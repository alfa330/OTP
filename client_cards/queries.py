# -*- coding: utf-8 -*-
"""SQL раздела «Карточка клиента».

Функции принимают ГОТОВЫЙ курсор (Database._get_cursor) и не управляют ни пулом, ни
транзакцией — их держит вызывающий: одно действие раздела меняет несколько таблиц
(карточка и её причины, запрос и его переписка), и один курсор держит их согласованными.

Время — наивное время Алматы; «сейчас» приходит аргументом (rules.now_almaty), а не
берётся в SQL: так его подставляют тесты и так оно одно на всё действие.
"""

import json

from psycopg2.extras import execute_values

from . import rules

# ─── Контекст доступа ────────────────────────────────────────────────────────

_ACCESS_CONTEXT_SQL = """
    SELECT u.name, u.role, u.status, u.department_id,
           ARRAY(SELECT h.id FROM departments h
                  WHERE h.head_user_id = u.id AND COALESCE(h.is_active, TRUE)),
           ARRAY(SELECT gom.group_id FROM group_operator_memberships gom
                  WHERE gom.operator_id = u.id AND gom.start_date <= CURRENT_DATE
                    AND (gom.end_date IS NULL OR gom.end_date >= CURRENT_DATE))
      FROM users u
     WHERE u.id = %(user_id)s
"""


def load_access_context(cursor, user_id):
    """Профиль для прав раздела. None — нет учётки.

    Группы — членство оператора на сегодня: по ним карточка включается не всему
    отделу, а линии (у Тез КЦ это группа техподдержки, без отдела продаж).
    """
    cursor.execute(_ACCESS_CONTEXT_SQL, {'user_id': int(user_id)})
    row = cursor.fetchone()
    if not row:
        return None
    name, role, status, department_id, headed, groups = row
    # Код отдела — для поимённых допусков к доске (access.BOARD_USER_IDS): id отдела у копий
    # базы свой, код — один.
    cursor.execute("""
        SELECT s.department_id, s.enabled, s.group_ids, d.code, s.see_all_roles
          FROM client_card_settings s
          LEFT JOIN departments d ON d.id = s.department_id
    """)
    departments = {int(dep): {'enabled': bool(enabled), 'group_ids': [int(x) for x in (group_ids or [])],
                              'code': str(code or '').strip().lower(),
                              'see_all_roles': rules.normalize_see_all(see_all)}
                   for dep, enabled, group_ids, code, see_all in cursor.fetchall()}
    # Отделы-получатели, где человек состоит (IC-370). Скрытый отдел операторам не
    # предлагается, но его запросы по-прежнему разбирают его люди.
    cursor.execute("""
        SELECT m.destination_id, m.role, dst.department_id, dst.title
          FROM client_card_destination_members m
          JOIN client_card_destinations dst ON dst.id = m.destination_id
         WHERE m.user_id = %s
    """, (int(user_id),))
    queues = {int(dest): {'role': role, 'department_id': int(dep), 'title': title}
              for dest, role, dep, title in cursor.fetchall()}
    return {
        'user_id': int(user_id),
        'name': name or '',
        'role': str(role or '').strip().lower(),
        'status': status,
        'department_id': int(department_id) if department_id is not None else None,
        'headed_ids': [int(x) for x in (headed or [])],
        'group_ids': [int(x) for x in (groups or [])],
        'departments': departments,
        'queues': queues,
    }


# ─── Настройки отдела ────────────────────────────────────────────────────────

_SETTINGS_COLUMNS = ('department_id', 'enabled', 'group_ids', 'wrapup_sec', 'alerts', 'alert_head',
                     'alert_chat_id', 'alert_chat_title', 'updated_by_name', 'updated_at',
                     'destination_required', 'see_all_roles', 'stage_labels', 'stages_hidden',
                     'default_destination_id')


def _settings(row):
    item = dict(zip(_SETTINGS_COLUMNS, row))
    alerts = item.get('alerts')
    if isinstance(alerts, str):
        alerts = json.loads(alerts or '{}')
    item['alerts'] = rules.normalize_alerts(alerts)
    item['group_ids'] = [int(x) for x in (item.get('group_ids') or [])]
    item['wrapup_sec'] = rules.normalize_wrapup(item.get('wrapup_sec'))
    labels = item.get('stage_labels')
    if isinstance(labels, str):
        labels = json.loads(labels or '{}')
    item['stage_labels'] = rules.normalize_stage_labels(labels)
    item['stages_hidden'] = rules.normalize_hidden_stages(item.get('stages_hidden'))
    item['see_all_roles'] = rules.normalize_see_all(item.get('see_all_roles'))
    item['destination_required'] = bool(item.get('destination_required'))
    return item


def get_settings(cursor, department_id):
    cursor.execute("SELECT " + ', '.join(_SETTINGS_COLUMNS) + " FROM client_card_settings WHERE department_id = %s",
                   (int(department_id),))
    row = cursor.fetchone()
    return _settings(row) if row else None


def provide_department(cursor, department_id):
    """Выдать раздел отделу: завести строку настроек (выключенной). Повтор ничего не меняет."""
    cursor.execute("""
        INSERT INTO client_card_settings (department_id) VALUES (%s)
        ON CONFLICT (department_id) DO NOTHING
    """, (int(department_id),))
    return get_settings(cursor, department_id)


def save_settings(cursor, department_id, fields, *, by, by_name, now):
    """Сохраняет названные поля настроек. Чего в fields нет — не трогает."""
    allowed = ('enabled', 'group_ids', 'wrapup_sec', 'alerts', 'alert_head', 'alert_chat_id', 'alert_chat_title',
               'destination_required', 'see_all_roles', 'stage_labels', 'stages_hidden', 'default_destination_id')
    sets, params = [], []
    for key in allowed:
        if key not in fields:
            continue
        value = fields[key]
        if key in ('alerts', 'stage_labels'):
            value = json.dumps(value, ensure_ascii=False)
        sets.append('%s = %%s' % key)
        params.append(value)
    if sets:
        params.extend([by, by_name, now, int(department_id)])
        cursor.execute("UPDATE client_card_settings SET " + ', '.join(sets)
                       + ", updated_by = %s, updated_by_name = %s, updated_at = %s WHERE department_id = %s",
                       params)
    return get_settings(cursor, department_id)


def departments(cursor, department_ids):
    """Отделы раздела с названиями — для переключателя у того, кто видит несколько."""
    ids = sorted({int(x) for x in department_ids or ()})
    if not ids:
        return []
    cursor.execute("""
        SELECT d.id, d.name, d.code, s.enabled
          FROM client_card_settings s
          JOIN departments d ON d.id = s.department_id
         WHERE d.id = ANY(%s)
         ORDER BY d.name, d.id
    """, (ids,))
    return [{'id': int(row[0]), 'name': row[1] or 'Отдел %s' % row[0], 'code': row[2], 'enabled': bool(row[3])}
            for row in cursor.fetchall()]


def all_departments(cursor):
    """Все действующие отделы — глобальному админу для «Выдать раздел отделу»."""
    cursor.execute("""
        SELECT d.id, d.name, (s.department_id IS NOT NULL)
          FROM departments d
          LEFT JOIN client_card_settings s ON s.department_id = d.id
         WHERE COALESCE(d.is_active, TRUE)
         ORDER BY d.name, d.id
    """)
    return [{'id': int(row[0]), 'name': row[1] or 'Отдел %s' % row[0], 'provided': bool(row[2])}
            for row in cursor.fetchall()]


def department_groups(cursor, department_id):
    """Действующие группы отдела — выбор «кому открывать карточку»."""
    cursor.execute("""
        SELECT id, name FROM groups
         WHERE department_id = %s AND status = 'active'
         ORDER BY name, id
    """, (int(department_id),))
    return [{'id': int(row[0]), 'name': row[1] or 'Группа %s' % row[0]} for row in cursor.fetchall()]


def user_department_id(cursor, user_id):
    cursor.execute("SELECT department_id FROM users WHERE id = %s", (int(user_id),))
    row = cursor.fetchone()
    return int(row[0]) if row and row[0] is not None else None


# ─── Причины обращения ───────────────────────────────────────────────────────

def categories(cursor, department_id, *, include_inactive=False):
    """Справочник причин деревом любой глубины: [{id, title, audience, direction, is_active, used, children}].

    audience — чья причина: водителя, клиента или третьего лица (rules.AUDIENCES); ветки
    приходят одним списком, основные причины каждой — в своём порядке. direction — дерево
    входящих или исходящих звонков (18.12.2026): оба приходят одним списком, делит экран.

    used — в скольких обращениях стоит причина или любая её подтема: такую нельзя
    удалить, только скрыть, и редактор говорит это до нажатия, а не ошибкой после.
    Без include_inactive (оператору) скрытая причина выпадает вместе со всей веткой.
    """
    cursor.execute("""
        SELECT c.id, c.parent_id, c.title, c.is_active, c.position,
               (SELECT COUNT(*) FROM client_card_topics t WHERE t.subcategory_id = c.id)
               + (SELECT COUNT(*) FROM client_card_topics t
                   WHERE t.category_id = c.id AND t.subcategory_id IS NULL),
               c.audience, c.direction
          FROM client_card_categories c
         WHERE c.department_id = %s
         ORDER BY c.position, c.id
    """, (int(department_id),))
    nodes, parents = {}, []
    for cat_id, parent_id, title, is_active, position, used, audience, direction in cursor.fetchall():
        nodes[int(cat_id)] = {'id': int(cat_id), 'title': title, 'audience': audience,
                              'direction': direction or rules.DIRECTION_IN,
                              'is_active': bool(is_active), 'position': int(position),
                              'used': int(used or 0), 'children': []}
        parents.append((int(cat_id), int(parent_id) if parent_id is not None else None))
    roots = []
    for cat_id, parent_id in parents:
        if parent_id is None:
            roots.append(nodes[cat_id])
        elif parent_id in nodes:
            nodes[parent_id]['children'].append(nodes[cat_id])

    def total(node):
        node['used'] += sum(total(child) for child in node['children'])
        return node['used']

    def visible(level):
        return [dict(node, children=visible(node['children'])) for node in level if node['is_active']]

    for root in roots:
        total(root)
    return roots if include_inactive else visible(roots)


def category_index(cursor, department_id):
    """{id: {'parent_id', 'is_active', 'has_children', 'title', 'audience'}} — для проверки
    выбора причин.

    Причины всех уровней одним словарём: путь и ветку по нему строит rules
    (category_path, category_subtree). has_children считает только видимые подтемы:
    причину, у которой все подтемы скрыты, выбирают саму.
    """
    cursor.execute("""
        SELECT c.id, c.parent_id, c.is_active, c.title,
               EXISTS (SELECT 1 FROM client_card_categories k
                        WHERE k.parent_id = c.id AND k.is_active),
               c.audience, c.direction
          FROM client_card_categories c
         WHERE c.department_id = %s
    """, (int(department_id),))
    return {int(row[0]): {'parent_id': int(row[1]) if row[1] is not None else None,
                          'is_active': bool(row[2]), 'title': row[3], 'has_children': bool(row[4]),
                          'audience': row[5], 'direction': row[6] or rules.DIRECTION_IN}
            for row in cursor.fetchall()}


def get_category(cursor, category_id):
    cursor.execute("""
        SELECT id, department_id, parent_id, title, is_active, position
          FROM client_card_categories WHERE id = %s
    """, (int(category_id),))
    row = cursor.fetchone()
    if not row:
        return None
    return {'id': int(row[0]), 'department_id': int(row[1]),
            'parent_id': int(row[2]) if row[2] is not None else None,
            'title': row[3], 'is_active': bool(row[4]), 'position': int(row[5])}


def create_category(cursor, department_id, *, title, parent_id, by, now, audience=rules.AUDIENCE_DEFAULT,
                    direction=rules.DIRECTION_IN):
    """Новая причина — в конец своего уровня.

    audience — чья причина (rules.AUDIENCES), direction — дерево входящих или исходящих звонков
    (18.12.2026); у подтемы оба всегда те же, что у причины над ней, присланные значения для
    неё не читаются.
    """
    cursor.execute("""
        INSERT INTO client_card_categories (department_id, parent_id, title, audience, direction, position,
                                            created_by, created_at, updated_at)
        VALUES (%(dep)s, %(parent)s, %(title)s,
                COALESCE((SELECT audience FROM client_card_categories WHERE id = %(parent)s), %(audience)s),
                COALESCE((SELECT direction FROM client_card_categories WHERE id = %(parent)s), %(direction)s),
                (SELECT COALESCE(MAX(position), 0) + 1 FROM client_card_categories
                  WHERE department_id = %(dep)s AND parent_id IS NOT DISTINCT FROM %(parent)s),
                %(by)s, %(now)s, %(now)s)
        RETURNING id
    """, {'dep': int(department_id), 'parent': parent_id, 'title': title, 'audience': audience,
          'direction': direction if direction in rules.DIRECTIONS else rules.DIRECTION_IN, 'by': by, 'now': now})
    return int(cursor.fetchone()[0])


def update_category(cursor, category_id, fields, *, now):
    sets, params = [], []
    for key in ('title', 'is_active'):
        if key in fields:
            sets.append('%s = %%s' % key)
            params.append(fields[key])
    if not sets:
        return
    params.extend([now, int(category_id)])
    cursor.execute("UPDATE client_card_categories SET " + ', '.join(sets) + ", updated_at = %s WHERE id = %s",
                   params)


# Причина и все её подтемы любого уровня — строками tree(id); параметр %(node)s.
_SUBTREE_SQL = """
    WITH RECURSIVE tree AS (
        SELECT id FROM client_card_categories WHERE id = %(node)s
        UNION ALL
        SELECT k.id FROM client_card_categories k JOIN tree ON k.parent_id = tree.id
    )
"""


def category_subtree_ids(cursor, category_id):
    """id причины и всех её подтем любого уровня."""
    cursor.execute(_SUBTREE_SQL + "SELECT id FROM tree", {'node': int(category_id)})
    return [int(row[0]) for row in cursor.fetchall()]


def category_in_use(cursor, category_id):
    """Стоит ли причина (или её подтема любого уровня) хоть в одном обращении."""
    cursor.execute(_SUBTREE_SQL + """
        SELECT EXISTS (
            SELECT 1 FROM client_card_topics t
             WHERE t.category_id IN (SELECT id FROM tree)
                OR t.subcategory_id IN (SELECT id FROM tree))
    """, {'node': int(category_id)})
    return bool(cursor.fetchone()[0])


def delete_category(cursor, category_id):
    cursor.execute("DELETE FROM client_card_categories WHERE id = %s", (int(category_id),))


def reorder_categories(cursor, department_id, parent_id, ordered_ids, *, now):
    """Порядок причин одного уровня — как в присланном списке. Чужие id молча не трогает."""
    ids = [int(x) for x in ordered_ids or ()]
    if not ids:
        return
    cursor.execute("""
        UPDATE client_card_categories c
           SET position = v.position, updated_at = %s
          FROM unnest(%s::int[]) WITH ORDINALITY AS v(id, position)
         WHERE c.id = v.id AND c.department_id = %s AND c.parent_id IS NOT DISTINCT FROM %s
    """, (now, ids, int(department_id), parent_id))


# ─── Аккаунты Тез и привязки номеров ─────────────────────────────────────────

_ACCOUNT_COLUMNS = ('id', 'kind', 'tez_id', 'full_name', 'phone', 'city', 'city_from_tez', 'status', 'status_text',
                    'registered_at', 'last_order_at', 'deleted_at', 'details', 'fetched_at')
_ACCOUNT_SELECT = ', '.join('a.' + column for column in _ACCOUNT_COLUMNS)


def _account(row):
    item = dict(zip(_ACCOUNT_COLUMNS, row))
    details = item.get('details')
    if isinstance(details, str):
        details = json.loads(details or '{}')
    item['details'] = details or {}
    item['id'] = int(item['id'])
    item['tez_id'] = int(item['tez_id'])
    return item


def get_account(cursor, account_id):
    cursor.execute("SELECT " + _ACCOUNT_SELECT + " FROM client_card_accounts a WHERE a.id = %s",
                   (int(account_id),))
    row = cursor.fetchone()
    return _account(row) if row else None


