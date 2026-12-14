# -*- coding: utf-8 -*-
"""Аналитика базы обзвона за месяц — вкладка «Аналитика» раздела.

Просьба владельца 29.09.2026: сводку сверху экрана убрать, чтобы не отвлекала,
а показатели собрать дашбордом на отдельной вкладке. Всё считается по базе
ОДНОГО месяца (период лида) — так же, как журнал и успешки: база месяца P
проверяется по документам месяца P − 1, успешка принадлежит строке базы.

Три запроса, каждый — один проход по лидам месяца со своими попытками:
    totals     воронка: база → с ИИН → обзвонены → разговор ≥10 с → подписали → успешки,
               и разбивка по состоянию документов
    by_day     по дням (Алматы): звонки, разговоры ≥10 с, подписи и успешки
    operators  по операторам: звонки, разговоры, водители, успешки

Номеров, ИИН и ФИО здесь нет — только числа и имена операторов.
"""
import re
from datetime import date, datetime, time, timedelta

from crm import sapar
from test_numbers import keys as test_keys
from . import month_base, signing

ANSWERED_SQL = ("ANSWER", "ANSWERED", "SUCCESS", "VM-SUCCESS")

# Лиды месяца и их попытки — общая часть всех трёх запросов.
# Ответ Binotel — ещё не разговор (владелец, 12.10.2026; то же условие —
# service.ATTEMPT_TALK_SQL, правятся вместе): сообщение сети «абонент недоступен»,
# плечо на котором положил сам телефон (auto_hangup 'announcement'), — недозвон даже при
# ANSWER с длительностью (автоответчик): ни «ответили», ни «поговорили», ни минуты. И
# «ответили» без единой секунды, когда телефон разговора не услышал (talk_detected FALSE),
# — тоже. У попыток телефонов до 3.22.34 оба условия верны всегда.
_LEADS_CTE = """
    leads AS (
        SELECT l.id, l.iin, l.status, l.sign_status, l.signed_at, l.success_attempt_id,
               l.success_operator_id, l.success_resolved_at, l.created_at, l.sign_checked_at, l.sign_error,
               l.attempts_total
        FROM dial_list_leads l
        WHERE l.department_id = %(department_id)s AND l.period = %(period)s
          -- Номер из реестра тестовых (test_numbers) — проверка обзвона, а не водитель.
          AND """ + test_keys.DIAL_LIST_LEAD_NOT_TEST_SQL + """
          -- Исключённый не из списка месяца — не в базе месяца (month_base, 10.11.2026).
          AND """ + month_base.in_month_base_sql("l") + """
    ),
    att AS (
        SELECT a.lead_id, t.operator_id, t.requested_at, t.cancelled,
               (t.state = 'finished' AND UPPER(t.disposition) IN %(answered)s
                AND t.auto_hangup <> 'announcement'
                AND (t.talk_detected IS NOT FALSE OR t.billsec >= 1)) AS answered,
               (t.state = 'finished' AND UPPER(t.disposition) IN %(answered)s
                AND t.auto_hangup <> 'announcement'
                AND t.billsec >= %(min_sec)s) AS talked,
               CASE WHEN t.state = 'finished' AND t.auto_hangup <> 'announcement'
                    THEN t.billsec ELSE 0 END AS talk_sec
        FROM leads l
        JOIN dial_list_assignments a ON a.lead_id = l.id
        JOIN dial_list_attempts t ON t.assignment_id = a.id
    )
"""

_TOTALS_SQL = "WITH " + _LEADS_CTE + """,
    per_lead AS (
        SELECT lead_id,
               COUNT(*) FILTER (WHERE NOT cancelled) AS attempts,
               BOOL_OR(answered) AS answered,
               BOOL_OR(talked) AS talked
        FROM att GROUP BY lead_id
    )
    SELECT
        COUNT(*),
        COUNT(*) FILTER (WHERE l.iin <> ''),
        COUNT(*) FILTER (WHERE COALESCE(p.attempts, 0) > 0),
        COUNT(*) FILTER (WHERE p.answered),
        COUNT(*) FILTER (WHERE p.talked),
        COUNT(*) FILTER (WHERE l.signed_at IS NOT NULL),
        COUNT(*) FILTER (WHERE l.success_attempt_id IS NOT NULL),
        COUNT(*) FILTER (WHERE l.signed_at IS NOT NULL AND l.success_resolved_at IS NOT NULL
                           AND l.success_attempt_id IS NULL),
        COUNT(*) FILTER (WHERE l.signed_at IS NOT NULL AND l.success_resolved_at IS NOT NULL
                           AND l.success_attempt_id IS NULL AND l.signed_at < l.created_at),
        COUNT(*) FILTER (WHERE l.signed_at IS NOT NULL AND l.success_resolved_at IS NULL),
        -- «На проверке у Яндекса» с 19.11.2026 — подписали (signed_at стоит, они в signed и в успешках);
        -- здесь — только строки, которые проверка ещё не обновила. Отдельно, а не подмножеством signed:
        -- полоса «Документы» складывает эти доли в итог.
        COUNT(*) FILTER (WHERE l.signed_at IS NULL AND l.iin <> '' AND l.sign_status = 'processing'),
        COUNT(*) FILTER (WHERE l.signed_at IS NULL AND l.iin <> ''
                           AND l.sign_status IN ('unsigned', 'not_formed', 'rejected')),
        COUNT(*) FILTER (WHERE l.signed_at IS NULL AND l.iin <> '' AND l.sign_status = 'expired'),
        COUNT(*) FILTER (WHERE l.signed_at IS NULL AND l.iin <> '' AND l.sign_status = 'no_docs'),
        COUNT(*) FILTER (WHERE l.signed_at IS NULL AND l.iin <> '' AND l.sign_status = ''),
        COUNT(*) FILTER (WHERE l.status = 'excluded' AND l.signed_at IS NULL),
        COALESCE(SUM(p.attempts), 0),
        -- Ещё доступно для обзвона (владелец, 24.11.2026: «тех, по которым ещё не производился звонок и ещё не
        -- подписали, т.е. тех, кого ещё можно обзвонить, потом ждут повтора»): обзвон этому водителю ещё позвонит —
        -- не подписал (и пакет не на проверке у Яндекса), в работе (не обработан и не исключён), попытки не кончились.
        -- Не звонили — ни одного звонка; ждут повтора — звонили: не взял трубку или итог вернул его в список.
        COUNT(*) FILTER (WHERE l.signed_at IS NULL AND l.sign_status <> 'processing'
                           AND l.status IN ('new', 'in_progress') AND l.attempts_total < %(max_attempts)s
                           AND COALESCE(p.attempts, 0) = 0),
        COUNT(*) FILTER (WHERE l.signed_at IS NULL AND l.sign_status <> 'processing'
                           AND l.status IN ('new', 'in_progress') AND l.attempts_total < %(max_attempts)s
                           AND COALESCE(p.attempts, 0) > 0),
        MAX(l.sign_checked_at),
        COUNT(*) FILTER (WHERE l.iin <> '' AND l.signed_at IS NULL AND l.sign_error <> ''),
        COUNT(*) FILTER (WHERE l.iin <> '' AND l.signed_at IS NULL AND l.sign_checked_at IS NULL)
    FROM leads l
    LEFT JOIN per_lead p ON p.lead_id = l.id
"""
_TOTAL_KEYS = ("leads", "with_iin", "called", "answered", "talked", "signed", "successes", "self_signed",
               "signed_before_upload", "pending_attribution", "processing", "unsigned", "expired", "no_docs",
               "not_checked", "excluded", "attempts", "open_new", "open_retry")
# Предел попыток, если отдел его не прислал (как dial_list.service.DEFAULT_MAX_ATTEMPTS — импорта сервиса здесь нет).
DEFAULT_MAX_ATTEMPTS = 3

_BY_DAY_SQL = "WITH " + _LEADS_CTE + """
    SELECT day, SUM(attempts), SUM(talked), SUM(talk_sec), SUM(signed), SUM(successes)
    FROM (
        SELECT (requested_at AT TIME ZONE 'Asia/Almaty')::date AS day,
               COUNT(*) FILTER (WHERE NOT cancelled) AS attempts,
               COUNT(*) FILTER (WHERE talked) AS talked,
               COALESCE(SUM(talk_sec), 0) AS talk_sec,
               0 AS signed, 0 AS successes
        FROM att GROUP BY 1
        UNION ALL
        SELECT (signed_at AT TIME ZONE 'Asia/Almaty')::date, 0, 0, 0,
               COUNT(*), COUNT(*) FILTER (WHERE success_attempt_id IS NOT NULL)
        FROM leads WHERE signed_at IS NOT NULL GROUP BY 1
    ) x
    GROUP BY day ORDER BY day
"""

