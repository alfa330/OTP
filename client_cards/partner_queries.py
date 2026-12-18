# -*- coding: utf-8 -*-
"""SQL внешнего входа «Запросов КЦ» для чата Тез (partner.py). Ни Flask, ни сети.

Запросы, их переписка и справочники — общие с разделом (queries.py); здесь то, что есть только
у партнёра: связи аккаунтов Тез с учётками iCORE, поиск сотрудника по почте, запросы ключа и
учёт того, что из переписки уже ушло партнёру вебхуком.

Время — наивное время Алматы, как во всём разделе (rules.now_almaty).
"""

import json

from . import rules
from .queries import _CARD_SELECT, _REQUEST_SELECT, _attach_topics, _card, _request

_INACTIVE = "('fired', 'dismissal')"


# ─── Отдел и сотрудники ──────────────────────────────────────────────────────

def department_by_code(cursor, code):
    """Отдел, которому раздел выдан, по коду: {id, name}. None — нет такого или раздел не выдан."""
    cursor.execute("""
        SELECT d.id, d.name
          FROM departments d
          JOIN client_card_settings s ON s.department_id = d.id
         WHERE lower(d.code) = lower(%s)
         ORDER BY d.id
         LIMIT 1
    """, (str(code or ''),))
    row = cursor.fetchone()
    return {'id': int(row[0]), 'name': row[1]} if row else None


def employees_by_email(cursor, email, department_id):
    """Работающие сотрудники отдела с этой почтой в карточке (рабочая или личная) — [{id, name}].

    Почту сравниваем без регистра и пробелов по краям: в карточках её вносили руками.
    """
    cursor.execute("""
        SELECT u.id, u.name
          FROM users u
         WHERE u.department_id = %(dep)s
           AND COALESCE(u.status, 'working') NOT IN """ + _INACTIVE + """
           AND (lower(btrim(COALESCE(u.email, ''))) = %(email)s
                OR lower(btrim(COALESCE(u.personal_email, ''))) = %(email)s)
         ORDER BY u.id
    """, {'dep': int(department_id), 'email': rules.normalize_email(email)})
    return [{'id': int(row[0]), 'name': row[1] or 'Сотрудник %s' % row[0]} for row in cursor.fetchall()]


def user_brief(cursor, user_id):
    """{id, name, working, department_id} или None — нет такой учётки."""
    cursor.execute("""
        SELECT id, name, COALESCE(status, 'working') NOT IN """ + _INACTIVE + """, department_id
          FROM users WHERE id = %s
    """, (int(user_id),))
    row = cursor.fetchone()
    if not row:
        return None
    return {'id': int(row[0]), 'name': row[1] or 'Сотрудник %s' % row[0], 'working': bool(row[2]),
            'department_id': int(row[3]) if row[3] is not None else None}


# ─── Связи аккаунтов Тез с учётками iCORE ────────────────────────────────────

_LINK_COLUMNS = ('id', 'key_id', 'department_id', 'external_user_id', 'external_name', 'email', 'user_id',
                 'user_name', 'status', 'code_hash', 'code_expires_at', 'attempts', 'email_sent_at', 'email_error',
                 'created_at', 'confirmed_at', 'confirmed_via', 'closed_at', 'closed_by', 'closed_by_name',
                 'close_reason')
_LINK_SELECT = ', '.join('l.' + column for column in _LINK_COLUMNS)


def _link(row):
    item = dict(zip(_LINK_COLUMNS, row))
    item['id'] = int(item['id'])
    item['user_id'] = int(item['user_id'])
    item['attempts'] = int(item.get('attempts') or 0)
    return item


def link_starts_since(cursor, key_id, *, external_user_id, email, since):
    """Сколько раз с момента since просили код (любая связь, кроме уже действующих): для этого
    аккаунта Тез и для этой почты — (n_аккаунт, n_почта)."""
    cursor.execute("""
        SELECT COUNT(*) FILTER (WHERE external_user_id = %(ext)s),
               COUNT(*) FILTER (WHERE email = %(email)s)
          FROM client_card_partner_links
         WHERE key_id = %(key)s AND created_at >= %(since)s
    """, {'key': int(key_id), 'ext': external_user_id, 'email': email, 'since': since})
    row = cursor.fetchone() or (0, 0)
    return int(row[0] or 0), int(row[1] or 0)