def upsert_account(cursor, account, *, by, now, fetched):
    """Записать аккаунт и вернуть его id.

    fetched=True — профиль пришёл из TEZ APP: поля обновляются, fetched_at двигается.
    fetched=False — известны только вид и ID (ссылка оператора): уже записанный
    профиль не трогаем — пустые поля ссылки не должны стирать то, что отдавал Тез.

    Город: пустой город Тез не стирает тот, что указал оператор; city_from_tez отмечает,
    что город отдал сам Тез, — такой оператор уже не правит (service._set_city).
    """
    params = {
        'kind': account['kind'], 'tez_id': int(account['tez_id']),
        'full_name': account.get('full_name'), 'phone': account.get('phone'),
        'city': account.get('city'), 'status': account.get('status'), 'status_text': account.get('status_text'),
        'registered_at': account.get('registered_at'), 'last_order_at': account.get('last_order_at'),
        'deleted_at': account.get('deleted_at'),
        'city_from_tez': bool(fetched and account.get('city')),
        'details': json.dumps(account.get('details') or {}, ensure_ascii=False, default=str),
        'fetched_at': now if fetched else None, 'by': by, 'now': now,
    }
    if fetched:
        cursor.execute("""
            INSERT INTO client_card_accounts (kind, tez_id, full_name, phone, city, city_from_tez, status,
                                              status_text, registered_at, last_order_at, deleted_at, details,
                                              fetched_at, created_by, created_at)
            VALUES (%(kind)s, %(tez_id)s, %(full_name)s, %(phone)s, %(city)s, %(city_from_tez)s, %(status)s,
                    %(status_text)s, %(registered_at)s, %(last_order_at)s, %(deleted_at)s, %(details)s,
                    %(fetched_at)s, %(by)s, %(now)s)
            ON CONFLICT (kind, tez_id) DO UPDATE
               SET full_name = COALESCE(EXCLUDED.full_name, client_card_accounts.full_name),
                   phone = COALESCE(EXCLUDED.phone, client_card_accounts.phone),
                   city = COALESCE(EXCLUDED.city, client_card_accounts.city),
                   city_from_tez = client_card_accounts.city_from_tez OR EXCLUDED.city_from_tez,
                   registered_at = COALESCE(EXCLUDED.registered_at, client_card_accounts.registered_at),
                   status = EXCLUDED.status, status_text = EXCLUDED.status_text,
                   last_order_at = EXCLUDED.last_order_at, deleted_at = EXCLUDED.deleted_at,
                   details = EXCLUDED.details, fetched_at = EXCLUDED.fetched_at
            RETURNING id
        """, params)
    else:
        cursor.execute("""
            INSERT INTO client_card_accounts (kind, tez_id, created_by, created_at)
            VALUES (%(kind)s, %(tez_id)s, %(by)s, %(now)s)
            ON CONFLICT (kind, tez_id) DO UPDATE SET kind = EXCLUDED.kind
            RETURNING id
        """, params)
    return int(cursor.fetchone()[0])


def set_account_city(cursor, account_id, city):
    """Город аккаунта со слов оператора — пока его не отдал TEZ APP (service._set_city)."""
    cursor.execute("UPDATE client_card_accounts SET city = %s WHERE id = %s", (city, int(account_id)))


def link_phone(cursor, phone, account_id, *, origin, by, by_name, now):
    """Закрепить аккаунт за номером. Уже закреплён — ничего не меняем: кто и когда
    привязал первым, тот и автор."""
    cursor.execute("""
        INSERT INTO client_card_phone_links (phone, account_id, origin, created_by, created_by_name, created_at)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (phone, account_id) DO NOTHING
    """, (phone, int(account_id), origin, by, by_name, now))


def phone_accounts(cursor, phone):
    """Аккаунты, закреплённые за номером. Первым — тот, по которому с этого номера
    обращались последним: его оператор выберет скорее всего.

    «Обращались» — по заполненным карточкам: выбор аккаунта в идущем звонке порядок
    не меняет, иначе строки прыгали бы под рукой оператора. Дальше — как отдаёт TEZ APP:
    действующие аккаунты, за ними удалённые. Найденные Тез по прежнему номеру (в профиле уже
    другой) — в самом конце, даже если по ним раньше обращались: номер мог перейти другому
    человеку, а обращения до смены номера про нового владельца ничего не говорят. Привязку
    оператора ссылкой «другой номер в профиле» вниз не опускает: звонить не с того номера, на
    который зарегистрирован, — ровно тот случай, ради которого её ставят. Среди равных —
    свежая привязка выше; найденные одним запросом в TEZ APP остаются в его порядке."""
    cursor.execute("""
        SELECT """ + _ACCOUNT_SELECT + """,
               l.id, l.origin, l.created_by, l.created_by_name, l.created_at,
               (SELECT MAX(c.created_at) FROM client_cards c
                 WHERE c.account_id = a.id AND c.phone = l.phone AND c.status = 'done') AS last_used
          FROM client_card_phone_links l
          JOIN client_card_accounts a ON a.id = l.account_id
         WHERE l.phone = %s
         ORDER BY (l.origin = 'tez' AND a.phone IS NOT NULL AND a.phone <> l.phone),
                  last_used DESC NULLS LAST,
                  (a.status IS NOT DISTINCT FROM 'deleted'),
                  l.created_at DESC, l.id
    """, (phone,))
    result = []
    width = len(_ACCOUNT_COLUMNS)
    for row in cursor.fetchall():
        account = _account(row[:width])
        account['link'] = {'id': int(row[width]), 'origin': row[width + 1], 'created_by': row[width + 2],
                           'created_by_name': row[width + 3], 'created_at': row[width + 4]}
        account['last_used_at'] = row[width + 5]
        result.append(account)
    return result


def get_link(cursor, link_id):
    cursor.execute("""
        SELECT id, phone, account_id, origin, created_by FROM client_card_phone_links WHERE id = %s
    """, (int(link_id),))
    row = cursor.fetchone()
    if not row:
        return None
    return {'id': int(row[0]), 'phone': row[1], 'account_id': int(row[2]), 'origin': row[3], 'created_by': row[4]}


def unlink_phone(cursor, link_id):
    cursor.execute("DELETE FROM client_card_phone_links WHERE id = %s", (int(link_id),))


def unlink_unconfirmed(cursor, link_ids, *, open_after):
    """Снять привязки, которые поставил поиск TEZ APP и которые он больше не подтверждает.

    Только найденные самим Тез и только те, которые не держит карточка этого номера (у
    любого оператора): заполненная — по аккаунту отсюда обращались; открытая, заведённая
    не раньше open_after, — её ещё заполняют, и выбранный аккаунт не должен пропасть из
    списка. Брошенный черновик старше этого срока привязку не держит: из черновиков он уже
    ушёл, а чужой аккаунт иначе остался бы на номере навсегда.
    """
    ids = [int(x) for x in link_ids or ()]
    if not ids:
        return
    cursor.execute("""
        DELETE FROM client_card_phone_links l
         WHERE l.id = ANY(%(ids)s) AND l.origin = 'tez'
           AND NOT EXISTS (SELECT 1 FROM client_cards c
                            WHERE c.phone = l.phone AND c.account_id = l.account_id
                              AND (c.status = 'done' OR (c.status = 'open' AND c.created_at >= %(open_after)s)))
    """, {'ids': ids, 'open_after': open_after})


def snapshot_account_status(cursor, card_id):
    """Запомнить в карточке статус её аккаунта в Тез — каким он был, когда карточку сохранили.

    Окно обращения показывает его, а не нынешний: водитель мог быть заблокирован, когда
    звонил, и разблокирован потом. Без аккаунта или без профиля из Тез — пусто.
    """
    cursor.execute("""
        UPDATE client_cards c
           SET account_status = (SELECT a.status FROM client_card_accounts a WHERE a.id = c.account_id),
               account_status_text = (SELECT a.status_text FROM client_card_accounts a WHERE a.id = c.account_id),
               account_deleted_at = (SELECT a.deleted_at FROM client_card_accounts a WHERE a.id = c.account_id)
         WHERE c.id = %s
    """, (int(card_id),))


def account_phones(cursor, account_id):
    """Номера, с которых обращались по аккаунту, — «звонит и с этих номеров»."""
    cursor.execute("""
        SELECT phone FROM client_card_phone_links WHERE account_id = %s ORDER BY created_at, id
    """, (int(account_id),))
    return [row[0] for row in cursor.fetchall()]


# ─── Карточка звонка ─────────────────────────────────────────────────────────

_CARD_COLUMNS = ('id', 'department_id', 'operator_id', 'operator_name', 'phone', 'direction', 'call_key',
                 'status', 'account_id', 'account_kind', 'city', 'comment', 'parent_id', 'wrapup_sec',
                 'created_at', 'answered_at', 'ended_at', 'completed_at', 'operator_sip', 'record_call_id',
                 'account_status', 'account_status_text', 'account_deleted_at',
                 # 18.12.2026: обращение из чата Тез через API партнёра — источник, ключ, номер, чат.
                 'source', 'partner_key_id', 'external_id', 'source_ref')
_CARD_SELECT = ', '.join('c.' + column for column in _CARD_COLUMNS)


def _card(row):
    item = dict(zip(_CARD_COLUMNS, row))
    item['id'] = int(item['id'])
    ref = item.get('source_ref')
    if isinstance(ref, str):
        ref = json.loads(ref or 'null')
    item['source_ref'] = ref if isinstance(ref, dict) else None
    item['source'] = item.get('source') or rules.SOURCE_CARD
    return item


def _category_paths(cursor, node_ids):
    """{id причины: [названия от основной причины до неё]} — одним запросом на все причины."""
    ids = sorted(node_ids)
    if not ids:
        return {}
    cursor.execute("""
        WITH RECURSIVE up AS (
            SELECT k.id AS node, k.parent_id, k.title, 0 AS height
              FROM client_card_categories k WHERE k.id = ANY(%s)
            UNION ALL
            SELECT up.node, p.parent_id, p.title, up.height + 1
              FROM up JOIN client_card_categories p ON p.id = up.parent_id
        )
        SELECT node, title FROM up ORDER BY node, height DESC
    """, (ids,))
    paths = {}
    for node, title in cursor.fetchall():
        paths.setdefault(int(node), []).append(title)
    return paths


def _attach_topics(cursor, cards):
    """Причины карточек — одним запросом на все.

    [{category_id, subcategory_id, title, sub_title, path}]: path — названия от основной
    причины до выбранной подтемы; title — основная причина, sub_title — всё, что под ней,
    одной строкой («Проблема с заказом → Не может завершить заказ») или None.
    """
    ids = [card['id'] for card in cards]
    for card in cards:
        card['topics'] = []
    if not ids:
        return cards
    cursor.execute("""
        SELECT t.card_id, t.category_id, t.subcategory_id
          FROM client_card_topics t
         WHERE t.card_id = ANY(%s)
         ORDER BY t.card_id, t.position, t.id
    """, (ids,))
    rows = cursor.fetchall()
    paths = _category_paths(cursor, {int(row[2] if row[2] is not None else row[1]) for row in rows})
    by_card = {card['id']: card for card in cards}
    for card_id, category_id, subcategory_id in rows:
        titles = paths.get(int(subcategory_id if subcategory_id is not None else category_id)) or []
        by_card[int(card_id)]['topics'].append({
            'category_id': int(category_id),
            'subcategory_id': int(subcategory_id) if subcategory_id is not None else None,
            'title': titles[0] if titles else None,
            'sub_title': rules.PATH_SEPARATOR.join(titles[1:]) or None,
            'path': titles,
        })
    return cards


def open_card(cursor, *, department_id, operator_id, operator_name, phone, direction, call_key,
              wrapup_sec, now):
    """Карточка звонка: новая или уже заведённая по этому же звонку. Возвращает (id, создана)."""
    if call_key:
        cursor.execute("SELECT id FROM client_cards WHERE operator_id = %s AND call_key = %s",
                       (int(operator_id), call_key))
        row = cursor.fetchone()
        if row:
            return int(row[0]), False
    # operator_sip — внутренний номер оператора СЕЙЧАС: по нему потом ищется запись разговора,
    # а номер со временем закрепляют за другим человеком.
    cursor.execute("""
        INSERT INTO client_cards (department_id, operator_id, operator_name, phone, direction, call_key,
                                  wrapup_sec, operator_sip, created_at, updated_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s,
                (SELECT NULLIF(btrim(COALESCE(u.sip_number, '')), '') FROM users u WHERE u.id = %s),
                %s, %s)
        ON CONFLICT (operator_id, call_key) WHERE call_key IS NOT NULL DO NOTHING
        RETURNING id
    """, (int(department_id), int(operator_id), operator_name, phone, direction, call_key or None,
          int(wrapup_sec), int(operator_id), now, now))
    row = cursor.fetchone()
    if row:
        return int(row[0]), True
    # Гонка двух запросов одного звонка: строку завёл соседний.
    cursor.execute("SELECT id FROM client_cards WHERE operator_id = %s AND call_key = %s",
                   (int(operator_id), call_key))
    return int(cursor.fetchone()[0]), False


# Карточка чата, которую открыл сам чат, а оператор ещё ничего в неё не внёс (ни причины, ни комментария,
# ни запроса), — не обращение: переход в другой чат её гасит (void_untouched_chat_cards), а последнюю
# открытую журнал, «Обращения» и отчёт не показывают, как не показывают несостоявшийся звонок.
_CHAT_DRAFT = """(c.direction = 'chat' AND c.status = 'open' AND COALESCE(btrim(c.comment), '') = ''
                AND NOT EXISTS (SELECT 1 FROM client_card_topics dt WHERE dt.card_id = c.id)
                AND NOT EXISTS (SELECT 1 FROM client_card_requests dr WHERE dr.card_id = c.id))"""
COUNTED_CARD = "c.status <> 'void' AND NOT " + _CHAT_DRAFT


def card_directions(cursor, card_ids):
    """Вид карточек (звонок in/out или переписка chat) по их id: {id: direction}."""
    ids = sorted({int(x) for x in card_ids or () if x is not None})
    if not ids:
        return {}
    cursor.execute("SELECT id, direction FROM client_cards WHERE id = ANY(%s)", (ids,))
    return {int(row[0]): row[1] for row in cursor.fetchall()}


def open_chat_card_id(cursor, operator_id, prefix):
    """Незаконченная карточка этого чата у оператора (последняя) или None."""
    cursor.execute("""
        SELECT id FROM client_cards
         WHERE operator_id = %s AND direction = 'chat' AND status = 'open'
           AND left(call_key, %s) = %s
         ORDER BY created_at DESC, id DESC LIMIT 1
    """, (int(operator_id), len(prefix), prefix))
    row = cursor.fetchone()
    return int(row[0]) if row else None


def void_untouched_chat_cards(cursor, operator_id, *, keep_prefix, now):
    """Пустые карточки других чатов оператора — «не состоялись»: открыть чат ещё не значит
    обратиться (как звонок без разговора и без записи, rules.void_on_end). Пустая — без причины,
    комментария и запроса; выбранный аккаунт записью не считается (rules.is_untouched)."""
    cursor.execute("""
        UPDATE client_cards c SET status = 'void', updated_at = %s
         WHERE c.operator_id = %s AND c.direction = 'chat' AND c.status = 'open'
           AND left(c.call_key, %s) <> %s
           AND COALESCE(btrim(c.comment), '') = ''
           AND NOT EXISTS (SELECT 1 FROM client_card_topics t WHERE t.card_id = c.id)
           AND NOT EXISTS (SELECT 1 FROM client_card_requests r WHERE r.card_id = c.id)
    """, (now, int(operator_id), len(keep_prefix), keep_prefix))
    return cursor.rowcount


def get_card(cursor, card_id, *, for_update=False):
    cursor.execute("SELECT " + _CARD_SELECT + " FROM client_cards c WHERE c.id = %s"
                   + (" FOR UPDATE" if for_update else ""), (int(card_id),))
    row = cursor.fetchone()
    if not row:
        return None
    return _attach_topics(cursor, [_card(row)])[0]


def update_card(cursor, card_id, fields, *, now):
    """Меняет названные поля карточки."""
    allowed = ('status', 'account_id', 'account_kind', 'city', 'comment', 'parent_id', 'wrapup_sec',
               'answered_at', 'ended_at', 'completed_at')
    sets, params = [], []
    for key in allowed:
        if key in fields:
            sets.append('%s = %%s' % key)
            params.append(fields[key])
    params.extend([now, int(card_id)])
    cursor.execute("UPDATE client_cards SET " + ', '.join(sets + ['updated_at = %s']) + " WHERE id = %s", params)


def set_record_call(cursor, card_id, call_id):
    """Номер звонка у АТС, найденный для карточки (records.py), — чтобы не искать его заново.
    Это не правка оператора: updated_at не трогаем."""
    cursor.execute("UPDATE client_cards SET record_call_id = %s WHERE id = %s", (str(call_id), int(card_id)))


def operator_sip(cursor, user_id):
    """Внутренний номер сотрудника на АТС сейчас (users.sip_number) или None."""
    cursor.execute("SELECT NULLIF(btrim(COALESCE(sip_number, '')), '') FROM users WHERE id = %s", (int(user_id),))
    row = cursor.fetchone()
    return row[0] if row else None


def department_code(cursor, department_id):
    """Код отдела строчными ('tez') или ''. По нему выбирается АТС отдела (records.py)."""
    cursor.execute("SELECT lower(COALESCE(code, '')) FROM departments WHERE id = %s", (int(department_id),))
    row = cursor.fetchone()
    return row[0] if row else ''


def set_topics(cursor, card_id, topics):
    """Причины карточки — полной заменой, в присланном порядке."""
    cursor.execute("DELETE FROM client_card_topics WHERE card_id = %s", (int(card_id),))
    if topics:
        execute_values(cursor, """
            INSERT INTO client_card_topics (card_id, category_id, subcategory_id, position) VALUES %s
        """, [(int(card_id), category_id, subcategory_id, index)
              for index, (category_id, subcategory_id) in enumerate(topics)])


def operator_pending(cursor, operator_id, *, since):
    """Незаполненные карточки оператора со времени since: то, что ему осталось доделать."""
    # Карточки переписки («Чаты Тез») — не черновики телефона: их продолжают в самом чате.
    cursor.execute("SELECT " + _CARD_SELECT + """
          FROM client_cards c
         WHERE c.operator_id = %s AND c.status = 'open' AND c.created_at >= %s
           AND c.direction <> 'chat'
         ORDER BY c.created_at DESC, c.id DESC
         LIMIT 30
    """, (int(operator_id), since))
    return _attach_topics(cursor, [_card(row) for row in cursor.fetchall()])