_OPERATORS_SQL = "WITH " + _LEADS_CTE + """,
    calls AS (
        SELECT operator_id,
               COUNT(*) FILTER (WHERE NOT cancelled) AS attempts,
               COUNT(DISTINCT lead_id) FILTER (WHERE NOT cancelled) AS leads_called,
               COUNT(*) FILTER (WHERE talked) AS talked_calls,
               COUNT(DISTINCT lead_id) FILTER (WHERE talked) AS leads_talked,
               COALESCE(SUM(talk_sec), 0) AS talk_sec
        FROM att GROUP BY operator_id
    ),
    suc AS (
        SELECT success_operator_id AS operator_id, COUNT(*) AS successes
        FROM leads WHERE success_attempt_id IS NOT NULL GROUP BY success_operator_id
    )
    SELECT COALESCE(c.operator_id, s.operator_id), COALESCE(u.name, ''),
           COALESCE(c.attempts, 0), COALESCE(c.leads_called, 0), COALESCE(c.talked_calls, 0),
           COALESCE(c.leads_talked, 0), COALESCE(c.talk_sec, 0), COALESCE(s.successes, 0)
    FROM calls c
    FULL JOIN suc s ON s.operator_id = c.operator_id
    LEFT JOIN users u ON u.id = COALESCE(c.operator_id, s.operator_id)
"""


def _pct(part, whole):
    return round(100.0 * part / whole, 1) if whole else None


def _month_end(period):
    return signing.shift_month(period, 1) - timedelta(days=1)


def department_analytics(cur, department_id, period, today=None, configured=None, max_attempts=None):
    """Дашборд базы месяца `period` (date первого дня). `today` — дата по Алматы,
    `configured` — есть ли доступ к Sapar (по умолчанию — по окружению), `max_attempts` — предел попыток
    отдела: по нему «ещё доступно для обзвона» (open_new, open_retry)."""
    today = today or datetime.now(signing.PERIOD_TZ).date()
    params = {"department_id": int(department_id), "period": period, "answered": ANSWERED_SQL,
              "min_sec": signing.SUCCESS_MIN_BILLSEC,
              "max_attempts": int(max_attempts or DEFAULT_MAX_ATTEMPTS)}

    cur.execute(_TOTALS_SQL, params)
    r = cur.fetchone() or (0,) * len(_TOTAL_KEYS) + (None, 0, 0)
    totals = {key: int(r[i] or 0) for i, key in enumerate(_TOTAL_KEYS)}
    totals["without_iin"] = totals["leads"] - totals["with_iin"]
    last_checked = r[len(_TOTAL_KEYS)]
    sign_errors, never_checked = int(r[len(_TOTAL_KEYS) + 1] or 0), int(r[len(_TOTAL_KEYS) + 2] or 0)

    cur.execute(_BY_DAY_SQL, params)
    by_day_rows = {row[0]: row for row in cur.fetchall()}
    # Ось — дни месяца базы до сегодня; дни после конца месяца добавляются, только
    # если в них что-то было (подписи догоняют базу в первые дни следующего месяца).
    # Что раньше начала месяца (подписал ещё до базы), в график не идёт — оно в итогах.
    start, end = period, min(_month_end(period), max(today, period))
    tail = [d for d in by_day_rows if d > end]
    if tail:
        end = max(tail)
    days = []
    day = start
    while day <= end:
        row = by_day_rows.get(day)
        days.append({
            "day": day.isoformat(),
            "attempts": int(row[1] or 0) if row else 0,
            "talked": int(row[2] or 0) if row else 0,
            "talk_sec": int(row[3] or 0) if row else 0,
            "signed": int(row[4] or 0) if row else 0,
            "successes": int(row[5] or 0) if row else 0,
        })
        day += timedelta(days=1)

    cur.execute(_OPERATORS_SQL, params)
    operators = []
    for row in cur.fetchall():
        if row[0] is None:
            continue
        leads_talked, successes = int(row[5] or 0), int(row[7] or 0)
        operators.append({
            "operator_id": int(row[0]), "name": row[1] or f"#{row[0]}",
            "attempts": int(row[2] or 0), "leads_called": int(row[3] or 0),
            "talked_calls": int(row[4] or 0), "leads_talked": leads_talked,
            "talk_sec": int(row[6] or 0), "successes": successes,
            "conversion": _pct(successes, leads_talked),
        })
    operators.sort(key=lambda o: (-o["successes"], -o["leads_talked"], -o["attempts"], o["name"]))

    month, year = signing.doc_month_for(period)
    in_window = signing.check_window(today)
    checked_now = in_window[0] <= period <= in_window[1]
    return {
        "totals": totals,
        "rates": {
            "called": _pct(totals["called"], totals["leads"]),
            "talked": _pct(totals["talked"], totals["called"]),
            "signed": _pct(totals["signed"], totals["with_iin"]),
            "conversion": _pct(totals["successes"], totals["talked"]),
        },
        "by_day": days,
        "operators": operators,
        "sign_check": {
            "configured": bool(sapar.configured() if configured is None else configured),
            # Проверяется ли база этого месяца сейчас: текущий и прошлый месяцы.
            "active": checked_now,
            "doc_month": date(year, month, 1).isoformat(),
            # Когда последний раз записано состояние водителя. Круг проверки (когда закончился последний и когда
            # закончится идущий — для отсчёта) дописывает сервис: он живёт в памяти проверки, а не в базе.
            "last_checked_at": last_checked.isoformat() if last_checked else None,
            "never_checked": never_checked,
            "errors": sign_errors,
            "min_billsec": signing.SUCCESS_MIN_BILLSEC,
        },
    }


# ── Автообзвон Тез КЦ (ТЗ руководителя Тез, п. 14–15; 15.10.2026) ─────────────────────────────
# Та же база одного месяца, но «цель» — водитель вышел на линию (signed_at из TEZ APP), у итогов
# есть даты (согласие выйти — due_kind 'online', перезвон — 'callback'), у попыток — автоцикл и
# просрочка постобработки, у итогов — офферы. Обработано / осталось — по статусу лида: осталось —
# ещё в работе (new / in_progress) и не вышел на линию. Номеров и ФИО водителей здесь нет.
_TEZ_CTE = """
    leads AS (
        SELECT l.id, l.status, l.signed_at, l.created_at, l.success_attempt_id, l.success_operator_id,
               l.promised_online_at
        FROM dial_list_leads l
        WHERE l.department_id = %(department_id)s AND l.period = %(period)s
          AND """ + test_keys.DIAL_LIST_LEAD_NOT_TEST_SQL + """
    ),
    att AS (
        SELECT a.lead_id, t.id AS attempt_id, t.operator_id, t.requested_at, t.cancelled, t.auto,
               t.wrapup_expired_at, t.outcome_id, t.outcome_subtype_id, t.outcome_at, t.phone_ended_at,
               COALESCE(o.due_kind, '') AS due_kind,
               (t.state = 'finished' AND UPPER(t.disposition) IN %(answered)s
                AND t.auto_hangup <> 'announcement'
                AND (t.talk_detected IS NOT FALSE OR t.billsec >= 1)) AS answered,
               (t.state = 'finished' AND UPPER(t.disposition) IN %(answered)s
                AND t.auto_hangup <> 'announcement'
                AND t.billsec >= %(min_sec)s) AS talked,
               CASE WHEN t.state = 'finished' AND t.auto_hangup <> 'announcement'
                    THEN t.billsec ELSE 0 END AS talk_sec
        FROM leads l
        JOIN dial_list_assignments a ON a.lead_id = l.id
        JOIN dial_list_attempts t ON t.assignment_id = a.id
        LEFT JOIN dial_list_outcomes o ON o.id = t.outcome_id
    )
"""