def cancel_pending_links(cursor, key_id, external_user_id, *, now):
    """Новый код взамен старого: ожидающие связи этого аккаунта Тез больше не принимают код."""
    cursor.execute("""
        UPDATE client_card_partner_links
           SET status = %s, closed_at = %s, close_reason = 'new_code'
         WHERE key_id = %s AND external_user_id = %s AND status = %s
    """, (rules.LINK_CANCELLED, now, int(key_id), external_user_id, rules.LINK_PENDING))
    return cursor.rowcount


def insert_link(cursor, *, key_id, department_id, external_user_id, external_name, email, user, now):
    cursor.execute("""
        INSERT INTO client_card_partner_links (key_id, department_id, external_user_id, external_name, email,
                                               user_id, user_name, status, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id
    """, (int(key_id), int(department_id), external_user_id, external_name, email, int(user['id']),
          user.get('name'), rules.LINK_PENDING, now))
    return int(cursor.fetchone()[0])


def set_link_code(cursor, link_id, *, code_hash, expires_at):
    cursor.execute("""
        UPDATE client_card_partner_links SET code_hash = %s, code_expires_at = %s WHERE id = %s
    """, (code_hash, expires_at, int(link_id)))


def get_link(cursor, link_id, *, for_update=False):
    cursor.execute("SELECT " + _LINK_SELECT + " FROM client_card_partner_links l WHERE l.id = %s"
                   + (" FOR UPDATE" if for_update else ""), (int(link_id),))
    row = cursor.fetchone()
    return _link(row) if row else None


def active_link(cursor, key_id, external_user_id, *, for_update=False):
    cursor.execute("SELECT " + _LINK_SELECT + """
          FROM client_card_partner_links l
         WHERE l.key_id = %s AND l.external_user_id = %s AND l.status = %s
         ORDER BY l.id DESC LIMIT 1""" + (" FOR UPDATE" if for_update else ""),
                   (int(key_id), external_user_id, rules.LINK_ACTIVE))
    row = cursor.fetchone()
    return _link(row) if row else None


def latest_link(cursor, key_id, external_user_id):
    """Последняя связь аккаунта Тез любого состояния: действующая — первой."""
    cursor.execute("SELECT " + _LINK_SELECT + """
          FROM client_card_partner_links l
         WHERE l.key_id = %s AND l.external_user_id = %s
         ORDER BY (l.status = %s) DESC, l.id DESC
         LIMIT 1""", (int(key_id), external_user_id, rules.LINK_ACTIVE))
    row = cursor.fetchone()
    return _link(row) if row else None


def links_of_key(cursor, key_id, *, statuses=None, limit=500):
    """Связи ключа: по умолчанию действующие и ожидающие — новые сверху."""
    statuses = list(statuses or (rules.LINK_ACTIVE, rules.LINK_PENDING))
    cursor.execute("SELECT " + _LINK_SELECT + """
          FROM client_card_partner_links l
         WHERE l.key_id = %s AND l.status = ANY(%s)
         ORDER BY l.id DESC
         LIMIT %s""", (int(key_id), statuses, int(limit)))
    return [_link(row) for row in cursor.fetchall()]


def links_of_user(cursor, user_id):
    """Связи сотрудника для его экрана: действующие и ожидающие ввода кода."""
    cursor.execute("SELECT " + _LINK_SELECT + """
          FROM client_card_partner_links l
         WHERE l.user_id = %s AND l.status = ANY(%s)
         ORDER BY l.id DESC
         LIMIT 50""", (int(user_id), [rules.LINK_ACTIVE, rules.LINK_PENDING]))
    return [_link(row) for row in cursor.fetchall()]


def links_of_department(cursor, department_id):
    """Действующие связи сотрудников отдела — список в «Настройках»."""
    cursor.execute("SELECT " + _LINK_SELECT + """
          FROM client_card_partner_links l
         WHERE l.department_id = %s AND l.status = %s
         ORDER BY l.user_name, l.id""", (int(department_id), rules.LINK_ACTIVE))
    return [_link(row) for row in cursor.fetchall()]