def account_names(cursor, account_ids):
    """Подписи аккаунтов для списков: {id: {kind, tez_id, full_name, city}}."""
    ids = sorted({int(x) for x in account_ids if x})
    if not ids:
        return {}
    cursor.execute("SELECT id, kind, tez_id, full_name, city, phone FROM client_card_accounts WHERE id = ANY(%s)",
                   (ids,))
    return {int(row[0]): {'id': int(row[0]), 'kind': row[1], 'tez_id': int(row[2]), 'full_name': row[3],
                          'city': row[4], 'phone': row[5]} for row in cursor.fetchall()}


def _search_clause(search, params):
    """Условие поиска по обращениям: цифры — номер телефона или ID аккаунта, слова —
    комментарий, причина, имя аккаунта и оператора.

    Причина ищется по названию любого уровня: «проблема с заказом» найдёт и карточки с её
    подтемами. Запросу нужен %(dep)s — отдел, чей справочник причин смотреть."""
    text = str(search or '').strip()
    if not text:
        return ''
    digits = ''.join(ch for ch in text if ch.isdigit())
    if digits and len(digits) >= 3 and not any(ch.isalpha() for ch in text):
        params['search_digits'] = '%' + digits + '%'
        params['search_id'] = int(digits) if len(digits) <= 12 else -1
        return """ AND (c.phone LIKE %(search_digits)s
                        OR EXISTS (SELECT 1 FROM client_card_accounts sa
                                    WHERE sa.id = c.account_id AND sa.tez_id = %(search_id)s))"""
    params['search_text'] = '%' + text.replace('\\', '\\\\').replace('%', r'\%').replace('_', r'\_') + '%'
    return """ AND (c.comment ILIKE %(search_text)s
                    OR c.operator_name ILIKE %(search_text)s
                    OR EXISTS (SELECT 1 FROM client_card_accounts sa
                                WHERE sa.id = c.account_id AND sa.full_name ILIKE %(search_text)s)
                    OR EXISTS (SELECT 1 FROM client_card_topics st
                                WHERE st.card_id = c.id
                                  AND COALESCE(st.subcategory_id, st.category_id) IN (
                                      WITH RECURSIVE hit AS (
                                          SELECT sc.id FROM client_card_categories sc
                                           WHERE sc.department_id = %(dep)s AND sc.title ILIKE %(search_text)s
                                          UNION
                                          SELECT k.id FROM client_card_categories k
                                            JOIN hit ON k.parent_id = hit.id)
                                      SELECT id FROM hit)))"""


def history(cursor, department_id, *, account_id=None, phone=None, search=None, exclude_id=None,
            before_id=None, limit=30):
    """Обращения человека: по аккаунту и по номеру, с которого он звонит.

    Аккаунт выбран — его обращения с любых номеров плюс обращения с этого номера, где
    аккаунт так и не указали. Аккаунта нет — всё, что было с этого номера. Ни того, ни
    другого (поиск «по всем») — обращения отдела. Несостоявшиеся звонки и нетронутые
    карточки чатов не показываем.
    """
    params = {'dep': int(department_id), 'limit': int(limit) + 1}
    where = ["c.department_id = %(dep)s", COUNTED_CARD]
    if account_id and phone:
        params.update(account=int(account_id), phone=phone)
        where.append("(c.account_id = %(account)s OR (c.phone = %(phone)s AND c.account_id IS NULL))")
    elif account_id:
        params['account'] = int(account_id)
        where.append("c.account_id = %(account)s")
    elif phone:
        params['phone'] = phone
        where.append("c.phone = %(phone)s")
    if exclude_id:
        params['exclude'] = int(exclude_id)
        where.append("c.id <> %(exclude)s")
    if before_id:
        params['before'] = int(before_id)
        where.append("c.id < %(before)s")
    sql = ("SELECT " + _CARD_SELECT + " FROM client_cards c WHERE " + ' AND '.join(where)
           + _search_clause(search, params) + " ORDER BY c.id DESC LIMIT %(limit)s")
    cursor.execute(sql, params)
    rows = [_card(row) for row in cursor.fetchall()]
    has_more = len(rows) > int(limit)
    return _attach_topics(cursor, rows[:int(limit)]), has_more


def journal(cursor, department_id, *, operator_id=None, date_from=None, date_to=None, category_id=None,
            state=None, search=None, now=None, before_id=None, limit=50, direction=None):
    """Журнал обращений отдела для портала. operator_id — «только мои» у оператора;
    direction — только входящие или только исходящие звонки (18.12.2026).

    state: done — заполненные, pending — не заполненные (звонок кончился или завис).
    category_id — причина любого уровня: в журнал попадают и карточки с её подтемами.
    """
    params = {'dep': int(department_id), 'limit': int(limit) + 1}
    where = ["c.department_id = %(dep)s", COUNTED_CARD]
    if direction in rules.DIRECTIONS:
        where.append(_card_direction_where(params, direction))
    if operator_id:
        params['operator'] = int(operator_id)
        where.append("c.operator_id = %(operator)s")
    if date_from:
        params['date_from'] = date_from
        where.append("c.created_at >= %(date_from)s")
    if date_to:
        params['date_to'] = date_to
        where.append("c.created_at < %(date_to)s")
    if category_id:
        params['nodes'] = category_subtree_ids(cursor, category_id)
        where.append("""EXISTS (SELECT 1 FROM client_card_topics jt
                                 WHERE jt.card_id = c.id
                                   AND COALESCE(jt.subcategory_id, jt.category_id) = ANY(%(nodes)s))""")
    if state == 'done':
        where.append("c.status = 'done'")
    elif state == 'pending':
        where.append("c.status = 'open'")
    if before_id:
        params['before'] = int(before_id)
        where.append("c.id < %(before)s")
    sql = ("SELECT " + _CARD_SELECT + " FROM client_cards c WHERE " + ' AND '.join(where)
           + _search_clause(search, params) + " ORDER BY c.id DESC LIMIT %(limit)s")
    cursor.execute(sql, params)
    rows = [_card(row) for row in cursor.fetchall()]
    has_more = len(rows) > int(limit)
    return _attach_topics(cursor, rows[:int(limit)]), has_more


def card_requests(cursor, card_ids):
    """Запросы по карточкам: {card_id: [{id, destination_title, status, stage, …}]}."""
    ids = sorted({int(x) for x in card_ids if x})
    if not ids:
        return {}
    # Тип, ответственный и причина — строке запроса в карточке звонка; по причине карточка не
    # предлагает второй запрос (18.12.2026, запрос прямо в карточке).
    cursor.execute("""
        SELECT r.card_id, r.id, r.destination_title, r.status, r.stage, r.delivery_status, r.created_at,
               r.last_inbound_at, r.type_title, r.assignee_name, r.topic_category_id, r.topic_subcategory_id
          FROM client_card_requests r
         WHERE r.card_id = ANY(%s)
         ORDER BY r.id
    """, (ids,))
    result = {}
    for (card_id, request_id, title, status, stage, delivery, created_at, inbound_at, type_title, assignee_name,
         topic_category_id, topic_subcategory_id) in cursor.fetchall():
        result.setdefault(int(card_id), []).append({
            'id': int(request_id), 'destination_title': title, 'status': status, 'stage': stage,
            'delivery_status': delivery, 'created_at': created_at, 'last_inbound_at': inbound_at,
            'type_title': type_title, 'assignee_name': assignee_name,
            'topic_category_id': topic_category_id, 'topic_subcategory_id': topic_subcategory_id})
    return result


# ─── Адресаты запросов ───────────────────────────────────────────────────────

_DESTINATION_COLUMNS = ('id', 'department_id', 'title', 'chat_id', 'chat_title', 'mention_usernames',
                        'position', 'is_active', 'accept_min', 'resolve_min', 'pause_on_info', 'category_ids')


def _destination(row):
    item = dict(zip(_DESTINATION_COLUMNS, row))
    item['id'] = int(item['id'])
    item['is_ready'] = item['chat_id'] is not None
    item['pause_on_info'] = bool(item.get('pause_on_info'))
    item['category_ids'] = sorted(int(x) for x in (item.get('category_ids') or ()))
    return item


def destinations(cursor, department_id, *, include_inactive=False):
    cursor.execute("SELECT " + ', '.join(_DESTINATION_COLUMNS) + """
          FROM client_card_destinations
         WHERE department_id = %s AND (%s OR is_active)
         ORDER BY position, id
    """, (int(department_id), bool(include_inactive)))
    return [_destination(row) for row in cursor.fetchall()]


def get_destination(cursor, destination_id):
    cursor.execute("SELECT " + ', '.join(_DESTINATION_COLUMNS)
                   + " FROM client_card_destinations WHERE id = %s", (int(destination_id),))
    row = cursor.fetchone()
    return _destination(row) if row else None


def create_destination(cursor, department_id, fields, *, by, now):
    cursor.execute("""
        INSERT INTO client_card_destinations (department_id, title, chat_id, chat_title, mention_usernames,
                                              accept_min, resolve_min, pause_on_info, category_ids,
                                              position, created_by, created_at, updated_at)
        VALUES (%(dep)s, %(title)s, %(chat_id)s, %(chat_title)s, %(mentions)s,
                %(accept)s, %(resolve)s, %(pause)s, %(categories)s,
                (SELECT COALESCE(MAX(position), 0) + 1 FROM client_card_destinations
                  WHERE department_id = %(dep)s),
                %(by)s, %(now)s, %(now)s)
        RETURNING id
    """, {'dep': int(department_id), 'title': fields['title'], 'chat_id': fields.get('chat_id'),
          'chat_title': fields.get('chat_title'), 'mentions': fields.get('mention_usernames'),
          'accept': fields.get('accept_min'), 'resolve': fields.get('resolve_min'),
          'pause': bool(fields.get('pause_on_info', True)), 'categories': list(fields.get('category_ids') or []),
          'by': by, 'now': now})
    return int(cursor.fetchone()[0])


def update_destination(cursor, destination_id, fields, *, now):
    sets, params = [], []
    for key in ('title', 'chat_id', 'chat_title', 'mention_usernames', 'is_active', 'accept_min', 'resolve_min',
                'pause_on_info', 'category_ids'):
        if key in fields:
            sets.append('%s = %%s' % key)
            params.append(fields[key])
    if not sets:
        return
    params.extend([now, int(destination_id)])
    cursor.execute("UPDATE client_card_destinations SET " + ', '.join(sets)
                   + ", updated_at = %s WHERE id = %s", params)


def destination_in_use(cursor, destination_id):
    cursor.execute("SELECT EXISTS (SELECT 1 FROM client_card_requests WHERE destination_id = %s)",
                   (int(destination_id),))
    return bool(cursor.fetchone()[0])


def delete_destination(cursor, destination_id):
    cursor.execute("DELETE FROM client_card_destinations WHERE id = %s", (int(destination_id),))


# ─── Люди отделов-получателей (IC-370) ───────────────────────────────────────

def destination_members(cursor, destination_ids):
    """Люди отделов: {id отдела: [{user_id, name, role, department, working}]} по роли и имени.

    working=False — человек уволен: в отделе он числится (снять его — решение руководителя),
    но запросы ему больше не назначаются и уведомления не идут.
    """
    ids = sorted({int(x) for x in destination_ids or () if x})
    if not ids:
        return {}
    cursor.execute("""
        SELECT m.destination_id, m.user_id, u.name, m.role, d.name,
               COALESCE(u.status, 'working') NOT IN ('fired', 'dismissal')
          FROM client_card_destination_members m
          LEFT JOIN users u ON u.id = m.user_id
          LEFT JOIN departments d ON d.id = u.department_id
         WHERE m.destination_id = ANY(%s)
         ORDER BY m.destination_id, CASE m.role WHEN 'lead' THEN 0 ELSE 1 END, u.name, m.user_id
    """, (ids,))
    result = {}
    for dest, user_id, name, role, department, working in cursor.fetchall():
        result.setdefault(int(dest), []).append({
            'user_id': int(user_id), 'name': name or 'Сотрудник %s' % user_id, 'role': role,
            'department': department, 'working': bool(working)})
    return result


def set_destination_members(cursor, destination_id, members, *, by, now):
    """Состав отдела полным списком [(user_id, role)]: кого нет — убираем, роль — обновляем."""
    destination_id = int(destination_id)
    ids = [int(user_id) for user_id, _role in members]
    cursor.execute("""
        DELETE FROM client_card_destination_members
         WHERE destination_id = %s AND NOT (user_id = ANY(%s))
    """, (destination_id, ids))
    if members:
        execute_values(cursor, """
            INSERT INTO client_card_destination_members (destination_id, user_id, role, added_by, added_at)
            VALUES %s
            ON CONFLICT (destination_id, user_id) DO UPDATE SET role = EXCLUDED.role
        """, [(destination_id, int(user_id), role, by, now) for user_id, role in members])


def existing_user_ids(cursor, user_ids):
    """Какие из названных учёток есть и работают — других в отдел не добавляем."""
    ids = sorted({int(x) for x in user_ids or () if x})
    if not ids:
        return set()
    cursor.execute("""
        SELECT id FROM users
         WHERE id = ANY(%s) AND COALESCE(status, 'working') NOT IN ('fired', 'dismissal')
    """, (ids,))
    return {int(row[0]) for row in cursor.fetchall()}


def queue_people(cursor, destination_id, roles=rules.MEMBER_ROLES):
    """Работающие люди отдела-получателя с данными ролями: [user_id]."""
    if destination_id is None:
        return []
    cursor.execute("""
        SELECT m.user_id
          FROM client_card_destination_members m
          JOIN users u ON u.id = m.user_id
         WHERE m.destination_id = %s AND m.role = ANY(%s)
           AND COALESCE(u.status, 'working') NOT IN ('fired', 'dismissal')
         ORDER BY m.user_id
    """, (int(destination_id), list(roles)))
    return [int(row[0]) for row in cursor.fetchall()]


def people_search(cursor, text, limit=30):
    """Сотрудники для выбора в отдел-получатель: по имени, работающие. [{id, name, department}]."""
    query = str(text or '').strip()
    params = {'limit': int(limit)}
    where = ["COALESCE(u.status, 'working') NOT IN ('fired', 'dismissal')"]
    if query:
        params['q'] = '%' + query.replace('\\', '\\\\').replace('%', r'\%').replace('_', r'\_') + '%'
        where.append("u.name ILIKE %(q)s")
    cursor.execute("""
        SELECT u.id, u.name, d.name
          FROM users u
          LEFT JOIN departments d ON d.id = u.department_id
         WHERE """ + ' AND '.join(where) + """
         ORDER BY u.name, u.id
         LIMIT %(limit)s
    """, params)
    return [{'id': int(row[0]), 'name': row[1] or 'Сотрудник %s' % row[0], 'department': row[2]}
            for row in cursor.fetchall()]


# ─── Типы запросов (IC-370, п. 1) ────────────────────────────────────────────

_TYPE_COLUMNS = ('id', 'destination_id', 'title', 'fields', 'order_required', 'files_required', 'accept_min',
                 'resolve_min', 'position', 'is_active', 'category_ids')


def _request_type(row):
    item = dict(zip(_TYPE_COLUMNS, row))
    item['id'] = int(item['id'])
    item['destination_id'] = int(item['destination_id'])
    fields = item.get('fields')
    if isinstance(fields, str):
        fields = json.loads(fields or '[]')
    item['fields'] = fields if isinstance(fields, list) else []
    item['order_required'] = bool(item.get('order_required'))
    item['files_required'] = bool(item.get('files_required'))
    item['is_active'] = bool(item.get('is_active'))
    item['category_ids'] = sorted(int(x) for x in (item.get('category_ids') or ()))
    return item


def request_types(cursor, destination_ids, *, include_inactive=False):
    """Типы запросов отделов-получателей в порядке показа: [{id, destination_id, title, fields, …}]."""
    ids = sorted({int(x) for x in destination_ids or () if x})
    if not ids:
        return []
    cursor.execute("SELECT " + ', '.join(_TYPE_COLUMNS) + """
          FROM client_card_request_types
         WHERE destination_id = ANY(%s) AND (%s OR is_active)
         ORDER BY destination_id, position, id
    """, (ids, bool(include_inactive)))
    return [_request_type(row) for row in cursor.fetchall()]


def get_request_type(cursor, type_id):
    cursor.execute("SELECT " + ', '.join(_TYPE_COLUMNS) + " FROM client_card_request_types WHERE id = %s",
                   (int(type_id),))
    row = cursor.fetchone()
    return _request_type(row) if row else None


def create_request_type(cursor, destination_id, fields, *, by, now):
    cursor.execute("""
        INSERT INTO client_card_request_types (destination_id, title, fields, order_required, files_required,
                                               accept_min, resolve_min, category_ids, position, created_by,
                                               created_at, updated_at)
        VALUES (%(dest)s, %(title)s, %(fields)s, %(order)s, %(files)s, %(accept)s, %(resolve)s, %(categories)s,
                (SELECT COALESCE(MAX(position), 0) + 1 FROM client_card_request_types
                  WHERE destination_id = %(dest)s),
                %(by)s, %(now)s, %(now)s)
        RETURNING id
    """, {'dest': int(destination_id), 'title': fields['title'],
          'fields': json.dumps(fields.get('fields') or [], ensure_ascii=False),
          'order': bool(fields.get('order_required')), 'files': bool(fields.get('files_required')),
          'accept': fields.get('accept_min'), 'resolve': fields.get('resolve_min'),
          'categories': list(fields.get('category_ids') or []), 'by': by, 'now': now})
    return int(cursor.fetchone()[0])


