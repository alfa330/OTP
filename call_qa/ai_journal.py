"""Оценки ИИ в качестве оператора (задача SZOV-7).

Оценка ИИ разговора — звонка из АТС или переписки — ложится в «Журнал оценок»
(таблица calls) обычной строкой с пометкой субъекта: calls.ai_subject_kind /
calls.ai_subject_id. Тогда она входит в качество оператора тем же расчётом, что и
оценки людей (средний балл последних версий), оператор видит её в «Моих оценках»
с комментариями ИИ и оспаривает штатным запросом на переоценку (руководитель
одобряет — СВ переоценивает, отклоняет — оценка подтверждена). Устроено как
оценка «Тестирования знаний» из «Опросов» (calls.survey_response_id): в средний
балл входит, в план прослушки, ОС и нагрузку проверяющего — нет.

Настройка — у отдела отдельно для звонков и переписки (ai_qa_quality_settings):
  all  — оценки ИИ разговоров с since_date учитываются в качестве;
  none — не учитываются: строки ИИ, которых не коснулся человек, уходят из журнала.
Нет строки настройки — «none».

Правила строки ИИ:
  * разговор, который в журнале уже оценил человек (по связи со звонком АТС или
    снапшотом переписки, а также по ключу журнала), строкой ИИ не дублируется —
    итог за человеком;
  * итоговые вердикты = вердикты ИИ, поправленные модератором: разбор этого
    прогона в «ИИ-оценке» (qa_adjudication_cases, case_status = 'verified');
  * человек поверх строки ИИ (переоценка в журнале, «Случайный звонок/чат»,
    «Моя оценка» → «учитывать в качестве») — новая строка без пометки, переоценка
    строки ИИ (db.add_call_evaluation сам связывает её с ней): она последняя по
    ключу журнала (оператор, номер, месяц, дата обращения) и вытесняет оценку ИИ;
  * строку ИИ, которой коснулся человек (переоценка от неё, обратная связь, запрос
    на переоценку), синхронизация больше не меняет и не удаляет — там уже работа
    людей, а call_feedbacks удалились бы каскадом;
  * звонки, взятые в выборку по триггеру фрода (SZOV-2), не учитываются: это не
    случайная выборка, они уронили бы средний балл;
  * строка ИИ уходит из журнала только по причине правила (выключили, исключили,
    человек оценил, разговор раньше даты, триггер). Если оценку сейчас не собрать
    (шкалу поправили и «Переоценить» ещё не нажимали, сбой модели) — лежащая
    строка остаётся как была: качество за прошлые дни от этого не меняется;
  * общий комментарий строки ИИ пуст (NULL): объяснения ИИ — в комментариях
    критериев. Уникальный ключ журнала включает comment, и NULL в нём не
    сталкивается — переоценка с тем же баллом не упрётся в него;
  * created_at строки ИИ — время оценки ИИ (UTC, как у журнала), и синхронизация
    его не двигает: иначе строка ИИ стала бы последней версией поверх человека;
  * Telegram о строке ИИ не уходит, imported_calls.status не трогается (план
    прослушки и пулы «Случайного звонка» остаются прежними). Поэтому строки ИИ
    пишутся здесь, а не через db.add_call_evaluation.

Проверяющий (calls.evaluator_id обязателен) — СВ оператора, иначе глава его
отдела, иначе глава отдела настройки. На экранах строка ИИ подписана «ИИ».
"""
from __future__ import annotations

import logging
from datetime import date, datetime
from zoneinfo import ZoneInfo

from psycopg2.extras import Json

from call_evaluation import trash as call_trash

from . import config
from . import human_review as human_review_mod
from . import subjects as subjects_mod

ALMATY = ZoneInfo("Asia/Almaty")

FAMILY_CALLS = "calls"
FAMILY_CHATS = "chats"
FAMILIES = (FAMILY_CALLS, FAMILY_CHATS)

MODE_ALL = "all"
MODE_NONE = "none"
MODES = (MODE_ALL, MODE_NONE)

# Подпись проверяющего у строки ИИ на всех экранах журнала.
AI_EVALUATOR_LABEL = "ИИ"

# Замок общей синхронизации: на проде несколько процессов (api ×2, worker), и
# расписание с ручкой настройки не должны идти одновременно.
_SYNC_LOCK_KEY = (71624, 7)

# Строк журнала за одну транзакцию: длинная транзакция по calls задержала бы
# миграцию выкладки (ALTER ждёт замок) — см. заметку о простое прода.
_WRITE_BATCH = 100

# Порог длины телефона журнала (calls.phone_number VARCHAR(255)).
_PHONE_MAX = 255

# Почему оценки ИИ нет в журнале. Причины правила («не учитывается») убирают уже
# лежащую строку ИИ; причины данных («сейчас не собрать») её не трогают.
POLICY_REASONS = frozenset({"journal_call", "trigger_pick", "no_operator", "human",
                            "excluded", "disabled", "before_since"})
DATA_REASONS = frozenset({"incomplete", "no_scale", "scale_changed", "no_evaluator",
                          "no_snapshot", "no_target"})


# ── настройка ─────────────────────────────────────────────────────────────────

def family_of(subject_kind) -> str | None:
    """'calls' | 'chats' — семейство вкладки, к которому относится вид субъекта."""
    try:
        kind = subjects_mod.normalise_kind(subject_kind)
    except ValueError:
        return None
    for family, kinds in config.SUBJECT_FAMILIES.items():
        if kind in kinds:
            return family
    return None


def normalise_family(value) -> str:
    family = str(value or "").strip().lower()
    if family not in FAMILIES:
        raise ValueError("ожидается calls или chats")
    return family


def normalise_mode(value) -> str:
    mode = str(value or "").strip().lower()
    if mode not in MODES:
        raise ValueError("ожидается all или none")
    return mode


def _today() -> date:  # pragma: no cover — обёртка времени для тестов
    return datetime.now(ALMATY).date()


def _parse_date(value) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        raise ValueError("дата — ГГГГ-ММ-ДД")


