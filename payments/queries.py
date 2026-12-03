"""SQL заявок раздела «Оплата счетов»: заявка, позиции, поставщики, подзадачи,
история, вложения, реестр, доски. Только запросы и разбор строк, без Flask.

Справочники — в directory.py, имущество — в assets.py, уведомления — в
notices.py; общие мелочи (время, plain, разбор строки) — в sqlutil.py.

Маршрут материализован: подзадачи заявки лежат строками `payment_subtasks`,
дальше запросы двигают состояние по ним, а не пересчитывают. Решения «что
дальше» принимает flow.py по правилам workflow.py; здесь только запись.

Номер карты наружу отсюда не выходит сам: в полях заявки только последние
четыре цифры. Полный номер читают `card_number()` (кнопка «Показать», окно заявки
у финансового отдела) и `card_numbers()` (доска финансового отдела, п. 9) — каждый
раз с проверкой прав у вызывающего и записью в журнал доступа.
"""

import re

from psycopg2.extras import Json

from . import cards, workflow
from .sqlutil import NOW_SQL as _NOW, columns, like_pattern, now_almaty, plain, row_map as _map, today_almaty

__all__ = ['now_almaty', 'today_almaty', 'plain']


# ─────────────────────────────────────────────────────────────────────────────
# Профиль смотрящего
# ─────────────────────────────────────────────────────────────────────────────

_ACCESS_CONTEXT_SQL = """
    SELECT u.name, u.role, u.department_id, d.code, d.name, u.supervisor_id,
           COALESCE((SELECT array_agg(h.id) FROM departments h
                      WHERE h.head_user_id = u.id AND h.is_active), '{}'),
           (u.telegram_id IS NOT NULL)
      FROM users u
      LEFT JOIN departments d ON d.id = u.department_id
     WHERE u.id = %(user_id)s
"""


def load_access_context(cursor, user_id):
    cursor.execute(_ACCESS_CONTEXT_SQL, {'user_id': int(user_id)})
    row = cursor.fetchone()
    if not row or row[1] is None:
        return None
    name, role, department_id, department_code, department_name, supervisor_id, headed, has_tg = row
    return {
        'user_id': int(user_id),
        'name': name,
        'role': str(role or '').strip().lower(),
        'department_id': department_id,
        'department_code': department_code,
        'department_name': department_name,
        'supervisor_id': supervisor_id,
        'headed_department_ids': list(headed or []),
        'has_telegram': bool(has_tg),
    }


# ─────────────────────────────────────────────────────────────────────────────
# Люди: участники ролей, руководитель, получатели уведомлений
# ─────────────────────────────────────────────────────────────────────────────

def list_users(cursor):
    """Сотрудники для выбора участников ролей, согласующих и ответственных.
    Уволенных нет: право согласовывать уволенному не выдают."""
    cursor.execute(
        """
        SELECT u.id, u.name, u.role, u.department_id, d.name, (u.telegram_id IS NOT NULL), u.job_title
          FROM users u
          LEFT JOIN departments d ON d.id = u.department_id
         WHERE u.status <> 'fired'
         ORDER BY u.name, u.id
        """
    )
    return [{
        'id': row[0], 'name': row[1], 'role': row[2], 'department_id': row[3],
        'department_name': row[4], 'has_telegram': bool(row[5]), 'job_title': row[6],
    } for row in cursor.fetchall()]


def avatar_refs(cursor, user_ids):
    """Где лежат фото людей: {user_id: (avatar_bucket, avatar_blob_path)} — только у тех, у
    кого фото есть. Одна выборка на весь список; ссылку из пары строит монолит (people.py)."""
    ids = sorted({int(user_id) for user_id in user_ids or () if user_id is not None})
    if not ids:
        return {}
    cursor.execute(
        """
        SELECT id, avatar_bucket, avatar_blob_path
          FROM users
         WHERE id = ANY(%s) AND avatar_bucket IS NOT NULL AND avatar_blob_path IS NOT NULL
        """,
        (ids,),
    )
    return {row[0]: (row[1], row[2]) for row in cursor.fetchall()}


def role_members(cursor):
    """{'approver': [{user_id, name, has_telegram, department_name}], 'accounting': [...], …}"""
    cursor.execute(
        """
        SELECT m.role_code, m.user_id, u.name, (u.telegram_id IS NOT NULL), d.name, m.id
          FROM payment_role_members m
          JOIN users u ON u.id = m.user_id
          LEFT JOIN departments d ON d.id = u.department_id
         ORDER BY m.role_code, u.name
        """
    )
    result = {}
    for role_code, user_id, name, has_tg, dept, member_id in cursor.fetchall():
        result.setdefault(role_code, []).append({
            'id': member_id, 'user_id': user_id, 'name': name,
            'has_telegram': bool(has_tg), 'department_name': dept,
        })
    return result


def role_member_ids(cursor):
    return {role: {int(m['user_id']) for m in members} for role, members in role_members(cursor).items()}


def roles_of_user(cursor, user_id):
    cursor.execute("SELECT role_code FROM payment_role_members WHERE user_id = %s", (int(user_id),))
    return {row[0] for row in cursor.fetchall()}


def add_role_member(cursor, role_code, user_id, actor_id):
    cursor.execute(
        """
        INSERT INTO payment_role_members (role_code, user_id, added_by)
        VALUES (%s, %s, %s)
        ON CONFLICT (role_code, user_id) DO NOTHING
        """,
        (role_code, int(user_id), actor_id),
    )


def remove_role_member(cursor, role_code, user_id):
    cursor.execute("DELETE FROM payment_role_members WHERE role_code = %s AND user_id = %s",
                   (role_code, int(user_id)))


def role_backlog(cursor, role_code):
    """Сколько живых заявок ещё ждут эту роль: её подзадача не выполнена и не назначена лично."""
    cursor.execute(
        "SELECT COUNT(DISTINCT s.request_id) FROM payment_subtasks s "
        "JOIN payment_requests r ON r.id = s.request_id "
        "WHERE r.status = 'active' AND r.deleted_at IS NULL AND r.submitted_at IS NOT NULL AND s.role_code = %s "
        "AND s.assignee_id IS NULL AND s.state IN ('pending', 'open', 'waiting')",
        (role_code,))
    return int(cursor.fetchone()[0] or 0)


def user_brief(cursor, user_id):
    if not user_id:
        return None
    cursor.execute(
        """
        SELECT u.id, u.name, u.telegram_id, u.department_id, d.name, u.status
          FROM users u LEFT JOIN departments d ON d.id = u.department_id
         WHERE u.id = %s
        """,
        (int(user_id),),
    )
    row = cursor.fetchone()
    if not row:
        return None
    return {'id': row[0], 'name': row[1], 'telegram_id': row[2],
            'department_id': row[3], 'department_name': row[4], 'fired': row[5] == 'fired'}


def resolve_manager(cursor, user_id):
    """Непосредственный руководитель: users.supervisor_id, иначе глава отдела.

    ТЗ, п. 4.1: руководитель «определяется автоматически» — инициатор его не
    выбирает (п. 6). Сам себе человек не руководитель: ни как глава своего
    отдела, ни по ошибочной записи, где он указан собственным начальником.
    Нет ни того, ни другого — None: этап руководителя будет пропущен с пометкой
    (см. workflow.build_route).
    """
    cursor.execute(
        """
        SELECT u.supervisor_id, s.name, s.status, d.head_user_id, h.name, h.status
          FROM users u
          LEFT JOIN users s ON s.id = u.supervisor_id
          LEFT JOIN departments d ON d.id = u.department_id
          LEFT JOIN users h ON h.id = d.head_user_id
         WHERE u.id = %s
        """,
        (int(user_id),),
    )
    row = cursor.fetchone()
    if not row:
        return None
    supervisor_id, supervisor_name, supervisor_status, head_id, head_name, head_status = row
    if supervisor_id and supervisor_id != int(user_id) and supervisor_status != 'fired':
        return {'id': supervisor_id, 'name': supervisor_name, 'source': 'supervisor'}
    if head_id and head_id != int(user_id) and head_status != 'fired':
        return {'id': head_id, 'name': head_name, 'source': 'department_head'}
    return None


def is_manager_somewhere(cursor, user_id):
    """Есть ли у человека лично назначенные согласования — показывать ли ему доску
    согласования. Это руководитель инициатора и согласующий, которого назвала
    матрица (лимит, маршрут, поставщик), даже если роли «Утвердитель» у него нет."""
    cursor.execute(
        "SELECT EXISTS (SELECT 1 FROM payment_subtasks WHERE kind = ANY(%s) AND assignee_id = %s "
        "AND state IN ('open', 'waiting', 'done'))",
        (list(workflow.APPROVAL_KINDS), int(user_id)))
    return bool(cursor.fetchone()[0])


def telegram_recipients(cursor, *, user_ids=(), exclude=()):
    """[{user_id, name, chat_id}] — у кого из названных людей привязан Telegram."""
    ids = {int(x) for x in user_ids if x} - {int(x) for x in exclude if x}
    if not ids:
        return []
    cursor.execute(
        "SELECT id, name, telegram_id FROM users WHERE id = ANY(%s) AND telegram_id IS NOT NULL "
        "AND status <> 'fired'",
        (sorted(ids),),
    )
    return [{'user_id': row[0], 'name': row[1], 'chat_id': row[2]} for row in cursor.fetchall()]


# ─────────────────────────────────────────────────────────────────────────────
# Заявка
# ─────────────────────────────────────────────────────────────────────────────

_REQUEST_FIELDS = (
    'id', 'created_at', 'updated_at',
    'initiator_id', 'initiator_name', 'manager_id', 'manager_name', 'department_id', 'department_name',
    'request_kind', 'project_id', 'branch', 'expense_name', 'justification', 'category_id', 'subcategory_id',
    'counterparty_id', 'counterparty_account_id', 'legal_entity_id', 'contract_id', 'no_contract',
    'amount', 'currency', 'payment_period', 'payment_method', 'payment_purpose',
    'card_recipient', 'card_holder_name', 'card_holder_user_id', 'card_id', 'card_last4',
    'object_type', 'accounting_category',
    'no_alternatives', 'no_alternatives_reason', 'no_alternatives_comment', 'supplier_choice_reason',
    'notes', 'due_on',
    'invoice_number', 'invoice_date', 'invoice_description',
    'paid_on', 'paid_amount', 'paid_comment', 'refund_on', 'refund_amount',
    'received_on', 'received_quantity', 'closing_docs_status', 'closing_docs_at',
    'supplier_kind', 'supplier_vat',
    'fixed_template_id',
    'stage', 'status', 'current_subtask_id', 'current_role_code', 'current_assignee_id',
    'current_assignee_name', 'approver_user_id', 'approval_order_id', 'route_basis',
    'submitted_at', 'submitted_snapshot', 'approved_at', 'approved_by', 'approved_by_name',
    'amount_approved', 'step_changed_at', 'closed_at', 'rejected_reason', 'legacy_step', 'it_purchase',
    'deleted_at', 'deleted_by', 'deleted_by_name', 'deleted_comment',
    # 16.11.2026: отдел проекта, документы оплаты «только если требуется», срок закрывающих
    # документов и заявка, закрытая раньше них.
    'project_department_id', 'needs_payment_order', 'needs_power_of_attorney', 'needs_transfer_proof',
    'docs_due_on', 'docs_deferred_at', 'docs_deferred_by', 'docs_deferred_by_name',
    # 17.11.2026: регулярный платёж «без счёта» (п. 1) — копия выбора справочника.
    'invoice_required',
)
_REQUEST_EXTRA = ('project_name', 'category_name', 'subcategory_name', 'counterparty_name',
                  'counterparty_bin', 'counterparty_vat', 'legal_entity_name', 'contract_number',
                  'template_name', 'current_kind', 'current_status', 'current_state',
                  'clarify_reason', 'clarify_comment', 'clarify_by_name', 'clarify_from', 'clarify_by_system',
                  'has_card', 'attachments_count', 'category_helpdesk', 'issued_from_stock',
                  'project_department_name')