_LINK_WRITABLE = ('status', 'attempts', 'confirmed_at', 'confirmed_via', 'closed_at', 'closed_by', 'closed_by_name',
                  'close_reason', 'email_sent_at', 'email_error', 'code_hash', 'user_name')


def update_link(cursor, link_id, fields):
    sets, params = [], []
    for key in _LINK_WRITABLE:
        if key in fields:
            sets.append('%s = %%s' % key)
            params.append(fields[key])
    if not sets:
        return False
    params.append(int(link_id))
    cursor.execute("UPDATE client_card_partner_links SET " + ', '.join(sets) + " WHERE id = %s", params)
    return cursor.rowcount > 0


def bump_link_attempts(cursor, link_id):
    """Ещё одна неверная попытка ввода кода — одним UPDATE (две попытки сразу не проскочат)."""
    cursor.execute("""
        UPDATE client_card_partner_links SET attempts = attempts + 1 WHERE id = %s RETURNING attempts
    """, (int(link_id),))
    row = cursor.fetchone()
    return int(row[0]) if row else 0


# ─── Запросы ключа ───────────────────────────────────────────────────────────

def request_by_external(cursor, key_id, external_id):
    """Запрос по номеру у партнёра (повтор POST) — или None."""
    cursor.execute("SELECT " + _REQUEST_SELECT + """
          FROM client_card_requests r
         WHERE r.partner_key_id = %s AND r.external_id = %s""", (int(key_id), external_id))
    row = cursor.fetchone()
    return _request(row) if row else None


def key_requests(cursor, key_id, *, status=None, author_id=None, chat_id=None, updated_since=None, before=None,
                 limit=50):
    """Запросы, созданные ключом, — сначала недавно изменённые. (строки, есть ли ещё).

    status: 'open' — открытые стадии, 'closed' — решённые и отменённые, или код стадии.
    before — (updated_at, id) последней строки прошлой порции.
    """
    params = {'key': int(key_id), 'limit': int(limit) + 1}
    where = ["r.partner_key_id = %(key)s"]
    closed = list(rules.REQUEST_STAGES_CLOSED)
    if status == 'open':
        params['closed'] = closed
        where.append("NOT (r.stage = ANY(%(closed)s))")
    elif status == 'closed':
        params['closed'] = closed
        where.append("r.stage = ANY(%(closed)s)")
    elif status in rules.REQUEST_STAGES:
        params['stage'] = status
        where.append("r.stage = %(stage)s")
    if author_id:
        params['author'] = int(author_id)
        where.append("r.created_by = %(author)s")
    if chat_id:
        params['chat'] = str(chat_id)
        where.append("r.source_ref ->> 'id' = %(chat)s")
    if updated_since is not None:
        params['since'] = updated_since
        where.append("r.updated_at >= %(since)s")
    if before:
        params['before_at'], params['before_id'] = before[0], int(before[1])
        where.append("(r.updated_at, r.id) < (%(before_at)s, %(before_id)s)")
    cursor.execute("SELECT " + _REQUEST_SELECT + ", r.updated_at FROM client_card_requests r WHERE "
                   + ' AND '.join(where) + " ORDER BY r.updated_at DESC, r.id DESC LIMIT %(limit)s", params)
    rows = []
    for row in cursor.fetchall():
        item = _request(row[:-1])
        item['updated_at'] = row[-1]
        rows.append(item)
    has_more = len(rows) > int(limit)
    return rows[:int(limit)], has_more


def request_updated_at(cursor, request_ids):
    """{id: updated_at} — для документа запроса (в общем наборе столбцов его нет)."""
    ids = sorted({int(x) for x in request_ids or () if x})
    if not ids:
        return {}
    cursor.execute("SELECT id, updated_at FROM client_card_requests WHERE id = ANY(%s)", (ids,))
    return {int(row[0]): row[1] for row in cursor.fetchall()}