def update_request_type(cursor, type_id, fields, *, now):
    sets, params = [], []
    for key in ('title', 'fields', 'order_required', 'files_required', 'accept_min', 'resolve_min', 'is_active',
                'category_ids'):
        if key in fields:
            value = fields[key]
            if key == 'fields':
                value = json.dumps(value or [], ensure_ascii=False)
            sets.append('%s = %%s' % key)
            params.append(value)
    if not sets:
        return
    params.extend([now, int(type_id)])
    cursor.execute("UPDATE client_card_request_types SET " + ', '.join(sets)
                   + ", updated_at = %s WHERE id = %s", params)


def request_type_in_use(cursor, type_id):
    cursor.execute("SELECT EXISTS (SELECT 1 FROM client_card_requests WHERE type_id = %s)", (int(type_id),))
    return bool(cursor.fetchone()[0])


def delete_request_type(cursor, type_id):
    cursor.execute("DELETE FROM client_card_request_types WHERE id = %s", (int(type_id),))


def reorder_request_types(cursor, destination_id, ordered_ids, *, now):
    """Порядок типов отдела — как прислан; чужие id не трогаем."""
    for position, type_id in enumerate(ordered_ids, start=1):
        cursor.execute("""
            UPDATE client_card_request_types SET position = %s, updated_at = %s
             WHERE id = %s AND destination_id = %s
        """, (position, now, int(type_id), int(destination_id)))


def move_chat(cursor, old_chat_id, new_chat_id, *, now):
    """Группа стала супергруппой: её id сменился навсегда — переносим адресатов и алерты."""
    cursor.execute("UPDATE client_card_destinations SET chat_id = %s, updated_at = %s WHERE chat_id = %s",
                   (int(new_chat_id), now, int(old_chat_id)))
    cursor.execute("UPDATE client_card_settings SET alert_chat_id = %s WHERE alert_chat_id = %s",
                   (int(new_chat_id), int(old_chat_id)))


def bot_chats(cursor):
    """Группы, где бот состоит, — для привязки адресата и чата алертов. Тот же реестр,
    что у «Обращений» и заявок в IT (it_ticket_channels)."""
    cursor.execute("""
        SELECT c.chat_id, c.title
          FROM it_ticket_channels c
         WHERE c.is_active AND c.chat_type IN ('group', 'supergroup')
         ORDER BY c.title NULLS LAST, c.chat_id
    """)
    return [{'chat_id': int(row[0]), 'title': row[1] or ('Чат %s' % row[0])} for row in cursor.fetchall()]


def chat_title(cursor, chat_id):
    """Название группы из реестра чатов бота. None — бот в ней не состоит."""
    cursor.execute("""
        SELECT title FROM it_ticket_channels
         WHERE chat_id = %s AND is_active AND chat_type IN ('group', 'supergroup')
    """, (int(chat_id),))
    row = cursor.fetchone()
    return (row[0] or 'Чат %s' % chat_id) if row else None


# ─── Запросы в другие отделы ─────────────────────────────────────────────────

_REQUEST_COLUMNS = ('id', 'department_id', 'card_id', 'destination_id', 'destination_title', 'body', 'status',
                    'stage', 'stage_changed_at', 'stage_changed_by_name',
                    'account_id', 'phone', 'topic_title', 'created_by', 'created_by_name', 'tg_chat_id',
                    'tg_chat_title', 'tg_message_id', 'delivery_status', 'delivery_error', 'first_reply_at',
                    'last_message_at', 'last_inbound_at', 'author_unread_count', 'author_unread_at',
                    'resolved_at', 'resolved_by_name', 'created_at',
                    # IC-370: тип и его поля, заказ, город, ответственный, сроки, итог.
                    'type_id', 'type_title', 'fields', 'order_number', 'city', 'assignee_id', 'assignee_name',
                    'assigned_at', 'accepted_at', 'accept_due_at', 'resolve_due_at', 'paused_at', 'resolution',
                    'reopen_count', 'accept_overdue_at', 'resolve_overdue_at',
                    # 17.12.2026: своя причина запроса (запрос на каждую причину карточки).
                    'topic_category_id', 'topic_subcategory_id',
                    # 18.12.2026: источник (звонок или чат Тез), ключ партнёра, его номер и чат.
                    'source', 'source_ref', 'external_id', 'partner_key_id',
                    # 18.12.2026: направление звонка карточки — входящие и исходящие раздельно.
                    'direction')
# Участники (присоединившиеся) — подзапросом: по ним решаются права (access.is_participant).
_REQUEST_SELECT = (', '.join('r.' + column for column in _REQUEST_COLUMNS)
                   + ", ARRAY(SELECT p.user_id FROM client_card_request_participants p"
                     " WHERE p.request_id = r.id ORDER BY p.joined_at, p.user_id)")


def _request(row):
    item = dict(zip(_REQUEST_COLUMNS, row))
    item['participant_ids'] = [int(x) for x in (row[len(_REQUEST_COLUMNS)] or [])] \
        if len(row) > len(_REQUEST_COLUMNS) else []
    item['id'] = int(item['id'])
    fields = item.get('fields')
    if isinstance(fields, str):
        fields = json.loads(fields or '[]')
    item['fields'] = fields if isinstance(fields, list) else []
    item['reopen_count'] = int(item.get('reopen_count') or 0)
    ref = item.get('source_ref')
    if isinstance(ref, str):
        ref = json.loads(ref or 'null')
    item['source_ref'] = ref if isinstance(ref, dict) else None
    item['source'] = item.get('source') or rules.SOURCE_CARD
    return item


def create_request(cursor, *, department_id, card_id, destination, body, account_id, phone, topic_title,
                   by, by_name, now, request_type=None, fields=None, order_number=None, city=None,
                   accept_due_at=None, resolve_due_at=None, topic=None, source=rules.SOURCE_CARD,
                   partner_key_id=None, external_id=None, source_ref=None, direction=rules.DIRECTION_IN):
    """Новый запрос — в первую колонку доски. destination None — только на доске: в
    Telegram ему уходить некуда (доставка 'none'); с отделом без Telegram-группы — тоже.

    request_type, fields, order_number, city и сроки — IC-370: тип запроса и снимок его
    полей, номер заказа, город обратившегося, когда запрос должны принять и решить.
    source, partner_key_id, external_id, source_ref — откуда запрос (18.12.2026): из карточки
    звонка или из чата Тез через API партнёра, его номер у партнёра и сам чат.
    direction — входящий или исходящий звонок карточки (18.12.2026); у чата Тез — входящий.
    """
    destination = destination or {}
    request_type = request_type or {}
    delivery = rules.DELIVERY_PENDING if destination.get('chat_id') else rules.DELIVERY_NONE
    cursor.execute("""
        INSERT INTO client_card_requests (department_id, card_id, destination_id, destination_title, body,
                                          account_id, phone, topic_title, created_by, created_by_name,
                                          tg_chat_id, tg_chat_title, delivery_status, stage,
                                          type_id, type_title, fields, order_number, city,
                                          accept_due_at, resolve_due_at, topic_category_id, topic_subcategory_id,
                                          source, partner_key_id, external_id, source_ref,
                                          direction, last_message_at, created_at, updated_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s)
        RETURNING id
    """, (int(department_id), card_id, destination.get('id'), destination.get('title'), body, account_id, phone,
          topic_title, by, by_name, destination.get('chat_id'), destination.get('chat_title'), delivery,
          rules.STAGE_NEW, request_type.get('id'), request_type.get('title'),
          json.dumps(fields or [], ensure_ascii=False), order_number, city, accept_due_at, resolve_due_at,
          (topic or {}).get('category_id'), (topic or {}).get('subcategory_id'),
          source or rules.SOURCE_CARD, partner_key_id, external_id,
          json.dumps(source_ref, ensure_ascii=False) if source_ref else None,
          direction if direction in rules.DIRECTIONS else rules.DIRECTION_IN, now, now, now))
    return int(cursor.fetchone()[0])


def get_request(cursor, request_id, *, for_update=False):
    cursor.execute("SELECT " + _REQUEST_SELECT + " FROM client_card_requests r WHERE r.id = %s"
                   + (" FOR UPDATE" if for_update else ""), (int(request_id),))
    row = cursor.fetchone()
    return _request(row) if row else None


# Что можно менять в запросе одним UPDATE (update_request): решения о значениях — в сервисе.
_REQUEST_WRITABLE = ('stage', 'status', 'stage_changed_at', 'stage_changed_by', 'stage_changed_by_name',
                     'resolved_at', 'resolved_by', 'resolved_by_name', 'resolution', 'assignee_id', 'assignee_name',
                     'assigned_at', 'accepted_at', 'accept_due_at', 'resolve_due_at', 'paused_at', 'reopen_count',
                     'accept_overdue_at', 'resolve_overdue_at', 'destination_id', 'destination_title',
                     'tg_chat_id', 'tg_chat_title', 'tg_message_id', 'delivery_status', 'delivery_error',
                     'last_message_at', 'topic_title', 'topic_category_id', 'topic_subcategory_id')


def update_request(cursor, request_id, fields, *, now, notify_author=False, author_exclude=None):
    """Записать названные поля запроса (только _REQUEST_WRITABLE) и updated_at.

    notify_author — автору загорается «непрочитано» (от него ждут информацию, запрос закрыт),
    если действие сделал не он сам (author_exclude — кто сделал).
    """
    sets, params = [], []
    for key in _REQUEST_WRITABLE:
        if key in fields:
            sets.append('%s = %%s' % key)
            params.append(fields[key])
    if notify_author:
        sets.append("author_unread_count = author_unread_count + CASE WHEN created_by IS DISTINCT FROM %s "
                    "THEN 1 ELSE 0 END")
        params.append(author_exclude)
        sets.append("author_unread_at = CASE WHEN created_by IS DISTINCT FROM %s THEN %s ELSE author_unread_at END")
        params.extend([author_exclude, now])
    sets.append('updated_at = %s')
    params.append(now)
    params.append(int(request_id))
    cursor.execute("UPDATE client_card_requests SET " + ', '.join(sets) + " WHERE id = %s", params)
    return cursor.rowcount > 0


def take_request(cursor, request_id, *, user_id, user_name, now):
    """«Принять в работу» одним UPDATE: ответственным становится тот, кто успел первым.

    Условие «ответственного ещё нет» стоит в самом UPDATE, а не в проверке перед ним: двое,
    нажавшие одновременно, не возьмут запрос оба (п. 4 ТЗ). True — принял этот человек.
    Новый запрос переходит «В работу»; в другой открытой стадии (кто-то вернул его в
    «Требуется информация» без ответственного) стадия остаётся.
    """
    cursor.execute("""
        UPDATE client_card_requests
           SET assignee_id = %(user)s, assignee_name = %(name)s, assigned_at = %(now)s,
               accepted_at = COALESCE(accepted_at, %(now)s),
               stage = CASE WHEN stage = 'new' THEN 'in_work' ELSE stage END,
               stage_changed_at = CASE WHEN stage = 'new' THEN %(now)s ELSE stage_changed_at END,
               stage_changed_by = CASE WHEN stage = 'new' THEN %(user)s ELSE stage_changed_by END,
               stage_changed_by_name = CASE WHEN stage = 'new' THEN %(name)s ELSE stage_changed_by_name END,
               last_message_at = %(now)s, updated_at = %(now)s
         WHERE id = %(id)s AND assignee_id IS NULL AND stage NOT IN ('resolved', 'failed')
    """, {'user': int(user_id), 'name': user_name, 'now': now, 'id': int(request_id)})
    return cursor.rowcount > 0


def _visibility(params, *, department_ids, queue_ids=None, viewer_id=None):
    """Какие запросы человеку видны в списке (одна форма правила для списка и счётчиков):
    все запросы отделов, которые он ведёт целиком, запросы его отделов-получателей, свои и
    те, где он ответственный (access.can_view_request — то же правило для одного запроса)."""
    parts = []
    deps = [int(x) for x in department_ids or ()]
    if deps:
        params['deps'] = deps
        parts.append("r.department_id = ANY(%(deps)s)")
    queues = [int(x) for x in queue_ids or ()]
    if queues:
        params['queues'] = queues
        parts.append("r.destination_id = ANY(%(queues)s)")
    if viewer_id:
        params['viewer'] = int(viewer_id)
        parts.append("r.created_by = %(viewer)s")
        parts.append("r.assignee_id = %(viewer)s")
    if not parts:
        return 'FALSE'
    return '(' + ' OR '.join(parts) + ')'


# Просрочен сейчас: не приняли вовремя или срок решения прошёл не на паузе (rules.request_overdue).
_OVERDUE_NOW_SQL = """(r.stage NOT IN ('resolved', 'failed')
                       AND ((r.accepted_at IS NULL AND r.accept_due_at < %(now)s)
                            OR (r.paused_at IS NULL AND r.resolve_due_at < %(now)s)))"""
# Срок нарушали хоть раз — для аналитики: принят или решён позже срока, просрочка отмечена
# проверкой или идёт прямо сейчас.
_OVERDUE_EVER_SQL = """(r.accept_overdue_at IS NOT NULL OR r.resolve_overdue_at IS NOT NULL
                        OR (r.accepted_at IS NOT NULL AND r.accepted_at > r.accept_due_at)
                        OR (r.stage = 'resolved' AND r.resolved_at > r.resolve_due_at)
                        OR """ + _OVERDUE_NOW_SQL + ")"


def _requests_where(department_ids, *, author_id=None, search=None, filters=None, queue_ids=None,
                    viewer_id=None, now=None):
    """Общее условие списка и счётчиков стадий: видимость, «только свои», фильтры, поиск.
    (where, params).

    department_ids — отделы, все запросы которых человек видит; queue_ids и viewer_id —
    его отделы-получатели и он сам (свои запросы и где он ответственный). Без queue_ids и
    viewer_id — прежнее правило: все запросы названных отделов.

    filters — фильтры списка, все необязательны:
        date_from, date_to   создан в [date_from, date_to) — наивное время Алматы;
        created_by           кто создал (фильтр «Автор» у тех, кто видит чужие запросы);
        kind                 driver | client — вид аккаунта, none — запрос без аккаунта;
        destination          id отдела-получателя или rules.DESTINATION_NONE — без отдела;
        category_nodes       причина и её подтемы любого уровня у карточки запроса;
        type_id              тип запроса;
        assignee             id ответственного или rules.ASSIGNEE_NONE — ещё не приняли;
        city                 город обратившегося;
        overdue              True — только просроченные сейчас;
        source               rules.SOURCE_CARD | rules.SOURCE_TEZ_CHAT — откуда запрос;
        direction            in | out — направление звонка карточки (18.12.2026).
    """
    params = {}
    where = [_visibility(params, department_ids=department_ids, queue_ids=queue_ids, viewer_id=viewer_id)]
    if author_id:
        params['author'] = int(author_id)
        where.append("r.created_by = %(author)s")
    filters = filters or {}
    if filters.get('date_from') is not None:
        params['date_from'] = filters['date_from']
        where.append("r.created_at >= %(date_from)s")
    if filters.get('date_to') is not None:
        params['date_to'] = filters['date_to']
        where.append("r.created_at < %(date_to)s")
    if filters.get('created_by'):
        params['created_by'] = int(filters['created_by'])
        where.append("r.created_by = %(created_by)s")
    kind = filters.get('kind')
    if kind == rules.KIND_NONE:
        where.append("r.account_id IS NULL")
    elif kind in rules.KINDS:
        params['kind'] = kind
        where.append("""EXISTS (SELECT 1 FROM client_card_accounts ka
                                 WHERE ka.id = r.account_id AND ka.kind = %(kind)s)""")
    destination = filters.get('destination')
    if destination == rules.DESTINATION_NONE:
        where.append("r.destination_id IS NULL")
    elif destination:
        params['destination'] = int(destination)
        where.append("r.destination_id = %(destination)s")
    if filters.get('category_nodes') is not None:
        # Причина — у карточки звонка, из которой создан запрос: любая из её причин, как в
        # журнале обращений (в самом запросе — снимок первой причины строкой). У запроса без
        # карточки (из чата Тез, 18.12.2026) — его собственная причина.
        params['nodes'] = [int(x) for x in filters['category_nodes']]
        where.append("""(EXISTS (SELECT 1 FROM client_card_topics rt
                                  WHERE rt.card_id = r.card_id
                                    AND COALESCE(rt.subcategory_id, rt.category_id) = ANY(%(nodes)s))
                         OR (r.card_id IS NULL
                             AND COALESCE(r.topic_subcategory_id, r.topic_category_id) = ANY(%(nodes)s)))""")
    source = filters.get('source')
    if source in rules.SOURCE_FILTERS:
        # Источник (18.12.2026): «Звонок» — из карточки звонка, «WhatsApp» — из карточки переписки
        # «Чатов Тез» (в базе тоже 'card', различает вид карточки), «Чат Тез» — через API партнёра.
        chat_card = ("EXISTS (SELECT 1 FROM client_cards sc WHERE sc.id = r.card_id AND sc.direction = %(chat)s)")
        if source == rules.SOURCE_WHATSAPP:
            params['chat'] = rules.DIRECTION_CHAT
            where.append("r.source = '" + rules.SOURCE_CARD + "' AND " + chat_card)
        else:
            params['source'] = source
            where.append("r.source = %(source)s")
            if source == rules.SOURCE_CARD:
                params['chat'] = rules.DIRECTION_CHAT
                where.append("NOT " + chat_card)
    if filters.get('type_id'):
        params['type_id'] = int(filters['type_id'])
        where.append("r.type_id = %(type_id)s")
    assignee = filters.get('assignee')
    if assignee == rules.ASSIGNEE_NONE:
        where.append("r.assignee_id IS NULL")
    elif assignee:
        params['assignee'] = int(assignee)
        where.append("r.assignee_id = %(assignee)s")
    if filters.get('city'):
        params['city'] = str(filters['city'])
        where.append("r.city = %(city)s")
    if filters.get('overdue'):
        params['now'] = now or rules.now_almaty()
        where.append(_OVERDUE_NOW_SQL)
    if filters.get('direction') in rules.DIRECTIONS:
        params['direction'] = filters['direction']
        where.append("r.direction = %(direction)s")
    if filters.get('channel') in rules.CHANNELS:
        # «Линия / Чаты» отчёта (18.12.2026) — для «Реестра запросов».
        where.append(_request_channel_sql('r', filters['channel']))
    text = str(search or '').strip()
    if text:
        digits = ''.join(ch for ch in text if ch.isdigit())
        if digits and not any(ch.isalpha() for ch in text):
            # Цифры — номер запроса; от четырёх цифр ещё и кусок телефона, ID аккаунта или
            # номер заказа (IC-370, п. 8). Короче — только номер: «12» нашло бы каждый второй телефон.
            params['number'] = int(digits) if len(digits) <= 9 else -1
            if len(digits) >= 4:
                params['digits'] = '%' + digits + '%'
                params['tez_id'] = int(digits) if len(digits) <= 12 else -1
                where.append("""(r.id = %(number)s OR r.phone LIKE %(digits)s OR r.order_number LIKE %(digits)s
                                 OR EXISTS (SELECT 1 FROM client_card_accounts sa
                                             WHERE sa.id = r.account_id AND sa.tez_id = %(tez_id)s))""")
            else:
                where.append("r.id = %(number)s")
        else:
            params['text'] = '%' + text.replace('\\', '\\\\').replace('%', r'\%').replace('_', r'\_') + '%'
            where.append("""(r.body ILIKE %(text)s OR r.topic_title ILIKE %(text)s
                             OR r.destination_title ILIKE %(text)s OR r.created_by_name ILIKE %(text)s
                             OR r.type_title ILIKE %(text)s OR r.order_number ILIKE %(text)s
                             OR EXISTS (SELECT 1 FROM client_card_accounts sa
                                         WHERE sa.id = r.account_id AND sa.full_name ILIKE %(text)s))""")
    return where, params