def _setting_out(row) -> dict:
    if not row:
        return {"mode": MODE_NONE, "since": None, "updated_by": None,
                "updated_by_name": None, "updated_at": None}
    mode, since, updated_by, updated_by_name, updated_at = row
    return {"mode": mode if mode in MODES else MODE_NONE,
            "since": since.isoformat() if since else None,
            "updated_by": updated_by, "updated_by_name": updated_by_name,
            "updated_at": (updated_at.astimezone(ALMATY).strftime("%d.%m.%Y %H:%M")
                           if updated_at is not None else None)}


def get_settings(department) -> dict:
    """{'calls': {...}, 'chats': {...}} отдела — режим, с какой даты, кто менял."""
    department = config.normalise_department_code(department)
    conn = config.connect_ro()
    try:
        cur = conn.cursor()
        cur.execute("SET client_encoding TO 'UTF8'")
        cur.execute("""SELECT s.family, s.mode, s.since_date, s.updated_by, u.name, s.updated_at
                         FROM ai_qa_quality_settings s
                         LEFT JOIN users u ON u.id = s.updated_by
                        WHERE s.department_code = %s""", (department,))
        rows = {r[0]: r[1:] for r in cur.fetchall()}
        cur.close()
    finally:
        conn.close()
    return {family: _setting_out(rows.get(family)) for family in FAMILIES}


def save_setting(department, family, mode, since=None, *, user_id=None) -> dict:
    """Записать настройку отдела для звонков или переписки.

    «Все» без даты — с сегодняшнего дня: перенос прошлых оценок — отдельное
    решение, и молча включать его нельзя."""
    department = config.normalise_department_code(department)
    if department not in config.DEPARTMENT_CODES:
        raise ValueError("неизвестный отдел")
    family = normalise_family(family)
    mode = normalise_mode(mode)
    since_date = _parse_date(since)
    if mode == MODE_ALL and since_date is None:
        since_date = _today()
    conn = config.connect_rw()
    try:
        with conn, conn.cursor() as cur:
            cur.execute(
                """INSERT INTO ai_qa_quality_settings
                     (department_code, family, mode, since_date, updated_by, updated_at)
                   VALUES (%s, %s, %s, %s, %s, now())
                   ON CONFLICT (department_code, family) DO UPDATE SET
                     mode = EXCLUDED.mode, since_date = EXCLUDED.since_date,
                     updated_by = EXCLUDED.updated_by, updated_at = now()""",
                (department, family, mode, since_date, user_id))
    finally:
        conn.close()
    return get_settings(department)


def _all_settings(cur) -> dict:
    """{(отдел, семейство): (режим, с какой даты)} — всё, что записано."""
    cur.execute("SELECT department_code, family, mode, since_date FROM ai_qa_quality_settings")
    out = {}
    for department, family, mode, since in cur.fetchall():
        department = config.normalise_department_code(department)
        if department in config.DEPARTMENT_CODES and family in FAMILIES and mode in MODES:
            out[(department, family)] = (mode, since or _today())
    return out


def _department_of_directions(cur) -> dict:
    """{id направления: код отдела} — тем же отбором, что скоуп раздела (живая строка
    шкалы и её архивные версии). Направление вне разделов ИИ-оценки — без отдела."""
    from . import api as api_mod
    out = {}
    for code in config.DEPARTMENT_CODES:
        try:
            family = api_mod._scoped_qa_family(cur, None, department=code) or []
        except Exception:
            logging.exception("ai-journal: не удалось прочитать направления отдела %s", code)
            family = []
        for direction_id in family:
            out.setdefault(int(direction_id), code)
    return out


# ── итоговые вердикты строки ИИ ──────────────────────────────────────────────

def _live_scales(cur, direction_ids) -> dict:
    """{id направления: {"active", "criteria": [{idx, name, weight, is_critical, deficiency}]}}.

    Облегчённый load_direction: шкале строки журнала нужны только критерии, а
    чтение статей вики и указаний на каждую строку было бы впустую. Архивная
    строка, как и у load_direction, отдаёт критерии живой (канонической)."""
    ids = sorted({int(d) for d in direction_ids if d is not None})
    if not ids:
        return {}
    cur.execute("""SELECT d.id, COALESCE(live.criteria, d.criteria),
                          COALESCE(live.is_active, d.is_active)
                     FROM directions d
                     LEFT JOIN directions live
                            ON live.id = d.canonical_id AND d.canonical_id <> d.id
                    WHERE d.id = ANY(%s)""", (ids,))
    out = {}
    for direction_id, raw, active in cur.fetchall():
        criteria = []
        for i, c in enumerate(raw or []):
            c = c if isinstance(c, dict) else {}
            criteria.append({"idx": i, "name": c.get("name") or f"Критерий {i + 1}",
                             "weight": c.get("weight"),
                             "is_critical": bool(c.get("isCritical")),
                             "deficiency": c.get("deficiency")})
        out[int(direction_id)] = {"active": bool(active), "criteria": criteria}
    return out


def _corrections(cur, run_ids) -> dict:
    """{id прогона: {idx: (вердикт, причина)}} — исправления модератора («разбор»)."""
    ids = sorted({str(r) for r in run_ids if r})
    if not ids:
        return {}
    cur.execute("""SELECT DISTINCT ON (evaluation_run_id, criterion_idx)
                          evaluation_run_id::text, criterion_idx, correct_verdict, reason
                     FROM qa_adjudication_cases
                    WHERE evaluation_run_id::text = ANY(%s) AND case_status = 'verified'
                      AND criterion_idx IS NOT NULL
                    ORDER BY evaluation_run_id, criterion_idx, created_at DESC""", (ids,))
    out: dict = {}
    for run_id, idx, verdict, reason in cur.fetchall():
        out.setdefault(str(run_id), {})[int(idx)] = (verdict, reason)
    return out


def _criterion_comment(card: dict, verdict: str, correction) -> str:
    """Комментарий критерия строки ИИ: что сказал ИИ (с цитатой у замечания) или
    почему его поправил модератор."""
    if correction is not None:
        reason = str(correction[1] or "").strip()
        return ("Исправлено проверяющим: " + reason) if reason else "Исправлено проверяющим"
    text = str(card.get("comment") or "").strip()
    quote = str(card.get("evidence") or "").strip()
    if quote and verdict in human_review_mod.NEGATIVE:
        text = (text + " " if text else "") + f"Цитата: «{quote}»"
    return text


