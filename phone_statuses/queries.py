# -*- coding: utf-8 -*-
"""SQL статусов ОП для партнёров. Только чтение operator_status_events и users.

Событие телефона — строка с client_event_id: его несут события самого телефона и сервера
о связи с ним (phone_liveness, «liveness-…»). Выгрузки Oktell/Binotel и ручной импорт его
не несут, рабочее место «Чатов ОП» в браузере несёт со своей меткой «wzws-» — это не
телефон. Фазы звонка и действия (event_kind 'action') статусом не считаются.

**Время статуса — момент, когда человек в него вошёл**, а не последнее событие: после каждого
звонка телефон снова присылает «Исход», и «Исход с 09:07» вместо «с 09:00» соврал бы. Начало —
первое событие после последнего события с другим статусом партнёра (rules.code_of, здесь —
тем же CASE). Оба поиска идут по индексу (operator_id, event_at) от события назад и вперёд и
не дальше суток: статус дольше суток — это зависание, его закрывает обход пульса.
"""

from . import rules

# Статус дольше этого — зависание; начало ищется не дальше.
RUN_WINDOW = "interval '1 day'"


def _phone_event(alias):
    return ("{a}.client_event_id IS NOT NULL"
            " AND {a}.client_event_id NOT LIKE %(browser)s"
            " AND COALESCE({a}.event_kind, 'status') <> 'action'"
            " AND LOWER(TRIM({a}.status_key)) <> ALL(%(phases)s)").format(a=alias)


def _code(alias):
    """Код партнёру из слова события — тот же разбор, что rules.code_of (сверено тестом)."""
    whens = ' '.join("WHEN LOWER(TRIM({a}.status_key)) = ANY(%(key_{c})s) THEN '{c}'".format(a=alias, c=code)
                     for code in _KEY_CODES)
    return ("(CASE " + whens + " WHEN regexp_replace(LOWER({a}.status_key), '[[:space:]._-]+', '', 'g')"
            " = ANY(%(tech_flat)s) THEN 'tech_break' END)").format(a=alias)


_KEY_CODES = tuple(code for code in rules.CODES if rules.phone_keys(code))


def _params(**extra):
    params = {'browser': rules.BROWSER_EVENT_PREFIX + '%',
              'phases': list(rules.CALL_PHASE_KEYS),
              'department': rules.DEPARTMENT_CODE,
              'tech_flat': sorted(rules.TECH_FLAT_KEYS)}
    for code in _KEY_CODES:
        params['key_' + code] = sorted(rules.phone_keys(code))
    params.update(extra)
    return params


def _run_start(ref, owner):
    """Два LATERAL: последнее событие с другим статусом до ref (<ref>_b) и первое событие после
    него (<ref>_s) — начало статуса ref. ref — алиас строки с event_at, id и code; owner —
    выражение id сотрудника."""
    phone_b, phone_s = _phone_event(ref + '_bx'), _phone_event(ref + '_sx')
    return """
          LEFT JOIN LATERAL (
                SELECT {r}_bx.event_at, {r}_bx.id
                  FROM operator_status_events {r}_bx
                 WHERE {r}_bx.operator_id = {o}
                   AND {r}_bx.event_at >= {r}.event_at - {w}
                   AND ({r}_bx.event_at < {r}.event_at OR ({r}_bx.event_at = {r}.event_at AND {r}_bx.id < {r}.id))
                   AND {pb}
                   AND {cb} IS DISTINCT FROM {r}.code
                 ORDER BY {r}_bx.event_at DESC, {r}_bx.id DESC
                 LIMIT 1
          ) {r}_b ON {r}.id IS NOT NULL
          LEFT JOIN LATERAL (
                SELECT {r}_sx.event_at, {r}_sx.status_key, {r}_sx.state_note
                  FROM operator_status_events {r}_sx
                 WHERE {r}_sx.operator_id = {o}
                   AND {r}_sx.event_at >= COALESCE({r}_b.event_at, {r}.event_at - {w})
                   AND ({r}_b.id IS NULL OR {r}_sx.event_at > {r}_b.event_at
                        OR ({r}_sx.event_at = {r}_b.event_at AND {r}_sx.id > {r}_b.id))
                   AND ({r}_sx.event_at < {r}.event_at OR ({r}_sx.event_at = {r}.event_at AND {r}_sx.id <= {r}.id))
                   AND {ps}
                 ORDER BY {r}_sx.event_at, {r}_sx.id
                 LIMIT 1
          ) {r}_s ON {r}.id IS NOT NULL""".format(
        r=ref, o=owner, w=RUN_WINDOW, pb=phone_b, cb=_code(ref + '_bx'), ps=phone_s)