_TEZ_TOTALS_SQL = "WITH " + _TEZ_CTE + """,
    per_lead AS (
        SELECT lead_id,
               COUNT(*) FILTER (WHERE NOT cancelled) AS attempts,
               COUNT(*) FILTER (WHERE auto AND NOT cancelled) AS auto_attempts,
               BOOL_OR(answered) AS answered,
               BOOL_OR(talked) AS talked,
               BOOL_OR(due_kind = 'online') AS agreed,
               BOOL_OR(due_kind = 'callback') AS callback,
               COUNT(*) FILTER (WHERE wrapup_expired_at IS NOT NULL) AS wrapup_expired
        FROM att GROUP BY lead_id
    )
    SELECT
        COUNT(*),
        COUNT(*) FILTER (WHERE l.signed_at IS NOT NULL AND l.signed_at <= l.created_at),
        COUNT(*) FILTER (WHERE COALESCE(p.attempts, 0) > 0),
        COUNT(*) FILTER (WHERE p.answered),
        COUNT(*) FILTER (WHERE p.talked),
        COUNT(*) FILTER (WHERE p.agreed),
        COUNT(*) FILTER (WHERE p.callback),
        COUNT(*) FILTER (WHERE l.signed_at IS NOT NULL AND l.signed_at > l.created_at),
        COUNT(*) FILTER (WHERE l.success_attempt_id IS NOT NULL),
        COUNT(*) FILTER (WHERE l.promised_online_at IS NOT NULL AND l.promised_online_at < CURRENT_TIMESTAMP
                           AND l.signed_at IS NULL),
        COUNT(*) FILTER (WHERE l.status IN ('new', 'in_progress') AND l.signed_at IS NULL),
        COUNT(*) FILTER (WHERE l.status = 'excluded' AND l.signed_at IS NULL),
        COALESCE(SUM(p.attempts), 0),
        COALESCE(SUM(p.auto_attempts), 0),
        COALESCE(SUM(p.wrapup_expired), 0)
    FROM leads l
    LEFT JOIN per_lead p ON p.lead_id = l.id
"""
_TEZ_TOTAL_KEYS = ("leads", "online_at_upload", "called", "answered", "talked", "agreements", "callbacks",
                   "went_online", "successes", "promised_not_online", "remaining", "excluded", "attempts",
                   "auto_attempts", "wrapup_expired")

# Итог водителя — итог его ПОСЛЕДНЕГО звонка, как у фильтра журнала по итогу (last_outcome — у
# последней попытки): число в строке равно числу водителей, которых откроет нажатие на неё. Последний
# звонок без итога (недозвон после «Перезвонить») — водителя в разбивке нет, как и в журнале.
_TEZ_OUTCOMES_SQL = "WITH " + _TEZ_CTE + """,
    last AS (
        SELECT DISTINCT ON (lead_id) lead_id, outcome_id, outcome_subtype_id
        FROM att
        ORDER BY lead_id, requested_at DESC
    )
    SELECT o.id, o.name, o.color, s.id, s.name, COUNT(*)
    FROM last
    JOIN dial_list_outcomes o ON o.id = last.outcome_id
    LEFT JOIN dial_list_outcome_subtypes s ON s.id = last.outcome_subtype_id
    GROUP BY o.id, o.name, o.color, o.position, s.id, s.name, s.position
    ORDER BY o.position, s.position NULLS FIRST
"""

_TEZ_BY_DAY_SQL = "WITH " + _TEZ_CTE + """
    SELECT day, SUM(attempts), SUM(talked), SUM(agreements), SUM(went_online), SUM(successes)
    FROM (
        SELECT (requested_at AT TIME ZONE 'Asia/Almaty')::date AS day,
               COUNT(*) FILTER (WHERE NOT cancelled) AS attempts,
               COUNT(*) FILTER (WHERE talked) AS talked,
               COUNT(*) FILTER (WHERE due_kind = 'online') AS agreements,
               0 AS went_online, 0 AS successes
        FROM att GROUP BY 1
        UNION ALL
        SELECT (signed_at AT TIME ZONE 'Asia/Almaty')::date, 0, 0, 0,
               COUNT(*), COUNT(*) FILTER (WHERE success_attempt_id IS NOT NULL)
        FROM leads WHERE signed_at IS NOT NULL AND signed_at > created_at GROUP BY 1
    ) x
    GROUP BY day ORDER BY day
"""

# Постобработка оператора — от конца разговора до итога; итог, сохранённый ещё во время
# разговора, — ноль. Больше часа — не постобработка (итог поставили на следующий день).
_TEZ_OPERATORS_SQL = "WITH " + _TEZ_CTE + """,
    calls AS (
        SELECT operator_id,
               COUNT(*) FILTER (WHERE NOT cancelled) AS attempts,
               COUNT(*) FILTER (WHERE auto AND NOT cancelled) AS auto_attempts,
               COUNT(DISTINCT lead_id) FILTER (WHERE NOT cancelled) AS leads_called,
               COUNT(DISTINCT lead_id) FILTER (WHERE talked) AS leads_talked,
               COALESCE(SUM(talk_sec), 0) AS talk_sec,
               COUNT(*) FILTER (WHERE due_kind = 'online') AS agreements,
               COUNT(*) FILTER (WHERE due_kind = 'callback') AS callbacks,
               COUNT(*) FILTER (WHERE wrapup_expired_at IS NOT NULL) AS wrapup_expired,
               AVG(GREATEST(0, EXTRACT(EPOCH FROM (outcome_at - phone_ended_at))))
                   FILTER (WHERE outcome_at IS NOT NULL AND phone_ended_at IS NOT NULL
                             AND outcome_at < phone_ended_at + INTERVAL '1 hour') AS avg_wrapup
        FROM att GROUP BY operator_id
    ),
    suc AS (
        SELECT success_operator_id AS operator_id, COUNT(*) AS successes
        FROM leads WHERE success_attempt_id IS NOT NULL GROUP BY success_operator_id
    )
    SELECT COALESCE(c.operator_id, s.operator_id), COALESCE(u.name, ''),
           COALESCE(c.attempts, 0), COALESCE(c.auto_attempts, 0), COALESCE(c.leads_called, 0),
           COALESCE(c.leads_talked, 0), COALESCE(c.talk_sec, 0), COALESCE(c.agreements, 0),
           COALESCE(c.callbacks, 0), COALESCE(c.wrapup_expired, 0), c.avg_wrapup, COALESCE(s.successes, 0)
    FROM calls c
    FULL JOIN suc s ON s.operator_id = c.operator_id
    LEFT JOIN users u ON u.id = COALESCE(c.operator_id, s.operator_id)
"""

# Офферы: сколько раз предлагали, сколько из этих звонков кончились согласием выйти на линию и
# сколько водителей, которым его предлагали, вышли после разговора (успешка).
_TEZ_OFFERS_SQL = "WITH " + _TEZ_CTE + """,
    ao AS (
        SELECT x.offer_id, att.lead_id, att.due_kind
        FROM att JOIN dial_list_attempt_offers x ON x.attempt_id = att.attempt_id
    )
    SELECT o.id, o.title, o.is_active,
           COUNT(ao.offer_id),
           COUNT(*) FILTER (WHERE ao.due_kind = 'online'),
           COUNT(DISTINCT ao.lead_id) FILTER (WHERE l.success_attempt_id IS NOT NULL)
    FROM dial_list_offers o
    LEFT JOIN ao ON ao.offer_id = o.id
    LEFT JOIN leads l ON l.id = ao.lead_id
    WHERE o.department_id = %(department_id)s
    GROUP BY o.id, o.title, o.is_active, o.position
    ORDER BY o.is_active DESC, o.position
"""

_TEZ_WA_SQL = """
    SELECT COUNT(*) FILTER (WHERE w.status = 'sent'), COUNT(*) FILTER (WHERE w.status = 'failed')
    FROM dial_list_wa_messages w
    JOIN dial_list_leads l ON l.id = w.lead_id
    WHERE l.department_id = %(department_id)s AND l.period = %(period)s
"""