def final_verdicts(live_criteria: list, card_criteria: list, corrections: dict | None = None):
    """Вердикты и комментарии строки журнала → (scores, comments) или (None, причина).

    Позиционно по живой шкале: имена критериев карточки обязаны совпасть со шкалой
    по порядку (как в «Моей оценке» — иначе вердикты легли бы на чужие критерии).
    Вердикт ИИ переводится кнопками журнала (human_review.verdict_from_ai);
    «Ожидает» у непроверяемого критерия (system_api/manual) — «Н/П»: и балл ИИ, и
    журнал засчитывают его полным весом. «Ожидает» у критерия транскрипта — модель
    не ответила, оценка неполная (у неё и балла ИИ нет). Исправление модератора
    по критерию (разбор прогона) заменяет вердикт ИИ."""
    corrections = corrections or {}
    cards = {c.get("idx"): c for c in (card_criteria or []) if isinstance(c, dict)}
    if not live_criteria or len(cards) != len(live_criteria) or any(
            str((cards.get(c["idx"]) or {}).get("name") or "") != str(c.get("name") or "")
            for c in live_criteria):
        return None, "scale_changed"
    scores, comments = [], []
    for criterion in live_criteria:
        card = cards[criterion["idx"]]
        correction = corrections.get(criterion["idx"])
        verdict = None
        if correction is not None:
            try:
                verdict = human_review_mod.normalise_verdict(correction[0])
            except ValueError:
                verdict = None
            if verdict is not None:
                verdict = human_review_mod.verdict_from_ai(criterion, verdict)
        if verdict is None:
            correction = None
            ai = card.get("ai")
            if ai == "Pending":
                if card.get("source") == "transcript":
                    return None, "incomplete"
                verdict = human_review_mod.NOT_APPLICABLE
            else:
                verdict = human_review_mod.verdict_from_ai(criterion, ai)
        if verdict is None:
            return None, "incomplete"
        scores.append(verdict)
        comments.append(_criterion_comment(card, verdict, correction))
    return scores, comments


# ── реквизиты строки журнала ─────────────────────────────────────────────────

def _local_iso(value) -> str | None:
    """Момент → наивное ISO по Алматы (формат appeal_date журнала)."""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if getattr(value, "tzinfo", None) is not None:
        value = value.astimezone(ALMATY).replace(tzinfo=None)
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    return f"{value.isoformat()}T00:00:00"


def _chat_phone(contact_phone, contact_name, key) -> str:
    phone = (str(contact_phone or "").strip() or str(contact_name or "").strip()
             or f"chat_{key}")
    return phone[:_PHONE_MAX]


def target_from_fields(kind: str, fields: dict) -> dict:
    """Реквизиты строки журнала по виду субъекта — РОВНО те, что ставит журналу
    «Моя оценка» из карточки (bot_schedule2._ai_qa_journal_target берёт их здесь же):
    тогда оценка человека поверх строки ИИ ложится тем же ключом журнала.

    imported_call — строка АТС: месяц и номер её, дата обращения = datetime_raw
    в UTC без зоны (по ней add_call_evaluation находит звонок АТС), запись и
    сторона завершения тоже её. Переписка — снапшот: дата обращения — начало
    эпизода (Syntony/Wazzup/ChatApp), иначе начало заявки Chat2Desk, иначе день."""
    kind = subjects_mod.normalise_kind(kind)
    operator_id = fields.get("operator_id")
    if operator_id is None:
        raise ValueError("разговор не привязан к сотруднику портала")
    if kind == config.SUBJECT_IMPORTED_CALL:
        appeal = fields.get("appeal_date")
        if not appeal or not fields.get("month"):
            raise ValueError("у звонка из АТС нет даты")
        return {"operator_id": int(operator_id),
                "phone_number": (str(fields.get("phone_number") or "").strip() or "—")[:_PHONE_MAX],
                "month": str(fields["month"]), "appeal_date": str(appeal),
                "audio_path": fields.get("audio_path"),
                "call_end_party": fields.get("call_end_party"),
                "imported_call_id": int(fields["id"]), "c2d_snapshot_id": None}
    if kind in config.CHAT_SUBJECT_KINDS:
        snapshot_id = fields.get("snapshot_id")
        if snapshot_id is None:
            raise ValueError("у переписки нет снапшота")
        appeal = (_local_iso(fields.get("started_at"))
                  or _local_iso(fields.get("request_start"))
                  or _local_iso(fields.get("day")))
        if not appeal:
            raise ValueError("у переписки нет даты начала")
        key = fields.get("key") or fields.get("id")
        return {"operator_id": int(operator_id),
                "phone_number": _chat_phone(fields.get("contact_phone"),
                                            fields.get("contact_name"), key),
                "month": appeal[:7], "appeal_date": appeal, "audio_path": None,
                "call_end_party": None, "imported_call_id": None,
                "c2d_snapshot_id": int(snapshot_id)}
    raise ValueError("у звонка журнала строки ИИ не бывает")


def _c2d_request_start(cur, request_id):
    if not request_id:
        return None
    cur.execute("SELECT request_start FROM c2d_requests WHERE request_id = %s", (request_id,))
    row = cur.fetchone()
    return row[0] if row else None