_REQUEST_SQL = """
    SELECT %s,
           p.name, c1.name, c2.name, cp.name, cp.bin, cp.vat_payer, le.name, ct.number, ft.name,
           cs.kind, cs.status, cs.state, cs.clarify_reason, cs.clarify_comment, cs.clarify_by_name, cs.outcome,
           -- Заявку остановила сама система (счёт или договор, flow.SYSTEM — без номера человека):
           -- подпись «iCore» одна для всех, а не «Бухгалтерия» одним и «iCore» другим (privacy).
           (cs.clarify_by IS NULL AND cs.clarify_by_name IS NOT NULL),
           (r.card_number_enc IS NOT NULL),
           (SELECT COUNT(*) FROM payment_attachments a WHERE a.request_id = r.id),
           COALESCE(c1.via_helpdesk, FALSE),
           EXISTS (SELECT 1 FROM payment_subtasks st WHERE st.request_id = r.id AND st.kind = 'it_review'
                   AND st.state = 'done' AND st.outcome = 'from_stock'),
           pd.name
      FROM payment_requests r
      LEFT JOIN payment_projects p ON p.id = r.project_id
      LEFT JOIN payment_project_departments pd ON pd.id = r.project_department_id
      LEFT JOIN payment_categories c1 ON c1.id = r.category_id
      LEFT JOIN payment_categories c2 ON c2.id = r.subcategory_id
      LEFT JOIN payment_counterparties cp ON cp.id = r.counterparty_id
      LEFT JOIN payment_legal_entities le ON le.id = r.legal_entity_id
      LEFT JOIN payment_contracts ct ON ct.id = r.contract_id
      LEFT JOIN payment_fixed_templates ft ON ft.id = r.fixed_template_id
      LEFT JOIN payment_subtasks cs ON cs.id = r.current_subtask_id
""" % columns('r', _REQUEST_FIELDS)

# Поля заявки, которые заполняет инициатор в форме. Служебные (этап, статус,
# исполнитель) сюда не входят — их двигает только маршрут; руководителя система
# определяет сама (п. 4.1).
EDITABLE_FIELDS = (
    'request_kind', 'department_id', 'project_id', 'project_department_id', 'branch', 'expense_name', 'justification',
    'category_id', 'subcategory_id', 'counterparty_id', 'counterparty_account_id', 'legal_entity_id',
    'contract_id', 'no_contract', 'payment_period', 'payment_method', 'payment_purpose', 'card_recipient',
    'card_holder_name', 'card_holder_user_id', 'card_id', 'object_type', 'accounting_category',
    'no_alternatives', 'no_alternatives_reason', 'no_alternatives_comment', 'supplier_choice_reason',
    'notes', 'due_on', 'invoice_number', 'invoice_date', 'invoice_description', 'fixed_template_id',
    # Нужны ли платёжное поручение, доверенность, подтверждение перевода (16.11.2026, пп. 3, 4, 10).
    'needs_payment_order', 'needs_power_of_attorney', 'needs_transfer_proof',
)
# Поля, которые пишут действия подзадач и сам маршрут.
PROCESS_FIELDS = (
    'department_name', 'manager_id', 'manager_name', 'paid_on', 'paid_amount', 'paid_comment',
    'refund_on', 'refund_amount', 'received_on', 'received_quantity', 'closing_docs_status',
    'supplier_kind', 'supplier_vat', 'it_purchase',
    # Срок закрывающих документов — его ставит бухгалтер (16.11.2026, п. 5).
    'docs_due_on',
    # Нужен ли счёт регулярному платежу — из справочника (17.11.2026, п. 1), не из формы.
    'invoice_required',
)


def _request_row(row):
    item = _map(_REQUEST_FIELDS, row[:len(_REQUEST_FIELDS)])
    for key, value in zip(_REQUEST_EXTRA, row[len(_REQUEST_FIELDS):]):
        item[key] = value
    item['attachments_count'] = int(item.get('attachments_count') or 0)
    item['has_card'] = bool(item.get('has_card'))
    item['it_purchase'] = bool(item.get('it_purchase'))
    item['category_helpdesk'] = bool(item.get('category_helpdesk'))
    item['issued_from_stock'] = bool(item.get('issued_from_stock'))
    item['clarify_by_system'] = (bool(item.get('clarify_by_system'))
                                 and item.get('clarify_by_name') == workflow.SYSTEM_NAME)
    for flag in workflow.PROOF_FLAGS:
        item[flag] = bool(item.get(flag))
    # Заявку закрыли раньше закрывающих документов — их ещё ждут (16.11.2026, п. 6).
    item['docs_tail'] = workflow.docs_tail(item)
    # Архив «Удалённые» (п. 18): заявка не стёрта, а убрана из работы.
    item['deleted'] = item.get('deleted_at') is not None
    item['card_mask'] = cards.mask(item.get('card_last4'))
    # В SQL колонка current_role_code: CURRENT_ROLE — зарезервированное слово Postgres.
    # Наружу ключ остаётся current_role, как его читают фронт и Telegram.
    item['current_role'] = item.get('current_role_code')
    item['stage_label'] = workflow.STAGE_LABELS.get(item.get('stage'))
    item['state'] = workflow.request_state(item, today_almaty())
    return item


def read_request(cursor, request_id, *, lock=False):
    cursor.execute(_REQUEST_SQL + ' WHERE r.id = %s' + (' FOR UPDATE OF r' if lock else ''),
                   (int(request_id),))
    row = cursor.fetchone()
    return _request_row(row) if row else None


def card_number(cursor, request_id):
    """Полный номер карты заявки цифрами либо None. Зовёт одна ручка — с проверкой прав."""
    cursor.execute("SELECT card_number_enc FROM payment_requests WHERE id = %s", (int(request_id),))
    row = cursor.fetchone()
    return cards.decrypt(row[0]) if row and row[0] else None


def card_numbers(cursor, request_ids):
    """Полные номера карт заявок {id: «1234 5678 …»} — доске финансового отдела (п. 9:
    «карточка должна содержать … полный номер карты»). Права проверяет вызывающий."""
    ids = sorted({int(x) for x in request_ids or () if x})
    if not ids:
        return {}
    cursor.execute("SELECT id, card_number_enc FROM payment_requests "
                   "WHERE id = ANY(%s) AND card_number_enc IS NOT NULL", (ids,))
    result = {}
    for request_id, encrypted in cursor.fetchall():
        number = cards.decrypt(encrypted)
        if number:
            result[request_id] = cards.pretty(number)
    return result


def log_card_shown(cursor, request_ids, actor):
    """Полный номер карты показан человеку сам — на доске финансового отдела или в окне
    заявки. В журнал доступа (скрытое событие, его видит администратор раздела) — один
    раз на человека, заявку и НОМЕР (последние четыре цифры): иначе каждое обновление доски
    писало бы по строке, а номер, заменённый на уточнении, показывался бы без записи.
    Две вкладки разом вторую строку не пишут — её не пускает уникальный индекс
    ux_payment_events_card_shown (ON CONFLICT DO NOTHING)."""
    ids = sorted({int(x) for x in request_ids or () if x})
    actor_id = (actor or {}).get('id')
    if not ids or actor_id is None:
        return 0
    cursor.execute(
        """
        INSERT INTO payment_events (request_id, kind, actor_id, actor_name, payload)
        SELECT r.id, 'card_revealed', %(actor_id)s, %(actor_name)s,
               jsonb_build_object('shown', TRUE, 'last4', r.card_last4)
          FROM payment_requests r
         WHERE r.id = ANY(%(ids)s)
           AND NOT EXISTS (SELECT 1 FROM payment_events e
                            WHERE e.request_id = r.id AND e.kind = 'card_revealed'
                              AND e.actor_id = %(actor_id)s AND e.payload ? 'shown'
                              AND e.payload->>'last4' IS NOT DISTINCT FROM r.card_last4)
        ON CONFLICT DO NOTHING
        """,
        {'ids': ids, 'actor_id': int(actor_id), 'actor_name': (actor or {}).get('name')})
    return cursor.rowcount


def set_card_number(cursor, request_id, number):
    """Записывает номер карты заявки зашифрованным. Возвращает, изменился ли он."""
    previous = card_number(cursor, request_id)
    number = cards.digits(number)
    if (previous or '') == number:
        return False
    cursor.execute(
        "UPDATE payment_requests SET card_number_enc = %s, card_last4 = %s WHERE id = %s",
        (cards.encrypt(number), cards.last4(number) or None, int(request_id)))
    return True


def copy_card_from_directory(cursor, request_id, card_id):
    """Номер из справочника карт → в заявку (заявка хранит свою копию: правка
    справочника не должна менять то, что уже согласовано)."""
    cursor.execute("SELECT card_number_enc, card_last4 FROM payment_cards WHERE id = %s", (int(card_id),))
    row = cursor.fetchone()
    if not row:
        return False
    previous = card_number(cursor, request_id)
    cursor.execute(
        "UPDATE payment_requests SET card_number_enc = %s, card_last4 = %s WHERE id = %s",
        (row[0], row[1], int(request_id)))
    return (previous or '') != (cards.decrypt(row[0]) or '')


# ── Реестр и фильтры (п. 19) ─────────────────────────────────────────────────

# Поиск: по номеру заявки, номеру счёта, поставщику и назначению платежа (п. 19);
# название закупа и инициатор оставлены из первой версии — ими ищут чаще всего.
# Дополнения #179: по примечаниям — «Комментарий», «Описание и обоснование»
# («Пожелания» у Helpdesk), описание счёта — и по номеру карты. Открытого номера
# в базе нет, поэтому карта ищется по последним четырём цифрам (_card_last4_query).
_SEARCH_SQL = """
    (CAST(r.id AS TEXT) = %(q)s
     OR COALESCE(r.invoice_number, '') ILIKE %(like)s
     OR COALESCE(cp.name, '') ILIKE %(like)s
     OR COALESCE(cp.bin, '') ILIKE %(like)s
     OR COALESCE(r.payment_purpose, '') ILIKE %(like)s
     OR r.expense_name ILIKE %(like)s
     OR COALESCE(r.initiator_name, '') ILIKE %(like)s
     OR COALESCE(r.notes, '') ILIKE %(like)s
     OR COALESCE(r.justification, '') ILIKE %(like)s
     OR COALESCE(r.invoice_description, '') ILIKE %(like)s
     OR r.card_last4 = %(card4)s)
"""

# Карту вводят как «1234», «•••• 1234», «*1234» или полным номером с пробелами и
# дефисами: из 13–19 цифр берутся последние четыре.
_CARD_QUERY_NOISE = re.compile(r'[\s*•·.\-]+')
_CARD_QUERY = re.compile(r'[0-9]{4}|[0-9]{13,19}')


def _card_last4_query(query):
    """Последние четыре цифры карты из строки поиска, иначе None."""
    compact = _CARD_QUERY_NOISE.sub('', str(query or ''))
    return compact[-4:] if _CARD_QUERY.fullmatch(compact) else None

# Что видит человек без полного реестра: заявки, где он инициатор, руководитель,
# исполнитель (лично либо ролью) или наблюдатель.
_VISIBLE_SQL = (
    "(r.initiator_id = %(visible_to)s OR r.manager_id = %(visible_to)s OR EXISTS ("
    "SELECT 1 FROM payment_subtasks vs WHERE vs.request_id = r.id AND vs.state <> 'pending' "
    "AND vs.state <> 'skipped' AND (vs.assignee_id = %(visible_to)s OR vs.done_by = %(visible_to)s "
    "OR (vs.assignee_id IS NULL AND vs.role_code = ANY(%(visible_roles)s)))) OR EXISTS ("
    "SELECT 1 FROM payment_request_observers vo WHERE vo.request_id = r.id AND vo.user_id = %(visible_to)s))")