def request_versions(cursor, request_ids):
    """{id: номер последней строки переписки} — версия запроса для партнёра: растёт с каждым
    изменением, по ней он отбрасывает опоздавшие события."""
    ids = sorted({int(x) for x in request_ids or () if x})
    if not ids:
        return {}
    # Внутренние комментарии (rules.MESSAGE_NOTE) партнёру не видны — и версию не двигают.
    cursor.execute("""
        SELECT request_id, MAX(id) FROM client_card_request_messages
         WHERE request_id = ANY(%s) AND direction <> %s GROUP BY request_id
    """, (ids, rules.MESSAGE_NOTE))
    return {int(row[0]): int(row[1] or 0) for row in cursor.fetchall()}


def accounts_by_ids(cursor, account_ids):
    """{id: аккаунт} одним запросом — для документов списка."""
    ids = sorted({int(x) for x in account_ids or () if x})
    if not ids:
        return {}
    cursor.execute("""
        SELECT id, kind, tez_id, full_name, phone, city FROM client_card_accounts WHERE id = ANY(%s)
    """, (ids,))
    return {int(row[0]): {'id': int(row[0]), 'kind': row[1], 'tez_id': int(row[2]), 'full_name': row[3],
                          'phone': row[4], 'city': row[5]} for row in cursor.fetchall()}


def claim_post(cursor, key_id, external_id, request_id, *, now):
    """Занять номер сообщения партнёра. False — такое сообщение уже приходило (повтор)."""
    cursor.execute("""
        INSERT INTO client_card_partner_posts (key_id, external_id, request_id, created_at)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (key_id, external_id) DO NOTHING
        RETURNING request_id
    """, (int(key_id), external_id, int(request_id), now))
    return cursor.fetchone() is not None


def release_post(cursor, key_id, external_id):
    """Сообщение не записалось — номер свободен для повтора."""
    cursor.execute("DELETE FROM client_card_partner_posts WHERE key_id = %s AND external_id = %s",
                   (int(key_id), external_id))


def account_by_tez(cursor, kind, tez_id):
    cursor.execute("SELECT id FROM client_card_accounts WHERE kind = %s AND tez_id = %s", (kind, int(tez_id)))
    row = cursor.fetchone()
    return int(row[0]) if row else None


def upsert_partner_account(cursor, account, *, by, now):
    """Аккаунт со слов партнёра (сам Тез): имя, номер и город, если прислал. Статус и время
    последнего опроса TEZ APP не трогаем — их пишет только поиск по номеру (tez.py)."""
    cursor.execute("""
        INSERT INTO client_card_accounts (kind, tez_id, full_name, phone, city, created_by, created_at)
        VALUES (%(kind)s, %(tez_id)s, %(name)s, %(phone)s, %(city)s, %(by)s, %(now)s)
        ON CONFLICT (kind, tez_id) DO UPDATE
           SET full_name = COALESCE(EXCLUDED.full_name, client_card_accounts.full_name),
               phone = COALESCE(EXCLUDED.phone, client_card_accounts.phone),
               city = CASE WHEN client_card_accounts.city_from_tez THEN client_card_accounts.city
                           ELSE COALESCE(EXCLUDED.city, client_card_accounts.city) END
        RETURNING id
    """, {'kind': account['kind'], 'tez_id': int(account['tez_id']), 'name': account.get('full_name'),
          'phone': account.get('phone'), 'city': account.get('city'), 'by': by, 'now': now})
    return int(cursor.fetchone()[0])


def account_open_requests(cursor, department_id, account_id, *, key_id=None, limit=20):
    """Открытые запросы отдела по аккаунту (п. 10 ТЗ IC-370: дополнить существующий вместо второго)."""
    cursor.execute("SELECT " + _REQUEST_SELECT + """
          FROM client_card_requests r
         WHERE r.department_id = %s AND r.account_id = %s AND r.stage NOT IN ('resolved', 'failed')
         ORDER BY r.id DESC
         LIMIT %s""", (int(department_id), int(account_id), int(limit)))
    return [_request(row) for row in cursor.fetchall()]


# ─── Обращения из чата Тез (карточки-переписки) ──────────────────────────────