def journal_target(subject: dict, *, snapshot_resolver=None) -> dict:
    """Реквизиты строки журнала по загруженному субъекту (subjects.load).

    snapshot_resolver(subject) → id снапшота — для эпизодов Wazzup/ChatApp, у
    которых снапшота может ещё не быть (его снимает bot_schedule2 теми же
    функциями, что «Случайный чат»)."""
    kind = subject["kind"]
    fields = {"id": subject.get("id"), "operator_id": subject.get("operator_user_id")}
    if fields["operator_id"] is None:
        if kind == config.SUBJECT_IMPORTED_CALL:
            raise ValueError("звонок из АТС не привязан к сотруднику портала — в журнал его не положить")
        raise ValueError("переписка не привязана к сотруднику портала — в журнал её не положить")
    if kind in (config.SUBJECT_WZ_EPISODE, config.SUBJECT_CA_EPISODE):
        resolver = snapshot_resolver or _snapshot_resolver
        if resolver is None:
            raise ValueError("у переписки нет снапшота")
        fields.update({"snapshot_id": resolver(subject),
                       "started_at": subject.get("started_at"),
                       "contact_phone": subject.get("contact_phone"),
                       "contact_name": subject.get("contact_name"),
                       "key": subject.get("chat_id") or subject.get("id")})
        return target_from_fields(kind, fields)
    conn = config.connect_ro()
    try:
        cur = conn.cursor()
        cur.execute("SET client_encoding TO 'UTF8'")
        if kind == config.SUBJECT_IMPORTED_CALL:
            cur.execute("""SELECT ic.month,
                                  TO_CHAR(ic.datetime_raw AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS'),
                                  ic.phone_number, ic.audio_path, ic.call_end_party
                             FROM imported_calls ic WHERE ic.id = %s""", (int(subject["id"]),))
            row = cur.fetchone()
            if not row:
                raise ValueError("звонок из АТС не найден")
            fields.update({"month": row[0], "appeal_date": row[1], "phone_number": row[2],
                           "audio_path": row[3], "call_end_party": row[4]})
        elif kind == config.SUBJECT_C2D_SNAPSHOT:
            fields.update({"snapshot_id": int(subject["id"]),
                           "started_at": subject.get("started_at"),
                           "request_start": (None if subject.get("started_at") is not None
                                             else _c2d_request_start(cur, subject.get("request_id"))),
                           "day": subject.get("day"),
                           "contact_phone": subject.get("contact_phone"),
                           "contact_name": subject.get("contact_name"),
                           "key": subject.get("request_id") or subject.get("id")})
        cur.close()
    finally:
        conn.close()
    return target_from_fields(kind, fields)


# ── отбор: какие оценки ИИ должны быть в журнале ─────────────────────────────

# Разговор уже оценил человек в журнале — по связи со звонком АТС или снапшотом
# переписки, без сверки шкалы: оценка по «Основе» звонка обзвона — тоже оценка
# человека этого разговора, и строка ИИ того же ключа вытеснила бы её.
_HUMAN_LINK_SQL = """EXISTS (
        SELECT 1 FROM calls hc
         WHERE COALESCE(hc.is_draft, FALSE) = FALSE AND hc.ai_subject_kind IS NULL
           AND ((rc.subject_kind = 'imported_call' AND hc.imported_call_id = ic.id)
             OR (rc.subject_kind = 'c2d_snapshot' AND hc.c2d_snapshot_id = cs.id)
             OR (rc.subject_kind = 'wz_episode' AND hc.c2d_snapshot_id IN (
                    SELECT s.id FROM c2d_chat_snapshots s
                     WHERE s.source = 'wazzup' AND s.wz_channel_id = e.channel_id
                       AND s.wz_chat_id = e.chat_id AND s.episode_start = e.started_at))
             OR (rc.subject_kind = 'ca_episode' AND hc.c2d_snapshot_id IN (
                    SELECT s.id FROM c2d_chat_snapshots s
                     WHERE s.source = 'chatapp'
                       AND s.wz_channel_id = ce.license_id::text || ':' || ce.messenger_type
                       AND s.wz_chat_id = ce.chat_id AND s.episode_start = ce.started_at))))"""

# Снапшот эпизода Wazzup/ChatApp, если уже снят: строке журнала нужен снапшот.
_EPISODE_SNAPSHOT_SQL = """(CASE
        WHEN rc.subject_kind = 'wz_episode' THEN (
            SELECT s.id FROM c2d_chat_snapshots s
             WHERE s.source = 'wazzup' AND s.wz_channel_id = e.channel_id
               AND s.wz_chat_id = e.chat_id AND s.episode_start = e.started_at
             ORDER BY s.id DESC LIMIT 1)
        WHEN rc.subject_kind = 'ca_episode' THEN (
            SELECT s.id FROM c2d_chat_snapshots s
             WHERE s.source = 'chatapp'
               AND s.wz_channel_id = ce.license_id::text || ':' || ce.messenger_type
               AND s.wz_chat_id = ce.chat_id AND s.episode_start = ce.started_at
             ORDER BY s.id DESC LIMIT 1)
        WHEN rc.subject_kind = 'c2d_snapshot' THEN cs.id END)"""

_CANDIDATE_COLUMNS = (
    "subject_kind", "call_id", "evaluated_at", "criteria", "ai_score", "direction_id",
    "run_id", "operator_id", "day", "trigger_pick", "human_link",
    "ic_month", "ic_appeal", "ic_phone", "ic_audio", "ic_end_party",
    "cs_request_id", "cs_day", "cs_phone", "cs_name", "cs_episode_start", "request_start",
    "e_phone", "e_name", "e_chat", "e_started", "ce_phone", "ce_name", "ce_chat", "ce_started",
    "snapshot_id", "supervisor_id", "operator_head_id",
)


