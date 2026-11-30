# -*- coding: utf-8 -*-
"""Журнал звонков Тез КЦ (задача #469, п. 2).

Просьба: «Создать единый журнал звонков для ОП и ТП… Журнал должен содержать всю историю звонков с возможностью
поиска и фильтрации по номеру телефона, оператору, дате; при возможности — с записями разговоров». Решение владельца
30.11.2026: вкладка «Журнал звонков» в iCORE Phone у операторов ОП и ТП Тез КЦ — все звонки Тез за всё время, поиск по
номеру, фильтр по оператору и дате, запись разговора; тот же журнал — на сайте у руководителя.

Источник — зеркало звонков компании Тез в Binotel (tez_lead_calls): весь трафик компании по дням с 24.06.2026 (раньше —
только по выехавшим лидам), входящие и исходящие, ОП и ТП, автообзвон и ручные звонки. Ночная сверка успешек
перекачивает дни окна месяца, а сегодняшние звонки докачивает частый прогон (tez/lead_service.sync_calls_today) —
журнал отстаёт от АТС на минуты, а не на сутки.

Кто говорил: оператор ОП — по привязке зеркала (operator_id, сверка успешек); остальные (ТП, линия) — по имени
сотрудника Binotel. Звонок автообзвона несёт ещё и итог оператора (dial_list_attempts по generalCallID).

Номер: оператору Тез (телефон с замком QR, номера он и так видит в строках) — целиком; руководителю на сайте — хвостом,
как везде в разделе, а искать можно и по полному номеру.
"""
import re
from datetime import date, datetime, timedelta

PAGE_DEFAULT = 50
PAGE_MAX = 100
# Список операторов для фильтра — по звонкам за столько дней (уволенные давно не засоряют выбор).
OPERATORS_DAYS = 90
NAME_QUERY_MAX = 80
DIRECTIONS = {"in": 0, "out": 1}
STATUSES = ("answered", "missed")
ANSWERED = ("ANSWER", "ANSWERED", "VM-SUCCESS", "SUCCESS")

# Звонок журнала: зеркало Binotel + кто говорил + итог автообзвона, если это его звонок.
_BASE_SQL = """
    FROM tez_lead_calls c
    LEFT JOIN users u ON u.id = c.operator_id
    LEFT JOIN LATERAL (
        SELECT o.name AS outcome_name, o.color AS outcome_color, t.operator_comment AS outcome_comment
        FROM dial_list_attempts t
        LEFT JOIN dial_list_outcomes o ON o.id = t.outcome_id
        WHERE t.general_call_id = c.general_call_id
        ORDER BY t.requested_at DESC
        LIMIT 1
    ) x ON TRUE
    -- Прямой звонок автообзвона Тез (телефон набирает сам; с 26.11.2026 — все звонки Тез): generalCallID у попытки
    -- нет, поэтому та же попытка находится по номеру водителя и времени — «Позвонить» нажали за секунды до начала
    -- звонка у Binotel. Окно — по индексу времени попыток, номер — у строки водителя.
    LEFT JOIN LATERAL (
        SELECT o.name AS outcome_name, o.color AS outcome_color, t.operator_comment AS outcome_comment
        FROM dial_list_attempts t
        JOIN dial_list_assignments a ON a.id = t.assignment_id
        JOIN dial_list_leads l ON l.id = a.lead_id
        LEFT JOIN dial_list_outcomes o ON o.id = t.outcome_id
        WHERE x.outcome_name IS NULL AND c.call_type = 1 AND t.direct AND t.outcome_id IS NOT NULL
          AND t.requested_at BETWEEN c.started_at - interval '3 minutes' AND c.started_at + interval '1 minute'
          AND l.phone_norm = c.phone_norm
        ORDER BY abs(extract(epoch FROM (t.requested_at - c.started_at)))
        LIMIT 1
    ) y ON TRUE
"""
_WHO_SQL = "COALESCE(NULLIF(u.name, ''), NULLIF(c.employee_name, ''), '')"


class JournalError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _digits(text):
    return re.sub(r"\D", "", str(text or ""))


def phone_query(query):
    """Цифры запроса, если он — номер или его кусок (тем же правилом, что поиск строк обзвона: от трёх цифр, только
    цифры, пробелы, скобки, плюс и дефис); 11 цифр с ведущей 8 — как с 7. Не номер — ''."""
    from .service import phone_query_digits
    return phone_query_digits(query)


def _parse_day(value, name):
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value).strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        raise JournalError(f"Дата «{name}» — в виде ГГГГ-ММ-ДД", 400)