_REQUEST_ORDER = {
    rules.REQUEST_SORT_UPDATED: "r.last_message_at DESC, r.id DESC",
    # Номер запроса растёт вместе со временем создания: порядок по нему — порядок поступления.
    rules.REQUEST_SORT_CREATED: "r.id DESC",
    rules.REQUEST_SORT_OLDEST: "r.id ASC",
}


def list_requests(cursor, department_ids, *, author_id=None, status=None, stage=None, search=None, before=None,
                  limit=40, filters=None, sort=rules.REQUEST_SORT_UPDATED, queue_ids=None, viewer_id=None,
                  now=None):
    """Запросы, видимые человеку (_requests_where); author_id — только свои (оператор).

    status: 'active' — открытые стадии, 'resolved' — «Решено»; stage — одна стадия. filters —
    фильтры списка (_requests_where). sort — порядок (rules.REQUEST_SORTS), по умолчанию по
    свежести переписки. before — (last_message_at, id) последней строки прошлой порции; при
    порядке по номеру нужен только id.

    viewer_id — ещё и «есть новое для меня» в строке (notice): непросмотренное уведомление
    человека по этому запросу (новый запрос в отделе, автор написал, назначили, просрочка).
    """
    sort = sort if sort in _REQUEST_ORDER else rules.REQUEST_SORT_UPDATED
    where, params = _requests_where(department_ids, author_id=author_id, search=search, filters=filters,
                                    queue_ids=queue_ids, viewer_id=viewer_id, now=now)
    params['limit'] = int(limit) + 1
    params['closed'] = list(rules.REQUEST_STAGES_CLOSED)
    params['me'] = int(viewer_id) if viewer_id else -1
    if status == 'active':
        where.append("NOT (r.stage = ANY(%(closed)s))")
    elif status == 'resolved':
        params['status_stage'] = rules.STAGE_RESOLVED
        where.append("r.stage = %(status_stage)s")
    if stage in rules.REQUEST_STAGES:
        params['stage'] = stage
        where.append("r.stage = %(stage)s")
    if before:
        params['before_id'] = int(before[1])
        if sort == rules.REQUEST_SORT_UPDATED:
            params['before_at'] = before[0]
            where.append("(r.last_message_at, r.id) < (%(before_at)s, %(before_id)s)")
        elif sort == rules.REQUEST_SORT_CREATED:
            where.append("r.id < %(before_id)s")
        else:
            where.append("r.id > %(before_id)s")
    cursor.execute("SELECT " + _REQUEST_SELECT + """,
                   EXISTS (SELECT 1 FROM client_card_request_notices n
                            WHERE n.request_id = r.id AND n.user_id = %(me)s AND n.seen_at IS NULL)
              FROM client_card_requests r WHERE """ + ' AND '.join(where)
                   + " ORDER BY " + _REQUEST_ORDER[sort] + " LIMIT %(limit)s", params)
    rows = []
    for row in cursor.fetchall():
        item = _request(row[:-1])
        item['notice'] = bool(row[-1])
        rows.append(item)
    has_more = len(rows) > int(limit)
    return rows[:int(limit)], has_more


def request_counts(cursor, department_ids, *, author_id=None, search=None, filters=None, queue_ids=None,
                   viewer_id=None, now=None):
    """Сколько запросов в каждой стадии при тех же отделах, фильтрах и поиске, что у списка,
    кроме самой стадии: {стадия: n}. Это строка статусов над списком — то, что раньше
    показывали счётчики колонок доски."""
    where, params = _requests_where(department_ids, author_id=author_id, search=search, filters=filters,
                                    queue_ids=queue_ids, viewer_id=viewer_id, now=now)
    cursor.execute("SELECT r.stage, COUNT(*) FROM client_card_requests r WHERE " + ' AND '.join(where)
                   + " GROUP BY r.stage", params)
    counts = {stage: 0 for stage in rules.REQUEST_STAGES}
    for stage, total in cursor.fetchall():
        if stage in counts:
            counts[stage] = int(total)
    return counts


def request_authors(cursor, department_ids, *, queue_ids=None, viewer_id=None):
    """Кто создавал видимые запросы — варианты фильтра «Автор»: [{id, name}] по имени.
    Имя — из последнего запроса человека: его могли переименовать."""
    params = {}
    visible = _visibility(params, department_ids=department_ids, queue_ids=queue_ids, viewer_id=viewer_id)
    cursor.execute("""
        SELECT r.created_by, (ARRAY_AGG(r.created_by_name ORDER BY r.id DESC))[1]
          FROM client_card_requests r
         WHERE """ + visible + """ AND r.created_by IS NOT NULL
         GROUP BY r.created_by
    """, params)
    authors = [{'id': int(user_id), 'name': name or 'Сотрудник %s' % user_id} for user_id, name in cursor.fetchall()]
    return sorted(authors, key=lambda item: (item['name'].lower(), item['id']))


def request_assignees(cursor, department_ids, *, queue_ids=None, viewer_id=None):
    """Кто был ответственным по видимым запросам — варианты фильтра «Исполнитель»."""
    params = {}
    visible = _visibility(params, department_ids=department_ids, queue_ids=queue_ids, viewer_id=viewer_id)
    cursor.execute("""
        SELECT r.assignee_id, (ARRAY_AGG(r.assignee_name ORDER BY r.id DESC))[1]
          FROM client_card_requests r
         WHERE """ + visible + """ AND r.assignee_id IS NOT NULL
         GROUP BY r.assignee_id
    """, params)
    people = [{'id': int(user_id), 'name': name or 'Сотрудник %s' % user_id} for user_id, name in cursor.fetchall()]
    return sorted(people, key=lambda item: (item['name'].lower(), item['id']))


def request_cities(cursor, department_ids, *, queue_ids=None, viewer_id=None):
    """Города видимых запросов — варианты фильтра «Город», по алфавиту."""
    params = {}
    visible = _visibility(params, department_ids=department_ids, queue_ids=queue_ids, viewer_id=viewer_id)
    cursor.execute("SELECT DISTINCT r.city FROM client_card_requests r WHERE " + visible
                   + " AND r.city IS NOT NULL AND r.city <> '' ORDER BY r.city", params)
    return [row[0] for row in cursor.fetchall()]


def requests_of_card(cursor, card_id):
    """Запросы, созданные из карточки звонка, — целиком (для проверки прав на карточку)."""
    cursor.execute("SELECT " + _REQUEST_SELECT + " FROM client_card_requests r WHERE r.card_id = %s ORDER BY r.id",
                   (int(card_id),))
    return [_request(row) for row in cursor.fetchall()]


def client_open_requests(cursor, department_id, *, account_id=None, phone=None, limit=10):
    """Открытые запросы по человеку (п. 10 ТЗ): по аккаунту и по номеру, с которого звонят.

    Их показывают при создании запроса — оператор дополняет существующий, а не заводит
    второй по тому же вопросу. Свои и коллег по отделу: клиента ведёт вся линия.
    """
    params = {'dep': int(department_id), 'limit': int(limit)}
    who = []
    if account_id:
        params['account'] = int(account_id)
        who.append("r.account_id = %(account)s")
    if phone:
        params['phone'] = phone
        who.append("r.phone = %(phone)s")
    if not who:
        return []
    cursor.execute("SELECT " + _REQUEST_SELECT + """
          FROM client_card_requests r
         WHERE r.department_id = %(dep)s AND r.stage NOT IN ('resolved', 'failed')
           AND (""" + ' OR '.join(who) + """)
         ORDER BY r.id DESC
         LIMIT %(limit)s
    """, params)
    return [_request(row) for row in cursor.fetchall()]


_MESSAGE_COLUMNS = ('id', 'request_id', 'direction', 'body', 'author_user_id', 'author_name', 'tg_chat_id',
                    'tg_message_id', 'tg_from_id', 'tg_username', 'reply_to_tg_message_id', 'file_ref',
                    'file_name', 'file_mime', 'file_size', 'file_kind', 'created_at', 'note', 'via',
                    # 18.12.2026: размеры фото — переписка держит место под ним до загрузки.
                    'file_width', 'file_height')

# Нить длиннее не читают с экрана; переписка по одному запросу — десятки строк, не тысячи.
MESSAGES_LIMIT = 300


def _message(row):
    item = dict(zip(_MESSAGE_COLUMNS, row))
    item['id'] = int(item['id'])
    return item


def request_messages(cursor, request_id):
    cursor.execute("SELECT " + ', '.join(_MESSAGE_COLUMNS) + """
          FROM client_card_request_messages
         WHERE request_id = %s
         ORDER BY created_at, id
         LIMIT %s
    """, (int(request_id), MESSAGES_LIMIT))
    return [_message(row) for row in cursor.fetchall()]


def get_message(cursor, request_id, message_id):
    """Строка переписки в пределах ЭТОГО запроса: номеру сообщения с клиента верить нельзя."""
    cursor.execute("SELECT " + ', '.join(_MESSAGE_COLUMNS) + """
          FROM client_card_request_messages WHERE id = %s AND request_id = %s
    """, (int(message_id), int(request_id)))
    row = cursor.fetchone()
    return _message(row) if row else None


def add_message(cursor, *, request_id, direction, now, body=None, author_user_id=None, author_name=None,
                tg_chat_id=None, tg_message_id=None, tg_from_id=None, tg_username=None,
                reply_to_tg_message_id=None, file=None, note=None, via=None):
    """Строка переписки. None — такое сообщение Telegram уже записано (повтор апдейта).

    note — пояснение к служебной строке (IC-370): итог или причина отмены у строки стадии,
    кому назначен и куда передан — у строки события. via — rules.VIA_PARTNER: строку прислал
    партнёр через API (чат Тез), вебхуком ему она не возвращается.
    """
    file = file or {}
    cursor.execute("""
        INSERT INTO client_card_request_messages (
            request_id, direction, body, author_user_id, author_name, tg_chat_id, tg_message_id,
            tg_from_id, tg_username, reply_to_tg_message_id, file_ref, file_name, file_mime, file_size,
            file_kind, created_at, note, via, file_width, file_height)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (tg_chat_id, tg_message_id) WHERE tg_message_id IS NOT NULL DO NOTHING
        RETURNING id
    """, (int(request_id), direction, body, author_user_id, author_name, tg_chat_id, tg_message_id,
          tg_from_id, tg_username, reply_to_tg_message_id, file.get('ref'), file.get('name'),
          file.get('mime'), file.get('size'), file.get('kind'), now, note, via, file.get('width'), file.get('height')))
    row = cursor.fetchone()
    return int(row[0]) if row else None


def set_message_tg(cursor, message_id, *, chat_id, tg_message_id):
    """Сообщение ушло в группу: запомнить его номер там — по нему найдётся ответ."""
    cursor.execute("""
        UPDATE client_card_request_messages SET tg_chat_id = %s, tg_message_id = %s WHERE id = %s
    """, (chat_id, tg_message_id, int(message_id)))


def set_delivery(cursor, request_id, *, status, now, chat_id=None, chat_title=None, message_id=None,
                 error=None):
    cursor.execute("""
        UPDATE client_card_requests
           SET delivery_status = %s, delivery_error = %s,
               tg_chat_id = COALESCE(%s, tg_chat_id), tg_chat_title = COALESCE(%s, tg_chat_title),
               tg_message_id = COALESCE(%s, tg_message_id), updated_at = %s
         WHERE id = %s
    """, (status, error, chat_id, chat_title, message_id, now, int(request_id)))


def find_request_by_tg_message(cursor, chat_id, message_id):
    """Запрос, к переписке которого относится сообщение группы. None — не наше."""
    cursor.execute("""
        SELECT m.request_id FROM client_card_request_messages m
         WHERE m.tg_chat_id = %s AND m.tg_message_id = %s
         LIMIT 1
    """, (int(chat_id), int(message_id)))
    row = cursor.fetchone()
    return int(row[0]) if row else None


def touch_inbound(cursor, request_id, *, now):
    """Пришёл ответ из группы: «есть ответ», непрочитанное автору, свежесть переписки.

    Закрытый запрос ответом не переоткрываем: оператор решил, что вопрос снят, а
    группа дописала «ок» — это не новый вопрос. Непрочитанное при этом растёт.
    """
    cursor.execute("""
        UPDATE client_card_requests
           SET status = CASE WHEN status = 'open' THEN 'answered' ELSE status END,
               first_reply_at = COALESCE(first_reply_at, %(now)s),
               last_inbound_at = %(now)s, last_message_at = %(now)s,
               author_unread_count = author_unread_count + 1, author_unread_at = %(now)s,
               updated_at = %(now)s
         WHERE id = %(id)s
    """, {'now': now, 'id': int(request_id)})


def touch_outbound(cursor, request_id, *, now):
    cursor.execute("UPDATE client_card_requests SET last_message_at = %s, updated_at = %s WHERE id = %s",
                   (now, now, int(request_id)))


def mark_seen(cursor, request_id, user_id, *, now):
    """Автор открыл запрос — непрочитанное гаснет. Чужой просмотр его не трогает."""
    cursor.execute("""
        UPDATE client_card_requests
           SET author_unread_count = 0, author_unread_at = NULL, updated_at = %s
         WHERE id = %s AND created_by = %s AND author_unread_count > 0
    """, (now, int(request_id), int(user_id)))


def unread_total(cursor, user_id):
    """Сколько запросов автора ждут его: пришёл ответ, а он ещё не открывал."""
    cursor.execute("""
        SELECT COUNT(*) FROM client_card_requests WHERE created_by = %s AND author_unread_count > 0
    """, (int(user_id),))
    return int(cursor.fetchone()[0] or 0)


def unread_for_bell(cursor, user_id, limit):
    """Для колокола: (сколько всего, строки [id, группа, причина, когда, стадия])."""
    total = unread_total(cursor, user_id)
    if not total:
        return 0, []
    cursor.execute("""
        SELECT r.id, r.destination_title, r.topic_title, r.author_unread_at, r.stage
          FROM client_card_requests r
         WHERE r.created_by = %s AND r.author_unread_count > 0
         ORDER BY r.author_unread_at DESC, r.id DESC
         LIMIT %s
    """, (int(user_id), int(limit)))
    return total, cursor.fetchall()


def user_names(cursor, ids):
    ids = sorted({int(x) for x in ids if x})
    if not ids:
        return {}
    cursor.execute("SELECT id, name FROM users WHERE id = ANY(%s)", (ids,))
    return {int(user_id): name or '' for user_id, name in cursor.fetchall()}


# ─── Уведомления тем, кто разбирает запросы (IC-370, п. 6–7) ─────────────────