def card_by_external(cursor, key_id, external_id, *, for_update=False):
    """Обращение по номеру у партнёра — карточка с причинами, или None."""
    cursor.execute("SELECT " + _CARD_SELECT + """
          FROM client_cards c
         WHERE c.partner_key_id = %s AND c.external_id = %s""" + (" FOR UPDATE" if for_update else ""),
                   (int(key_id), external_id))
    row = cursor.fetchone()
    return _attach_topics(cursor, [_card(row)])[0] if row else None


def insert_partner_card(cursor, *, department_id, operator_id, operator_name, phone, account_id, account_kind,
                        city, comment, started_at, ended_at, partner_key_id, external_id, source_ref, now):
    """Обращение из чата Тез — карточка-переписка, сразу сохранённая: в журнал и отчёт она идёт как
    обращение по переписке (direction 'chat'), звонковых отметок и постобработки у неё нет."""
    cursor.execute("""
        INSERT INTO client_cards (department_id, operator_id, operator_name, phone, direction, status,
                                  account_id, account_kind, city, comment, wrapup_sec, source, partner_key_id,
                                  external_id, source_ref, created_at, answered_at, ended_at, completed_at,
                                  updated_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 0, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id
    """, (int(department_id), int(operator_id), operator_name, phone, rules.DIRECTION_CHAT, rules.STATUS_DONE,
          account_id, account_kind, city, comment, rules.SOURCE_TEZ_CHAT, int(partner_key_id), external_id,
          json.dumps(source_ref, ensure_ascii=False) if source_ref else None, started_at, started_at, ended_at,
          now, now))
    return int(cursor.fetchone()[0])


_PARTNER_CARD_WRITABLE = ('operator_id', 'operator_name', 'phone', 'status', 'account_id', 'account_kind', 'city',
                          'comment', 'ended_at', 'source_ref')


def update_partner_card(cursor, card_id, fields, *, now):
    sets, params = [], []
    for key in _PARTNER_CARD_WRITABLE:
        if key in fields:
            value = fields[key]
            if key == 'source_ref':
                value = json.dumps(value, ensure_ascii=False) if value else None
            sets.append('%s = %%s' % key)
            params.append(value)
    sets.append('updated_at = %s')
    params.extend([now, int(card_id)])
    cursor.execute("UPDATE client_cards SET " + ', '.join(sets) + " WHERE id = %s", params)


def card_external_ids(cursor, card_ids, key_id):
    """{id карточки: номер обращения у партнёра} — только обращений этого ключа."""
    ids = sorted({int(x) for x in card_ids or () if x})
    if not ids:
        return {}
    cursor.execute("""
        SELECT id, external_id FROM client_cards
         WHERE id = ANY(%s) AND partner_key_id = %s AND external_id IS NOT NULL
    """, (ids, int(key_id)))
    return {int(row[0]): row[1] for row in cursor.fetchall()}


def card_requests_brief(cursor, card_id):
    """Запросы, привязанные к обращению: [{id, stage, partner_key_id}] по порядку."""
    cursor.execute("""
        SELECT id, stage, partner_key_id FROM client_card_requests WHERE card_id = %s ORDER BY id
    """, (int(card_id),))
    return [{'id': int(row[0]), 'stage': row[1], 'partner_key_id': row[2]} for row in cursor.fetchall()]


# ─── Что из переписки уже ушло партнёру ──────────────────────────────────────

def lock_partner_request(cursor, request_id):
    """Ключ партнёра запроса под замком строки — два отправителя событий одного запроса идут по
    очереди. None — запрос не партнёрский (или его нет): событий у него нет."""
    cursor.execute("SELECT partner_key_id FROM client_card_requests WHERE id = %s", (int(request_id),))
    row = cursor.fetchone()
    if not row or row[0] is None:
        return None
    cursor.execute("SELECT partner_key_id FROM client_card_requests WHERE id = %s FOR UPDATE",
                   (int(request_id),))
    row = cursor.fetchone()
    return int(row[0]) if row and row[0] is not None else None


_EMIT_COLUMNS = ('id', 'direction', 'body', 'author_user_id', 'author_name', 'file_ref', 'file_name', 'file_mime',
                 'file_size', 'file_kind', 'note', 'created_at', 'tg_username')