def tez_department_analytics(cur, department_id, period, today=None, sqls=None, extra=None):
    """Дашборд базы месяца автообзвона на движке Тез («Активация водителей»): totals, rates, by_outcome, by_day,
    operators, offers, whatsapp. Номеров и ФИО водителей нет — числа и имена операторов. sqls/extra — запросы и их
    параметры другого разреза (tez_month_analytics: Тез КЦ по месяцу событий)."""
    today = today or datetime.now(signing.PERIOD_TZ).date()
    sqls = sqls or _TEZ_SQL_BY_BASE
    params = {"department_id": int(department_id), "period": period, "answered": ANSWERED_SQL,
              "min_sec": signing.SUCCESS_MIN_BILLSEC}
    params.update(extra or {})

    cur.execute(sqls["totals"], params)
    r = cur.fetchone() or (0,) * len(_TEZ_TOTAL_KEYS)
    totals = {key: int(r[i] or 0) for i, key in enumerate(_TEZ_TOTAL_KEYS)}
    totals["processed"] = totals["leads"] - totals["remaining"]
    cur.execute(sqls["wa"], params)
    w = cur.fetchone() or (0, 0)
    totals["wa_sent"] = int(w[0] or 0)

    cur.execute(sqls["outcomes"], params)
    by_outcome, index = [], {}
    for oid, name, color, sid, sname, count in cur.fetchall():
        key = str(oid)
        if key not in index:
            index[key] = {"outcome_id": key, "name": name or "", "color": color or "#8E8E93", "count": 0,
                          "subtypes": []}
            by_outcome.append(index[key])
        entry = index[key]
        entry["count"] += int(count or 0)
        if sid is not None:
            entry["subtypes"].append({"id": str(sid), "name": sname or "", "count": int(count or 0)})

    cur.execute(sqls["by_day"], params)
    by_day_rows = {row[0]: row for row in cur.fetchall()}
    start, end = period, min(_month_end(period), max(today, period))
    tail = [d for d in by_day_rows if d > end]
    if tail:
        end = max(tail)
    days, day = [], start
    while day <= end:
        row = by_day_rows.get(day)
        days.append({"day": day.isoformat(),
                     "attempts": int(row[1] or 0) if row else 0,
                     "talked": int(row[2] or 0) if row else 0,
                     "agreements": int(row[3] or 0) if row else 0,
                     "went_online": int(row[4] or 0) if row else 0,
                     "successes": int(row[5] or 0) if row else 0})
        day += timedelta(days=1)

    cur.execute(sqls["operators"], params)
    operators = []
    for row in cur.fetchall():
        if row[0] is None:
            continue
        leads_talked, successes = int(row[5] or 0), int(row[11] or 0)
        operators.append({
            "operator_id": int(row[0]), "name": row[1] or f"#{row[0]}",
            "attempts": int(row[2] or 0), "auto_attempts": int(row[3] or 0), "leads_called": int(row[4] or 0),
            "talked": leads_talked, "talk_sec": int(row[6] or 0), "agreements": int(row[7] or 0),
            "callbacks": int(row[8] or 0), "wrapup_expired": int(row[9] or 0),
            "avg_wrapup_sec": int(round(float(row[10]))) if row[10] is not None else None,
            "successes": successes, "conversion": _pct(successes, leads_talked),
        })
    operators.sort(key=lambda o: (-o["successes"], -o["agreements"], -o["talked"], -o["attempts"], o["name"]))

    cur.execute(sqls["offers"], params)
    offers = [{"offer_id": str(row[0]), "title": row[1] or "", "is_active": bool(row[2]),
               "offered": int(row[3] or 0), "agreements": int(row[4] or 0), "successes": int(row[5] or 0)}
              for row in cur.fetchall()]

    return {
        "profile": "tez",
        "totals": totals,
        "rates": {
            "called": _pct(totals["called"], totals["leads"]),
            "talked": _pct(totals["talked"], totals["called"]),
            "conversion": _pct(totals["successes"], totals["talked"]),
            "agreement": _pct(totals["agreements"], totals["talked"]),
            "processed": _pct(totals["processed"], totals["leads"]),
        },
        "by_outcome": by_outcome,
        "by_day": days,
        "operators": operators,
        "offers": offers,
        "whatsapp": {"sent": totals["wa_sent"], "failed": int(w[1] or 0)},
        "min_billsec": signing.SUCCESS_MIN_BILLSEC,
    }


# ── Тез КЦ по месяцу событий (владелец, 12.12.2026) ──────────────────────────────────────────────
# «Вообще нужно убрать закрепление базы за какой либо месяц»: база Тез одна, и «Аналитика» за месяц — что за этот
# месяц случилось с её водителями, когда бы их ни загрузили. Раньше она считала базу месяца загрузки: ноябрьская база
# в декабре показывала только ноябрьские выходы, а вкладка «Успешки» за декабрь — декабрьские (99 против 89, 11.12).
#   Объём                      — водители, загруженные до конца месяца;
#   звонки, разговоры, согласия, перезвоны, офферы, просрочки — по звонкам месяца;
#   итоги                      — водители, которым звонили в месяце, по итогу их последнего звонка (как журнал с
#                                отбором «Дата звонка» за месяц: число в строке = строкам журнала);
#   вышли на линию, успешки    — по первому заказу в месяце (signed_at), после загрузки;
#   уже работали при загрузке  — загруженные в этом месяце, у кого заказ был до загрузки;
#   обещали и не вышли         — срок выхода в месяце уже прошёл, а водитель не вышел;
#   осталось                   — сколько из этих водителей ещё в обзвоне сейчас.
# «Загружен» у водителя — начало его круга: возврат в обзвон повторной загрузкой (returned_at, 14.12.2026) или первая
# загрузка; выход на линию прошлого круга возвращённого водителя — из истории (dial_list_lead_cycles), месяцы до
# возврата от него не меняются.
_TEZ_MONTH_CTE = """
    leads AS (
        SELECT l.id, l.status, l.signed_at, COALESCE(l.returned_at, l.created_at) AS created_at,
               l.success_attempt_id, l.success_operator_id, l.promised_online_at
        FROM dial_list_leads l
        WHERE l.department_id = %(department_id)s AND l.created_at < %(end)s
          AND """ + test_keys.DIAL_LIST_LEAD_NOT_TEST_SQL + """
    ),
    att AS (
        SELECT a.lead_id, t.id AS attempt_id, t.operator_id, t.requested_at, t.cancelled, t.auto,
               t.wrapup_expired_at, t.outcome_id, t.outcome_subtype_id, t.outcome_at, t.phone_ended_at,
               COALESCE(o.due_kind, '') AS due_kind,
               (t.state = 'finished' AND UPPER(t.disposition) IN %(answered)s
                AND t.auto_hangup <> 'announcement'
                AND (t.talk_detected IS NOT FALSE OR t.billsec >= 1)) AS answered,
               (t.state = 'finished' AND UPPER(t.disposition) IN %(answered)s
                AND t.auto_hangup <> 'announcement'
                AND t.billsec >= %(min_sec)s) AS talked,
               CASE WHEN t.state = 'finished' AND t.auto_hangup <> 'announcement'
                    THEN t.billsec ELSE 0 END AS talk_sec
        FROM leads l
        JOIN dial_list_assignments a ON a.lead_id = l.id
        JOIN dial_list_attempts t ON t.assignment_id = a.id
        LEFT JOIN dial_list_outcomes o ON o.id = t.outcome_id
        WHERE t.requested_at >= %(start)s AND t.requested_at < %(end)s
    ),
    went AS (
        SELECT l.id, l.signed_at, l.success_attempt_id, l.success_operator_id
        FROM leads l
        WHERE l.signed_at >= %(start)s AND l.signed_at < %(end)s AND l.signed_at > l.created_at
        UNION ALL
        SELECT c.lead_id, c.signed_at, c.success_attempt_id, c.success_operator_id
        FROM dial_list_lead_cycles c
        JOIN leads l ON l.id = c.lead_id
        WHERE c.signed_at >= %(start)s AND c.signed_at < %(end)s AND c.signed_at > c.started_at
    )
"""

_TEZ_MONTH_TOTALS_SQL = "WITH " + _TEZ_MONTH_CTE + """,
    per_lead AS (
        SELECT lead_id,
               COUNT(*) FILTER (WHERE NOT cancelled) AS attempts,
               COUNT(*) FILTER (WHERE auto AND NOT cancelled) AS auto_attempts,
               BOOL_OR(answered) AS answered,
               BOOL_OR(talked) AS talked,
               BOOL_OR(due_kind = 'online') AS agreed,
               BOOL_OR(due_kind = 'callback') AS callback,
               COUNT(*) FILTER (WHERE wrapup_expired_at IS NOT NULL) AS wrapup_expired
        FROM att GROUP BY lead_id
    )
    SELECT
        COUNT(*),
        COUNT(*) FILTER (WHERE l.created_at >= %(start)s AND l.signed_at IS NOT NULL AND l.signed_at <= l.created_at),
        COUNT(*) FILTER (WHERE COALESCE(p.attempts, 0) > 0),
        COUNT(*) FILTER (WHERE p.answered),
        COUNT(*) FILTER (WHERE p.talked),
        COUNT(*) FILTER (WHERE p.agreed),
        COUNT(*) FILTER (WHERE p.callback),
        (SELECT COUNT(*) FROM went),
        (SELECT COUNT(*) FROM went WHERE success_attempt_id IS NOT NULL),
        COUNT(*) FILTER (WHERE l.promised_online_at >= %(start)s
                           AND l.promised_online_at < LEAST(%(end)s, CURRENT_TIMESTAMP)
                           AND l.signed_at IS NULL),
        COUNT(*) FILTER (WHERE l.status IN ('new', 'in_progress') AND l.signed_at IS NULL),
        COUNT(*) FILTER (WHERE l.status = 'excluded' AND l.signed_at IS NULL),
        COALESCE(SUM(p.attempts), 0),
        COALESCE(SUM(p.auto_attempts), 0),
        COALESCE(SUM(p.wrapup_expired), 0)
    FROM leads l
    LEFT JOIN per_lead p ON p.lead_id = l.id
"""