_FILTER_KEYS = ('query', 'state', 'legal_entity_id', 'department_id', 'project_id', 'project_department_id',
                'initiator_id', 'assignee_id',
                'assignee_roles', 'approver_id', 'counterparty_id', 'request_kind', 'payment_method',
                'amount_from', 'amount_to', 'date_from', 'date_to', 'overdue', 'mine',
                'viewer_id', 'viewer_roles', 'viewer_approves_own', 'visible_to', 'visible_roles',
                'deleted_visible')

# Заявка в работе — не в архиве «Удалённые» (п. 18). Отдельной строкой: этим условием
# удалённая заявка уходит отовсюду, где раздел ищет работу, — доски, стол, напоминания,
# справки о прошлых оплатах и дубле счёта.
_LIVE_SQL = "r.deleted_at IS NULL"

# Заявка ждёт смотрящего: она у него лично либо у его роли. Своя заявка на
# согласовании у роли целиком ждёт не его, а остальных утверждающих
# (access.approves_own_request) — если только он не администратор раздела.
_MINE_SQL = (
    "r.status = 'active' AND (r.current_assignee_id = %(viewer_id)s "
    "OR (r.current_assignee_id IS NULL AND r.current_role_code = ANY(%(viewer_roles)s) "
    "AND (%(viewer_approves_own)s OR r.current_role_code <> 'approver' "
    "OR r.initiator_id IS DISTINCT FROM %(viewer_id)s)))")

# Смотрящий — наблюдатель заявки в работе: срез «Наблюдаю» в реестре. Закрытые в нём не
# считаются, как и в «Ждут меня»: снять наблюдателя с закрытой заявки нельзя, и плитка с
# растущим числом стояла бы у человека навсегда (разбор 15.10.2026). Закрытые наблюдаемые
# видны во «Все».
_WATCHING_SQL = ("r.status = 'active' AND EXISTS (SELECT 1 FROM payment_request_observers wo "
                 "WHERE wo.request_id = r.id AND wo.user_id = %(viewer_id)s)")

# Срез «Оплачено» (владелец 16.11.2026, п. 13): деньги ушли, а заявка ещё идёт — ждёт
# получения, учёта имущества или закрывающих документов. Закрытые — в «Закрыты».
_PAID_SQL = "r.status = 'active' AND r.paid_on IS NOT NULL"


def _filter_clause(params, *, query=None, state=None, legal_entity_id=None, department_id=None,
                   project_id=None, project_department_id=None, initiator_id=None, assignee_id=None, assignee_roles=(), approver_id=None,
                   counterparty_id=None, request_kind=None, payment_method=None,
                   amount_from=None, amount_to=None, date_from=None, date_to=None,
                   overdue=False, mine=False, viewer_id=None, viewer_roles=(), viewer_approves_own=False,
                   visible_to=None, visible_roles=(), deleted_visible=False, include_deleted=False):
    """Условия отбора заявок. Набор фильтров — п. 19 ТЗ: компания, отдел,
    инициатор, исполнитель, согласующий, поставщик, тип заявки, способ оплаты,
    статус, сумма, дата, «просрочено», «только мои».

    `visible_to` — ограничение видимости: человек без полного реестра видит
    заявки, где он инициатор, руководитель или исполнитель (лично либо ролью).

    Удалённых заявок (архив, п. 18) в отборе нет. Срез `state='deleted'` — только
    они, и только тому, кому архив открыт (`deleted_visible` — администратор
    раздела); остальным этот срез пуст. `include_deleted` — без условия вовсе:
    счётчики полосы считают архив сами (state_counters).
    """
    clauses = []
    params['today'] = today_almaty()
    params['viewer_id'] = int(viewer_id or 0)
    params['viewer_roles'] = sorted(viewer_roles or [])
    params['viewer_approves_own'] = bool(viewer_approves_own)
    mine_sql = _MINE_SQL
    overdue_sql = ("r.status = 'active' AND r.due_on IS NOT NULL AND r.due_on < %(today)s "
                   "AND r.paid_on IS NULL")
    clarify_sql = "r.status = 'active' AND r.stage = 'initiation' AND r.submitted_at IS NOT NULL"
    if state == 'deleted':
        clauses.append('r.deleted_at IS NOT NULL' if deleted_visible else 'FALSE')
    elif not include_deleted:
        clauses.append(_LIVE_SQL)
    if query:
        params.update({'like': like_pattern(query.strip()), 'q': query.strip().lstrip('№#'),
                       'card4': _card_last4_query(query)})
        clauses.append(_SEARCH_SQL)
    if state == 'mine' or mine:
        clauses.append(mine_sql)
    if state == 'watching':
        clauses.append(_WATCHING_SQL)
    if state == 'open':
        clauses.append("r.status = 'active'")
    elif state == 'clarification':
        clauses.append(clarify_sql)
    elif state == 'overdue':
        clauses.append(overdue_sql + ' AND NOT (%s)' % clarify_sql)
    elif state in ('done', 'rejected', 'cancelled'):
        params['state'] = state
        clauses.append("r.status = %(state)s")
    elif state == 'closed':
        clauses.append("r.status IN ('done', 'rejected', 'cancelled')")
    elif state == 'paid':
        clauses.append(_PAID_SQL)
    if overdue:
        clauses.append(overdue_sql)
    for key, column, value in (
        ('legal_entity_id', 'r.legal_entity_id', legal_entity_id),
        ('department_id', 'r.department_id', department_id),
        # Проект и его отдел (справочник «Проекты и отделы», 16.11.2026).
        ('project_id', 'r.project_id', project_id),
        ('project_department_id', 'r.project_department_id', project_department_id),
        ('initiator_id', 'r.initiator_id', initiator_id),
        ('counterparty_id', 'r.counterparty_id', counterparty_id),
    ):
        if value:
            params[key] = int(value)
            clauses.append('%s = %%(%s)s' % (column, key))
    if assignee_id:
        params['assignee_id'] = int(assignee_id)
        params['assignee_roles'] = sorted(assignee_roles or [])
        clauses.append("(r.current_assignee_id = %(assignee_id)s "
                       "OR (r.current_assignee_id IS NULL AND r.current_role_code = ANY(%(assignee_roles)s)))")
    if approver_id:
        # Согласующий — тот, кому заявка ушла на утверждение или кто её утвердил.
        params['approver_id'] = int(approver_id)
        clauses.append(
            "EXISTS (SELECT 1 FROM payment_subtasks fs WHERE fs.request_id = r.id "
            "AND fs.kind IN ('manager_approval', 'approval') "
            "AND (fs.assignee_id = %(approver_id)s OR fs.done_by = %(approver_id)s))")
    if request_kind:
        params['request_kind'] = request_kind
        clauses.append("r.request_kind = %(request_kind)s")
    if payment_method:
        params['payment_method'] = payment_method
        clauses.append("r.payment_method = %(payment_method)s")
    if amount_from not in (None, ''):
        params['amount_from'] = workflow.to_decimal(amount_from)
        clauses.append("r.amount >= %(amount_from)s")
    if amount_to not in (None, ''):
        params['amount_to'] = workflow.to_decimal(amount_to)
        clauses.append("r.amount <= %(amount_to)s")
    if date_from:
        params['date_from'] = date_from
        clauses.append("r.created_at >= %(date_from)s")
    if date_to:
        params['date_to'] = date_to
        clauses.append("r.created_at < (%(date_to)s::date + INTERVAL '1 day')")
    if visible_to:
        params['visible_to'] = int(visible_to)
        params['visible_roles'] = sorted(visible_roles or [])
        clauses.append(_VISIBLE_SQL)
    return (' WHERE ' + ' AND '.join('(%s)' % c for c in clauses)) if clauses else ''


def filters_only(filters):
    return {key: value for key, value in (filters or {}).items() if key in _FILTER_KEYS}


def list_requests(cursor, *, limit=50, offset=0, **filters):
    params = {}
    where = _filter_clause(params, **filters_only(filters))
    sql = _REQUEST_SQL.replace('SELECT ', 'SELECT COUNT(*) OVER () AS total, ', 1) + where
    sql += " ORDER BY (r.status = 'active') DESC, r.id DESC"
    if limit:
        params['limit'] = int(limit)
        params['offset'] = int(offset or 0)
        sql += " LIMIT %(limit)s OFFSET %(offset)s"
    cursor.execute(sql, params)
    rows = cursor.fetchall()
    total = int(rows[0][0]) if rows else 0
    return total, [_request_row(row[1:]) for row in rows]


def state_counters(cursor, **filters):
    """Счётчики полосы-легенды по ТЕКУЩИМ фильтрам без учёта состояния.

    Удалённые заявки (архив, п. 18) не входят ни в один счётчик, кроме своего —
    `deleted`; его считают только тому, кому архив открыт (`deleted_visible`)."""
    params = {}
    filters = filters_only(filters)
    filters.pop('state', None)
    filters.pop('mine', None)
    deleted_visible = bool(filters.get('deleted_visible'))
    where = _filter_clause(params, include_deleted=deleted_visible, **filters)
    live = _LIVE_SQL + ' AND '
    cursor.execute(
        """
        SELECT COUNT(*) FILTER (WHERE """ + _LIVE_SQL + """) AS all_count,
               COUNT(*) FILTER (WHERE """ + live + """r.status = 'active') AS open_count,
               COUNT(*) FILTER (WHERE """ + live + _MINE_SQL + """) AS mine,
               COUNT(*) FILTER (WHERE """ + live + """r.status = 'active' AND r.stage = 'initiation'
                        AND r.submitted_at IS NOT NULL) AS clarification,
               COUNT(*) FILTER (WHERE """ + live + """r.status = 'active' AND r.due_on IS NOT NULL
                        AND r.due_on < %(today)s AND r.paid_on IS NULL
                        AND NOT (r.stage = 'initiation' AND r.submitted_at IS NOT NULL)) AS overdue,
               COUNT(*) FILTER (WHERE """ + live + """r.status = 'done') AS done,
               COUNT(*) FILTER (WHERE """ + live + """r.status = 'rejected') AS rejected,
               COUNT(*) FILTER (WHERE """ + live + """r.status = 'cancelled') AS cancelled,
               COUNT(*) FILTER (WHERE """ + live + _WATCHING_SQL + """) AS watching,
               COUNT(*) FILTER (WHERE r.deleted_at IS NOT NULL) AS deleted,
               COUNT(*) FILTER (WHERE """ + live + _PAID_SQL + """) AS paid
          FROM payment_requests r
          LEFT JOIN payment_counterparties cp ON cp.id = r.counterparty_id
        """ + where,
        params,
    )
    row = cursor.fetchone() or (0,) * 11
    counters = {'all': int(row[0] or 0), 'open': int(row[1] or 0), 'mine': int(row[2] or 0),
                'clarification': int(row[3] or 0), 'overdue': int(row[4] or 0), 'done': int(row[5] or 0),
                'rejected': int(row[6] or 0), 'cancelled': int(row[7] or 0), 'watching': int(row[8] or 0),
                'paid': int(row[10] or 0)}
    if deleted_visible:
        counters['deleted'] = int(row[9] or 0)
    return counters


def requests_by_ids(cursor, request_ids):
    ids = sorted({int(x) for x in request_ids if x})
    if not ids:
        return []
    cursor.execute(_REQUEST_SQL + ' WHERE r.id = ANY(%s) ORDER BY r.id DESC', (ids,))
    return [_request_row(row) for row in cursor.fetchall()]


# ── Позиции ──────────────────────────────────────────────────────────────────

_ITEM_FIELDS = ('id', 'position', 'name', 'quantity', 'unit', 'unit_price')