def add_notices(cursor, request_id, user_ids, kind, *, now, exclude=None):
    """Уведомление вида kind людям user_ids (кроме exclude — того, кто сделал действие).

    Уволенным не пишем. Непросмотренное уведомление того же вида по тому же запросу не
    дублируется, а поднимается наверх (created_at): второй ответ автора — та же строка.
    Копия в Telegram (tg_state='pending') — тем, кто включил этот вид себе и привязал Telegram;
    у поднятой строки она второй раз не уходит. Возвращает, скольким людям записано.
    """
    ids = sorted({int(x) for x in user_ids or () if x} - ({int(exclude)} if exclude else set()))
    if not ids:
        return 0
    cursor.execute("""
        INSERT INTO client_card_request_notices (request_id, user_id, kind, created_at, tg_state)
        SELECT %(request)s, u.id, %(kind)s, %(now)s,
               CASE WHEN u.telegram_id IS NOT NULL AND %(kind)s = ANY(COALESCE(p.kinds, '{}'))
                    THEN 'pending' END
          FROM users u
          LEFT JOIN client_card_notify_prefs p ON p.user_id = u.id
         WHERE u.id = ANY(%(users)s) AND COALESCE(u.status, 'working') NOT IN ('fired', 'dismissal')
        ON CONFLICT (request_id, user_id, kind) WHERE seen_at IS NULL
        DO UPDATE SET created_at = EXCLUDED.created_at
    """, {'request': int(request_id), 'kind': kind, 'now': now, 'users': ids})
    return cursor.rowcount


def queue_author_answer_copy(cursor, request_id, *, now, exclude=None):
    """Копия в Telegram автору запроса (ответ, «Требуется информация», закрытие), если он её
    включил (rules.TG_ANSWER). В колоколе автор видит это своим «непрочитано» в запросе,
    поэтому строка сразу просмотрена (seen_at) и живёт только ради отправки в Telegram."""
    cursor.execute("""
        INSERT INTO client_card_request_notices (request_id, user_id, kind, created_at, seen_at, tg_state)
        SELECT r.id, r.created_by, %(kind)s, %(now)s, %(now)s, 'pending'
          FROM client_card_requests r
          JOIN users u ON u.id = r.created_by
          JOIN client_card_notify_prefs p ON p.user_id = u.id
         WHERE r.id = %(request)s AND r.created_by IS DISTINCT FROM %(exclude)s
           AND u.telegram_id IS NOT NULL AND %(kind)s = ANY(p.kinds)
           AND COALESCE(u.status, 'working') NOT IN ('fired', 'dismissal')
    """, {'request': int(request_id), 'kind': rules.TG_ANSWER, 'now': now,
          'exclude': int(exclude) if exclude else None})
    return cursor.rowcount


def clear_notices(cursor, request_id, kind, *, now):
    """Погасить уведомления по запросу у всех: kind — только этого вида, None — все.

    «Новый запрос» больше ни к чему, когда запрос приняли; после закрытия и передачи в другой
    отдел ни одно прежнее уведомление по нему уже не зовёт к действию.
    """
    if kind:
        cursor.execute("""
            UPDATE client_card_request_notices SET seen_at = %s
             WHERE request_id = %s AND kind = %s AND seen_at IS NULL
        """, (now, int(request_id), kind))
    else:
        cursor.execute("""
            UPDATE client_card_request_notices SET seen_at = %s
             WHERE request_id = %s AND seen_at IS NULL
        """, (now, int(request_id)))


def mark_notices_seen(cursor, request_id, user_id, *, now):
    """Человек открыл запрос — его уведомления по нему гаснут."""
    cursor.execute("""
        UPDATE client_card_request_notices SET seen_at = %s
         WHERE request_id = %s AND user_id = %s AND seen_at IS NULL
    """, (now, int(request_id), int(user_id)))
    return cursor.rowcount


def notices_for_bell(cursor, user_id, limit):
    """Для колокола: (сколько запросов ждут человека, строки [запрос, вид, когда, отдел, тип,
    причина, стадия]) — по одной строке на запрос, самым свежим уведомлением."""
    cursor.execute("""
        SELECT COUNT(DISTINCT request_id) FROM client_card_request_notices
         WHERE user_id = %s AND seen_at IS NULL
    """, (int(user_id),))
    total = int(cursor.fetchone()[0] or 0)
    if not total:
        return 0, []
    cursor.execute("""
        SELECT DISTINCT ON (n.request_id) n.request_id, n.kind, n.created_at, r.destination_title, r.type_title,
               r.topic_title, r.stage
          FROM client_card_request_notices n
          JOIN client_card_requests r ON r.id = n.request_id
         WHERE n.user_id = %s AND n.seen_at IS NULL
         ORDER BY n.request_id, n.created_at DESC
    """, (int(user_id),))
    rows = sorted(cursor.fetchall(), key=lambda row: (row[2], row[0]), reverse=True)
    return total, rows[:int(limit)]


def notices_total(cursor, user_id):
    """Сколько запросов ждут человека как получателя (бейдж вкладки «Запросы»)."""
    cursor.execute("""
        SELECT COUNT(DISTINCT request_id) FROM client_card_request_notices
         WHERE user_id = %s AND seen_at IS NULL
    """, (int(user_id),))
    return int(cursor.fetchone()[0] or 0)


def pending_telegram_notices(cursor, limit=50):
    """Уведомления, ждущие копии в Telegram, с тем, что нужно тексту: [{…}]. Строки берутся под
    замок без ожидания — два захода проверки одну строку не отправят дважды."""
    cursor.execute("""
        SELECT n.id, n.kind, n.request_id, u.telegram_id, r.destination_title, r.type_title, r.topic_title,
               r.stage, r.body, r.created_by_name, r.assignee_name, r.department_id
          FROM client_card_request_notices n
          JOIN users u ON u.id = n.user_id
          JOIN client_card_requests r ON r.id = n.request_id
         WHERE n.tg_state = 'pending'
         ORDER BY n.id
         LIMIT %s
           FOR UPDATE OF n SKIP LOCKED
    """, (int(limit),))
    columns = ('id', 'kind', 'request_id', 'telegram_id', 'destination_title', 'type_title', 'topic_title',
               'stage', 'body', 'created_by_name', 'assignee_name', 'department_id')
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def mark_telegram_notices(cursor, ids, state):
    ids = [int(x) for x in ids or ()]
    if ids:
        cursor.execute("UPDATE client_card_request_notices SET tg_state = %s WHERE id = ANY(%s)", (state, ids))


def notify_prefs(cursor, user_id):
    """Что человек получает в Telegram и привязан ли он вообще: (виды, есть ли Telegram)."""
    cursor.execute("""
        SELECT COALESCE(p.kinds, '{}'), u.telegram_id IS NOT NULL
          FROM users u LEFT JOIN client_card_notify_prefs p ON p.user_id = u.id
         WHERE u.id = %s
    """, (int(user_id),))
    row = cursor.fetchone()
    if not row:
        return [], False
    return rules.normalize_telegram_kinds(row[0]), bool(row[1])


def save_notify_prefs(cursor, user_id, kinds, *, now):
    cursor.execute("""
        INSERT INTO client_card_notify_prefs (user_id, kinds, updated_at) VALUES (%s, %s, %s)
        ON CONFLICT (user_id) DO UPDATE SET kinds = EXCLUDED.kinds, updated_at = EXCLUDED.updated_at
    """, (int(user_id), list(kinds), now))


def sound_prefs(cursor, user_id):
    """Звук уведомлений человека: (включён, мелодия). Строки нет — включён, мелодия по умолчанию."""
    cursor.execute("SELECT sound_enabled, sound_name FROM client_card_notify_prefs WHERE user_id = %s",
                   (int(user_id),))
    row = cursor.fetchone()
    if not row:
        return True, rules.SOUND_DEFAULT
    name = row[1] if row[1] in rules.SOUND_NAMES else rules.SOUND_DEFAULT
    return bool(row[0]), name


def save_sound_prefs(cursor, user_id, *, enabled, name, now):
    cursor.execute("""
        INSERT INTO client_card_notify_prefs (user_id, sound_enabled, sound_name, updated_at)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (user_id) DO UPDATE SET sound_enabled = EXCLUDED.sound_enabled,
                                            sound_name = EXCLUDED.sound_name, updated_at = EXCLUDED.updated_at
    """, (int(user_id), bool(enabled), name, now))


# ─── Участники запроса и исправления категории (17.12.2026) ─────────────────

def add_participant(cursor, request_id, user_id, *, now):
    """Присоединиться к запросу. Повтор ничего не меняет. True — человек добавлен сейчас."""
    cursor.execute("""
        INSERT INTO client_card_request_participants (request_id, user_id, joined_at) VALUES (%s, %s, %s)
        ON CONFLICT (request_id, user_id) DO NOTHING
    """, (int(request_id), int(user_id), now))
    return cursor.rowcount > 0


def remove_participant(cursor, request_id, user_id):
    cursor.execute("DELETE FROM client_card_request_participants WHERE request_id = %s AND user_id = %s",
                   (int(request_id), int(user_id)))
    return cursor.rowcount > 0


def request_participants(cursor, request_id):
    """Участники запроса по времени присоединения: [{user_id, name}]."""
    cursor.execute("""
        SELECT p.user_id, COALESCE(u.name, '')
          FROM client_card_request_participants p
          LEFT JOIN users u ON u.id = p.user_id
         WHERE p.request_id = %s
         ORDER BY p.joined_at, p.user_id
    """, (int(request_id),))
    return [{'user_id': int(row[0]), 'name': row[1]} for row in cursor.fetchall()]


def replace_card_topic(cursor, card_id, old, new):
    """Причина карточки old (category_id, subcategory_id) → new: исправление категории запроса
    правит и обращение, по которому он создан, — отчёты по причинам считают исправленное.
    Новая уже есть в карточке — старая просто снимается; старой нет — новая добавляется."""
    card_id = int(card_id)
    cursor.execute("""
        SELECT 1 FROM client_card_topics
         WHERE card_id = %s AND category_id = %s AND subcategory_id IS NOT DISTINCT FROM %s
    """, (card_id, new[0], new[1]))
    if cursor.fetchone():
        if old and old[0] is not None:
            cursor.execute("""
                DELETE FROM client_card_topics
                 WHERE card_id = %s AND category_id = %s AND subcategory_id IS NOT DISTINCT FROM %s
            """, (card_id, old[0], old[1]))
        return
    if old and old[0] is not None:
        cursor.execute("""
            UPDATE client_card_topics SET category_id = %s, subcategory_id = %s
             WHERE card_id = %s AND category_id = %s AND subcategory_id IS NOT DISTINCT FROM %s
        """, (new[0], new[1], card_id, old[0], old[1]))
        if cursor.rowcount:
            return
    cursor.execute("""
        INSERT INTO client_card_topics (card_id, category_id, subcategory_id, position)
        VALUES (%s, %s, %s, (SELECT COALESCE(MAX(position), -1) + 1 FROM client_card_topics WHERE card_id = %s))
    """, (card_id, new[0], new[1], card_id))


def add_correction(cursor, *, request, operator_name, from_topic, from_title, to_topic, to_title, by, by_name, now):
    cursor.execute("""
        INSERT INTO client_card_category_corrections
            (request_id, card_id, department_id, operator_id, operator_name, from_category_id, from_subcategory_id,
             from_title, to_category_id, to_subcategory_id, to_title, corrected_by, corrected_by_name, corrected_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id
    """, (int(request['id']), request.get('card_id'), int(request['department_id']), request.get('created_by'),
          operator_name, from_topic[0], from_topic[1], from_title, to_topic[0], to_topic[1], to_title,
          by, by_name, now))
    return int(cursor.fetchone()[0])


def department_settings_labels(cursor, department_ids):
    """Свои названия статусов отделов: {отдел: {стадия: название}} — подписать строки списка."""
    ids = sorted({int(x) for x in department_ids or () if x})
    if not ids:
        return {}
    cursor.execute("SELECT department_id, stage_labels FROM client_card_settings WHERE department_id = ANY(%s)",
                   (ids,))
    result = {}
    for department_id, labels in cursor.fetchall():
        if isinstance(labels, str):
            labels = json.loads(labels or '{}')
        result[int(department_id)] = rules.normalize_stage_labels(labels)
    return result


# ─── Просрочка (IC-370, п. 7) ────────────────────────────────────────────────

def due_requests(cursor, now, limit=200):
    """Открытые запросы, у которых срок только что прошёл и о просрочке ещё не писали:
    [{id, kind, destination_id, assignee_id}] — kind 'accept' или 'resolve'. Под замок без
    ожидания: строку, которую прямо сейчас кто-то принимает в работу, пропускаем до
    следующего захода."""
    cursor.execute("""
        SELECT r.id, r.destination_id, r.assignee_id,
               (r.accepted_at IS NULL AND r.accept_due_at < %(now)s AND r.accept_overdue_at IS NULL),
               (r.paused_at IS NULL AND r.resolve_due_at < %(now)s AND r.resolve_overdue_at IS NULL)
          FROM client_card_requests r
         WHERE r.stage NOT IN ('resolved', 'failed')
           AND (r.accept_due_at IS NOT NULL OR r.resolve_due_at IS NOT NULL)
           AND ((r.accepted_at IS NULL AND r.accept_due_at < %(now)s AND r.accept_overdue_at IS NULL)
                OR (r.paused_at IS NULL AND r.resolve_due_at < %(now)s AND r.resolve_overdue_at IS NULL))
         ORDER BY r.id
         LIMIT %(limit)s
           FOR UPDATE OF r SKIP LOCKED
    """, {'now': now, 'limit': int(limit)})
    result = []
    for request_id, destination_id, assignee_id, accept, resolve in cursor.fetchall():
        result.append({'id': int(request_id), 'destination_id': destination_id, 'assignee_id': assignee_id,
                       'accept': bool(accept), 'resolve': bool(resolve)})
    return result


def mark_overdue(cursor, request_id, *, accept, resolve, now):
    cursor.execute("""
        UPDATE client_card_requests
           SET accept_overdue_at = CASE WHEN %(accept)s THEN %(now)s ELSE accept_overdue_at END,
               resolve_overdue_at = CASE WHEN %(resolve)s THEN %(now)s ELSE resolve_overdue_at END
         WHERE id = %(id)s
    """, {'accept': bool(accept), 'resolve': bool(resolve), 'now': now, 'id': int(request_id)})


# ─── Аналитика запросов (IC-370, п. 9) ───────────────────────────────────────

# Отдел запроса без отдела-получателя — по ветке причины, второй уровень пути: «Запрос в другие отделы → L2 (ООЗ)
# → …» (владелец, 18.12.2026: «отдел по ветке причины» — у Тез КЦ отделов-получателей нет, и вся «Аналитика
# по отделам» стояла одной строкой «Без отдела»). То же правило — колонка «Отдел» реестра (rules.registry_topic);
# путь, срезанный сверху («… → …»), по уровням не разложить.
_BRANCH_DEPARTMENT = ("(CASE WHEN r.topic_title LIKE '…%%' OR POSITION(' → ' IN r.topic_title) = 0 THEN NULL"
                      " ELSE NULLIF(BTRIM(split_part(r.topic_title, ' → ', 2)), '') END)")

_ANALYTICS_GROUPS = {
    # Отдел — по нынешнему названию, без отдела-получателя — по ветке причины, а без причины — своей строкой.
    'destination': ("CASE WHEN r.destination_id IS NOT NULL THEN r.destination_id::text"
                    " ELSE 'branch:' || " + _BRANCH_DEPARTMENT + " END",
                    "COALESCE(MAX(dst.title), MAX(r.destination_title), MAX(" + _BRANCH_DEPARTMENT + "), 'Без отдела')"),
    'type': ("r.type_id", "COALESCE(MAX(r.type_title), 'Без типа')"),
    'assignee': ("r.assignee_id", "COALESCE(MAX(r.assignee_name), 'Не приняты')"),
}


def requests_analytics(cursor, department_ids, *, date_from, date_to, now, queue_ids=None, viewer_id=None,
                       direction=None):
    """Аналитика запросов, созданных за [date_from, date_to): итог и разрезы по отделам,
    типам и исполнителям (п. 9: «в разрезе отделов, типов запросов и исполнителей»).

    Время — медианой, а не средним: один запрос, пролежавший неделю, не должен делать
    «обычное» время принятия в разы больше настоящего. Возвратов — сколько раз закрытые
    запросы возвращали в работу.
    """
    params = {'date_from': date_from, 'date_to': date_to, 'now': now}
    visible = _visibility(params, department_ids=department_ids, queue_ids=queue_ids, viewer_id=viewer_id)
    measures = """
        COUNT(*) AS received,
        COUNT(*) FILTER (WHERE r.stage = 'resolved') AS resolved,
        COUNT(*) FILTER (WHERE r.stage = 'failed') AS cancelled,
        COUNT(*) FILTER (WHERE r.stage NOT IN ('resolved', 'failed')) AS open,
        COUNT(*) FILTER (WHERE """ + _OVERDUE_NOW_SQL + """) AS overdue_now,
        COUNT(*) FILTER (WHERE """ + _OVERDUE_EVER_SQL + """) AS overdue_ever,
        percentile_cont(0.5) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM (r.accepted_at - r.created_at)))
            FILTER (WHERE r.accepted_at IS NOT NULL) AS accept_median,
        percentile_cont(0.5) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM (r.first_reply_at - r.created_at)))
            FILTER (WHERE r.first_reply_at IS NOT NULL) AS reply_median,
        percentile_cont(0.5) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM (r.resolved_at - r.created_at)))
            FILTER (WHERE r.stage = 'resolved' AND r.resolved_at IS NOT NULL) AS resolve_median,
        COALESCE(SUM(r.reopen_count), 0) AS reopens
    """
    base = (" FROM client_card_requests r LEFT JOIN client_card_destinations dst ON dst.id = r.destination_id"
            " WHERE " + visible + " AND r.created_at >= %(date_from)s AND r.created_at < %(date_to)s")
    if direction in rules.DIRECTIONS:
        # 18.12.2026: входящие и исходящие — раздельно.
        params['direction'] = direction
        base += " AND r.direction = %(direction)s"
    names = ('received', 'resolved', 'cancelled', 'open', 'overdue_now', 'overdue_ever', 'accept_median',
             'reply_median', 'resolve_median', 'reopens')

    def pack(values):
        item = dict(zip(names, values))
        for key in ('accept_median', 'reply_median', 'resolve_median'):
            item[key] = int(round(float(item[key]))) if item[key] is not None else None
        for key in ('received', 'resolved', 'cancelled', 'open', 'overdue_now', 'overdue_ever', 'reopens'):
            item[key] = int(item[key] or 0)
        return item

    cursor.execute("SELECT " + measures + base, params)
    result = {'total': pack(cursor.fetchone())}
    for group, (key, title) in _ANALYTICS_GROUPS.items():
        cursor.execute("SELECT " + key + ", " + title + ", " + measures + base
                       + " GROUP BY 1 ORDER BY COUNT(*) DESC, 2", params)
        result[group] = [dict(pack(row[2:]), id=_group_id(row[0]), title=row[1]) for row in cursor.fetchall()]
    return result