def _candidates(cur, department: str, family: str, since: date, subject=None) -> list[dict]:
    """Оценки ИИ отдела и семейства с since — что должно лежать в журнале.

    Отбор тот же, что у списков раздела (api._SUBJECT_EXISTS: разговор есть, номер
    не тестовый, оценка не исключена; скоуп — направления отдела), плюс правила
    строки журнала: не звонок журнала, есть сотрудник портала, есть балл ИИ, не
    триггер фрода. Человеческая оценка и шкала проверяются при сборке строки."""
    from . import api as api_mod
    scope_sql, scope_params = api_mod._direction_predicate(cur, None, department,
                                                           api_mod._SUBJECT_DIRECTION)
    if scope_sql is None:
        return []
    kinds = [k for k in config.SUBJECT_FAMILIES[family] if k != config.SUBJECT_CALL]
    params: list = [kinds, datetime.combine(since, datetime.min.time(), tzinfo=ALMATY)]
    subject_sql = ""
    if subject is not None:
        subject_sql = " AND rc.subject_kind = %s AND rc.call_id = %s"
        params.extend([subject[0], int(subject[1])])
    # Последняя оценка субъекта — как у списков (_LATEST_EVALUATIONS), только по
    # нужным видам и с оценки, сделанной не раньше since: разговор оценивается
    # после того, как прошёл, и прошлые прогоны давно оценённых не нужны.
    latest = f"""(SELECT DISTINCT ON (rc.subject_kind, rc.call_id)
                         rc.subject_kind, rc.call_id, rc.model, rc.created_at, rc.payload
                    FROM ai_review_cache rc
                   WHERE rc.subject_kind = ANY(%s) AND rc.created_at >= %s{subject_sql}
                   ORDER BY rc.subject_kind, rc.call_id, rc.created_at DESC) rc"""
    sql = f"""SELECT rc.subject_kind, rc.call_id, (rc.created_at AT TIME ZONE 'UTC'),
                     rc.payload->'criteria', rc.payload->>'ai_score',
                     rc.payload->>'direction_id', rc.payload->>'_evaluation_run_id',
                     {api_mod._SUBJECT_OPERATOR_ID}, {api_mod._SUBJECT_DAY},
                     {api_mod._SUBJECT_TRIGGER_PICK}, {_HUMAN_LINK_SQL},
                     ic.month, TO_CHAR(ic.datetime_raw AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS'),
                     ic.phone_number, ic.audio_path, ic.call_end_party,
                     cs.request_id, cs.day, cs.client_phone, cs.client_name, cs.episode_start,
                     (SELECT r.request_start FROM c2d_requests r WHERE r.request_id = cs.request_id),
                     e.contact_phone, e.contact_name, e.chat_id, e.started_at,
                     ce.contact_phone, ce.contact_name, ce.chat_id, ce.started_at,
                     {_EPISODE_SNAPSHOT_SQL},
                     ou.supervisor_id,
                     (SELECT dh.head_user_id FROM departments dh WHERE dh.id = ou.department_id)
                FROM {latest}
                {api_mod._SUBJECT_JOIN}
                LEFT JOIN users ou ON ou.id = {api_mod._SUBJECT_OPERATOR_ID}
               WHERE TRUE {api_mod._SUBJECT_EXISTS}{scope_sql}
                 AND {api_mod._SUBJECT_DAY} >= %s"""
    params.extend(scope_params)
    params.append(since)
    cur.execute(sql, params)
    return [dict(zip(_CANDIDATE_COLUMNS, row)) for row in cur.fetchall()]


def _fields_of(candidate: dict) -> dict:
    kind = candidate["subject_kind"]
    fields = {"id": candidate["call_id"], "operator_id": candidate["operator_id"]}
    if kind == config.SUBJECT_IMPORTED_CALL:
        fields.update({"month": candidate["ic_month"], "appeal_date": candidate["ic_appeal"],
                       "phone_number": candidate["ic_phone"], "audio_path": candidate["ic_audio"],
                       "call_end_party": candidate["ic_end_party"]})
    elif kind == config.SUBJECT_C2D_SNAPSHOT:
        fields.update({"snapshot_id": candidate["snapshot_id"],
                       "started_at": candidate["cs_episode_start"],
                       "request_start": (None if candidate["cs_episode_start"] is not None
                                         else candidate["request_start"]),
                       "day": candidate["cs_day"], "contact_phone": candidate["cs_phone"],
                       "contact_name": candidate["cs_name"],
                       "key": candidate["cs_request_id"] or candidate["call_id"]})
    elif kind == config.SUBJECT_WZ_EPISODE:
        fields.update({"snapshot_id": candidate["snapshot_id"], "started_at": candidate["e_started"],
                       "contact_phone": candidate["e_phone"], "contact_name": candidate["e_name"],
                       "key": candidate["e_chat"] or candidate["call_id"]})
    elif kind == config.SUBJECT_CA_EPISODE:
        fields.update({"snapshot_id": candidate["snapshot_id"], "started_at": candidate["ce_started"],
                       "contact_phone": candidate["ce_phone"], "contact_name": candidate["ce_name"],
                       "key": candidate["ce_chat"] or candidate["call_id"]})
    return fields


def _ai_score(value):
    try:
        return round(float(value)) if value not in (None, "", "null") else None
    except (TypeError, ValueError):
        return None


_snapshot_resolver = None


def set_snapshot_resolver(resolver) -> None:
    """Кто снимает снапшот эпизода Wazzup/ChatApp для строки журнала — bot_schedule2
    (те же функции, что «Случайный чат»). Пока не задан, такие эпизоды без готового
    снапшота пропускаются как «данных нет»."""
    global _snapshot_resolver
    _snapshot_resolver = resolver


def build_row(candidate: dict, scales: dict, corrections: dict, *, fallback_evaluator=None,
              snapshot_resolver=None):
    """Строка журнала из оценки ИИ → (row, None) или (None, причина пропуска)."""
    kind = candidate["subject_kind"]
    if kind == config.SUBJECT_CALL:
        return None, "journal_call"
    if candidate.get("trigger_pick"):
        return None, "trigger_pick"
    if candidate.get("operator_id") is None:
        return None, "no_operator"
    if candidate.get("human_link"):
        return None, "human"
    if _ai_score(candidate.get("ai_score")) is None:
        return None, "incomplete"
    try:
        direction_id = int(candidate.get("direction_id"))
    except (TypeError, ValueError):
        return None, "no_scale"
    scale = scales.get(direction_id)
    if not scale or not scale["active"]:
        return None, "scale_changed"
    run_corrections = corrections.get(str(candidate.get("run_id") or "")) or {}
    scores, comments = final_verdicts(scale["criteria"], candidate.get("criteria") or [],
                                      run_corrections)
    if scores is None:
        return None, comments
    # Балл — тот, что поставил ИИ (он же в карточке), как у оценки человека: поправили
    # в шкале только веса — прошлые оценки журнала не пересчитываются. Исправления
    # модератора меняют вердикты — тогда балл считается формулой журнала по ним.
    score = (human_review_mod.score_of(scale["criteria"], scores) if run_corrections
             else _ai_score(candidate.get("ai_score")))
    if score is None:
        return None, "incomplete"
    evaluator_id = (candidate.get("supervisor_id") or candidate.get("operator_head_id")
                    or fallback_evaluator)
    if evaluator_id is None:
        return None, "no_evaluator"
    fields = _fields_of(candidate)
    resolver = snapshot_resolver or _snapshot_resolver
    if kind in (config.SUBJECT_WZ_EPISODE, config.SUBJECT_CA_EPISODE) \
            and fields.get("snapshot_id") is None:
        if resolver is None:
            return None, "no_snapshot"
        try:
            fields["snapshot_id"] = resolver(subjects_mod.load(kind, candidate["call_id"]))
        except Exception as error:  # ретеншн удалил переписку, API не ответил
            logging.info("ai-journal: снапшот %s %s не снят: %s", kind, candidate["call_id"], error)
            return None, "no_snapshot"
    try:
        target = target_from_fields(kind, fields)
    except ValueError:
        return None, "no_target"
    return {**target, "subject_kind": kind, "subject_id": int(candidate["call_id"]),
            "evaluator_id": int(evaluator_id), "direction_id": direction_id,
            "score": float(score), "scores": scores, "criterion_comments": comments,
            "evaluated_at": candidate.get("evaluated_at")}, None