def subject(cursor, operator_id, event_at, event_id):
    """Сотрудник ОП и его статус до этого события: {'id', 'name', 'email', 'previous'} или None
    (не ОП или нет такой учётки). previous — последнее событие телефона до этого:
    {'id', 'status_key', 'state_note', 'event_at'} или None. С какого момента человек был в том
    статусе, спрашивает status_since — только когда статус сменился: после каждого звонка
    телефон снова присылает «Исход», и искать начало ради повтора незачем."""
    cursor.execute(
        """
        SELECT u.id, u.name, u.email, p.id, p.status_key, p.state_note, p.event_at
          FROM users u
          JOIN departments d ON d.id = u.department_id AND LOWER(COALESCE(d.code, '')) = %(department)s
          LEFT JOIN LATERAL (
                SELECT e.id, e.status_key, e.state_note, e.event_at
                  FROM operator_status_events e
                 WHERE e.operator_id = u.id
                   AND (e.event_at < %(at)s OR (e.event_at = %(at)s AND e.id < %(event_id)s))
                   AND """ + _phone_event('e') + """
                 ORDER BY e.event_at DESC, e.id DESC
                 LIMIT 1
          ) p ON TRUE
         WHERE u.id = %(operator)s
        """,
        _params(operator=int(operator_id), at=event_at, event_id=int(event_id)),
    )
    row = cursor.fetchone()
    if not row:
        return None
    previous = None
    if row[3] is not None:
        previous = {'id': int(row[3]), 'status_key': row[4], 'state_note': row[5], 'event_at': row[6]}
    return {'id': int(row[0]), 'name': row[1], 'email': row[2], 'previous': previous}


def status_since(cursor, operator_id, event):
    """С какого момента сотрудник был в статусе события event ({'id', 'event_at', 'status_key'}):
    первое событие после последнего события с другим статусом партнёра, не дальше суток."""
    cursor.execute(
        """
        SELECT p_s.event_at
          FROM (SELECT %(ref_id)s::bigint AS id, %(ref_at)s::timestamp AS event_at, %(ref_code)s::text AS code) p
        """ + _run_start('p', '%(operator)s') + """
        """,
        _params(operator=int(operator_id), ref_id=int(event['id']), ref_at=event['event_at'],
                ref_code=rules.code_of(event['status_key'])),
    )
    row = cursor.fetchone()
    return (row[0] if row else None) or event['event_at']


def current(cursor, since):
    """Статус телефона каждого работающего сотрудника ОП с событием после since, по ФИО:
    [{'id', 'name', 'email', 'status_key', 'event_at', 'start_key', 'start_note', 'since'}].
    status_key и event_at — последнего события; start_key, start_note и since — того, которым
    человек вошёл в этот статус (по нему видна причина)."""
    cursor.execute(
        """
        SELECT u.id, u.name, u.email, l.status_key, l.state_note, l.event_at,
               l_s.status_key, l_s.state_note, l_s.event_at
          FROM users u
          JOIN departments d ON d.id = u.department_id AND LOWER(COALESCE(d.code, '')) = %(department)s
          JOIN LATERAL (
                SELECT e.id, e.status_key, e.state_note, e.event_at, """ + _code('e') + """ AS code
                  FROM operator_status_events e
                 WHERE e.operator_id = u.id
                   AND e.event_at >= %(since)s
                   AND """ + _phone_event('e') + """
                 ORDER BY e.event_at DESC, e.id DESC
                 LIMIT 1
          ) l ON TRUE""" + _run_start('l', 'u.id') + """
         WHERE COALESCE(u.status, '') NOT IN ('fired', 'dismissal')
         ORDER BY u.name, u.id
        """,
        _params(since=since),
    )
    rows = []
    for row in cursor.fetchall():
        started = row[8] is not None
        rows.append({'id': int(row[0]), 'name': row[1], 'email': row[2], 'status_key': row[3],
                     'event_at': row[5],
                     'start_key': row[6] if started else row[3],
                     'start_note': row[7] if started else row[4],
                     'since': row[8] if started else row[5]})
    return rows


def codes_of(cursor, keys):
    """Код партнёру по слову — разбором SQL (для сверки с rules.code_of в тестах)."""
    cursor.execute(
        "SELECT k.status_key, " + _code('k') + " FROM unnest(%(keys)s::text[]) AS k(status_key)",
        _params(keys=list(keys)))
    return dict(cursor.fetchall())


def has_subscribers(cursor, scope):
    """Есть ли живая подписка на область: включена, ключ не отозван, область ключу открыта."""
    cursor.execute(
        """
        SELECT EXISTS (
            SELECT 1 FROM partner_webhooks w JOIN partner_keys k ON k.id = w.key_id
             WHERE w.scope = %(scope)s AND w.enabled AND k.revoked_at IS NULL
               AND %(scope)s = ANY(k.scopes))
        """,
        {'scope': scope},
    )
    row = cursor.fetchone()
    return bool(row and row[0])