# Итог водителя — итог его ПОСЛЕДНЕГО звонка вообще (как у фильтра журнала по итогу), у водителей, которым звонили
# в месяце: журнал с этим итогом и «Датой звонка» за месяц показывает ровно столько же строк.
_TEZ_MONTH_OUTCOMES_SQL = "WITH " + _TEZ_MONTH_CTE + """,
    last AS (
        SELECT DISTINCT ON (a.lead_id) a.lead_id, t.outcome_id, t.outcome_subtype_id
        FROM dial_list_assignments a
        JOIN dial_list_attempts t ON t.assignment_id = a.id
        WHERE a.lead_id IN (SELECT DISTINCT lead_id FROM att)
        ORDER BY a.lead_id, t.requested_at DESC
    )
    SELECT o.id, o.name, o.color, s.id, s.name, COUNT(*)
    FROM last
    JOIN dial_list_outcomes o ON o.id = last.outcome_id
    LEFT JOIN dial_list_outcome_subtypes s ON s.id = last.outcome_subtype_id
    GROUP BY o.id, o.name, o.color, o.position, s.id, s.name, s.position
    ORDER BY o.position, s.position NULLS FIRST
"""

_TEZ_MONTH_BY_DAY_SQL = "WITH " + _TEZ_MONTH_CTE + """
    SELECT day, SUM(attempts), SUM(talked), SUM(agreements), SUM(went_online), SUM(successes)
    FROM (
        SELECT (requested_at AT TIME ZONE 'Asia/Almaty')::date AS day,
               COUNT(*) FILTER (WHERE NOT cancelled) AS attempts,
               COUNT(*) FILTER (WHERE talked) AS talked,
               COUNT(*) FILTER (WHERE due_kind = 'online') AS agreements,
               0 AS went_online, 0 AS successes
        FROM att GROUP BY 1
        UNION ALL
        SELECT (signed_at AT TIME ZONE 'Asia/Almaty')::date, 0, 0, 0,
               COUNT(*), COUNT(*) FILTER (WHERE success_attempt_id IS NOT NULL)
        FROM went GROUP BY 1
    ) x
    GROUP BY day ORDER BY day
"""

_TEZ_MONTH_OPERATORS_SQL = "WITH " + _TEZ_MONTH_CTE + """,
    calls AS (
        SELECT operator_id,
               COUNT(*) FILTER (WHERE NOT cancelled) AS attempts,
               COUNT(*) FILTER (WHERE auto AND NOT cancelled) AS auto_attempts,
               COUNT(DISTINCT lead_id) FILTER (WHERE NOT cancelled) AS leads_called,
               COUNT(DISTINCT lead_id) FILTER (WHERE talked) AS leads_talked,
               COALESCE(SUM(talk_sec), 0) AS talk_sec,
               COUNT(*) FILTER (WHERE due_kind = 'online') AS agreements,
               COUNT(*) FILTER (WHERE due_kind = 'callback') AS callbacks,
               COUNT(*) FILTER (WHERE wrapup_expired_at IS NOT NULL) AS wrapup_expired,
               AVG(GREATEST(0, EXTRACT(EPOCH FROM (outcome_at - phone_ended_at))))
                   FILTER (WHERE outcome_at IS NOT NULL AND phone_ended_at IS NOT NULL
                             AND outcome_at < phone_ended_at + INTERVAL '1 hour') AS avg_wrapup
        FROM att GROUP BY operator_id
    ),
    suc AS (
        SELECT success_operator_id AS operator_id, COUNT(*) AS successes
        FROM went WHERE success_attempt_id IS NOT NULL GROUP BY success_operator_id
    )
    SELECT COALESCE(c.operator_id, s.operator_id), COALESCE(u.name, ''),
           COALESCE(c.attempts, 0), COALESCE(c.auto_attempts, 0), COALESCE(c.leads_called, 0),
           COALESCE(c.leads_talked, 0), COALESCE(c.talk_sec, 0), COALESCE(c.agreements, 0),
           COALESCE(c.callbacks, 0), COALESCE(c.wrapup_expired, 0), c.avg_wrapup, COALESCE(s.successes, 0)
    FROM calls c
    FULL JOIN suc s ON s.operator_id = c.operator_id
    LEFT JOIN users u ON u.id = COALESCE(c.operator_id, s.operator_id)
"""

# Офферы месяца: предложили в звонках месяца, из них — с согласием выйти; вышли — водители с оффером в месяце, у
# которых успешка в этом же месяце.
_TEZ_MONTH_OFFERS_SQL = "WITH " + _TEZ_MONTH_CTE + """,
    ao AS (
        SELECT x.offer_id, att.lead_id, att.due_kind
        FROM att JOIN dial_list_attempt_offers x ON x.attempt_id = att.attempt_id
    )
    SELECT o.id, o.title, o.is_active,
           COUNT(ao.offer_id),
           COUNT(*) FILTER (WHERE ao.due_kind = 'online'),
           COUNT(DISTINCT ao.lead_id) FILTER (WHERE EXISTS (SELECT 1 FROM went w WHERE w.id = ao.lead_id
                                                                AND w.success_attempt_id IS NOT NULL))
    FROM dial_list_offers o
    LEFT JOIN ao ON ao.offer_id = o.id
    WHERE o.department_id = %(department_id)s
    GROUP BY o.id, o.title, o.is_active, o.position
    ORDER BY o.is_active DESC, o.position
"""

_TEZ_MONTH_WA_SQL = """
    SELECT COUNT(*) FILTER (WHERE w.status = 'sent'), COUNT(*) FILTER (WHERE w.status = 'failed')
    FROM dial_list_wa_messages w
    JOIN dial_list_leads l ON l.id = w.lead_id
    WHERE l.department_id = %(department_id)s AND w.created_at >= %(start)s AND w.created_at < %(end)s
"""

_TEZ_SQL_BY_BASE = {"totals": _TEZ_TOTALS_SQL, "wa": _TEZ_WA_SQL, "outcomes": _TEZ_OUTCOMES_SQL,
                    "by_day": _TEZ_BY_DAY_SQL, "operators": _TEZ_OPERATORS_SQL, "offers": _TEZ_OFFERS_SQL}
_TEZ_SQL_BY_MONTH = {"totals": _TEZ_MONTH_TOTALS_SQL, "wa": _TEZ_MONTH_WA_SQL, "outcomes": _TEZ_MONTH_OUTCOMES_SQL,
                     "by_day": _TEZ_MONTH_BY_DAY_SQL, "operators": _TEZ_MONTH_OPERATORS_SQL,
                     "offers": _TEZ_MONTH_OFFERS_SQL}


def month_bounds(month):
    """Месяц (date первого дня) → границы [начало, начало следующего) моментами по Алматы."""
    start = datetime.combine(month, datetime.min.time(), tzinfo=signing.PERIOD_TZ)
    end = datetime.combine(signing.shift_month(month, 1), datetime.min.time(), tzinfo=signing.PERIOD_TZ)
    return start, end


def tez_month_analytics(cur, department_id, month, today=None):
    """Дашборд Тез КЦ за календарный месяц `month` (date первого дня) по всей базе отдела — к месяцу база не привязана
    (12.12.2026). Вид ответа — как у tez_department_analytics; by_month=True."""
    start, end = month_bounds(month)
    data = tez_department_analytics(cur, department_id, month, today=today, sqls=_TEZ_SQL_BY_MONTH,
                                    extra={"start": start, "end": end})
    data["by_month"] = True
    return data