def _filters(q="", operator="", date_from=None, date_to=None, direction="", status=""):
    """WHERE и параметры журнала. q — номер (кусок от трёх цифр, с 8 — и как с 7) или ФИО оператора."""
    where, params = ["TRUE"], {}
    q = str(q or "").strip()
    digits = phone_query(q)
    if digits:
        params["digits"] = "%" + digits + "%"
        if digits[0] == "8":
            params["digits7"] = "%7" + digits[1:] + "%"
            where.append("(c.phone_norm LIKE %(digits)s OR c.phone_norm LIKE %(digits7)s)")
        else:
            where.append("c.phone_norm LIKE %(digits)s")
    elif q:
        params["name"] = "%" + q[:NAME_QUERY_MAX].lower() + "%"
        where.append(f"LOWER({_WHO_SQL}) LIKE %(name)s")
    operator = str(operator or "").strip()
    if operator:
        params["operator"] = operator
        where.append(f"{_WHO_SQL} = %(operator)s")
    day_from = _parse_day(date_from, "с")
    day_to = _parse_day(date_to, "по")
    if day_from and day_to and day_from > day_to:
        day_from, day_to = day_to, day_from
    if day_from:
        params["from"] = day_from
        where.append("c.started_at >= (%(from)s::date)::timestamp AT TIME ZONE 'Asia/Almaty'")
    if day_to:
        params["to"] = day_to + timedelta(days=1)
        where.append("c.started_at < (%(to)s::date)::timestamp AT TIME ZONE 'Asia/Almaty'")
    direction = str(direction or "").strip().lower()
    if direction:
        if direction not in DIRECTIONS:
            raise JournalError("Направление — in или out", 400)
        params["call_type"] = DIRECTIONS[direction]
        where.append("c.call_type = %(call_type)s")
    status = str(status or "").strip().lower()
    if status:
        if status not in STATUSES:
            raise JournalError("Статус — answered или missed", 400)
        where.append("c.billsec > 0" if status == "answered" else "c.billsec <= 0")
    return " AND ".join(where), params


def _row(r, masked):
    from .service import mask_phone, phone_display, _iso
    general_call_id, phone, started_at, call_type, billsec, waitsec, disposition, internal_number, who, \
        outcome_name, outcome_color, outcome_comment = r
    billsec = int(billsec or 0)
    answered = billsec > 0
    return {
        "id": str(general_call_id),
        "at": _iso(started_at),
        "direction": "in" if int(call_type) == 0 else "out" if int(call_type) == 1 else "",
        "phone": mask_phone(phone) if masked else phone_display(phone),
        "operator": who or "",
        "internal_number": internal_number or "",
        "billsec": billsec,
        "waitsec": int(waitsec or 0),
        "answered": answered,
        "disposition": str(disposition or ""),
        # Запись есть у разговора (у недозвона её нет вовсе); саму ссылку телефон и сайт берут отдельной ручкой —
        # она подписана и живёт около часа.
        "recording": answered,
        **({"outcome": {"name": outcome_name, "color": outcome_color or "#8E8E93",
                        "comment": (outcome_comment or "")[:500]}} if outcome_name else {}),
    }


def list_calls(cur, *, masked, q="", operator="", date_from=None, date_to=None, direction="", status="",
               limit=PAGE_DEFAULT, offset=0, with_operators=False):
    """Страница журнала: свежие сверху, всего по фильтру и (with_operators) список операторов для фильтра."""
    try:
        limit = max(1, min(int(limit or PAGE_DEFAULT), PAGE_MAX))
        offset = max(0, int(offset or 0))
    except (TypeError, ValueError):
        raise JournalError("limit и offset — числа", 400)
    where, params = _filters(q, operator, date_from, date_to, direction, status)
    cur.execute(f"""
        SELECT c.general_call_id, c.phone_norm, c.started_at, c.call_type, c.billsec, c.waitsec, c.disposition,
               c.internal_number, {_WHO_SQL}, COALESCE(x.outcome_name, y.outcome_name),
               CASE WHEN x.outcome_name IS NOT NULL THEN x.outcome_color ELSE y.outcome_color END,
               CASE WHEN x.outcome_name IS NOT NULL THEN x.outcome_comment ELSE y.outcome_comment END
        {_BASE_SQL}
        WHERE {where}
        ORDER BY c.started_at DESC, c.general_call_id DESC
        LIMIT %(limit)s OFFSET %(offset)s
    """, dict(params, limit=limit, offset=offset))
    items = [_row(r, masked) for r in cur.fetchall()]
    cur.execute(f"""
        SELECT COUNT(*) FROM tez_lead_calls c LEFT JOIN users u ON u.id = c.operator_id WHERE {where}
    """, params)
    total = int(cur.fetchone()[0])
    out = {"items": items, "total": total, "limit": limit, "offset": offset}
    if with_operators:
        cur.execute(f"""
            SELECT {_WHO_SQL} AS who, COUNT(*)
            FROM tez_lead_calls c LEFT JOIN users u ON u.id = c.operator_id
            WHERE c.started_at >= CURRENT_TIMESTAMP - make_interval(days => %s)
            GROUP BY 1 HAVING {_WHO_SQL} <> ''
            ORDER BY 1
        """, (OPERATORS_DAYS,))
        out["operators"] = [{"name": r[0], "calls": int(r[1])} for r in cur.fetchall()]
    cur.execute("SELECT MIN(started_at), MAX(fetched_at) FROM tez_lead_calls")
    first, fetched = cur.fetchone()
    from .service import _iso
    out["since"] = _iso(first)
    out["fetched_at"] = _iso(fetched)
    return out


def call_for_recording(cur, general_call_id):
    """Звонок для записи: (general_call_id, billsec) или JournalError — нет такого или разговора не было."""
    gid = str(general_call_id or "").strip()[:32]
    if not gid or not re.match(r"^[0-9A-Za-z_.-]+$", gid):
        raise JournalError("Звонок не найден", 404)
    cur.execute("SELECT general_call_id, billsec FROM tez_lead_calls WHERE general_call_id = %s", (gid,))
    row = cur.fetchone()
    if not row:
        raise JournalError("Звонок не найден", 404)
    if int(row[1] or 0) <= 0:
        raise JournalError("Разговора не было — записи нет", 404)
    return str(row[0]), int(row[1] or 0)