def list_items(cursor, request_id):
    cursor.execute(
        "SELECT %s FROM payment_request_items WHERE request_id = %%s ORDER BY position, id"
        % ', '.join(_ITEM_FIELDS), (int(request_id),))
    items = [_map(_ITEM_FIELDS, row) for row in cursor.fetchall()]
    for item in items:
        item['total'] = workflow.item_total(item)
    return items


def items_for_requests(cursor, request_ids):
    """{request_id: [позиции]} одним запросом — для выгрузки."""
    ids = sorted({int(x) for x in request_ids if x})
    if not ids:
        return {}
    cursor.execute(
        "SELECT request_id, %s FROM payment_request_items WHERE request_id = ANY(%%s) "
        "ORDER BY request_id, position, id" % ', '.join(_ITEM_FIELDS), (ids,))
    result = {}
    for row in cursor.fetchall():
        result.setdefault(row[0], []).append(_map(_ITEM_FIELDS, row[1:]))
    return result


def replace_items(cursor, request_id, items):
    cursor.execute("DELETE FROM payment_request_items WHERE request_id = %s", (int(request_id),))
    for position, item in enumerate(items or []):
        cursor.execute(
            "INSERT INTO payment_request_items (request_id, position, name, quantity, unit, unit_price) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (int(request_id), position, item['name'], workflow.item_quantity(item),
             item.get('unit'), workflow.item_price(item)))
    total = workflow.items_total(items)
    cursor.execute("UPDATE payment_requests SET amount = %s WHERE id = %s", (total, int(request_id)))
    return total


# ── Поставщики заявки (п. 4.2) ───────────────────────────────────────────────

_OFFER_FIELDS = ('id', 'request_id', 'position', 'counterparty_id', 'supplier_name', 'amount', 'terms',
                 'link', 'comment', 'is_recommended')


def list_offers(cursor, request_id):
    cursor.execute(
        "SELECT %s FROM payment_request_offers WHERE request_id = %%s ORDER BY position, id"
        % ', '.join(_OFFER_FIELDS), (int(request_id),))
    return [_map(_OFFER_FIELDS, row) for row in cursor.fetchall()]


def offers_for_requests(cursor, request_ids):
    ids = sorted({int(x) for x in request_ids if x})
    if not ids:
        return {}
    cursor.execute(
        "SELECT %s FROM payment_request_offers WHERE request_id = ANY(%%s) ORDER BY request_id, position, id"
        % ', '.join(_OFFER_FIELDS), (ids,))
    result = {}
    for row in cursor.fetchall():
        item = _map(_OFFER_FIELDS, row)
        result.setdefault(item['request_id'], []).append(item)
    return result


def save_offers(cursor, request_id, offers):
    """Сохраняет варианты поставщиков заявки и возвращает их id по порядку.

    Вариант с `id` правится на месте, без `id` — заводится, исчезнувший из
    списка — удаляется. На месте, а не «стереть и записать»: к варианту
    привязаны вложения (КП), и пересоздание оторвало бы их от поставщика.
    """
    existing = {item['id'] for item in list_offers(cursor, request_id)}
    kept, ids = set(), []
    for position, offer in enumerate(offers or []):
        values = (position, offer.get('counterparty_id'), offer['supplier_name'], offer.get('amount'),
                  offer.get('terms'), offer.get('link'), offer.get('comment'), bool(offer.get('is_recommended')))
        offer_id = offer.get('id')
        if offer_id and int(offer_id) in existing:
            cursor.execute(
                "UPDATE payment_request_offers SET position = %s, counterparty_id = %s, supplier_name = %s, "
                "amount = %s, terms = %s, link = %s, comment = %s, is_recommended = %s "
                "WHERE id = %s AND request_id = %s",
                values + (int(offer_id), int(request_id)))
            offer_id = int(offer_id)
        else:
            cursor.execute(
                "INSERT INTO payment_request_offers (request_id, position, counterparty_id, supplier_name, "
                "amount, terms, link, comment, is_recommended) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "RETURNING id",
                (int(request_id),) + values)
            offer_id = cursor.fetchone()[0]
        kept.add(offer_id)
        ids.append(offer_id)
    gone = sorted(existing - kept)
    if gone:
        cursor.execute("DELETE FROM payment_request_offers WHERE id = ANY(%s)", (gone,))
    return ids


# ── Подзадачи ────────────────────────────────────────────────────────────────

_SUBTASK_FIELDS = ('id', 'request_id', 'kind', 'position', 'stage', 'role_code', 'assignee_id',
                   'assignee_name', 'state', 'status', 'status_before', 'clarify_reason',
                   'clarify_comment', 'clarify_by', 'clarify_by_name', 'clarify_at', 'opened_at',
                   'done_at', 'done_by', 'done_by_name', 'outcome', 'comment')


def _subtask_row(row):
    item = _map(_SUBTASK_FIELDS, row)
    definition = workflow.subtask(item['kind']) or {}
    item['title'] = definition.get('title') or item['kind']
    item['brief'] = definition.get('brief')
    item['board'] = definition.get('board')
    item['stage_label'] = workflow.STAGE_LABELS.get(item['stage'])
    item['role_label'] = workflow.ROLE_LABELS.get(item['role_code'], item['role_code'])
    item['clarify_label'] = workflow.clarify_label(item['clarify_reason']) if item.get('clarify_reason') else None
    return item


def list_subtasks(cursor, request_id):
    cursor.execute(
        "SELECT %s FROM payment_subtasks WHERE request_id = %%s ORDER BY position, id"
        % ', '.join(_SUBTASK_FIELDS), (int(request_id),))
    return [_subtask_row(row) for row in cursor.fetchall()]


def read_subtask(cursor, request_id, kind):
    cursor.execute(
        "SELECT %s FROM payment_subtasks WHERE request_id = %%s AND kind = %%s" % ', '.join(_SUBTASK_FIELDS),
        (int(request_id), kind))
    row = cursor.fetchone()
    return _subtask_row(row) if row else None


def subtasks_for_requests(cursor, request_ids):
    ids = sorted({int(x) for x in request_ids if x})
    if not ids:
        return {}
    cursor.execute(
        "SELECT %s FROM payment_subtasks WHERE request_id = ANY(%%s) ORDER BY request_id, position, id"
        % ', '.join(_SUBTASK_FIELDS), (ids,))
    result = {}
    for row in cursor.fetchall():
        item = _subtask_row(row)
        result.setdefault(item['request_id'], []).append(item)
    return result


def ensure_initiation(cursor, request_id, initiator, *, status='draft'):
    """Заводит (или открывает заново) подзадачу инициатора и делает её текущей."""
    definition = workflow.SUBTASK_BY_KIND[workflow.KIND_INITIATION]
    cursor.execute(
        """
        INSERT INTO payment_subtasks (request_id, kind, position, stage, role_code, assignee_id, assignee_name,
                                      state, status, opened_at)
        VALUES (%%s, %%s, %%s, %%s, %%s, %%s, %%s, 'open', %%s, %s)
        ON CONFLICT (request_id, kind) DO UPDATE
           SET state = 'open', status = EXCLUDED.status, assignee_id = EXCLUDED.assignee_id,
               assignee_name = EXCLUDED.assignee_name, opened_at = EXCLUDED.opened_at,
               done_at = NULL, done_by = NULL, done_by_name = NULL
        RETURNING id
        """ % _NOW,
        (int(request_id), workflow.KIND_INITIATION, definition['position'], definition['stage'],
         definition['role'], (initiator or {}).get('id'), (initiator or {}).get('name'), status))
    subtask_id = cursor.fetchone()[0]
    set_current(cursor, request_id, read_subtask(cursor, request_id, workflow.KIND_INITIATION))
    return subtask_id


def write_route(cursor, request_id, route, *, keep=()):
    """Записывает маршрут заявки: подзадачи кроме инициации сбрасываются в
    начало («не начата» либо «пропущена»). Вид, которого в маршруте нет, а в
    заявке он остался от прежнего маршрута, помечается пропущенным.

    `keep` — виды, уже пройденные в этом же маршруте: их не трогают вовсе
    (маршрут после уточнения компании строится заново, а этап уточнения остаётся
    выполненным — с тем, кто и когда указал компанию)."""
    keep = tuple(keep or ())
    kinds = list(keep)
    for entry in route:
        if entry['kind'] == workflow.KIND_INITIATION or entry['kind'] in keep:
            continue
        kinds.append(entry['kind'])
        cursor.execute(
            """
            INSERT INTO payment_subtasks (request_id, kind, position, stage, role_code, assignee_id,
                                          assignee_name, state, comment)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (request_id, kind) DO UPDATE
               SET position = EXCLUDED.position, stage = EXCLUDED.stage, role_code = EXCLUDED.role_code,
                   assignee_id = EXCLUDED.assignee_id, assignee_name = EXCLUDED.assignee_name,
                   state = EXCLUDED.state, comment = EXCLUDED.comment, status = NULL, status_before = NULL,
                   clarify_reason = NULL, clarify_comment = NULL, clarify_by = NULL, clarify_by_name = NULL,
                   clarify_at = NULL, opened_at = NULL, done_at = NULL, done_by = NULL, done_by_name = NULL,
                   outcome = NULL
            """,
            (int(request_id), entry['kind'], entry['position'], entry['stage'], entry['role_code'],
             entry.get('assignee_id'), entry.get('assignee_name'), entry.get('state', 'pending'),
             entry.get('comment')))
    cursor.execute(
        "UPDATE payment_subtasks SET state = 'skipped', status = NULL, comment = %s "
        "WHERE request_id = %s AND kind <> %s AND NOT (kind = ANY(%s))",
        ('Этап не требуется по условиям заявки', int(request_id), workflow.KIND_INITIATION, kinds))


def set_current(cursor, request_id, subtask):
    """Переписывает денормализованное «где заявка сейчас»: подзадача, этап, исполнитель."""
    subtask = subtask or {}
    cursor.execute(
        "UPDATE payment_requests SET current_subtask_id = %%s, current_role_code = %%s, "
        "current_assignee_id = %%s, current_assignee_name = %%s, stage = %%s, "
        "step_changed_at = %s, updated_at = %s WHERE id = %%s" % (_NOW, _NOW),
        (subtask.get('id'), subtask.get('role_code'), subtask.get('assignee_id'),
         subtask.get('assignee_name') or workflow.ROLE_LABELS.get(subtask.get('role_code')),
         subtask.get('stage'), int(request_id)))


def open_subtask(cursor, request_id, kind, *, status=None):
    cursor.execute(
        "UPDATE payment_subtasks SET state = 'open', status = %%s, status_before = NULL, opened_at = %s "
        "WHERE request_id = %%s AND kind = %%s RETURNING id" % _NOW,
        (status or workflow.initial_status(kind), int(request_id), kind))
    item = read_subtask(cursor, request_id, kind)
    set_current(cursor, request_id, item)
    return item


def set_subtask_status(cursor, subtask_id, status):
    cursor.execute("UPDATE payment_subtasks SET status = %s WHERE id = %s", (status, int(subtask_id)))


def wait_subtask(cursor, subtask_id, *, reason, comment=None, actor=None, status_before=None):
    """Подзадача ждёт инициатора: исполнитель запросил уточнение или вернул на доработку."""
    cursor.execute(
        "UPDATE payment_subtasks SET state = 'waiting', status_before = COALESCE(%%s, status), "
        "status = 'clarification', clarify_reason = %%s, clarify_comment = %%s, clarify_by = %%s, "
        "clarify_by_name = %%s, clarify_at = %s, opened_at = COALESCE(opened_at, %s) WHERE id = %%s"
        % (_NOW, _NOW),
        (status_before, reason, comment, (actor or {}).get('id'), (actor or {}).get('name'), int(subtask_id)))