# ── «Активация водителей» (СЗоВ, 26.11.2026): вторая цель — провайдер ЭДО Sapar ──────────────────────
# Поверх дашборда Тез (цель — добрал поездки): сколько водителей базы месяца на Sapar сейчас, сколько перевели
# (проверка увидела переход — sapar_at), сколько из них засчитано операторам (sapar_attempt_id) и по операторам.
# Тестовые номера — мимо, как у дашборда.
_ACTIVATION_SAPAR_SQL = """
    SELECT COUNT(*) FILTER (WHERE lower(l.edm_provider) = 'sapar'),
           COUNT(*) FILTER (WHERE l.sapar_at IS NOT NULL),
           COUNT(*) FILTER (WHERE l.sapar_attempt_id IS NOT NULL),
           COUNT(*) FILTER (WHERE l.edm_source IN ('card', 'none')),
           COUNT(*) FILTER (WHERE l.trip_checked_at IS NOT NULL)
    FROM dial_list_leads l
    WHERE l.department_id = %(department_id)s AND l.period = %(period)s
      AND """ + test_keys.DIAL_LIST_LEAD_NOT_TEST_SQL + """
"""

_ACTIVATION_SAPAR_OPERATORS_SQL = """
    SELECT l.sapar_operator_id, COUNT(*)
    FROM dial_list_leads l
    WHERE l.department_id = %(department_id)s AND l.period = %(period)s AND l.sapar_attempt_id IS NOT NULL
      AND """ + test_keys.DIAL_LIST_LEAD_NOT_TEST_SQL + """
    GROUP BY l.sapar_operator_id
"""


# Итоги по целям звонка (вкладки итогов «Активации», владелец 27.11.2026): по каждой неглавной вкладке — сколько раз
# выбран каждый итог и его тип в звонках водителей базы месяца. Главная вкладка — итог самой попытки, его считает
# основной дашборд (outcomes).
_ACTIVATION_GROUP_OUTCOMES_SQL = """
    SELECT ao.group_key, o.id, o.name, o.color, o.position, COALESCE(s.name, ''), COUNT(*)
    FROM dial_list_attempt_outcomes ao
    JOIN dial_list_attempts t ON t.id = ao.attempt_id
    JOIN dial_list_assignments a ON a.id = t.assignment_id
    JOIN dial_list_leads l ON l.id = a.lead_id
    JOIN dial_list_outcomes o ON o.id = ao.outcome_id
    LEFT JOIN dial_list_outcome_subtypes s ON s.id = ao.outcome_subtype_id
    WHERE l.department_id = %(department_id)s AND l.period = %(period)s
      AND """ + test_keys.DIAL_LIST_LEAD_NOT_TEST_SQL + """
    GROUP BY ao.group_key, o.id, o.name, o.color, o.position, s.name
    ORDER BY o.position, o.name, s.name
"""


def activation_groups(cur, department_id, period, groups):
    """Блок «итоги по целям» к дашборду «Активации»: {outcome_groups: [{key, name, total, items: [{id, name, color,
    count, subtypes: [{name, count}]}]}]} — по неглавным вкладкам отдела в их порядке; вкладок нет — []. Выключенная
    вкладка (05.12.2026) — только если по ней в месяце есть итоги: история остаётся, пустая карточка — нет."""
    extra = [g for g in (groups or [])[1:]]
    if not extra:
        return {"outcome_groups": []}
    cur.execute(_ACTIVATION_GROUP_OUTCOMES_SQL, {"department_id": int(department_id), "period": period})
    by_group = {g["key"]: {"key": g["key"], "name": g["name"], "total": 0, "items": {}} for g in extra}
    for key, outcome_id, name, color, _position, subtype, count in cur.fetchall():
        group = by_group.get(key)
        if group is None:
            continue
        item = group["items"].setdefault(str(outcome_id), {"id": str(outcome_id), "name": name or "",
                                                           "color": color or "#8E8E93", "count": 0, "subtypes": []})
        item["count"] += int(count or 0)
        group["total"] += int(count or 0)
        if subtype:
            item["subtypes"].append({"name": subtype, "count": int(count or 0)})
    result = []
    for g in extra:
        group = by_group[g["key"]]
        if g.get("enabled", True) is False and not group["total"]:
            continue
        result.append({"key": group["key"], "name": group["name"], "total": group["total"],
                       "items": list(group["items"].values())})
    return {"outcome_groups": result}


def activation_sapar(cur, department_id, period):
    """Блок Sapar к дашборду «Активации водителей»: {sapar: {on_sapar, switched, successes, provider_checked,
    trips_checked}, sapar_by_operator: {operator_id: успешек}}."""
    params = {"department_id": int(department_id), "period": period}
    cur.execute(_ACTIVATION_SAPAR_SQL, params)
    r = cur.fetchone() or (0,) * 5
    cur.execute(_ACTIVATION_SAPAR_OPERATORS_SQL, params)
    by_operator = {str(row[0]): int(row[1] or 0) for row in cur.fetchall() if row[0] is not None}
    return {"sapar": {"on_sapar": int(r[0] or 0), "switched": int(r[1] or 0), "successes": int(r[2] or 0),
                      "provider_checked": int(r[3] or 0), "trips_checked": int(r[4] or 0)},
            "sapar_by_operator": by_operator}


# ── Воронка ОП Тез (задача #407 Алчинбаевой Анель, 03.11.2026) ─────────────────────────────────
# База → уже зарегистрированы → состоялся диалог → зарегистрировались после контакта → вышли к
# заказам, по городам; выбор месяца базы, файла загрузки, периода звонков и города; отдельно —
# причины отказа. Каждый водитель — один раз в каждом показателе.
#
# Считается по БАЗЕ УСПЕШЕК (tez_leads — вкладка «Успешки», бывшая «База лидов и успешки» «Учёта
# часов»), а не по базе автообзвона: ОП Тез работает её обычными звонками Binotel, а база
# автообзвона у Тез КЦ пустая (владелец 06.11.2026). Звонки — зеркало Binotel tez_lead_calls по
# правилам «Обзвонено» и «Дозвонились» вкладки «Успешки» (db.get_tez_lead_funnel): исходящие
# операторов ОП, окно месяца базы — последние 7 дней прошлого месяца и весь месяц
# (tez.op_leads.call_window_for_period). Файл, загруженный в «Базу водителей» раздела, зеркало
# кладёт и в базу успешек — воронка видит и его.
#
#   уже зарегистрированы  аккаунт в TEZ APP создан раньше ПЕРВОГО звонка оператора ОП водителю с
#                   начала окна («до начала обзвона» в ТЗ; недозвон — тоже звонок); кому ещё не
#                   звонили — у кого аккаунт уже есть. Свойство базы: от периода звонков не зависит;
#   диалог          исходящий звонок оператора ОП не короче 10 с (is_qualifying) в выбранные дни;
#                   без дней — в окне месяца базы, и тогда число совпадает с «Дозвонились»;
#   зарегистрировались после контакта — аккаунт создан позже ПЕРВОГО диалога водителя;
#   вышли к заказам первый заказ месяца базы, заказ месяца доработки (перенос) или начало последней
#                   завершённой поездки позже первого диалога: поездка до контакта в результат не
#                   идёт, и ранее работавшие, и новые;
#   конверсии       зарегистрировались после (вышли к заказам) ÷ диалог × 100; нет диалогов — 0, а
#                   не ошибка деления.
#
# Регистрация и последняя поездка — ответ TEZ APP (поля с 04.11.2026); их сохраняет сверка успешек
# (db.save_tez_first_orders — ночью и кнопкой «Сверить сейчас»). Водитель, о котором TEZ APP ещё не
# ответил (account_checked_at), не учтён ни в регистрации, ни в поездках после диалога; сколько
# таких — tez_unchecked: сайт предупреждает, а не показывает молча ноль.
#
# Итоги звонков (27.11.2026: Анель — «в воронке не хватает показателей по итогам диалога: согласен,
# подумает, отказ…», «согласия и отказы как основные показатели отдельно»; владелец — «всё, что в
# настройках итогов звонка добавлено, всё должно быть выведено»). Итог ставят в карточке водителя
# iCORE Phone при обзвоне через раздел, у звонков Binotel мимо обзвона итога нет. Итог водителя базы —
# его ПОСЛЕДНИЙ итог в выбранные дни среди попыток автообзвона отдела (по номеру), водитель считается
# один раз. Выводятся ВСЕ включённые итоги из «Настройки» → «Итоги», в их порядке, и с нулём;
# выключенный — только если по нему есть водители (история). Доля — от всех водителей с итогом.
#
# Отказ — итог, название которого начинается с «Отказ»; причина — его тип. Согласие — итог с датой
# выхода на линию (тот же признак, что у «Согласились» дашборда автообзвона; но там водитель — согласившийся
# хоть раз за месяц, а здесь — по последнему итогу, и числа расходятся) или названный «Согласен…». Отказы и их
# причины считаются из тех же последних итогов: «Отказ» в итогах и сумма причин отказа на экране
# совпадают (до 27.11.2026 причины брались по последнему ОТКАЗУ водителя — отказавший, а потом
# согласившийся оставался и в отказах). Город — колонка «город» файла базы; без неё — «не указан».