# ── запись ───────────────────────────────────────────────────────────────────

# Строка ИИ, которой коснулся человек: от неё идёт переоценка, по ней дана
# обратная связь или подан запрос на переоценку. Такую синхронизация не трогает.
_TOUCHED_SQL = """(COALESCE({a}.sv_request, FALSE)
        OR EXISTS (SELECT 1 FROM calls n WHERE n.previous_version_id = {a}.id)
        OR EXISTS (SELECT 1 FROM call_feedbacks f WHERE f.call_id = {a}.id))"""

# Над строкой ИИ — оценка человека того же разговора: по связи или ключу журнала.
_ROW_HUMAN_SQL = """EXISTS (
        SELECT 1 FROM calls h
         WHERE h.id <> {a}.id AND h.ai_subject_kind IS NULL
           AND COALESCE(h.is_draft, FALSE) = FALSE
           AND (({a}.imported_call_id IS NOT NULL AND h.imported_call_id = {a}.imported_call_id)
             OR ({a}.c2d_snapshot_id IS NOT NULL AND h.c2d_snapshot_id = {a}.c2d_snapshot_id)
             OR (h.operator_id = {a}.operator_id AND h.month = {a}.month
                 AND h.phone_number = {a}.phone_number
                 AND h.appeal_date IS NOT DISTINCT FROM {a}.appeal_date)))"""

_EXISTING_KEYS = ("id", "kind", "subject_id", "operator_id", "phone_number", "month",
                  "appeal_date", "score", "scores", "criterion_comments", "direction_id",
                  "evaluator_id", "audio_path", "imported_call_id", "c2d_snapshot_id",
                  "call_end_party", "touched", "excluded", "trigger_pick", "human", "day")


def _existing_ai_rows(cur, subject=None) -> dict:
    """{(вид, id): строка ИИ в журнале} — с признаками для правила удаления."""
    where, params = "a.ai_subject_kind IS NOT NULL", []
    if subject is not None:
        where += " AND a.ai_subject_kind = %s AND a.ai_subject_id = %s"
        params = [subject[0], int(subject[1])]
    cur.execute(f"""SELECT a.id, a.ai_subject_kind, a.ai_subject_id, a.operator_id,
                           a.phone_number, a.month,
                           TO_CHAR(a.appeal_date, 'YYYY-MM-DD"T"HH24:MI:SS'),
                           a.score, a.scores, a.criterion_comments, a.direction_id,
                           a.evaluator_id, a.audio_path, a.imported_call_id, a.c2d_snapshot_id,
                           a.call_end_party,
                           {_TOUCHED_SQL.format(a='a')},
                           EXISTS (SELECT 1 FROM ai_qa_exclusions qx
                                    WHERE qx.subject_kind = a.ai_subject_kind
                                      AND qx.call_id = a.ai_subject_id AND qx.restored_at IS NULL),
                           EXISTS (SELECT 1 FROM ai_qa_daily_samples qs
                                    WHERE qs.subject_kind = a.ai_subject_kind
                                      AND qs.subject_id = a.ai_subject_id
                                      AND qs.pick_reason = 'trigger'),
                           {_ROW_HUMAN_SQL.format(a='a')},
                           a.appeal_date::date
                      FROM calls a WHERE {where}""", params)
    out = {}
    for row in cur.fetchall():
        item = dict(zip(_EXISTING_KEYS, row))
        out[(item["kind"], int(item["subject_id"]))] = item
    return out


def removal_reason(item: dict, settings: dict, departments: dict) -> str | None:
    """Почему лежащую строку ИИ пора убрать (причина правила) — или None: оставить.

    Строку, не попавшую в план по причине данных или по неизвестной причине (сотрудника
    перевели в другой отдел, кэш оценки пропал), не трогаем: качество за прошлые дни
    не должно меняться само."""
    if item.get("excluded"):
        return "excluded"
    if item.get("trigger_pick"):
        return "trigger_pick"
    if item.get("human"):
        return "human"
    department = departments.get(item.get("direction_id"))
    family = family_of(item.get("kind"))
    if department is None or family is None:
        return None
    mode, since = settings.get((department, family), (MODE_NONE, None))
    if mode != MODE_ALL:
        return "disabled"
    if since is not None and item.get("day") is not None and item["day"] < since:
        return "before_since"
    return None


def _same_content(existing: dict, row: dict) -> bool:
    return (int(existing["operator_id"]) == row["operator_id"]
            and existing["phone_number"] == row["phone_number"]
            and existing["month"] == row["month"]
            and existing["appeal_date"] == row["appeal_date"]
            and existing["score"] is not None and float(existing["score"]) == row["score"]
            and list(existing["scores"] or []) == row["scores"]
            and list(existing["criterion_comments"] or []) == row["criterion_comments"]
            and existing["direction_id"] == row["direction_id"]
            and int(existing["evaluator_id"]) == row["evaluator_id"]
            and existing["audio_path"] == row.get("audio_path")
            and existing["imported_call_id"] == row.get("imported_call_id")
            and existing["c2d_snapshot_id"] == row.get("c2d_snapshot_id")
            and existing["call_end_party"] == row.get("call_end_party"))


def _human_key_exists(cur, row: dict) -> bool:
    """Человек уже оценил разговор под тем же ключом журнала (без связи со звонком
    или снапшотом — например, оценка старше связки). Строка ИИ того же ключа
    встала бы рядом и, будучи свежее, вытеснила бы её."""
    cur.execute("""SELECT 1 FROM calls
                    WHERE operator_id = %s AND month = %s AND phone_number = %s
                      AND appeal_date IS NOT DISTINCT FROM %s::timestamp
                      AND COALESCE(is_draft, FALSE) = FALSE AND ai_subject_kind IS NULL
                    LIMIT 1""",
                (row["operator_id"], row["month"], row["phone_number"], row["appeal_date"]))
    return cur.fetchone() is not None