def resume_subtask(cursor, request_id, kind):
    """Ответ инициатора получен: подзадача снова у исполнителя, в прежнем статусе."""
    cursor.execute(
        "UPDATE payment_subtasks SET state = 'open', status = COALESCE(status_before, %s), "
        "status_before = NULL, clarify_reason = NULL, clarify_comment = NULL, clarify_by = NULL, "
        "clarify_by_name = NULL, clarify_at = NULL WHERE request_id = %s AND kind = %s",
        (workflow.initial_status(kind), int(request_id), kind))
    item = read_subtask(cursor, request_id, kind)
    set_current(cursor, request_id, item)
    return item


def reopen_initiation(cursor, request_id, *, status, reason, comment, actor, asked_by):
    """Заявка возвращается инициатору. `asked_by` — вид подзадачи, которая спросила:
    к ней заявка вернётся после ответа (хранится в `outcome` подзадачи инициатора)."""
    cursor.execute(
        "UPDATE payment_subtasks SET state = 'open', status = %%s, clarify_reason = %%s, clarify_comment = %%s, "
        "clarify_by = %%s, clarify_by_name = %%s, clarify_at = %s, outcome = %%s, opened_at = %s, "
        "done_at = NULL, done_by = NULL, done_by_name = NULL WHERE request_id = %%s AND kind = %%s"
        % (_NOW, _NOW),
        (status, reason, comment, (actor or {}).get('id'), (actor or {}).get('name'), asked_by,
         int(request_id), workflow.KIND_INITIATION))
    item = read_subtask(cursor, request_id, workflow.KIND_INITIATION)
    set_current(cursor, request_id, item)
    return item


def drop_unstarted(cursor, request_id, kinds):
    """Этапы этих видов, которые так и не начинались и пересборкой маршрута стали не нужны, —
    убрать совсем, а не держать в «Ходе заявки» пропущенными. У IT-закупа способ оплаты выбирает
    Helpdesk IT (владелец 06.11.2026): оплата, поставленная при отправке, была лишь местом под неё."""
    cursor.execute(
        "DELETE FROM payment_subtasks WHERE request_id = %s AND kind = ANY(%s) AND state = 'skipped' "
        "AND opened_at IS NULL AND done_at IS NULL",
        (int(request_id), list(kinds)))


def skip_pending(cursor, request_id, comment):
    """Этапы, до которых заявка не дошла, больше не нужны (Helpdesk IT выдал из наличия):
    в «Ходе заявки» они стоят пропущенными с причиной, а не «ещё впереди»."""
    cursor.execute(
        "UPDATE payment_subtasks SET state = 'skipped', status = NULL, comment = %s "
        "WHERE request_id = %s AND state = 'pending'",
        (comment, int(request_id)))


def complete_subtask(cursor, subtask_id, actor, *, outcome=None, comment=None):
    cursor.execute(
        "UPDATE payment_subtasks SET state = 'done', done_at = %s, done_by = %%s, done_by_name = %%s, "
        "outcome = %%s, comment = %%s WHERE id = %%s" % _NOW,
        ((actor or {}).get('id'), (actor or {}).get('name'), outcome, comment, int(subtask_id)))


def set_subtask_assignee(cursor, request_id, kind, user, actor, *, reason=None):
    """Переназначить исполнителя подзадачи (None — вернуть её роли)."""
    cursor.execute(
        "UPDATE payment_subtasks SET assignee_id = %s, assignee_name = %s WHERE request_id = %s AND kind = %s "
        "RETURNING id, state, role_code",
        ((user or {}).get('id'), (user or {}).get('name'), int(request_id), kind))
    row = cursor.fetchone()
    if row and row[1] == 'open':
        cursor.execute(
            "UPDATE payment_requests SET current_assignee_id = %s, current_assignee_name = %s "
            "WHERE id = %s AND current_subtask_id = %s",
            ((user or {}).get('id'), (user or {}).get('name') or workflow.ROLE_LABELS.get(row[2]),
             int(request_id), row[0]))
    log_event(cursor, request_id, 'reassigned', actor, comment=reason,
              payload={'kind': kind, 'assignee_id': (user or {}).get('id'),
                       'assignee_name': (user or {}).get('name')})
    return row[0] if row else None


# ── История (п. 18) ──────────────────────────────────────────────────────────

def log_event(cursor, request_id, kind, actor, *, step_no=None, comment=None, payload=None):
    cursor.execute(
        "INSERT INTO payment_events (request_id, kind, step_no, actor_id, actor_name, comment, payload) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (int(request_id), kind, step_no, (actor or {}).get('id'), (actor or {}).get('name'),
         comment, Json(plain(payload)) if payload is not None else None))


_EVENT_FIELDS = ('id', 'kind', 'step_no', 'actor_id', 'actor_name', 'created_at', 'comment', 'payload')
# В общей ленте карточки этих событий нет: это журнал доступа к номеру карты, а не
# действие над заявкой. Показывается он администратору раздела.
HIDDEN_EVENT_KINDS = ('card_revealed',)


def list_events(cursor, request_id, *, with_hidden=False):
    """Лента заявки. `with_hidden` — вместе с обращениями к номеру карты: их
    видит администратор раздела (кто и когда смотрел номер)."""
    cursor.execute(
        "SELECT %s FROM payment_events WHERE request_id = %%s AND NOT (kind = ANY(%%s)) ORDER BY id"
        % ', '.join(_EVENT_FIELDS),
        (int(request_id), [] if with_hidden else list(HIDDEN_EVENT_KINDS)))
    return [_map(_EVENT_FIELDS, row) for row in cursor.fetchall()]


# ── Создание и правка ────────────────────────────────────────────────────────

def create_request(cursor, *, fields, items, actor, initiator, system_comment=None):
    """Заводит заявку с позициями и подзадачей инициатора. Возвращает id.

    Заявка рождается у инициатора (этап «Инициация»); на согласование её
    отправляет flow.submit — он же строит маршрут.
    """
    cols = ['initiator_id', 'initiator_name'] + list(EDITABLE_FIELDS)
    values = {'initiator_id': initiator.get('id'), 'initiator_name': initiator.get('name')}
    for col in EDITABLE_FIELDS:
        values[col] = fields.get(col)
    values['no_alternatives'] = bool(values.get('no_alternatives'))
    values['no_contract'] = bool(values.get('no_contract')) and not values.get('contract_id')
    for flag in workflow.PROOF_FLAGS:
        values[flag] = bool(values.get(flag))
    for extra in ('department_name', 'supplier_kind', 'supplier_vat', 'invoice_required'):
        if fields.get(extra) is not None:
            cols.append(extra)
            values[extra] = fields[extra]
    cols.append('stage')
    values['stage'] = workflow.STAGE_INITIATION
    cursor.execute(
        "INSERT INTO payment_requests (%s) VALUES (%s) RETURNING id"
        % (', '.join(cols), ', '.join(['%%(%s)s' % col for col in cols])),
        values)
    request_id = cursor.fetchone()[0]
    replace_items(cursor, request_id, items)
    ensure_initiation(cursor, request_id, initiator)
    log_event(cursor, request_id, 'created', actor, comment=system_comment)
    return request_id


def update_request_fields(cursor, request_id, fields):
    """Правит перечисленные поля заявки. Возвращает {поле: (было, стало)}."""
    if not fields:
        return {}
    cols = [col for col in fields if col in EDITABLE_FIELDS + PROCESS_FIELDS]
    if not cols:
        return {}
    cursor.execute("SELECT %s FROM payment_requests WHERE id = %%s" % ', '.join(cols), (int(request_id),))
    before = dict(zip(cols, cursor.fetchone() or ()))
    cursor.execute(
        "UPDATE payment_requests SET %s, updated_at = %s WHERE id = %%s"
        % (', '.join('%s = %%s' % col for col in cols), _NOW),
        [fields[col] for col in cols] + [int(request_id)])
    changes = {}
    for col in cols:
        old, new = before.get(col), fields[col]
        if plain(old) != plain(new) and not (old in (None, '') and new in (None, '')):
            changes[col] = (plain(old), plain(new))
    return changes


def mark_submitted(cursor, request_id, *, snapshot, basis=None, manager=None, set_manager=False,
                   reset_approval=False):
    """Заявка ушла от инициатора: снимок условий; при новом маршруте — ещё и
    руководитель с основанием согласования."""
    sets = ["submitted_at = %s" % _NOW, "submitted_snapshot = %s", "updated_at = %s" % _NOW]
    params = [Json(plain(snapshot))]
    if set_manager:
        sets += ["manager_id = %s", "manager_name = %s"]
        params += [(manager or {}).get('id'), (manager or {}).get('name')]
    if basis is not None:
        sets += ["route_basis = %s", "approver_user_id = %s", "approval_order_id = %s"]
        params += [Json(plain(basis)), basis.get('approver_user_id'), basis.get('limit_id')]
    if reset_approval:
        sets += ["approved_at = NULL", "approved_by = NULL", "approved_by_name = NULL", "amount_approved = NULL"]
    cursor.execute("UPDATE payment_requests SET %s WHERE id = %%s" % ', '.join(sets), params + [int(request_id)])


def set_route_basis(cursor, request_id, basis):
    """Основание согласования, выбранное заново (после уточнения компании): кто
    утверждает и по какому лимиту. Время отправки не меняется."""
    cursor.execute(
        "UPDATE payment_requests SET route_basis = %%s, approver_user_id = %%s, approval_order_id = %%s, "
        "updated_at = %s WHERE id = %%s" % _NOW,
        (Json(plain(basis)), basis.get('approver_user_id'), basis.get('limit_id'), int(request_id)))


def touch_snapshot(cursor, request_id, snapshot):
    cursor.execute("UPDATE payment_requests SET submitted_snapshot = %s WHERE id = %s",
                   (Json(plain(snapshot)), int(request_id)))


def mark_snapshot_stale(cursor, request_id):
    """Номер карты сменили — снимок условий устарел: заявка согласуется заново."""
    cursor.execute(
        "UPDATE payment_requests SET submitted_snapshot = submitted_snapshot || '{\"stale\": true}'::jsonb "
        "WHERE id = %s AND submitted_snapshot IS NOT NULL", (int(request_id),))


def mark_approved(cursor, request_id, actor, amount):
    cursor.execute(
        "UPDATE payment_requests SET approved_at = %s, approved_by = %%s, approved_by_name = %%s, "
        "amount_approved = %%s, updated_at = %s WHERE id = %%s" % (_NOW, _NOW),
        ((actor or {}).get('id'), (actor or {}).get('name'), amount, int(request_id)))


def set_closing_docs(cursor, request_id, status):
    cursor.execute(
        "UPDATE payment_requests SET closing_docs_status = %%s, closing_docs_at = %s, updated_at = %s "
        "WHERE id = %%s" % (_NOW, _NOW),
        (status, int(request_id)))


def close_request(cursor, request_id, status, actor, comment=None):
    """Закрывает заявку: done — пройдена, rejected — отклонена, cancelled — отменена."""
    cursor.execute(
        "UPDATE payment_requests SET status = %%s, rejected_reason = %%s, closed_at = %s, updated_at = %s, "
        "stage = CASE WHEN %%s = 'done' THEN 'closed' ELSE stage END, "
        "current_subtask_id = CASE WHEN %%s = 'done' THEN NULL ELSE current_subtask_id END, "
        "current_role_code = NULL, current_assignee_id = NULL, current_assignee_name = NULL "
        "WHERE id = %%s" % (_NOW, _NOW),
        (status, comment if status != 'done' else None, status, status, int(request_id)))
    log_event(cursor, request_id, 'closed' if status == 'done' else status, actor, comment=comment)


def defer_docs(cursor, request_id, due_on, actor):
    """Бухгалтер закрывает заявку раньше закрывающих документов (16.11.2026, п. 6): срок, к
    которому их ждут, и кто так решил. Саму заявку закрывает маршрут (flow._finish)."""
    cursor.execute(
        "UPDATE payment_requests SET docs_due_on = %%s, docs_deferred_at = %s, docs_deferred_by = %%s, "
        "docs_deferred_by_name = %%s, updated_at = %s WHERE id = %%s" % (_NOW, _NOW),
        (due_on, (actor or {}).get('id'), (actor or {}).get('name'), int(request_id)))