def _group_id(value):
    """Ключ строки разреза: id отдела, типа или исполнителя числом; отдел по ветке причины — строкой
    «branch:…»; None — «Без отдела» / «Без типа» / «Не приняты»."""
    if value is None or isinstance(value, int):
        return value
    text = str(value)
    return int(text) if text.isdigit() else text


# ─── Алерты о росте обращений ────────────────────────────────────────────────

ALERT_LOCK_NAMESPACE = 'client_cards:alerts'

# «Один человек» в счёте обращений: аккаунт, а без него — номер. Пять звонков одного
# водителя — один человек, и волной это не считается.
_PERSON = "COALESCE('a' || c.account_id::text, 'p' || c.phone)"
# Причина, выбранная в карточке: подтема любого уровня, а без неё — сама основная причина.
_CHOSEN = "COALESCE(t.subcategory_id, t.category_id)"


def lock_alerts(cursor, department_id):
    """Одна проверка алертов на отдел за раз — до конца транзакции. Иначе две карточки,
    сохранённые в одну секунду, отправили бы руководителю одно и то же дважды."""
    cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s), %s)", (ALERT_LOCK_NAMESPACE, int(department_id)))


def alert_counts(cursor, department_id, index, *, since, until):
    """Сколько РАЗНЫХ людей обратилось по каждой причине за окно: {id причины: число}.

    Человек — аккаунт, а без него номер: пять звонков одного водителя — один человек.
    Причины — всех уровней (index — category_index отдела): у подтемы её люди, у причины
    над ней — разные люди на всю ветку, а не сумма подтем. Считаются заполненные
    карточки: у незаполненной причины ещё нет.
    """
    cursor.execute("""
        SELECT DISTINCT """ + _CHOSEN + """, """ + _PERSON + """
          FROM client_cards c
          JOIN client_card_topics t ON t.card_id = c.id
         WHERE c.department_id = %(dep)s AND c.status = 'done'
           AND c.created_at >= %(since)s AND c.created_at <= %(until)s
    """, {'dep': int(department_id), 'since': since, 'until': until})
    people = rules.rollup_people([(int(node), person) for node, person in cursor.fetchall()], index)
    return {node: len(group) for node, group in people.items()}


def alert_baseline(cursor, department_id, index, *, until, window_min, days):
    """Сколько людей обычно обращается по причине в то же окно часов: {id причины: среднее}.

    Среднее по `days` прошлым дням: окно той же длины, кончающееся в тот же час и
    минуту. Дни без обращений считаются нулём — причина, по которой звонят раз в
    неделю, не должна выглядеть «обычно по пять». Уровни — как у alert_counts.
    """
    cursor.execute("""
        SELECT DISTINCT g, """ + _CHOSEN + """, """ + _PERSON + """
          FROM generate_series(1, %(days)s) AS g
          JOIN client_cards c
            ON c.department_id = %(dep)s AND c.status = 'done'
           AND c.created_at >= %(until)s::timestamp - (g * interval '1 day')
                               - (%(window)s * interval '1 minute')
           AND c.created_at < %(until)s::timestamp - (g * interval '1 day')
          JOIN client_card_topics t ON t.card_id = c.id
    """, {'dep': int(department_id), 'until': until, 'window': int(window_min), 'days': int(days)})
    slots = {}
    for slot, node, person in cursor.fetchall():
        slots.setdefault(slot, []).append((int(node), person))
    totals = {}
    for rows in slots.values():
        for node, group in rules.rollup_people(rows, index).items():
            totals[node] = totals.get(node, 0) + len(group)
    return {node: total / float(days) for node, total in totals.items()}


def last_alerts(cursor, department_id, *, day_start):
    """Прошлые алерты по причинам: {category_id: {'at', 'count', 'sent_today'}}."""
    cursor.execute("""
        SELECT DISTINCT ON (a.category_id) a.category_id, a.sent_at, a.count,
               (SELECT COUNT(*) FROM client_card_alerts d
                 WHERE d.department_id = a.department_id AND d.category_id = a.category_id
                   AND d.sent_at >= %(day_start)s)
          FROM client_card_alerts a
         WHERE a.department_id = %(dep)s
         ORDER BY a.category_id, a.sent_at DESC, a.id DESC
    """, {'dep': int(department_id), 'day_start': day_start})
    return {int(row[0]): {'at': row[1], 'count': int(row[2]), 'sent_today': int(row[3] or 0)}
            for row in cursor.fetchall()}


ALERT_BREAKDOWN_LIMIT = 5


def alert_breakdown(cursor, department_id, node_id, index, *, since, until):
    """Города и подтемы волны — подробности для сообщения руководителю.

    Города — по всей ветке причины; подтемы — её следующий уровень, у каждой люди всей
    её ветки. У причины без подтем список подтем пуст.
    """
    children = rules.category_children(index)
    node_id = int(node_id)
    cursor.execute("""
        SELECT DISTINCT """ + _CHOSEN + """, """ + _PERSON + """, NULLIF(c.city, '')
          FROM client_cards c
          JOIN client_card_topics t ON t.card_id = c.id
         WHERE c.department_id = %(dep)s AND c.status = 'done'
           AND c.created_at >= %(since)s AND c.created_at <= %(until)s
           AND """ + _CHOSEN + """ = ANY(%(nodes)s)
    """, {'dep': int(department_id), 'since': since, 'until': until,
          'nodes': sorted(rules.category_subtree(index, node_id, children))})
    rows = [(int(node), person, city) for node, person, city in cursor.fetchall()]

    by_city = {}
    for _node, person, city in rows:
        by_city.setdefault(city, set()).add(person)
    # Город не указан — в конец своего числа, как NULL в сортировке базы.
    cities = sorted(({'city': city, 'count': len(group)} for city, group in by_city.items()),
                    key=lambda item: (-item['count'], item['city'] is None, item['city'] or ''))

    subtopics = []
    for child in children.get(node_id, ()):
        branch = rules.category_subtree(index, child, children)
        people = {person for node, person, _city in rows if node in branch}
        if people:
            subtopics.append({'title': index[child].get('title'), 'count': len(people)})
    subtopics.sort(key=lambda item: (-item['count'], item['title'] or ''))
    return {'cities': cities[:ALERT_BREAKDOWN_LIMIT], 'subtopics': subtopics[:ALERT_BREAKDOWN_LIMIT]}


def insert_alert(cursor, department_id, node, *, window_min, details, now):
    cursor.execute("""
        INSERT INTO client_card_alerts (department_id, category_id, kind, count, baseline, threshold,
                                        window_min, details, sent_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id
    """, (int(department_id), int(node['id']), node['kind'], int(node['count']),
          round(float(node['baseline'] or 0), 2), int(node['threshold']), int(window_min),
          json.dumps(details, ensure_ascii=False), now))
    return int(cursor.fetchone()[0])


def mark_alerts_delivered(cursor, alert_ids):
    ids = [int(x) for x in alert_ids or ()]
    if ids:
        cursor.execute("UPDATE client_card_alerts SET delivered = TRUE WHERE id = ANY(%s)", (ids,))


def alert_recipients(cursor, department_id):
    """Кому уходит алерт: глава отдела лично (если включено и у него есть Telegram) и группа."""
    cursor.execute("""
        SELECT s.alert_head, s.alert_chat_id, u.telegram_id, u.name
          FROM client_card_settings s
          JOIN departments d ON d.id = s.department_id
          LEFT JOIN users u ON u.id = d.head_user_id
         WHERE s.department_id = %s
    """, (int(department_id),))
    row = cursor.fetchone()
    if not row:
        return []
    alert_head, chat_id, head_telegram, head_name = row
    targets = []
    if alert_head and head_telegram:
        targets.append({'chat_id': int(head_telegram), 'label': head_name or 'глава отдела', 'personal': True})
    if chat_id:
        targets.append({'chat_id': int(chat_id), 'label': 'группа', 'personal': False})
    return targets


def department_head(cursor, department_id):
    """Глава отдела для настройки алертов: имя и подключён ли у него Telegram."""
    cursor.execute("""
        SELECT u.name, (u.telegram_id IS NOT NULL)
          FROM departments d JOIN users u ON u.id = d.head_user_id
         WHERE d.id = %s
    """, (int(department_id),))
    row = cursor.fetchone()
    return {'name': row[0], 'has_telegram': bool(row[1])} if row else None


def alerts_log(cursor, department_id, limit=30):
    """Последние алерты отдела. title — причина, parent_title — путь до неё («Запрос →
    Проблема с заказом») или None у основной причины."""
    index = category_index(cursor, department_id)
    cursor.execute("""
        SELECT a.id, a.kind, a.count, a.baseline, a.threshold, a.window_min, a.sent_at, a.delivered,
               a.category_id
          FROM client_card_alerts a
         WHERE a.department_id = %s
         ORDER BY a.sent_at DESC, a.id DESC
         LIMIT %s
    """, (int(department_id), int(limit)))
    result = []
    for row in cursor.fetchall():
        titles = rules.category_titles(index, int(row[8]))
        result.append({'id': int(row[0]), 'kind': row[1], 'count': int(row[2]), 'baseline': float(row[3] or 0),
                       'threshold': int(row[4]), 'window_min': int(row[5]), 'sent_at': row[6],
                       'delivered': bool(row[7]), 'title': titles[-1],
                       'parent_title': rules.PATH_SEPARATOR.join(titles[:-1]) or None,
                       'audience': (index.get(int(row[8])) or {}).get('audience')})
    return result


# ─── Отчёт ───────────────────────────────────────────────────────────────────

# Состоявшиеся звонки отдела за период — общая часть всех разрезов отчёта.
_PERIOD_WHERE = """
     WHERE c.department_id = %(dep)s AND """ + COUNTED_CARD + """
       AND c.created_at >= %(from)s AND c.created_at < %(to)s
"""


def _card_direction_where(params, direction):
    """Условие на направление карточек для фильтра «Входящие / Исходящие» (18.12.2026): входящие — звонки
    и обращения из «Чатов Тез» (клиент обратился сам, rules.inbound_directions), исходящие — звонки."""
    params['card_directions'] = list(rules.inbound_directions(direction))
    return "c.direction = ANY(%(card_directions)s)"


def _period_where(params, direction=None, channel=None):
    """_PERIOD_WHERE отчёта — и только одно направление звонков, если оно задано (18.12.2026); channel —
    только линия или только чаты (rules.CHANNELS, 18.12.2026)."""
    where = _PERIOD_WHERE
    if direction in rules.DIRECTIONS:
        where += "       AND " + _card_direction_where(params, direction) + "\n"
    if channel in rules.CHANNELS:
        params['card_channel'] = list(rules.channel_directions(channel))
        where += "       AND c.direction = ANY(%(card_channel)s)\n"
    return where


def _request_channel_sql(alias, channel):
    """Условие на канал запроса alias: чаты — из чата Тез по API партнёра или из карточки переписки,
    линия — остальные (из карточки звонка). Пусто — оба канала."""
    if channel not in rules.CHANNELS:
        return ''
    chat = ("(COALESCE({a}.source, 'card') <> 'card' OR EXISTS (SELECT 1 FROM client_cards cc"
            " WHERE cc.id = {a}.card_id AND cc.direction = 'chat'))").format(a=alias)
    return chat if channel == rules.CHANNEL_CHAT else 'NOT ' + chat


def _request_direction(params, direction=None, channel=None):
    """Условие на направление (r.direction) и канал запросов отчёта или пусто."""
    sql = ""
    if direction in rules.DIRECTIONS:
        params['direction'] = direction
        sql += " AND r.direction = %(direction)s"
    if channel in rules.CHANNELS:
        sql += " AND " + _request_channel_sql('r', channel)
    return sql
# Сколько секунд ушло на карточку после конца звонка, и сдана ли она позже срока
# постобработки. Карточку, сохранённую ещё во время разговора, в среднее не берём.
_WRAPUP_AVG = """AVG(EXTRACT(EPOCH FROM (c.completed_at - c.ended_at)))
                   FILTER (WHERE c.status = 'done' AND c.ended_at IS NOT NULL AND c.completed_at >= c.ended_at)"""
_LATE_COUNT = """COUNT(*) FILTER (WHERE c.status = 'done' AND c.ended_at IS NOT NULL
                                  AND c.completed_at > c.ended_at + (c.wrapup_sec * interval '1 second'))"""


def _seconds(value):
    return round(float(value), 1) if value is not None else None


def reason_tree(rows, index):
    """[(id выбранной причины, id карточки)] → дерево причин с числом карточек.

    [{id, title, audience, count, own, children: [...]}] на любую глубину; audience — чья
    причина (rules.AUDIENCES), список у всех веток общий. count — карточки с этой
    причиной или ЛЮБОЙ её подтемой, без двойного счёта; own — из них карточки, где выбрана
    она сама (подтем у неё тогда не было или они были скрыты). Ветки без обращений в
    дерево не попадают; на каждом уровне — от частых причин к редким.
    """
    cards = rules.rollup_people(rows, index)
    own = {}
    for node, _card in set(rows):
        own[node] = own.get(node, 0) + 1
    children = rules.category_children(index)

    def level(parent_id):
        nodes = [{'id': node_id, 'title': index[node_id].get('title'),
                  'audience': index[node_id].get('audience'), 'count': len(cards[node_id]),
                  'own': own.get(node_id, 0), 'children': level(node_id)}
                 for node_id in children.get(parent_id, ()) if node_id in cards]
        nodes.sort(key=lambda node: (-node['count'], node['title'] or '', node['id']))
        return nodes

    return level(None)


def topic_city_table(rows, index):
    """[(id причины, id обращения или запроса, город)] → таблица «тематика × город».

    {cities: [{city, count}] — от частых к редким, total, unknown, tree: [{id, title, audience,
    total, cities: {город: число}, children}]}. Как в отчёте по причинам (reason_tree): число у
    причины с подтемами — обращения с ЛЮБОЙ её подтемой без двойного счёта. Причины, которой
    уже нет в справочнике, в дереве нет: такие строки — в unknown.
    """
    known = [(node, item, city) for node, item, city in rows if node is not None and node in index]
    unknown = len({item for node, item, _city in rows if node is None or node not in index})
    by_city = {}
    for node, item, city in known:
        by_city.setdefault(city or '', []).append((node, item))
    rolled = {city: rules.rollup_people(pairs, index) for city, pairs in by_city.items()}
    total = rules.rollup_people([(node, item) for node, item, _city in known], index)
    city_counts = {city: len({item for _node, item in pairs}) for city, pairs in by_city.items()}
    cities = sorted(city_counts, key=lambda city: (-city_counts[city], city))
    children = rules.category_children(index)

    def level(parent_id):
        nodes = []
        for node_id in children.get(parent_id, ()):
            if node_id not in total:
                continue
            nodes.append({'id': node_id, 'title': index[node_id].get('title'),
                          'audience': index[node_id].get('audience'), 'total': len(total[node_id]),
                          'cities': {city: len(rolled[city][node_id]) for city in cities
                                     if node_id in rolled[city]},
                          'children': level(node_id)})
        nodes.sort(key=lambda node: (-node['total'], node['title'] or '', node['id']))
        return nodes

    return {'cities': [{'city': city, 'count': city_counts[city]} for city in cities],
            'total': len({item for _node, item, _city in known}), 'unknown': unknown, 'tree': level(None)}