FUNNEL_CITY_NONE = "__none__"  # город фильтра «не указан»
# Итог-отказ и итог-согласие узнаём в Python, а не LIKE в SQL: lower() и ILIKE по кириллице зависят
# от локали кластера (в C-локали «Отказ» не опускается) — правило не должно от неё зависеть.
REFUSAL_NAME_PREFIX = "отказ"
AGREEMENT_NAME_PREFIX = "соглас"
# Итог с датой «когда выйдет на линию» (service.DUE_ONLINE): «Согласен выйти на линию» стартового набора Тез.
AGREEMENT_DUE_KIND = "online"
OUTCOME_KIND_REFUSAL = "refusal"
OUTCOME_KIND_AGREEMENT = "agreement"
OUTCOME_COLOR_DEFAULT = "#8E8E93"
# Выбор месяца базы: столько последних месяцев.
FUNNEL_MONTHS_LIMIT = 24


def is_refusal_outcome(name):
    """Итог — отказ: название начинается с «Отказ» (без учёта регистра и пробелов по краям)."""
    return str(name or "").strip().lower().startswith(REFUSAL_NAME_PREFIX)


def is_agreement_outcome(name, due_kind=""):
    """Итог — согласие: с датой выхода на линию или назван «Согласен…» (без учёта регистра). Отказ —
    никогда не согласие, как бы его ни настроили."""
    if is_refusal_outcome(name):
        return False
    return str(due_kind or "") == AGREEMENT_DUE_KIND or str(name or "").strip().lower().startswith(AGREEMENT_NAME_PREFIX)


def outcome_kind(name, due_kind=""):
    """'refusal' | 'agreement' | '' — чем итог считается в главных показателях воронки."""
    if is_refusal_outcome(name):
        return OUTCOME_KIND_REFUSAL
    if is_agreement_outcome(name, due_kind):
        return OUTCOME_KIND_AGREEMENT
    return ""


_TEZ_LEAD_NOT_TEST_SQL = test_keys.sql_not_test("l.phone_norm", digits=True)

_FUNNEL_LEADS_CTE = """
    leads AS (
        SELECT l.id, l.phone_norm, l.city, lower(btrim(l.city)) AS city_key, l.registered_at,
               l.last_order_at, l.month_first_order_at, l.carry_first_order_at, l.account_checked_at
        FROM tez_leads l
        WHERE l.year = %(year)s AND l.month = %(month)s
          AND """ + _TEZ_LEAD_NOT_TEST_SQL + """
          {lead_filters}
    )
"""

# Попытка ОП — как «Обзвонено» вкладки «Успешки»: исходящий, оператор отдела продаж определён
# (звонки ТП и линии на тот же номер работой ОП не считаются).
_OP_CALL_SQL = "c.call_type = 1 AND c.operator_id IS NOT NULL"

_FUNNEL_SQL = "WITH " + _FUNNEL_LEADS_CTE + """,
    calls AS (
        SELECT l.id AS lead_id, MIN(c.started_at) AS first_at
        FROM leads l
        JOIN tez_lead_calls c ON c.phone_norm = l.phone_norm
        WHERE """ + _OP_CALL_SQL + """ AND c.started_at >= %(window_from)s
        GROUP BY l.id
    ),
    dialogs AS (
        SELECT l.id AS lead_id, MIN(c.started_at) AS first_at
        FROM leads l
        JOIN tez_lead_calls c ON c.phone_norm = l.phone_norm
        WHERE """ + _OP_CALL_SQL + """ AND c.is_qualifying
          AND c.started_at >= %(dialog_from)s AND c.started_at < %(dialog_to)s
        GROUP BY l.id
    )
    SELECT l.city_key, MAX(l.city), COUNT(*),
           COUNT(*) FILTER (WHERE l.registered_at < COALESCE(c.first_at, 'infinity'::timestamptz)),
           COUNT(d.lead_id),
           COUNT(*) FILTER (WHERE l.registered_at > d.first_at),
           COUNT(*) FILTER (WHERE GREATEST(l.month_first_order_at, l.carry_first_order_at, l.last_order_at)
                                  > d.first_at),
           COUNT(*) FILTER (WHERE l.account_checked_at IS NULL)
    FROM leads l
    LEFT JOIN calls c ON c.lead_id = l.id
    LEFT JOIN dialogs d ON d.lead_id = l.id
    GROUP BY l.city_key
"""

# Последний итог каждого водителя базы в выбранные дни (попытки автообзвона отдела по номеру) — и по
# нему число водителей на итог и его тип. Одним запросом: из этих же строк — итоги, отказы и причины.
_LAST_OUTCOMES_SQL = "WITH " + _FUNNEL_LEADS_CTE + """,
    last_outcome AS (
        SELECT DISTINCT ON (l.id) l.id AS lead_id, t.outcome_id, t.outcome_subtype_id
        FROM leads l
        JOIN dial_list_leads dl ON dl.department_id = %(department_id)s AND dl.phone_norm = l.phone_norm
        JOIN dial_list_assignments a ON a.lead_id = dl.id
        JOIN dial_list_attempts t ON t.assignment_id = a.id
        WHERE t.outcome_id IS NOT NULL
          AND t.requested_at >= %(dialog_from)s AND t.requested_at < %(dialog_to)s
        ORDER BY l.id, t.requested_at DESC, t.id DESC
    )
    SELECT lo.outcome_id, lo.outcome_subtype_id, s.name, COUNT(*)
    FROM last_outcome lo
    LEFT JOIN dial_list_outcome_subtypes s ON s.id = lo.outcome_subtype_id
    GROUP BY lo.outcome_id, lo.outcome_subtype_id, s.name
"""

# Итоги отдела в порядке настроек (и выключенные: история на них ссылается) и сколько у каждого
# включённых причин — без причин телефон их не спросит.
_OUTCOMES_REASONS_SQL = """
    SELECT o.id, o.name, o.is_active, COUNT(s.id) FILTER (WHERE s.is_active), o.color, o.due_kind
    FROM dial_list_outcomes o
    LEFT JOIN dial_list_outcome_subtypes s ON s.outcome_id = o.id
    WHERE o.department_id = %(department_id)s
    GROUP BY o.id, o.name, o.is_active, o.position, o.color, o.due_kind
    ORDER BY o.position, o.created_at
"""

# Выбор фильтров: города базы (с учётом файла, но не города), живые загрузки месяца, месяцы базы.
_FUNNEL_CITIES_SQL = """
    SELECT lower(btrim(l.city)), MAX(l.city), COUNT(*)
    FROM tez_leads l
    WHERE l.year = %(year)s AND l.month = %(month)s
      AND """ + _TEZ_LEAD_NOT_TEST_SQL + """
      {batch_filter}
    GROUP BY 1
"""

_FUNNEL_BATCHES_SQL = """
    SELECT id, file_name, created_at, rows_total
    FROM tez_lead_batches
    WHERE year = %(year)s AND month = %(month)s AND deleted_at IS NULL
    ORDER BY created_at DESC
"""

_FUNNEL_MONTHS_SQL = """
    SELECT l.year, l.month, COUNT(*)
    FROM tez_leads l
    WHERE """ + _TEZ_LEAD_NOT_TEST_SQL + """
    GROUP BY l.year, l.month
    ORDER BY l.year DESC, l.month DESC
    LIMIT %(months_limit)s
"""

_BATCH_FILTER = "AND (l.first_batch_id = %(batch_id)s::uuid OR l.last_batch_id = %(batch_id)s::uuid)"


def _pct0(part, whole):
    """Доля в процентах; нет знаменателя — 0 (задача #407: «при отсутствии диалогов — 0%»)."""
    return round(100.0 * part / whole, 1) if whole else 0.0


def _day_start(day):
    """Полночь дня по Алматы — граница периода звонков считается здесь, а не в SQL."""
    return datetime.combine(day, time.min, tzinfo=signing.PERIOD_TZ)