def mark_deleted(cursor, request_id, actor, comment=None):
    """Заявка уходит в архив «Удалённые» (п. 18): строка, история и файлы остаются.
    Возвращает, удалена ли она этим вызовом (повторное удаление ничего не меняет)."""
    cursor.execute(
        "UPDATE payment_requests SET deleted_at = %s, deleted_by = %%s, deleted_by_name = %%s, "
        "deleted_comment = %%s, updated_at = %s WHERE id = %%s AND deleted_at IS NULL" % (_NOW, _NOW),
        ((actor or {}).get('id'), (actor or {}).get('name'), comment, int(request_id)))
    return cursor.rowcount == 1


# ── Вложения ─────────────────────────────────────────────────────────────────

_ATTACHMENT_FIELDS = ('id', 'request_id', 'step_no', 'subtask_kind', 'offer_id', 'kind', 'file_name',
                      'content_type', 'file_size', 'bucket', 'blob_path', 'uploaded_by',
                      'uploaded_by_name', 'uploaded_at')


def _attachment_row(row):
    item = _map(_ATTACHMENT_FIELDS, row)
    item['kind_label'] = workflow.ATTACHMENT_LABELS.get(item['kind'], item['kind'])
    item['stage_label'] = workflow.subtask_title(item['subtask_kind']) if item.get('subtask_kind') else None
    return item


def list_attachments(cursor, request_id):
    cursor.execute(
        "SELECT %s FROM payment_attachments WHERE request_id = %%s ORDER BY id"
        % ', '.join(_ATTACHMENT_FIELDS), (int(request_id),))
    return [_attachment_row(row) for row in cursor.fetchall()]


def public_attachment(item):
    """Без bucket/blob_path: фронту они не нужны, а в ответе служили бы подсказкой."""
    return {key: value for key, value in item.items() if key not in ('bucket', 'blob_path')}


def add_attachment(cursor, request_id, *, kind, file_name, content_type, file_size, bucket, blob_path,
                   actor, subtask_kind=None, offer_id=None):
    cursor.execute(
        """
        INSERT INTO payment_attachments (request_id, subtask_kind, offer_id, kind, file_name, content_type,
                                         file_size, bucket, blob_path, uploaded_by, uploaded_by_name)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id
        """,
        (int(request_id), subtask_kind, offer_id, kind, file_name, content_type, int(file_size or 0),
         bucket, blob_path, (actor or {}).get('id'), (actor or {}).get('name')))
    attachment_id = cursor.fetchone()[0]
    log_event(cursor, request_id, 'attachment_added', actor,
              payload={'file_name': file_name, 'kind': kind, 'attachment_id': attachment_id,
                       'subtask_kind': subtask_kind})
    return attachment_id


def read_attachment(cursor, attachment_id):
    cursor.execute(
        "SELECT %s FROM payment_attachments WHERE id = %%s" % ', '.join(_ATTACHMENT_FIELDS),
        (int(attachment_id),))
    row = cursor.fetchone()
    return _attachment_row(row) if row else None


def remove_attachment(cursor, attachment_id, actor):
    item = read_attachment(cursor, attachment_id)
    if not item:
        return None
    cursor.execute("DELETE FROM payment_attachments WHERE id = %s", (int(attachment_id),))
    log_event(cursor, item['request_id'], 'attachment_removed', actor,
              payload={'file_name': item['file_name'], 'kind': item['kind']})
    return item


# ─────────────────────────────────────────────────────────────────────────────
# Дубль счёта (п. 8)
# ─────────────────────────────────────────────────────────────────────────────

def contract_usage(cursor, contract_ids, *, exclude_request_id=None):
    """Сколько выбрано по договорам (владелец 17.11.2026, пп. 2–4): {id договора: {'paid', 'paid_count',
    'in_work', 'in_work_count'}}.

    Оплачено — заявки с датой оплаты (фактическая сумма, нет её — сумма заявки); в работе — живые
    заявки, ушедшие от инициатора и ещё не оплаченные. Отменённые, отклонённые и удалённые лимит не
    выбирают. `exclude_request_id` — заявка, глазами которой смотрим: её сумма считается отдельно
    (workflow.contract_limit), иначе она вошла бы в «в работе» дважды. Считается по ВСЕМ заявкам
    договора, а не по видимым человеку: остаток лимита — свойство договора, а не реестра."""
    ids = sorted({int(x) for x in contract_ids or () if x})
    if not ids:
        return {}
    cursor.execute(
        """
        SELECT contract_id,
               COALESCE(SUM(COALESCE(paid_amount, amount)) FILTER (WHERE paid_on IS NOT NULL), 0),
               COUNT(*) FILTER (WHERE paid_on IS NOT NULL),
               COALESCE(SUM(amount) FILTER (WHERE paid_on IS NULL AND status = 'active'
                                              AND submitted_at IS NOT NULL), 0),
               COUNT(*) FILTER (WHERE paid_on IS NULL AND status = 'active' AND submitted_at IS NOT NULL)
          FROM payment_requests
         WHERE contract_id = ANY(%s) AND id <> %s AND deleted_at IS NULL
           AND status IN ('active', 'done')
         GROUP BY contract_id
        """,
        (ids, int(exclude_request_id or 0)))
    return {row[0]: {'paid': row[1], 'paid_count': int(row[2] or 0), 'in_work': row[3],
                     'in_work_count': int(row[4] or 0)} for row in cursor.fetchall()}


def find_duplicates(cursor, request, *, visible_to=None, visible_roles=()):
    """Другие заявки с тем же поставщиком, номером счёта, суммой и датой счёта.

    ТЗ, п. 8: «система должна предупреждать о возможном дубле при совпадении
    поставщика, номера счёта, суммы и даты счёта» — совпасть должны все четыре.
    Отменённые и отклонённые заявки не считаются: по ним не платили.

    `visible_to` — граница видимости того, кому реестр целиком не положен: ему
    предупреждение называет только его же заявки, чужие он не видит и здесь.
    """
    number = str((request or {}).get('invoice_number') or '').strip()
    if not (request and request.get('counterparty_id') and number and request.get('invoice_date')):
        return []
    params = {'id': int(request['id']), 'cp': int(request['counterparty_id']), 'number': number,
              'date': request['invoice_date'], 'amount': workflow.to_decimal(request.get('amount'))}
    scope = ''
    if visible_to:
        params.update({'visible_to': int(visible_to), 'visible_roles': sorted(visible_roles or [])})
        scope = ' AND ' + _VISIBLE_SQL
    cursor.execute(
        """
        SELECT r.id, r.expense_name, r.status, r.stage, r.paid_on, r.paid_amount, r.amount, r.initiator_name,
               r.created_at
          FROM payment_requests r
         WHERE r.id <> %(id)s AND r.counterparty_id = %(cp)s AND lower(btrim(r.invoice_number)) = lower(%(number)s)
           AND r.invoice_date = %(date)s AND r.amount = %(amount)s AND r.status IN ('active', 'done')
           AND r.deleted_at IS NULL
        """ + scope + " ORDER BY r.id DESC LIMIT 10",
        params)
    return [{'id': row[0], 'expense_name': row[1], 'status': row[2], 'stage': row[3],
             'stage_label': workflow.STAGE_LABELS.get(row[3]), 'paid_on': row[4], 'paid_amount': row[5],
             'amount': row[6], 'initiator_name': row[7], 'created_at': row[8]} for row in cursor.fetchall()]


def duplicate_request_ids(cursor, request_ids):
    """Какие из заявок имеют возможный дубль — для отметки на доске бухгалтерии."""
    ids = sorted({int(x) for x in request_ids if x})
    if not ids:
        return set()
    cursor.execute(
        """
        SELECT DISTINCT a.id
          FROM payment_requests a
          JOIN payment_requests b
            ON b.id <> a.id AND b.counterparty_id = a.counterparty_id
           AND lower(btrim(b.invoice_number)) = lower(btrim(a.invoice_number))
           AND b.invoice_date = a.invoice_date AND b.amount = a.amount
           AND b.status IN ('active', 'done') AND b.deleted_at IS NULL
         WHERE a.id = ANY(%s) AND a.invoice_number IS NOT NULL AND btrim(a.invoice_number) <> ''
           AND a.invoice_date IS NOT NULL AND a.counterparty_id IS NOT NULL
        """,
        (ids,))
    return {row[0] for row in cursor.fetchall()}


# ─────────────────────────────────────────────────────────────────────────────
# Доски и рабочий стол (пп. 7–9, п. 16)
# ─────────────────────────────────────────────────────────────────────────────

# Сколько дней закрытая заявка остаётся в итоговых колонках доски. Доска — про
# текущую работу; историю смотрят в реестре.
BOARD_CLOSED_DAYS = 30
BOARD_MAX_REQUESTS = 600


def board_requests(cursor, board_code, *, own_user_id=None, own_roles=(), **filters):
    """Заявки доски вместе с их подзадачами: [(заявка, [подзадачи])].

    `own_user_id` — показывать только заявки, где у человека своя подзадача этой
    доски (доска согласования, п. 16). Без него — все заявки доски: задача
    подразделения видна каждому его участнику (п. 9).
    """
    board = workflow.board(board_code)
    params = {'kinds': list(board['kinds']), 'closed_days': BOARD_CLOSED_DAYS}
    where = _filter_clause(params, **filters_only(filters))
    scope = ''
    if own_user_id:
        params['own_user_id'] = int(own_user_id)
        params['own_roles'] = sorted(own_roles or [])
        # Своя заявка у роли целиком — не «моё согласование»: её утверждают другие.
        scope = (" AND (bs.assignee_id = %(own_user_id)s OR bs.done_by = %(own_user_id)s "
                 "OR (bs.assignee_id IS NULL AND bs.role_code = ANY(%(own_roles)s) "
                 "AND r.initiator_id IS DISTINCT FROM %(own_user_id)s))")
    exists = ("EXISTS (SELECT 1 FROM payment_subtasks bs WHERE bs.request_id = r.id "
              "AND bs.kind = ANY(%(kinds)s) AND bs.state IN ('open', 'waiting', 'done')" + scope + ")")
    # Заявка, закрытая раньше закрывающих документов (16.11.2026), стоит на доске бухгалтерии в
    # «Ожидаются закрывающие документы», пока их не закроют, — сколько бы дней ни прошло. На чужих
    # досках (согласование, финотдел, Helpdesk) она уходит, как любая закрытая, — там ждать нечего.
    tail = (" OR (r.docs_deferred_at IS NOT NULL AND r.closing_docs_status <> 'closed')"
            if board_code == workflow.BOARD_ACCOUNTING else "")
    recent = ("(r.status = 'active' OR r.closed_at IS NULL "
              "OR r.closed_at >= %s - make_interval(days => %%(closed_days)s)" % _NOW) + tail + ")"
    where = (where + ' AND ' if where else ' WHERE ') + exists + ' AND ' + recent
    params['board_limit'] = BOARD_MAX_REQUESTS
    # Живые заявки — первыми: предел выборки не должен вытеснить с доски старую незакрытую.
    cursor.execute(_REQUEST_SQL + where + " ORDER BY (r.status = 'active') DESC, r.id DESC "
                   'LIMIT %(board_limit)s', params)
    requests = [_request_row(row) for row in cursor.fetchall()]
    by_request = subtasks_for_requests(cursor, [item['id'] for item in requests])
    return [(item, by_request.get(item['id'], [])) for item in requests]