def topics_by_city(cursor, department_id, *, date_from, date_to, direction=None, channel=None):
    """Отчёт «Тематика по городам» (владелец, 17.12.2026, для главы Тез КЦ): обращения и запросы
    за период [date_from, date_to) — причина × город.

    Обращения — заполненные карточки, город — карточки. Запросы — по своей причине
    (topic_category_id/topic_subcategory_id), город — запроса; запросы до 17.12.2026 без
    причины — числом unknown.
    """
    params = {'dep': int(department_id), 'from': date_from, 'to': date_to}
    index = category_index(cursor, department_id)
    cursor.execute("""
        SELECT DISTINCT """ + _CHOSEN + """, c.id, COALESCE(c.city, '')
          FROM client_cards c
          JOIN client_card_topics t ON t.card_id = c.id
    """ + _period_where(params, direction, channel) + " AND c.status = 'done'", params)
    cards = [(int(node), int(card), city) for node, card, city in cursor.fetchall()]
    cursor.execute("""
        SELECT COALESCE(r.topic_subcategory_id, r.topic_category_id), r.id, COALESCE(r.city, '')
          FROM client_card_requests r
         WHERE r.department_id = %(dep)s AND r.created_at >= %(from)s AND r.created_at < %(to)s
    """ + _request_direction(params, direction, channel), params)
    requests = [(int(node) if node is not None else None, int(request), city)
                for node, request, city in cursor.fetchall()]
    return {'cards': topic_city_table(cards, index), 'requests': topic_city_table(requests, index)}


def city_pivots(cursor, department_id, *, date_from, date_to, direction=None, channel=None):
    """Лист «Темы по городам» выгрузки отчёта (владелец, 18.12.2026: «1 блок — все основные темы в
    разбивке по городам по убыванию, 2 блок — тематики запросов в разбивке по городам по убыванию»).

    Основные темы — заполненные карточки по основной причине, тематика запросов — запросы в отделы
    по своей причине (rules.city_pivot). Город — как на листе «Города»: обращение без аккаунта —
    столбцом «Аккаунта нет», у запроса — его город, а без него — город аккаунта (как в реестре)."""
    params = {'dep': int(department_id), 'from': date_from, 'to': date_to, 'no_account': rules.NO_ACCOUNT_LABEL}
    index = category_index(cursor, department_id)
    cursor.execute("""
        SELECT DISTINCT """ + _CHOSEN + """, c.id,
               CASE WHEN c.account_id IS NULL AND c.account_kind IS NOT DISTINCT FROM 'none' THEN %(no_account)s
                    ELSE COALESCE(c.city, '') END
          FROM client_cards c
          JOIN client_card_topics t ON t.card_id = c.id
    """ + _period_where(params, direction, channel) + " AND c.status = 'done'", params)
    cards = [(int(node), int(card), city) for node, card, city in cursor.fetchall()]
    cursor.execute("""
        SELECT COALESCE(r.topic_subcategory_id, r.topic_category_id), r.id,
               CASE WHEN COALESCE(r.city, '') <> '' THEN r.city
                    WHEN COALESCE(a.city, '') <> '' THEN a.city
                    WHEN r.account_id IS NULL THEN %(no_account)s
                    ELSE '' END
          FROM client_card_requests r
          LEFT JOIN client_card_accounts a ON a.id = r.account_id
         WHERE r.department_id = %(dep)s AND r.created_at >= %(from)s AND r.created_at < %(to)s
    """ + _request_direction(params, direction, channel), params)
    requests = [(int(node) if node is not None else None, int(request), city)
                for node, request, city in cursor.fetchall()]
    themes, themes_unknown = rules.city_pivot(cards, index, roots=True)
    topics, topics_unknown = rules.city_pivot(requests, index, roots=False)
    return {'themes': themes, 'topics': topics, 'themes_unknown': themes_unknown, 'topics_unknown': topics_unknown}


def reason_phones(cursor, department_id, *, date_from, date_to, direction=None, channel=None):
    """Номера телефонов строк листа «Причины» (владелец, 18.12.2026: «в листе причины нет номеров»):
    {id причины: {'all': [номера карточек с ней или любой её подтемой], 'own': [номера карточек, где выбрана
    она сама]}} — заполненные карточки периода, по порядку карточек; как reason_tree, без двойного счёта."""
    params = {'dep': int(department_id), 'from': date_from, 'to': date_to}
    cursor.execute("""
        SELECT DISTINCT """ + _CHOSEN + """, c.id, c.phone
          FROM client_cards c
          JOIN client_card_topics t ON t.card_id = c.id
    """ + _period_where(params, direction, channel) + " AND c.status = 'done'", params)
    rows = [(int(node), int(card), phone or '') for node, card, phone in cursor.fetchall()]
    phones = {card: phone for _node, card, phone in rows}
    everyone = rules.rollup_people([(node, card) for node, card, _phone in rows], category_index(cursor, department_id))
    own = {}
    for node, card, _phone in rows:
        own.setdefault(node, set()).add(card)
    return {node: {'all': [phones[card] for card in sorted(cards)],
                   'own': [phones[card] for card in sorted(own.get(node) or ())]}
            for node, cards in everyone.items()}

def report_card_list(cursor, department_id, *, date_from, date_to, direction=None, channel=None,
                     limit=rules.REPORT_LIST_LIMIT):
    """Лист «Список обращений» выгрузки отчёта (владелец, 18.12.2026: «в отчётах не имеется номеров
    телефонов»): все обращения периода, что считает «Сводка» (А), — с номером, аккаунтом, городом и
    причинами; незаполненные тоже. (карточки по времени, {id аккаунта: подпись}, ветки причин, обрезан ли)."""
    params = {'dep': int(department_id), 'from': date_from, 'to': date_to, 'limit': int(limit) + 1}
    cursor.execute("SELECT " + _CARD_SELECT + " FROM client_cards c" + _period_where(params, direction, channel)
                   + " ORDER BY c.created_at, c.id LIMIT %(limit)s", params)
    cards = [_card(row) for row in cursor.fetchall()]
    truncated = len(cards) > int(limit)
    cards = _attach_topics(cursor, cards[:int(limit)])
    names = account_names(cursor, [card['account_id'] for card in cards])
    audiences = {node_id: node.get('audience') for node_id, node in category_index(cursor, department_id).items()}
    return cards, names, audiences, truncated


def corrections_report(cursor, department_id, *, date_from, date_to, limit=2000, direction=None, channel=None):
    """Отчёт «Ошибки в категориях» (владелец, 17.12.2026): какие причины ООЗ исправила за
    операторами за период — для тренинга. {items, operators, pairs, total}.

    operators — по каждому оператору: исправлений и всего его запросов за тот же период;
    pairs — частые пары «выбрал → исправили на»."""
    params = {'dep': int(department_id), 'from': date_from, 'to': date_to, 'limit': int(limit)}
    period = " WHERE c.department_id = %(dep)s AND c.corrected_at >= %(from)s AND c.corrected_at < %(to)s"
    own_requests = _request_direction(params, direction, channel)
    request_where = []
    if direction in rules.DIRECTIONS:
        request_where.append("dr.direction = %(direction)s")
    if channel in rules.CHANNELS:
        request_where.append(_request_channel_sql('dr', channel))
    if request_where:
        # Исправление — у запроса: направление его звонка и канал (18.12.2026).
        period += (" AND EXISTS (SELECT 1 FROM client_card_requests dr WHERE dr.id = c.request_id AND "
                   + " AND ".join(request_where) + ")")
    cursor.execute("""
        SELECT c.id, c.request_id, c.operator_id, COALESCE(c.operator_name, ''), COALESCE(c.from_title, ''),
               c.to_title, COALESCE(c.corrected_by_name, ''), c.corrected_at
          FROM client_card_category_corrections c""" + period + """
         ORDER BY c.corrected_at DESC, c.id DESC
         LIMIT %(limit)s
    """, params)
    items = [{'id': int(row[0]), 'request_id': int(row[1]),
              'operator_id': int(row[2]) if row[2] is not None else None, 'operator_name': row[3],
              'from_title': row[4], 'to_title': row[5], 'corrected_by_name': row[6], 'corrected_at': row[7]}
             for row in cursor.fetchall()]
    cursor.execute("""
        SELECT c.operator_id, MAX(c.operator_name), COUNT(*),
               (SELECT COUNT(*) FROM client_card_requests r
                 WHERE r.department_id = %(dep)s AND r.created_by = c.operator_id
                   AND r.created_at >= %(from)s AND r.created_at < %(to)s""" + own_requests + """)
          FROM client_card_category_corrections c""" + period + """
         GROUP BY c.operator_id
         ORDER BY 3 DESC, 2
    """, params)
    operators = [{'operator_id': int(row[0]) if row[0] is not None else None, 'name': row[1] or '',
                  'corrections': int(row[2]), 'requests': int(row[3] or 0)} for row in cursor.fetchall()]
    cursor.execute("""
        SELECT COALESCE(c.from_title, ''), c.to_title, COUNT(*)
          FROM client_card_category_corrections c""" + period + """
         GROUP BY 1, 2
         ORDER BY 3 DESC, 1, 2
         LIMIT 20
    """, params)
    pairs = [{'from_title': row[0], 'to_title': row[1], 'count': int(row[2])} for row in cursor.fetchall()]
    # Сколько всего запросов и их авторов за период — «исправлено 9 из 47», «ошибались 5 из 6» (18.12.2026).
    cursor.execute("""
        SELECT COUNT(*), COUNT(DISTINCT r.created_by)
          FROM client_card_requests r
         WHERE r.department_id = %(dep)s AND r.created_at >= %(from)s AND r.created_at < %(to)s""" + own_requests,
                   params)
    requests_total, authors_total = cursor.fetchone()
    # Частая ошибка оператора и кто ошибался в паре — по строкам исправлений (rules.corrections_details).
    top, who = rules.corrections_details(items)
    for operator in operators:
        operator['top_error'] = top.get(operator['operator_id'])
    for pair in pairs:
        pair['operators'] = who.get((pair['from_title'], pair['to_title']), [])
    return {'items': items, 'operators': operators, 'pairs': pairs, 'total': sum(item['corrections'] for item in operators),
            'requests_total': int(requests_total or 0), 'authors_total': int(authors_total or 0)}


def report(cursor, department_id, *, date_from, date_to, direction=None, channel=None):
    """Отчёт по обращениям за период [date_from, date_to) — причины всех уровней, города.

    Считаются звонки, которые состоялись (не void). В разрезах по причинам и городам —
    заполненные карточки: у незаполненной причины нет, она идёт отдельным числом.
    Карточка с двумя причинами входит в строки обеих, поэтому сумма строк бывает больше
    числа карточек; число у причины с подтемами при этом — карточки с ЛЮБОЙ её подтемой,
    без двойного счёта (reason_tree).
    """
    params = {'dep': int(department_id), 'from': date_from, 'to': date_to}
    # 18.12.2026: отчёт входящих и исходящих — раздельно (direction), линии и чатов — раздельно (channel),
    # без них — всё вместе.
    period = _period_where(params, direction, channel)

    cursor.execute("""
        SELECT COUNT(*),
               COUNT(*) FILTER (WHERE c.status = 'done'),
               COUNT(*) FILTER (WHERE c.status = 'open'),
               COUNT(*) FILTER (WHERE c.direction = 'in'),
               COUNT(*) FILTER (WHERE c.direction = 'out'),
               COUNT(*) FILTER (WHERE c.status = 'done' AND c.account_kind = 'driver'),
               COUNT(*) FILTER (WHERE c.status = 'done' AND c.account_kind = 'client'),
               COUNT(DISTINCT """ + _PERSON + """),
               """ + _WRAPUP_AVG + """,
               """ + _LATE_COUNT + """,
               COUNT(*) FILTER (WHERE c.status = 'done' AND c.account_id IS NULL AND c.account_kind = 'none'),
               COUNT(*) FILTER (WHERE c.direction = 'chat')
          FROM client_cards c
    """ + period, params)
    row = cursor.fetchone()
    totals = {
        'calls': int(row[0] or 0), 'done': int(row[1] or 0), 'pending': int(row[2] or 0),
        'incoming': int(row[3] or 0), 'outgoing': int(row[4] or 0),
        'drivers': int(row[5] or 0), 'clients': int(row[6] or 0), 'people': int(row[7] or 0),
        'avg_wrapup_sec': _seconds(row[8]), 'late': int(row[9] or 0),
        # Заполненные карточки с отметкой «Аккаунта нет»: звонивший не зарегистрирован в Тез.
        # Вместе с водителями и клиентами дают все заполненные.
        'no_account': int(row[10] or 0),
        # Обращения по переписке «Чатов Тез» (18.12.2026): в calls они входят, во входящие и
        # исходящие звонки — нет.
        'chats': int(row[11] or 0),
    }

    cursor.execute("""
        SELECT DISTINCT """ + _CHOSEN + """, c.id
          FROM client_cards c
          JOIN client_card_topics t ON t.card_id = c.id
    """ + period + " AND c.status = 'done'", params)
    chosen = [(int(node), int(card)) for node, card in cursor.fetchall()]
    categories_list = reason_tree(chosen, category_index(cursor, department_id))

    # Города — по карточкам с аккаунтом: у отметки «Аккаунта нет» города быть не может, и в
    # строке «город не указан» она сошла бы за аккаунт, которому город забыли поставить.
    # Такие карточки считает totals['no_account']: строки городов + оно = все заполненные.
    cursor.execute("""
        SELECT COALESCE(c.city, ''), COUNT(*)
          FROM client_cards c
    """ + period + """ AND c.status = 'done'
           AND NOT (c.account_id IS NULL AND c.account_kind IS NOT DISTINCT FROM 'none')
         GROUP BY 1 ORDER BY 2 DESC, 1""", params)
    cities = [{'city': row[0], 'count': int(row[1])} for row in cursor.fetchall()]

    cursor.execute("""
        SELECT c.created_at::date, COUNT(*), COUNT(*) FILTER (WHERE c.status = 'done')
          FROM client_cards c
    """ + period + " GROUP BY 1 ORDER BY 1", params)
    days = [{'date': row[0], 'calls': int(row[1]), 'done': int(row[2])} for row in cursor.fetchall()]

    cursor.execute("""
        SELECT c.operator_id, MAX(c.operator_name), COUNT(*),
               COUNT(*) FILTER (WHERE c.status = 'done'),
               COUNT(*) FILTER (WHERE c.status = 'open'),
               """ + _WRAPUP_AVG + """,
               """ + _LATE_COUNT + """
          FROM client_cards c
    """ + period + " GROUP BY c.operator_id ORDER BY 3 DESC, 2", params)
    operators = [{'id': int(row[0]), 'name': row[1] or '', 'calls': int(row[2]), 'done': int(row[3]),
                  'pending': int(row[4]), 'avg_wrapup_sec': _seconds(row[5]), 'late': int(row[6] or 0)}
                 for row in cursor.fetchall()]

    cursor.execute("""
        SELECT COUNT(*), COUNT(*) FILTER (WHERE r.status IN ('open', 'answered')),
               AVG(EXTRACT(EPOCH FROM (r.first_reply_at - r.created_at)))
                   FILTER (WHERE r.first_reply_at IS NOT NULL)
          FROM client_card_requests r
         WHERE r.department_id = %(dep)s AND r.created_at >= %(from)s AND r.created_at < %(to)s
    """ + _request_direction(params, direction, channel), params)
    row = cursor.fetchone()
    requests = {'total': int(row[0] or 0), 'active': int(row[1] or 0),
                'avg_first_reply_sec': _seconds(row[2])}

    return {'totals': totals, 'categories': categories_list, 'cities': cities, 'days': days,
            'operators': operators, 'requests': requests,
            'audiences': audience_totals(cursor, params, period, direction, channel)}


def audience_totals(cursor, params, period, direction=None, channel=None):
    """Отчёт по веткам «кто обращается» (владелец, 18.12.2026: «деление между клиентами, водителями и
    посторонним обращением»): [{audience, done, people, late, avg_wrapup_sec, requests, requests_active,
    avg_first_reply_sec}] — всегда три ветки rules.AUDIENCES, по порядку.

    Ветка — у причины заполненной карточки (как лист «Причины»): у незаполненной причины нет, она только
    в итогах. Карточка с причинами двух веток входит в обе. Запрос — по ветке своей причины."""
    cursor.execute("""
        SELECT a.audience, COUNT(*), COUNT(DISTINCT """ + _PERSON + """), """ + _LATE_COUNT + """,
               """ + _WRAPUP_AVG + """
          FROM client_cards c
          JOIN (SELECT DISTINCT t.card_id, cat.audience
                  FROM client_card_topics t
                  JOIN client_card_categories cat ON cat.id = t.category_id) a ON a.card_id = c.id
    """ + period + " AND c.status = 'done' GROUP BY a.audience", params)
    cards = {row[0]: row for row in cursor.fetchall()}
    cursor.execute("""
        SELECT cat.audience, COUNT(*), COUNT(*) FILTER (WHERE r.status IN ('open', 'answered')),
               AVG(EXTRACT(EPOCH FROM (r.first_reply_at - r.created_at))) FILTER (WHERE r.first_reply_at IS NOT NULL)
          FROM client_card_requests r
          JOIN client_card_categories cat ON cat.id = r.topic_category_id
         WHERE r.department_id = %(dep)s AND r.created_at >= %(from)s AND r.created_at < %(to)s
    """ + _request_direction(params, direction, channel) + " GROUP BY cat.audience", params)
    requests = {row[0]: row for row in cursor.fetchall()}
    result = []
    for audience in rules.AUDIENCES:
        card = cards.get(audience) or (audience, 0, 0, 0, None)
        request = requests.get(audience) or (audience, 0, 0, None)
        result.append({'audience': audience, 'done': int(card[1] or 0), 'people': int(card[2] or 0),
                       'late': int(card[3] or 0), 'avg_wrapup_sec': _seconds(card[4]),
                       'requests': int(request[1] or 0), 'requests_active': int(request[2] or 0),
                       'avg_first_reply_sec': _seconds(request[3])})
    return result