def unemitted_messages(cursor, request_id):
    """Строки переписки запроса, которые партнёру ещё не уходили, — по порядку. Строки,
    присланные самим партнёром (via), не в счёт."""
    cursor.execute("SELECT " + ', '.join('m.' + column for column in _EMIT_COLUMNS) + """
          FROM client_card_request_messages m
         WHERE m.request_id = %s AND m.via IS DISTINCT FROM %s AND m.direction <> %s
           AND NOT EXISTS (SELECT 1 FROM client_card_partner_emitted e WHERE e.message_id = m.id)
         ORDER BY m.id""", (int(request_id), rules.VIA_PARTNER, rules.MESSAGE_NOTE))
    return [dict(zip(_EMIT_COLUMNS, row)) for row in cursor.fetchall()]


def mark_emitted(cursor, request_id, message_ids, *, now):
    ids = sorted({int(x) for x in message_ids or ()})
    if not ids:
        return 0
    cursor.execute("""
        INSERT INTO client_card_partner_emitted (message_id, request_id, emitted_at)
        SELECT unnest(%s::int[]), %s, %s
        ON CONFLICT (message_id) DO NOTHING
    """, (ids, int(request_id), now))
    return cursor.rowcount


def pending_emit_requests(cursor, *, since, before, limit=200):
    """Запросы партнёров, у которых есть неотправленные строки переписки за окно [since, before):
    сторож добирает то, что не ушло сразу (сбой процесса между записью и отправкой)."""
    cursor.execute("""
        SELECT DISTINCT m.request_id
          FROM client_card_request_messages m
          JOIN client_card_requests r ON r.id = m.request_id
         WHERE r.partner_key_id IS NOT NULL
           AND m.created_at >= %s AND m.created_at < %s
           AND m.via IS DISTINCT FROM %s AND m.direction <> %s
           AND NOT EXISTS (SELECT 1 FROM client_card_partner_emitted e WHERE e.message_id = m.id)
         LIMIT %s
    """, (since, before, rules.VIA_PARTNER, rules.MESSAGE_NOTE, int(limit)))
    return [int(row[0]) for row in cursor.fetchall()]


def prune_emitted(cursor, *, before):
    """Забыть давно отправленное: сторож смотрит только на двое суток назад."""
    cursor.execute("DELETE FROM client_card_partner_emitted WHERE emitted_at < %s", (before,))
    cursor.execute("DELETE FROM client_card_partner_posts WHERE created_at < %s", (before,))
    return cursor.rowcount


# ─── Подписки и что из справочника уже ушло (partner_keys) ───────────────────

def subscribed_keys(cursor, scope):
    """Ключи с включённой подпиской на область, не отозванные и с этой областью."""
    cursor.execute("""
        SELECT w.key_id
          FROM partner_webhooks w
          JOIN partner_keys k ON k.id = w.key_id
         WHERE w.scope = %(scope)s AND w.enabled AND k.revoked_at IS NULL AND %(scope)s = ANY(k.scopes)
         ORDER BY w.key_id
    """, {'scope': scope})
    return [int(row[0]) for row in cursor.fetchall()]


def feed_version(cursor, key_id, feed):
    cursor.execute("SELECT version FROM partner_feed_state WHERE key_id = %s AND feed = %s",
                   (int(key_id), feed))
    row = cursor.fetchone()
    return row[0] if row else None


def touch_feed(cursor, key_id, feed, *, version, now, changed):
    cursor.execute("""
        INSERT INTO partner_feed_state (key_id, feed, version, checked_at, changed_at)
        VALUES (%(key)s, %(feed)s, %(version)s, %(now)s, %(changed_at)s)
        ON CONFLICT (key_id, feed) DO UPDATE
           SET version = EXCLUDED.version, checked_at = EXCLUDED.checked_at,
               changed_at = COALESCE(EXCLUDED.changed_at, partner_feed_state.changed_at)
    """, {'key': int(key_id), 'feed': feed, 'version': version, 'now': now, 'changed_at': now if changed else None})


def forget_feed(cursor, key_id, feed):
    cursor.execute("DELETE FROM partner_feed_state WHERE key_id = %s AND feed = %s", (int(key_id), feed))