# Открытая подзадача ждёт человека: назначена ему либо его роли. Согласование
# СВОЕЙ заявки у роли целиком его не ждёт — её утверждают другие (п. 16: «только
# те задачи, по которым от него требуется действие»); `approves_own` — исключение
# для администратора раздела, который на пилоте проходит маршрут за все роли.
# Заявку, закрытую раньше закрывающих документов (16.11.2026, п. 6), этап документов снова ставит
# в задачи бухгалтерии, когда документы пришли (скан или оригинал): их осталось проверить и закрыть.
# Пока документов нет, ждут инициатора — у бухгалтерии она только на доске, в «Ожидаются …».
_WAITS_FOR_ME_SQL = (
    "(r.status = 'active' OR (r.status = 'done' AND r.docs_deferred_at IS NOT NULL AND s.kind = %(closing)s "
    "AND r.closing_docs_status <> 'none')) "
    "AND r.deleted_at IS NULL AND s.state = 'open' AND (s.assignee_id = %(user_id)s "
    "OR (s.assignee_id IS NULL AND s.role_code = ANY(%(roles)s) "
    "AND (%(approves_own)s OR s.kind <> ALL(%(approval_kinds)s) "
    "OR r.initiator_id IS DISTINCT FROM %(user_id)s)))")


# Закрывающие документы ждут от инициатора: этап документов открыт, скана ещё нет. Заявка идёт —
# либо закрыта раньше документов (16.11.2026, п. 6): тогда документы ждут и у закрытой.
_DOCS_WANTED_SQL = (
    "(r.status = 'active' OR (r.status = 'done' AND r.docs_deferred_at IS NOT NULL)) "
    "AND r.deleted_at IS NULL AND r.initiator_id = %(user_id)s AND r.closing_docs_status = 'none'")


def _desk_params(user_id, roles, approves_own):
    return {'user_id': int(user_id), 'roles': sorted(roles or []), 'approves_own': bool(approves_own),
            'approval_kinds': list(workflow.APPROVAL_KINDS), 'closing': workflow.KIND_CLOSING}


def desk_pairs(cursor, user_id, roles, approves_own=False):
    """Открытые подзадачи, которые ждут ЭТОГО человека, в порядке рабочего стола:
    [(id заявки, вид подзадачи)]. Сами заявки читает `desk_page` — только для
    страницы, которую показывают.

    П. 16: «каждый пользователь должен видеть только те задачи, по которым от
    него требуется действие» — лично назначенные и задачи его подразделения.
    Последние ключи сортировки — ради постраничного показа: при равных сроке и
    времени строки не должны меняться местами между запросами страниц.
    """
    cursor.execute(
        """
        SELECT s.request_id, s.kind
          FROM payment_subtasks s
          JOIN payment_requests r ON r.id = s.request_id
         WHERE """ + _WAITS_FOR_ME_SQL + """
         ORDER BY r.due_on NULLS LAST, s.opened_at, s.request_id, s.kind
        """,
        _desk_params(user_id, roles, approves_own))
    return [(row[0], row[1]) for row in cursor.fetchall()]


def desk_page(cursor, pairs):
    """(заявка, подзадача) для пар страницы — в том же порядке."""
    requests = {item['id']: item for item in requests_by_ids(cursor, sorted({pair[0] for pair in pairs}))}
    by_request = subtasks_for_requests(cursor, list(requests))
    rows = []
    for request_id, kind in pairs:
        subtask = next((s for s in by_request.get(request_id, []) if s['kind'] == kind), None)
        if request_id in requests and subtask:
            rows.append((requests[request_id], subtask))
    return rows


def desk_rows(cursor, user_id, roles, approves_own=False):
    """Все задачи стола разом: (заявка, подзадача)."""
    return desk_page(cursor, desk_pairs(cursor, user_id, roles, approves_own))


def desk_count(cursor, user_id, roles, approves_own=False):
    """Сколько задач ждут человека — число для вкладки «Мои задачи»."""
    cursor.execute(
        """
        SELECT (SELECT COUNT(*) FROM payment_subtasks s JOIN payment_requests r ON r.id = s.request_id
                 WHERE """ + _WAITS_FOR_ME_SQL + """)
             + (SELECT COUNT(*) FROM payment_requests r
                  JOIN payment_subtasks s ON s.request_id = r.id AND s.kind = %(closing)s AND s.state = 'open'
                 WHERE """ + _DOCS_WANTED_SQL + """)
        """,
        _desk_params(user_id, roles, approves_own))
    return int(cursor.fetchone()[0] or 0)


# «Мои заявки» на рабочем столе: заявки человека, которые он отправил, которые ещё идут и
# которые сейчас у других — где каждая и у кого. Не входят:
#   * черновик — маршрута у него ещё нет, а сам он стоит в задачах («Отправьте заявку…»);
#   * заявка, по которой ждут самого человека (вернули, чек, получение, закрывающие
#     документы, своя на утверждении у администратора), — она уже стоит в задачах стола
#     тем же условием, что и они (_WAITS_FOR_ME_SQL, docs_wanted_ids), и второй раз на том
#     же экране её не повторяем.
_OWN_SQL = (
    "r.initiator_id = %(user_id)s AND r.status = 'active' AND r.deleted_at IS NULL AND r.submitted_at IS NOT NULL "
    "AND NOT EXISTS (SELECT 1 FROM payment_subtasks s WHERE s.request_id = r.id AND " + _WAITS_FOR_ME_SQL + ") "
    "AND NOT (r.closing_docs_status = 'none' AND EXISTS (SELECT 1 FROM payment_subtasks c "
    "WHERE c.request_id = r.id AND c.kind = %(closing)s AND c.state = 'open'))")


def own_requests(cursor, user_id, roles, approves_own=False, *, limit):
    """Свои заявки, которые идут у других, новые сверху: (сколько всего, первые `limit`)."""
    params = _desk_params(user_id, roles, approves_own)
    params['limit'] = int(limit)
    cursor.execute(
        _REQUEST_SQL.replace('SELECT ', 'SELECT COUNT(*) OVER () AS total, ', 1)
        + ' WHERE ' + _OWN_SQL + ' ORDER BY r.id DESC LIMIT %(limit)s', params)
    rows = cursor.fetchall()
    total = int(rows[0][0]) if rows else 0
    return total, [_request_row(row[1:]) for row in rows]


def own_open_count(cursor, user_id, roles, approves_own=False):
    """Сколько своих заявок идёт у других — по этому числу «Мои заявки» на рабочем столе
    стоят заготовкой точного роста, пока сами заявки не пришли."""
    cursor.execute("SELECT COUNT(*) FROM payment_requests r WHERE " + _OWN_SQL,
                   _desk_params(user_id, roles, approves_own))
    return int(cursor.fetchone()[0] or 0)


def docs_wanted_ids(cursor, user_id):
    """Заявки инициатора, по которым бухгалтерия ждёт закрывающие документы,
    а он их ещё не приложил (п. 17: «необходимость приложить закрывающие документы»). С
    16.11.2026 — и закрытые раньше документов (п. 6): документы по ним всё ещё ждут."""
    cursor.execute(
        """
        SELECT r.id FROM payment_requests r
          JOIN payment_subtasks s ON s.request_id = r.id AND s.kind = %(closing)s AND s.state = 'open'
         WHERE """ + _DOCS_WANTED_SQL + """
         ORDER BY r.id
        """,
        {'closing': workflow.KIND_CLOSING, 'user_id': int(user_id)})
    return [row[0] for row in cursor.fetchall()]


def docs_wanted(cursor, user_id):
    return requests_by_ids(cursor, docs_wanted_ids(cursor, user_id))


def participates(cursor, request_id, user_id, roles):
    """Есть ли у человека своя подзадача в заявке — лично или ролью."""
    cursor.execute(
        """
        SELECT EXISTS (
            SELECT 1 FROM payment_subtasks s
             WHERE s.request_id = %(request_id)s AND s.state NOT IN ('pending', 'skipped')
               AND (s.assignee_id = %(user_id)s OR s.done_by = %(user_id)s
                    OR (s.assignee_id IS NULL AND s.role_code = ANY(%(roles)s))))
        """,
        {'request_id': int(request_id), 'user_id': int(user_id), 'roles': sorted(roles or [])})
    return bool(cursor.fetchone()[0])


# ─────────────────────────────────────────────────────────────────────────────
# Наблюдатели заявки (просьба владельца 15.10.2026)
# ─────────────────────────────────────────────────────────────────────────────

def list_observers(cursor, request_id):
    """Наблюдатели заявки в порядке добавления: [{user_id, name, department_name, fired, added_at}].
    Уволенный остаётся в списке с пометкой — его снимает инициатор, а не молчание."""
    cursor.execute(
        """
        SELECT o.user_id, u.name, d.name, u.status, o.added_at
          FROM payment_request_observers o
          JOIN users u ON u.id = o.user_id
          LEFT JOIN departments d ON d.id = u.department_id
         WHERE o.request_id = %s
         ORDER BY o.added_at, u.name, o.user_id
        """,
        (int(request_id),))
    return [{'user_id': row[0], 'name': row[1], 'department_name': row[2], 'fired': row[3] == 'fired',
             'added_at': row[4]} for row in cursor.fetchall()]


def observers_by_request(cursor, request_ids):
    """{id заявки: {кто наблюдает}} — одной выборкой на всю пачку заявок (напоминания о сроках).
    Уволенных нет: уведомлять их незачем."""
    ids = sorted({int(x) for x in request_ids or () if x})
    if not ids:
        return {}
    cursor.execute(
        "SELECT o.request_id, o.user_id FROM payment_request_observers o JOIN users u ON u.id = o.user_id "
        "WHERE o.request_id = ANY(%s) AND u.status <> 'fired'",
        (ids,))
    result = {}
    for request_id, user_id in cursor.fetchall():
        result.setdefault(request_id, set()).add(int(user_id))
    return result


def observer_ids(cursor, request_id):
    """Кто наблюдает за заявкой — кому слать сведения о её ходе."""
    return observers_by_request(cursor, [request_id]).get(int(request_id), set())


def observes(cursor, request_id, user_id):
    """Человек в наблюдателях заявки — она ему видна."""
    cursor.execute("SELECT EXISTS (SELECT 1 FROM payment_request_observers WHERE request_id = %s AND user_id = %s)",
                   (int(request_id), int(user_id)))
    return bool(cursor.fetchone()[0])


def add_observers(cursor, request_id, user_ids, actor_id):
    """Добавляет наблюдателей; уже записанных не трогает. Возвращает номера добавленных."""
    ids = sorted({int(x) for x in user_ids or () if x})
    if not ids:
        return []
    cursor.execute(
        """
        INSERT INTO payment_request_observers (request_id, user_id, added_by)
        SELECT %s, uid, %s FROM unnest(%s::int[]) AS uid
        ON CONFLICT (request_id, user_id) DO NOTHING
        RETURNING user_id
        """,
        (int(request_id), actor_id, ids))
    return sorted(row[0] for row in cursor.fetchall())


def remove_observers(cursor, request_id, user_ids):
    """Снимает наблюдателей. Возвращает номера снятых."""
    ids = sorted({int(x) for x in user_ids or () if x})
    if not ids:
        return []
    cursor.execute(
        "DELETE FROM payment_request_observers WHERE request_id = %s AND user_id = ANY(%s) RETURNING user_id",
        (int(request_id), ids))
    return sorted(row[0] for row in cursor.fetchall())


def users_brief(cursor, user_ids):
    """{id: {id, name, fired}} — одной выборкой на список людей."""
    ids = sorted({int(x) for x in user_ids or () if x})
    if not ids:
        return {}
    cursor.execute("SELECT id, name, status FROM users WHERE id = ANY(%s)", (ids,))
    return {row[0]: {'id': row[0], 'name': row[1], 'fired': row[2] == 'fired'} for row in cursor.fetchall()}