def _upsert(cur, row: dict) -> str:
    """Записать строку ИИ: новая — INSERT, есть и не тронута человеком — UPDATE на
    месте (created_at не двигается). → 'inserted' | 'updated' | 'touched'."""
    cur.execute(
        f"""INSERT INTO calls (
                evaluator_id, operator_id, month, phone_number, appeal_date, score, comment,
                audio_path, is_draft, created_at, is_correction, scores, criterion_comments,
                direction_id, comment_visible_to_operator, question_resolved,
                resolved_first_contact, imported_call_id, c2d_snapshot_id, call_end_party,
                ai_subject_kind, ai_subject_id, ai_synced_at)
            VALUES (%s, %s, %s, %s, %s::timestamp, %s, NULL, %s, FALSE,
                    COALESCE(%s::timestamp, CURRENT_TIMESTAMP), FALSE, %s, %s, %s, TRUE,
                    FALSE, NULL, %s, %s, %s, %s, %s, now())
            ON CONFLICT (ai_subject_kind, ai_subject_id) WHERE ai_subject_kind IS NOT NULL
            DO UPDATE SET evaluator_id = EXCLUDED.evaluator_id,
                          operator_id = EXCLUDED.operator_id, month = EXCLUDED.month,
                          phone_number = EXCLUDED.phone_number,
                          appeal_date = EXCLUDED.appeal_date, score = EXCLUDED.score,
                          audio_path = EXCLUDED.audio_path, scores = EXCLUDED.scores,
                          criterion_comments = EXCLUDED.criterion_comments,
                          direction_id = EXCLUDED.direction_id,
                          imported_call_id = EXCLUDED.imported_call_id,
                          c2d_snapshot_id = EXCLUDED.c2d_snapshot_id,
                          call_end_party = EXCLUDED.call_end_party,
                          ai_synced_at = now()
             WHERE NOT {_TOUCHED_SQL.format(a='calls')}
            RETURNING (xmax = 0)""",
        (row["evaluator_id"], row["operator_id"], row["month"], row["phone_number"],
         row["appeal_date"], row["score"], row.get("audio_path"), row.get("evaluated_at"),
         Json(row["scores"]), Json(row["criterion_comments"]), row["direction_id"],
         row.get("imported_call_id"), row.get("c2d_snapshot_id"), row.get("call_end_party"),
         row["subject_kind"], row["subject_id"]))
    result = cur.fetchone()
    if result is None:
        return "touched"
    return "inserted" if result[0] else "updated"


def _delete_untouched(cur, ids) -> int:
    ids = [int(i) for i in ids]
    if not ids:
        return 0
    cur.execute(f"""DELETE FROM calls a
                     WHERE a.id = ANY(%s) AND a.ai_subject_kind IS NOT NULL
                       AND NOT {_TOUCHED_SQL.format(a='a')}""", (ids,))
    return cur.rowcount or 0


# ── синхронизация ────────────────────────────────────────────────────────────

def _department_head(cur, department: str):
    cur.execute("""SELECT head_user_id FROM departments
                    WHERE lower(COALESCE(code, '')) = %s AND head_user_id IS NOT NULL
                    LIMIT 1""", (department,))
    row = cur.fetchone()
    return row[0] if row else None


def _plan(cur, settings: dict, subject=None, snapshot_resolver=None):
    """Что должно лежать в журнале: {(вид, id): строка}, кого не трогать (оценку
    сейчас не собрать) и счётчики пропусков по причинам."""
    wanted, keep, skipped = {}, set(), {}
    candidates = []
    for (department, family), (mode, since) in settings.items():
        if mode != MODE_ALL:
            continue
        if subject is not None and family_of(subject[0]) != family:
            continue
        rows = _candidates(cur, department, family, since, subject=subject)
        fallback = _department_head(cur, department) if rows else None
        candidates.extend((row, fallback) for row in rows)
    if not candidates:
        return wanted, keep, skipped
    scales = _live_scales(cur, [c.get("direction_id") for c, _ in candidates
                                if str(c.get("direction_id") or "").isdigit()])
    corrections = _corrections(cur, [c.get("run_id") for c, _ in candidates])
    for candidate, fallback in candidates:
        key = (candidate["subject_kind"], int(candidate["call_id"]))
        if key in wanted:
            continue
        row, reason = build_row(candidate, scales, corrections, fallback_evaluator=fallback,
                                snapshot_resolver=snapshot_resolver)
        if row is None:
            skipped[reason] = skipped.get(reason, 0) + 1
            if reason in DATA_REASONS:
                keep.add(key)
            continue
        wanted[key] = row
    return wanted, keep, skipped


def _apply(conn, wanted: dict, keep: set, existing: dict, settings: dict, departments: dict,
           *, dry_run=False) -> dict:
    """Привести журнал к плану: вставить/обновить нужные, убрать строки ИИ, которые
    не учитываются по правилу (не тронутые человеком). Пачками по _WRITE_BATCH."""
    counts = {"inserted": 0, "updated": 0, "unchanged": 0, "deleted": 0, "touched": 0,
              "human_key": 0, "kept": 0}
    to_write = []
    for key, row in wanted.items():
        current = existing.get(key)
        if current is not None and current["touched"]:
            counts["touched"] += 1
            continue
        if current is not None and _same_content(current, row):
            counts["unchanged"] += 1
            continue
        to_write.append((key, row, current))
    to_delete, removal = [], {}
    for key, item in existing.items():
        if key in wanted or item["touched"]:
            continue
        reason = None if key in keep else removal_reason(item, settings, departments)
        if reason is None:
            counts["kept"] += 1
            continue
        to_delete.append(item["id"])
        removal[reason] = removal.get(reason, 0) + 1
    counts["removed_by"] = removal
    if dry_run:
        counts["inserted"] = sum(1 for _, _, current in to_write if current is None)
        counts["updated"] = len(to_write) - counts["inserted"]
        counts["deleted"] = len(to_delete)
        return counts
    for start in range(0, len(to_write), _WRITE_BATCH):
        with conn, conn.cursor() as cur:
            for key, row, current in to_write[start:start + _WRITE_BATCH]:
                if _human_key_exists(cur, row):
                    # Человек оценил тот же разговор тем же ключом журнала без связи
                    # со звонком или снапшотом: строке ИИ рядом не место.
                    counts["human_key"] += 1
                    if current is not None:
                        counts["deleted"] += _delete_untouched(cur, [current["id"]])
                    continue
                counts[_upsert(cur, row)] += 1
    for start in range(0, len(to_delete), _WRITE_BATCH):
        with conn, conn.cursor() as cur:
            counts["deleted"] += _delete_untouched(cur, to_delete[start:start + _WRITE_BATCH])
    return counts