def _city_order(row):
    # Сначала крупные города; «не указан» — в конце, как в отчёте о подписании.
    return (row["city"] == "", -row["base"], row["city"].lower())


def _subtype_order(entry):
    # По убыванию количества; «без причины» при равенстве — последней.
    return (-entry["count"], entry["id"] is None, entry["name"].lower())


def _funnel_outcomes(catalog, rows):
    """Итоги звонков воронки. catalog — итоги отдела в порядке настроек (_OUTCOMES_REASONS_SQL), rows —
    (итог, тип, имя типа, водителей) последних итогов (_LAST_OUTCOMES_SQL). Каждый включённый итог — и с
    нулём, выключенный — только если по нему есть водители. Итог, которого нет в списке отдела (чужой),
    не считается вовсе: сумма строк = total, доли сходятся в 100 %."""
    used = {}
    for outcome_id, subtype_id, subtype_name, count in rows:
        if outcome_id is None:
            continue
        entry = used.setdefault(str(outcome_id), {"count": 0, "subtypes": []})
        count = int(count or 0)
        entry["count"] += count
        entry["subtypes"].append({"id": str(subtype_id) if subtype_id else None,
                                  "name": (subtype_name or "") if subtype_id else "", "count": count})
    items = []
    for outcome_id, name, active, _reasons, color, due_kind in catalog:
        entry = used.get(str(outcome_id), {"count": 0, "subtypes": []})
        if not active and not entry["count"]:
            continue
        color = str(color or "")
        items.append({
            "outcome_id": str(outcome_id), "name": name or "",
            "color": color if re.fullmatch(r"#[0-9A-Fa-f]{6}", color) else OUTCOME_COLOR_DEFAULT,
            "kind": outcome_kind(name, due_kind), "is_active": bool(active), "count": entry["count"],
            "subtypes": sorted(entry["subtypes"], key=_subtype_order),
        })
    total = sum(item["count"] for item in items)
    for item in items:
        item["share"] = _pct0(item["count"], total)
        for subtype in item["subtypes"]:
            subtype["share"] = _pct0(subtype["count"], total)
    return {
        "total": total,
        "agreements": sum(i["count"] for i in items if i["kind"] == OUTCOME_KIND_AGREEMENT),
        "refusals": sum(i["count"] for i in items if i["kind"] == OUTCOME_KIND_REFUSAL),
        "items": items,
    }


def _refusal_reasons(items):
    """Причины отказа — типы итогов-отказов из тех же последних итогов: сумма причин = «Отказ» в итогах.
    Отказ без причины (телефон до причин) — строка «без причины»; у нескольких итогов-отказов одна такая.
    Доля — от всех отказов."""
    merged = {}
    for item in items:
        if item["kind"] != OUTCOME_KIND_REFUSAL:
            continue
        for subtype in item["subtypes"]:
            reason = merged.setdefault(subtype["id"], {"subtype_id": subtype["id"], "name": subtype["name"], "count": 0})
            reason["count"] += subtype["count"]
    reasons = list(merged.values())
    total = sum(r["count"] for r in reasons)
    for reason in reasons:
        reason["share"] = _pct0(reason["count"], total)
    reasons.sort(key=lambda r: (-r["count"], r["subtype_id"] is None, r["name"].lower()))
    return reasons


def tez_funnel(cur, department_id, period, batch_id=None, date_from=None, date_to=None, city=None):
    """Воронка ОП базы успешек месяца `period` (date первого дня). department_id — отдел раздела
    (по нему — итоги-отказы автообзвона), batch_id — файл загрузки базы (uuid строкой),
    date_from/date_to — дни звонков (date, по Алматы, включительно; не заданы — окно месяца базы),
    city — ключ города (lower) или FUNNEL_CITY_NONE. Номеров и ФИО нет — только числа, города и
    названия причин."""
    from tez.op_leads import DEFAULT_MIN_BILLSEC, call_window_for_period
    window_start, window_end = call_window_for_period(period.year, period.month)
    window_from, window_to = _day_start(window_start), _day_start(window_end + timedelta(days=1))
    params = {"department_id": int(department_id), "year": period.year, "month": period.month,
              "window_from": window_from,
              "dialog_from": _day_start(date_from) if date_from else window_from,
              "dialog_to": _day_start(date_to + timedelta(days=1)) if date_to else window_to,
              "months_limit": FUNNEL_MONTHS_LIMIT}
    batch_filter, lead_filters = "", []
    if batch_id:
        params["batch_id"] = str(batch_id)
        batch_filter = _BATCH_FILTER
        lead_filters.append(_BATCH_FILTER)
    if city == FUNNEL_CITY_NONE:
        lead_filters.append("AND btrim(l.city) = ''")
    elif city:
        # Ключ города — ровно тот, что вернул этот же SQL в options.cities (lower на стороне базы):
        # опускать его ещё и в Python нельзя — в C-локали кластера кириллица ниже не опускается.
        params["city"] = str(city)
        lead_filters.append("AND lower(btrim(l.city)) = %(city)s")
    fmt = {"lead_filters": "\n          ".join(lead_filters)}

    cur.execute(_FUNNEL_SQL.format(**fmt), params)
    by_city, unchecked = [], 0
    for key, name, base, registered, dialog, registered_after, orders, not_checked in cur.fetchall():
        dialog, registered_after, orders = int(dialog or 0), int(registered_after or 0), int(orders or 0)
        unchecked += int(not_checked or 0)
        by_city.append({"city": (name or "").strip() if key else "", "key": key or FUNNEL_CITY_NONE,
                        "base": int(base or 0), "already_registered": int(registered or 0), "dialog": dialog,
                        "registered_after": registered_after, "orders_after": orders,
                        "dialog_to_registration": _pct0(registered_after, dialog),
                        "dialog_to_orders": _pct0(orders, dialog)})
    by_city.sort(key=_city_order)
    totals = {step: sum(r[step] for r in by_city)
              for step in ("base", "already_registered", "dialog", "registered_after", "orders_after")}

    cur.execute(_OUTCOMES_REASONS_SQL, params)
    catalog = cur.fetchall()
    refusal_outcomes = [{"name": name or "", "reasons": int(count or 0)}
                        for _oid, name, active, count, _color, _due in catalog if active and is_refusal_outcome(name)]
    cur.execute(_LAST_OUTCOMES_SQL.format(**fmt), params)
    outcomes = _funnel_outcomes(catalog, cur.fetchall())
    reasons = _refusal_reasons(outcomes["items"])
    refusals_total = sum(r["count"] for r in reasons)

    cur.execute(_FUNNEL_CITIES_SQL.format(batch_filter=batch_filter), params)
    cities = [{"key": key or FUNNEL_CITY_NONE, "name": (name or "").strip() if key else "", "base": int(count or 0)}
              for key, name, count in cur.fetchall()]
    cities.sort(key=lambda c: (c["name"] == "", -c["base"], c["name"].lower()))
    cur.execute(_FUNNEL_BATCHES_SQL, params)
    batches = [{"id": str(bid), "file_name": file_name or "", "rows_total": int(rows_total or 0),
                "created_at": created_at.isoformat() if created_at else None}
               for bid, file_name, created_at, rows_total in cur.fetchall()]
    cur.execute(_FUNNEL_MONTHS_SQL, params)
    months = [{"period": date(int(y), int(m), 1).isoformat(), "base": int(count or 0)} for y, m, count in cur.fetchall()]
    # Выбранный месяц есть в выборе, даже если базы за него ещё нет (текущий месяц до загрузки).
    if not any(m["period"] == period.isoformat() for m in months):
        months.append({"period": period.isoformat(), "base": 0})
        months.sort(key=lambda m: m["period"], reverse=True)

    return {
        "profile": "tez",
        "totals": totals,
        "rates": {"dialog_to_registration": _pct0(totals["registered_after"], totals["dialog"]),
                  "dialog_to_orders": _pct0(totals["orders_after"], totals["dialog"])},
        "tez_unchecked": unchecked,
        "by_city": by_city,
        "outcomes": outcomes,
        "refusals": {"total": refusals_total, "reasons": reasons, "outcomes": refusal_outcomes},
        "options": {"months": months, "cities": cities, "batches": batches},
        "filters": {"batch_id": str(batch_id) if batch_id else "", "city": city or "",
                    "date_from": date_from.isoformat() if date_from else "",
                    "date_to": date_to.isoformat() if date_to else ""},
        "call_window": {"from": window_start.isoformat(), "to": window_end.isoformat()},
        "min_billsec": DEFAULT_MIN_BILLSEC,
    }