# ─────────────────────────────────────────────────────────────────────────────
# Сроки (п. 17: «приближении срока», «просрочке»)
# ─────────────────────────────────────────────────────────────────────────────

def due_requests(cursor, today, soon_days):
    """Неоплаченные живые заявки со сроком: (заявка, 'soon' | 'overdue')."""
    cursor.execute(
        "SELECT id, due_on FROM payment_requests WHERE status = 'active' AND deleted_at IS NULL "
        "AND paid_on IS NULL "
        "AND due_on IS NOT NULL AND due_on <= %s::date + make_interval(days => %s)",
        (today, int(soon_days)))
    marks = {row[0]: ('overdue' if row[1] < today else 'soon') for row in cursor.fetchall()}
    return [(item, marks[item['id']]) for item in requests_by_ids(cursor, list(marks))]


def stage_deadline_rows(cursor):
    """Открытые этапы со своим сроком (п. 17, решение владельца 09.11.2026): чек после
    пополнения карты и закрывающие документы после подтверждения получения.

    [(заявка, этап {kind, role_code, assignee_id, opened_at}, когда подтвердили получение)] —
    срок и пора ли напоминать, решает workflow (stage_due_on, deadline_mark), кому — flow."""
    cursor.execute(
        """
        SELECT s.request_id, s.kind, s.opened_at, rc.done_at, s.role_code, s.assignee_id
          FROM payment_subtasks s
          JOIN payment_requests r ON r.id = s.request_id
          LEFT JOIN payment_subtasks rc ON rc.request_id = s.request_id AND rc.kind = %(receiving)s
         WHERE (r.status = 'active' OR (r.status = 'done' AND r.docs_deferred_at IS NOT NULL))
           AND r.deleted_at IS NULL AND s.state = 'open' AND s.kind = ANY(%(kinds)s)
         ORDER BY s.request_id, s.kind
        """,
        {'receiving': workflow.KIND_RECEIVING, 'kinds': sorted(workflow.STAGE_DEADLINE_SETTINGS)})
    found = cursor.fetchall()
    if not found:
        return []
    requests = {item['id']: item for item in requests_by_ids(cursor, [row[0] for row in found])}
    return [(requests[row[0]], {'kind': row[1], 'opened_at': row[2], 'role_code': row[4], 'assignee_id': row[5]},
             row[3]) for row in found if row[0] in requests]


# ─────────────────────────────────────────────────────────────────────────────
# Справка «История оплат»
# ─────────────────────────────────────────────────────────────────────────────

def payment_history(cursor, *, counterparty_id=None, category_id=None, subcategory_id=None,
                    expense_name=None, exclude_request_id=None, limit=5, visible_to=None, visible_roles=()):
    """Ранее ОПЛАЧЕННЫЕ заявки, похожие на заводимую: по контрагенту, по
    категории/подкатегории, по названию расхода. У каждой — дата последней
    оплаты, сумма и цена за единицу первой позиции (п. 9 дополнения Дмитриевой;
    ТЗ «Закуп и оплата», п. 8: бухгалтер проверяет «историю предыдущих оплат»).

    `visible_to` — граница видимости того, кому реестр целиком не положен: он
    видит прошлые оплаты только по своим заявкам, как и в реестре.
    """
    clauses, params = [], {'limit': int(limit)}
    if counterparty_id:
        params['cp'] = int(counterparty_id)
        clauses.append("r.counterparty_id = %(cp)s")
    if subcategory_id:
        params['sub'] = int(subcategory_id)
        clauses.append("r.subcategory_id = %(sub)s")
    elif category_id:
        params['cat'] = int(category_id)
        clauses.append("r.category_id = %(cat)s")
    name = str(expense_name or '').strip()
    if len(name) >= 3:
        params['name_like'] = like_pattern(name)
        clauses.append("r.expense_name ILIKE %(name_like)s")
    if not clauses:
        return []
    where = ' AND (' + ' OR '.join(clauses) + ')'
    if exclude_request_id:
        params['exclude'] = int(exclude_request_id)
        where += ' AND r.id <> %(exclude)s'
    if visible_to:
        params.update({'visible_to': int(visible_to), 'visible_roles': sorted(visible_roles or [])})
        where += ' AND ' + _VISIBLE_SQL
    cursor.execute(
        """
        SELECT r.id, r.expense_name, r.paid_on, r.paid_amount, r.amount, r.counterparty_id, cp.name,
               r.category_id, r.subcategory_id,
               (SELECT i.unit_price FROM payment_request_items i WHERE i.request_id = r.id
                 ORDER BY i.position, i.id LIMIT 1),
               (SELECT i.name FROM payment_request_items i WHERE i.request_id = r.id
                 ORDER BY i.position, i.id LIMIT 1),
               (SELECT i.quantity FROM payment_request_items i WHERE i.request_id = r.id
                 ORDER BY i.position, i.id LIMIT 1)
          FROM payment_requests r
          LEFT JOIN payment_counterparties cp ON cp.id = r.counterparty_id
         WHERE r.paid_on IS NOT NULL AND r.status IN ('active', 'done') AND r.deleted_at IS NULL
        """ + where + " ORDER BY r.paid_on DESC, r.id DESC LIMIT %(limit)s",
        params)
    rows = cursor.fetchall()
    result = []
    for row in rows:
        matched = []
        if counterparty_id and row[5] == int(counterparty_id):
            matched.append('counterparty')
        if subcategory_id and row[8] == int(subcategory_id):
            matched.append('subcategory')
        elif category_id and row[7] == int(category_id):
            matched.append('category')
        if len(name) >= 3 and name.lower() in str(row[1] or '').lower():
            matched.append('name')
        result.append({
            'request_id': row[0], 'expense_name': row[1], 'paid_on': row[2], 'paid_amount': row[3],
            'amount': row[4], 'counterparty_name': row[6], 'unit_price': row[9], 'first_item': row[10],
            'quantity': row[11], 'matched': matched,
        })
    return result


# ─────────────────────────────────────────────────────────────────────────────
# Прошлые закупы того же товара или услуги (владелец 16.11.2026, п. 1)
# ─────────────────────────────────────────────────────────────────────────────

# Сколько названий заявки (наименование и позиции) сравнивать с прошлыми закупами: заявка в
# десятки позиций иначе собирала бы запрос на сотню подстрок, а суть видна по первым.
SIMILAR_NAMES_MAX = 12
# Короче — не название, а обрывок («А4», «ПО»): по нему «совпало» бы что угодно.
SIMILAR_NAME_MIN = 3


def purchase_names(request, items=()):
    """Чем заявка называет то, что покупает: наименование закупа и позиции — без повторов и
    обрывков, в нижнем регистре и с одним пробелом между словами."""
    names = []
    for value in [(request or {}).get('expense_name')] + [(item or {}).get('name') for item in items or ()]:
        text = ' '.join(str(value or '').split()).lower()
        if len(text) >= SIMILAR_NAME_MIN and text not in names:
            names.append(text)
    return names[:SIMILAR_NAMES_MAX]


def similar_purchases(cursor, request, items=(), *, limit=5, visible_to=None, visible_roles=()):
    """Прошлые закупы того же товара или услуги — для окна заявки (п. 1 списка правок
    владельца 16.11.2026: «связь по прошлому товару или услуге»; на вопрос с вариантами он
    выбрал «подбирать само, без выбора инициатором»).

    Оплаченные заявки (как в справке «История оплат»), у которых наименование или позиция
    совпадает с наименованием или позицией этой заявки — одно содержит другое («Картридж HP
    85A» и «Картридж HP 85A чёрный»), — и заявки той же подкатегории. Сначала совпавшие по
    названию в той же категории, потом остальные по названию, потом по подкатегории; внутри —
    новые сверху. У каждой — совпавшая позиция (иначе первая) с количеством и ценой: по ним
    сравнивают цену. `visible_to` — граница видимости, как в реестре.
    """
    names = purchase_names(request, items)
    subcategory_id = (request or {}).get('subcategory_id')
    if not (request or {}).get('id') or (not names and not subcategory_id):
        return []
    params = {
        'exclude': int(request['id']), 'limit': int(limit),
        'lowers': names, 'likes': [like_pattern(name) for name in names],
        'sub': int(subcategory_id) if subcategory_id else None,
        'cat': int(request['category_id']) if request.get('category_id') else None,
    }
    visible = ''
    if visible_to:
        params.update({'visible_to': int(visible_to), 'visible_roles': sorted(visible_roles or [])})
        visible = ' AND ' + _VISIBLE_SQL
    # Совпадение в обе стороны: прошлое название содержит нынешнее (ILIKE) либо нынешнее —
    # прошлое (position); у прошлого — не короче четырёх знаков, иначе «Мышь» в «Мышь
    # беспроводная» и «ПО» в чём угодно были бы одним и тем же.
    # Пробелы внутри прошлого названия схлопываются так же, как у нынешнего (purchase_names): «Мышь  Logitech»,
    # набранная с лишним пробелом, — та же «Мышь Logitech» (разбор 16.11.2026).
    def hit(column):
        norm = "regexp_replace(btrim(%s), '[[:space:]]+', ' ', 'g')" % column
        return "(%s ILIKE w.pat OR (length(%s) >= 4 AND position(lower(%s) IN w.v) > 0))" % (norm, norm, norm)
    item_hit = hit('i.name')
    name_hit = hit('r.expense_name')
    cursor.execute(
        """
        WITH wanted (v, pat) AS (SELECT * FROM unnest(%(lowers)s::text[], %(likes)s::text[])),
        found AS (
            SELECT r.id,
                   (SELECT i.id FROM payment_request_items i, wanted w
                     WHERE i.request_id = r.id AND """ + item_hit + """
                     ORDER BY i.position, i.id LIMIT 1) AS item_id,
                   EXISTS (SELECT 1 FROM wanted w WHERE """ + name_hit + """) AS name_match
              FROM payment_requests r
             WHERE r.id <> %(exclude)s AND r.paid_on IS NOT NULL AND r.status IN ('active', 'done')
               AND r.deleted_at IS NULL""" + visible + """
        )
        SELECT r.id, r.expense_name, r.paid_on, r.paid_amount, r.amount, cp.name,
               COALESCE(mi.name, fi.name), COALESCE(mi.quantity, fi.quantity),
               COALESCE(mi.unit_price, fi.unit_price), COALESCE(mi.unit, fi.unit),
               (f.item_id IS NOT NULL), f.name_match, (r.category_id = %(cat)s)
          FROM found f
          JOIN payment_requests r ON r.id = f.id
          LEFT JOIN payment_counterparties cp ON cp.id = r.counterparty_id
          LEFT JOIN payment_request_items mi ON mi.id = f.item_id
          LEFT JOIN LATERAL (SELECT i.name, i.quantity, i.unit_price, i.unit FROM payment_request_items i
                              WHERE i.request_id = r.id ORDER BY i.position, i.id LIMIT 1) fi ON TRUE
         WHERE f.item_id IS NOT NULL OR f.name_match
               OR (%(sub)s::int IS NOT NULL AND r.subcategory_id = %(sub)s::int)
         ORDER BY CASE WHEN (f.item_id IS NOT NULL OR f.name_match) AND r.category_id = %(cat)s THEN 0
                       WHEN f.item_id IS NOT NULL OR f.name_match THEN 1 ELSE 2 END,
                  r.paid_on DESC, r.id DESC
         LIMIT %(limit)s
        """,
        params)
    return [{
        'request_id': row[0], 'expense_name': row[1], 'paid_on': row[2], 'paid_amount': row[3],
        'amount': row[4], 'counterparty_name': row[5], 'item_name': row[6], 'quantity': row[7],
        'unit_price': row[8], 'unit': row[9],
        # Чем совпала: позицией, наименованием или только подкатегорией.
        'match': 'item' if row[10] else ('name' if row[11] else 'subcategory'),
        'same_category': bool(row[12]),
    } for row in cursor.fetchall()]