def sync(*, subject=None, snapshot_resolver=None, dry_run=False) -> dict:
    """Привести строки ИИ журнала к настройкам отделов.

    subject=(вид, id) — один разговор (после новой оценки, разбора, исключения,
    возврата): без замка, затрагивает одну строку. Без subject — все отделы под
    замком в базе: второй процесс в это время ничего не делает ('busy')."""
    if subject is not None:
        subject = (subjects_mod.normalise_kind(subject[0]), int(subject[1]))
        if subject[0] == config.SUBJECT_CALL:
            return {"status": "skipped", "reason": "journal_call"}
    conn = config.connect_rw()
    locked = False
    try:
        conn.autocommit = False
        with conn.cursor() as cur:
            cur.execute("SET client_encoding TO 'UTF8'")
            if subject is None:
                cur.execute("SELECT pg_try_advisory_lock(%s, %s)", _SYNC_LOCK_KEY)
                locked = bool(cur.fetchone()[0])
                if not locked:
                    conn.rollback()
                    return {"status": "busy"}
            settings = _all_settings(cur)
            existing = _existing_ai_rows(cur, subject=subject)
            if not existing and not any(mode == MODE_ALL for mode, _ in settings.values()):
                conn.commit()
                return {"status": "success", "wanted": 0, "inserted": 0, "updated": 0,
                        "unchanged": 0, "deleted": 0, "touched": 0, "human_key": 0,
                        "kept": 0, "removed_by": {}, "skipped": {}}
            wanted, keep, skipped = _plan(cur, settings, subject=subject,
                                          snapshot_resolver=snapshot_resolver)
            # Оценку, которую руководитель удалил из журнала («Недавно удалённые» на 15 дней,
            # потом насовсем), синхронизация не возвращает: иначе удалённая оценка ИИ всплывала
            # бы обратно в качестве через 15 минут (call_evaluation/trash.py).
            removed = call_trash.removed_marks(cur)
            if removed:
                for key in [k for k, row in wanted.items() if call_trash.is_removed(removed, row, k)]:
                    wanted.pop(key)
                    skipped["head_removed"] = skipped.get("head_removed", 0) + 1
            departments = _department_of_directions(cur) if existing else {}
        conn.commit()
        counts = _apply(conn, wanted, keep, existing, settings, departments, dry_run=dry_run)
        result = {"status": "success", "wanted": len(wanted), **counts, "skipped": skipped}
        if subject is None and not dry_run:
            logging.info("ai-journal: синхронизация %s", result)
        return result
    finally:
        try:
            if locked:
                conn.rollback()
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_unlock(%s, %s)", _SYNC_LOCK_KEY)
                conn.commit()
        except Exception:
            logging.exception("ai-journal: не удалось снять замок синхронизации")
        conn.close()


def sync_subject_safely(subject_kind, call_id, *, snapshot_resolver=None) -> None:
    """Синхронизация одного разговора после его оценки — без права уронить оценку."""
    try:
        if subjects_mod.normalise_kind(subject_kind) == config.SUBJECT_CALL:
            return
        sync(subject=(subject_kind, call_id), snapshot_resolver=snapshot_resolver)
    except Exception:
        logging.exception("ai-journal: строка журнала %s %s не обновлена", subject_kind, call_id)


def stats(department) -> dict:
    """Сколько оценок ИИ отдела сейчас в журнале — по семействам и месяцам.

    «Учтено» — строка ИИ последняя версия своего ключа журнала (человек её не
    переоценил); «переоценено людьми» — над ней уже человеческая версия."""
    department = config.normalise_department_code(department)
    from . import api as api_mod
    empty = {family: {"counted": 0, "superseded": 0, "months": {}} for family in FAMILIES}
    conn = config.connect_ro()
    try:
        cur = conn.cursor()
        cur.execute("SET client_encoding TO 'UTF8'")
        scope_sql, scope_params = api_mod._direction_predicate(cur, None, department, "a.direction_id")
        if scope_sql is None:
            cur.close()
            return empty
        cur.execute(f"""SELECT a.ai_subject_kind, a.month,
                               COUNT(*) FILTER (WHERE NOT EXISTS (
                                   SELECT 1 FROM calls n
                                    WHERE n.operator_id = a.operator_id AND n.month = a.month
                                      AND n.phone_number = a.phone_number
                                      AND n.appeal_date IS NOT DISTINCT FROM a.appeal_date
                                      AND COALESCE(n.is_draft, FALSE) = FALSE
                                      AND (n.created_at, n.id) > (a.created_at, a.id))),
                               COUNT(*)
                          FROM calls a
                         WHERE a.ai_subject_kind IS NOT NULL{scope_sql}
                         GROUP BY a.ai_subject_kind, a.month""", scope_params)
        rows = cur.fetchall()
        cur.close()
    finally:
        conn.close()
    out = empty
    for kind, month, counted, total in rows:
        family = family_of(kind)
        if family is None:
            continue
        bucket = out[family]
        bucket["counted"] += int(counted or 0)
        bucket["superseded"] += int(total or 0) - int(counted or 0)
        month_bucket = bucket["months"].setdefault(month, {"counted": 0, "superseded": 0})
        month_bucket["counted"] += int(counted or 0)
        month_bucket["superseded"] += int(total or 0) - int(counted or 0)
    return out


__all__ = [
    "FAMILY_CALLS", "FAMILY_CHATS", "FAMILIES", "MODE_ALL", "MODE_NONE", "MODES",
    "AI_EVALUATOR_LABEL", "POLICY_REASONS", "DATA_REASONS", "family_of", "get_settings",
    "save_setting", "final_verdicts", "target_from_fields", "journal_target", "build_row",
    "removal_reason", "set_snapshot_resolver", "sync", "sync_subject_safely", "stats",
]
