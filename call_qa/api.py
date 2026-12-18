"""Слой данных для раздела «ИИ-оценка» (форма контракта фронтенда src/components/call_qa).
Тяжёлые операции (review_payload) запускают реальный пайплайн: GCS → Soniox → Claude."""
from __future__ import annotations
import os
import logging
import math
from collections import Counter
import re
import tempfile
import threading
import time
import uuid
from datetime import date
from concurrent.futures import ThreadPoolExecutor
from psycopg2.extras import Json

from common import call_records
from test_numbers import keys as test_keys

from . import call_end
from . import config
from . import human_review as human_review_mod
from . import speaker_roles
from . import subjects as subjects_mod
from .asr import second_pass
from .asr import soniox
from .evaluation import criteria as criteria_mod
from .evaluation import criterion_config as cc
from .evaluation import evaluator
from .evaluation import runtime_store
from .evaluation import wiki_lookup
from .evaluation.fingerprint import (RETRIEVAL_PIPELINE_VERSION, build_evaluation_fingerprint,
                                     content_hash, transcript_fingerprint)
from .review import queue as review_queue
from .review.evidence import (EvidenceValidationError, VALID_VERDICTS,
                              locate_excerpt, validate_evidence)


# ── Скоуп направлений (СВ ОП видит только свои направления) ──────────────────
# allowed_direction_ids=None — без ограничений (супер-админ / глава ОП / whitelist);
# список канонических id — только эти направления; пустой список — ничего.

def _scope_family(cur, allowed_direction_ids) -> list[int]:
    """Разворачивает канонические id направлений в семью: сами id + архивные версии
    шкалы (canonical_id -> живая строка), как config.op_direction_id_family."""
    ids = [int(x) for x in (allowed_direction_ids or [])]
    if not ids:
        return []
    cur.execute("SELECT id FROM directions WHERE id = ANY(%s) OR canonical_id = ANY(%s)",
                (ids, ids))
    family = [r[0] for r in cur.fetchall()]
    return family or ids


def _scoped_qa_family(cur, allowed_direction_ids, department=None) -> list[int]:
    """Семья направлений оцениваемых отделов, суженная до скоупа.

    `department` — код одного отдела (селектор отдела в разделе) либо None =
    все оцениваемые отделы. Раньше здесь была жёстко семья ОП, из-за чего
    «Случайный звонок» не мог выбрать звонок СЗоВ/ТЭЗ даже супер-админу."""
    family = config.ai_qa_direction_id_family(
        cur, [department] if department else None)
    if allowed_direction_ids is None:
        return family
    allowed = set(_scope_family(cur, allowed_direction_ids))
    return [i for i in family if i in allowed]


def _direction_predicate(cur, allowed_direction_ids, department, direction_expr):
    """Предикат по направлениям: скоуп пользователя ∩ выбранный в селекторе отдел.

    Возвращает (sql, params) либо (None, ()) — «показывать нечего».
    Когда не задано ни то, ни другое, предикат пустой: так раздел вёл себя всегда
    для неограниченного зрителя, и добавлять фильтр молча означало бы спрятать у
    него уже сохранённые оценки."""
    if allowed_direction_ids is None and not department:
        return "", ()
    family = _scoped_qa_family(cur, allowed_direction_ids, department=department)
    if not family:
        return None, ()
    return f" AND {direction_expr} = ANY(%s)", (family,)


# Как достать каноническое направление субъекта. У всех, кроме звонка из
# журнала, направления своего нет — оно берётся у оператора (users.direction_id),
# так же, как это делает человеческая оценка «Случайного чата»/«Случайного звонка».
_SCOPE_SQL = {
    config.SUBJECT_CALL: """SELECT COALESCE(d.canonical_id, d.id)
                              FROM calls c
                              LEFT JOIN directions d ON d.id = c.direction_id
                             WHERE c.id = %s""",
    config.SUBJECT_WZ_EPISODE: """SELECT COALESCE(d.canonical_id, d.id)
                                    FROM wazzup_episodes e
                                    LEFT JOIN users u ON u.id = e.operator_user_id
                                    LEFT JOIN directions d ON d.id = u.direction_id
                                   WHERE e.id = %s""",
    # Разговор, который принадлежит направлению, а не оператору (scope_direction_id:
    # звонки базы удалённого КЦ — «Обзвон — подписание АВР»), — по этому направлению.
    config.SUBJECT_IMPORTED_CALL: """SELECT COALESCE(d.canonical_id, d.id)
                                       FROM imported_calls ic
                                       LEFT JOIN users u ON u.id = ic.operator_id
                                       LEFT JOIN directions d
                                              ON d.id = COALESCE(ic.scope_direction_id, u.direction_id)
                                      WHERE ic.id = %s""",
    config.SUBJECT_C2D_SNAPSHOT: """SELECT COALESCE(d.canonical_id, d.id)
                                      FROM c2d_chat_snapshots s
                                      LEFT JOIN users u ON u.id = s.operator_id
                                      LEFT JOIN directions d ON d.id = u.direction_id
                                     WHERE s.id = %s AND s.source IN ('chat2desk', 'syntony')""",
    config.SUBJECT_CA_EPISODE: """SELECT COALESCE(d.canonical_id, d.id)
                                    FROM chatapp_episodes e
                                    LEFT JOIN users u ON u.id = e.operator_user_id
                                    LEFT JOIN directions d ON d.id = u.direction_id
                                   WHERE e.id = %s""",
}


def call_in_scope(call_id, allowed_direction_ids,
                  subject_kind: str = config.SUBJECT_CALL) -> bool:
    """Принадлежит ли субъект направлениям скоупа (по каноническому id направления).

    У эпизода чата своего направления нет — оно берётся у оператора, которому
    эпизод атрибутирован (так же, как в человеческой оценке «Случайного чата»)."""
    if allowed_direction_ids is None:
        return True
    try:
        call_id = int(call_id)
    except (TypeError, ValueError):
        return False
    allowed = {int(x) for x in allowed_direction_ids}
    if not allowed:
        return False
    try:
        sql = _SCOPE_SQL[subject_kind]
    except KeyError:
        # Неизвестный субъект не пропускаем «по умолчанию как звонок»: молчаливое
        # расширение скоупа — это утечка чужого отдела супервайзеру.
        raise ValueError(f"нет проверки скоупа для субъекта {subject_kind!r}")
    conn = config.connect_ro()
    try:
        cur = conn.cursor()
        cur.execute(sql, (int(call_id),))
        row = cur.fetchone(); cur.close()
    finally:
        conn.close()
    return bool(row and row[0] is not None and int(row[0]) in allowed)


def subject_direction_id(call_id, subject_kind: str = config.SUBJECT_CALL):
    """Каноническое направление субъекта (или None).

    Нужно проверке ОТДЕЛА при открытии карточки по id: у главы отдела скоуп по
    направлениям не ограничен, и без второй оси он открывал бы карточку чужого
    отдела, подставив её id в адрес."""
    try:
        sql = _SCOPE_SQL[subjects_mod.normalise_kind(subject_kind)]
    except KeyError:
        raise ValueError(f"нет проверки скоупа для субъекта {subject_kind!r}")
    try:
        call_id = int(call_id)
    except (TypeError, ValueError):
        return None
    conn = config.connect_ro()
    try:
        cur = conn.cursor()
        cur.execute(sql, (call_id,))
        row = cur.fetchone()
        cur.close()
    finally:
        conn.close()
    return int(row[0]) if row and row[0] is not None else None


def direction_in_scope(direction_id, allowed_direction_ids) -> bool:
    """Принадлежит ли направление скоупу (архивная версия шкалы сводится к канонической)."""
    if allowed_direction_ids is None:
        return True
    try:
        did = int(direction_id)
    except (TypeError, ValueError):
        return False
    allowed = {int(x) for x in allowed_direction_ids}
    if not allowed:
        return False
    if did in allowed:
        return True
    conn = config.connect_ro()
    try:
        cur = conn.cursor()
        cur.execute("SELECT COALESCE(canonical_id, id) FROM directions WHERE id = %s", (did,))
        row = cur.fetchone(); cur.close()
    finally:
        conn.close()
    return bool(row and row[0] is not None and int(row[0]) in allowed)


_QUEUE_FETCH_CAP = 3000  # верх глобальной сортировки по критичности до постраничной нарезки
QUEUE_NO_DAY = "none"    # день очереди у разговора без даты (карточка «Без даты»)
# Сводке дней потолок 3000 не годится: он режет по свежести ОЦЕНКИ, и с ежедневной
# выборкой (до 270 оценок в сутки, call_qa.daily_sample) старые дни — вместе с
# критическими разговорами — через несколько недель молча выпадали бы из очереди.
# Сводка идёт облегчённой выборкой (_CRITERIA_FOR_REASONS), и этот верх —
# страховка памяти инстанса (2 ГБ на всё приложение), а не рабочий предел: в отдел
# приходит 90–150 оценок в сутки, двадцать тысяч непроверенных — это месяцы. Дойдёт
# — в шапке очереди появится «показаны первые N».
_QUEUE_SUMMARY_CAP = 20000

# Сводке дней из критериев нужны только поля, по которым считаются причины очереди
# (review_queue.review_reasons): вердикт, источник, уверенность, критичность.
# Целиком критерии с обоснованиями и цитатами весят ~14 КБ на разговор (замер
# 01.10.2026 на проде: 8,4 МБ на 583 оценки), облегчённые — в семь раз меньше.
# Причины при этом считаются тем же Python, что у строк дня: сохранённые
# ai_evaluation_meta.review_reasons для этого не годятся — у 40 из 198 текущих
# оценок строки меты нет вовсе, и счётчик дня разошёлся бы с метками строк.
_CRITERIA_FOR_REASONS = """(CASE WHEN jsonb_typeof(rc.payload->'criteria') = 'array'
        THEN (SELECT jsonb_agg(jsonb_build_object('ai', c->'ai', 'source', c->'source',
                                                  'conf', c->'conf',
                                                  'is_critical', c->'is_critical'))
                FROM jsonb_array_elements(rc.payload->'criteria') c) END)"""

# Один субъект оценки на строку кэша: звонок из журнала, звонок из АТС,
# эпизод Wazzup/ChatApp или заявка Chat2Desk. Соединения намеренно LEFT +
# условие по subject_kind — INNER JOIN calls прятал бы всё остальное, а при
# совпадении числовых id подставлял бы чужого оператора и направление.
#
# ВАЖНО: каждый вид субъекта обязан быть перечислен здесь. Раньше вид, забытый
# в этих строках, проходил все проверки на Python и потом молча исчезал из
# очереди ревью и списка оценок — его отсекал _SUBJECT_EXISTS.
_SUBJECT_JOIN = """
                 LEFT JOIN calls c
                        ON rc.subject_kind = 'call' AND c.id = rc.call_id
                           AND c.ai_subject_kind IS NULL
                 LEFT JOIN wazzup_episodes e
                        ON rc.subject_kind = 'wz_episode' AND e.id = rc.call_id
                 LEFT JOIN imported_calls ic
                        ON rc.subject_kind = 'imported_call' AND ic.id = rc.call_id
                 LEFT JOIN c2d_chat_snapshots cs
                        ON rc.subject_kind = 'c2d_snapshot' AND cs.id = rc.call_id
                 LEFT JOIN chatapp_episodes ce
                        ON rc.subject_kind = 'ca_episode' AND ce.id = rc.call_id
                 LEFT JOIN users uc ON uc.id = c.operator_id
                 LEFT JOIN users ue ON ue.id = e.operator_user_id
                 LEFT JOIN users ui ON ui.id = ic.operator_id
                 LEFT JOIN users us ON us.id = cs.operator_id
                 LEFT JOIN users ua ON ua.id = ce.operator_user_id
                 LEFT JOIN directions d
                        ON d.id = COALESCE(c.direction_id, ue.direction_id,
                                           ic.scope_direction_id, ui.direction_id,
                                           us.direction_id, ua.direction_id)
                 LEFT JOIN directions dq ON dq.id = ic.qa_direction_id
"""
# Номер разговора по виду субъекта — чтобы разговоры с номерами «Реестра тестовых
# номеров» (test_numbers) не попадали ни в один список, счётчик и сводку раздела.
# Алиасы те же, что у _SUBJECT_JOIN и _RAW_BENCHMARK_SQL. У звонка журнала номер —
# свободный текст, у остальных — цифры; у заявки Chat2Desk клиента WhatsApp с
# идентификатором «[wa_…] KZ.…» номер лежит в assigned_phone исходного обращения.
_SUBJECT_PHONE_KEYS = (
    test_keys.sql_key('c.phone_number'),
    test_keys.sql_digits_key(test_keys.wazzup_phone_sql('e')),
    test_keys.sql_key("COALESCE(NULLIF(ic.phone_normalized, ''), ic.phone_number)"),
    test_keys.sql_digits_key('cs.client_phone'),
    test_keys.sql_digits_key('(SELECT r.assigned_phone FROM c2d_requests r'
                             ' WHERE r.request_id = cs.request_id)'),
    test_keys.sql_digits_key('ce.contact_phone'),
)
_SUBJECT_NOT_TEST = test_keys.sql_not_test_keys(*_SUBJECT_PHONE_KEYS)


def _not_excluded_sql(kind_expr: str = "rc.subject_kind", id_expr: str = "rc.call_id") -> str:
    """Субъект не исключён кнопкой «Исключить оценку» (call_qa.exclusions).

    Исключённый разговор уходит из раздела целиком — из очереди, списков,
    «Обзора» и «Сводки» — тем же местом, что номера «Реестра тестовых номеров»:
    условие стоит внутри _SUBJECT_EXISTS, и выборка, собранная на нём, не может
    его забыть. Опора — частичный уникальный индекс uq_ai_qa_exclusions_active."""
    return (f"NOT EXISTS (SELECT 1 FROM ai_qa_exclusions qx"
            f" WHERE qx.subject_kind = {kind_expr} AND qx.call_id = {id_expr}"
            f" AND qx.restored_at IS NULL)")


_SUBJECT_NOT_EXCLUDED = _not_excluded_sql()
# Субъект существует и не тестовый — без условия об исключении. Отдельно нужен
# списку исключённых: он строится тем же отбором, но по исключённым.
_SUBJECT_PRESENT = (" AND (c.id IS NOT NULL OR e.id IS NOT NULL OR ic.id IS NOT NULL"
                    " OR cs.id IS NOT NULL OR ce.id IS NOT NULL)"
                    " AND " + _SUBJECT_NOT_TEST)
_SUBJECT_EXISTS = _SUBJECT_PRESENT + " AND " + _SUBJECT_NOT_EXCLUDED
# Разговор взят в выборку по триггеру фрода (звонки удалённого КЦ, SZOV-2), а не
# случайно. Такие идут сверх N случайных и в цифры сводки, «обычно» и периода не
# входят: случайная выборка остаётся честной, а короткие подозрительные звонки не
# роняют средний балл направления. Строка выборки у субъекта одна (UNIQUE), и
# случайный выбор записывается раньше триггерного — «trigger» значит «только по нему».
_SUBJECT_TRIGGER_PICK = ("EXISTS (SELECT 1 FROM ai_qa_daily_samples qs"
                         " WHERE qs.subject_kind = rc.subject_kind AND qs.subject_id = rc.call_id"
                         " AND qs.pick_reason = 'trigger')")
_SUBJECT_NOT_TRIGGER_PICK = "NOT " + _SUBJECT_TRIGGER_PICK
# Направление субъекта — по нему считаются отдел и скоуп зрителя. Обычно это
# направление оператора; у звонка из АТС, который принадлежит направлению, а не
# человеку (imported_calls.scope_direction_id — звонки базы удалённого КЦ: звонят
# фронт-офисы, удалённые операторы и СЗоВ, а разговор — работа «Обзвона — подписания
# АВР», задача SZOV-2), — направление разговора.
_SUBJECT_DIRECTION = ("COALESCE(c.direction_id, ue.direction_id, ic.scope_direction_id,"
                      " ui.direction_id, us.direction_id, ua.direction_id)")
# Направление ШКАЛЫ субъекта — для фильтра «Направление», подписей и пометки
# «устарела». Отличается от _SUBJECT_DIRECTION только у звонка из АТС со своей
# шкалой (imported_calls.qa_direction_id, звонки обзвона): оператор там остаётся в
# основном направлении. Скоуп и отдел по-прежнему считаются по _SUBJECT_DIRECTION —
# иначе СВ «Основы» потерял бы звонки своих операторов (в его скоупе шкалы нет).
# Чатовая карта ТЭЗ сюда не входит: её поверх кладёт subjects.scale_direction_id.
#
# Разговор, который ИИ уже оценивал, остаётся на шкале своей оценки и после перевода
# сотрудника (subjects.scale_direction_id, владелец 18.12.2026): направление оценки —
# rc.payload->>'direction_id' (проекция последнего прогона; на проде 18.12 совпала с
# ним у всех 18 942 строк). Подставляется, только когда оно разошлось со шкалой по
# сотруднику (_SUBJECT_MOVED_DIRECTION): у переписки ТЭЗ оценка всегда по «ТП чат»
# при сотруднике на «ТП линия», и фильтр «ТП линия» с подписью линии не должны
# меняться. Выражения требуют rc с payload (ai_review_cache или _LATEST_EVALUATIONS) —
# поэтому они не в _SUBJECT_JOIN: тот же JOIN стоит и над разборами (rc без payload).
def _chat_map_sql(direction_sql: str) -> str:
    """Чатовая карта (config.CHAT_CRITERIA_DIRECTION_MAP) на SQL — для переписки,
    как subjects.criteria_direction_id; у звонков направление как есть."""
    pairs = sorted((int(a), int(b)) for a, b in config.CHAT_CRITERIA_DIRECTION_MAP.items())
    if not pairs:
        return direction_sql
    kinds = ", ".join(f"'{kind}'" for kind in config.CHAT_SUBJECT_KINDS)
    whens = " ".join(f"WHEN {a} THEN {b}" for a, b in pairs)
    return (f"(CASE WHEN rc.subject_kind IN ({kinds})"
            f" THEN (CASE {direction_sql} {whens} ELSE {direction_sql} END)"
            f" ELSE {direction_sql} END)")


_SUBJECT_EVALUATED_DIRECTION = ("(CASE WHEN rc.subject_kind <> 'call'"
                                " AND jsonb_typeof(rc.payload->'direction_id') = 'number'"
                                " THEN (rc.payload->>'direction_id')::int END)")
_SUBJECT_MOVED_DIRECTION = (f"(CASE WHEN {_SUBJECT_EVALUATED_DIRECTION}"
                            f" IS DISTINCT FROM {_chat_map_sql(_SUBJECT_DIRECTION)}"
                            f" THEN {_SUBJECT_EVALUATED_DIRECTION} END)")
_SUBJECT_SCALE_DIRECTION = ("COALESCE(ic.qa_direction_id, " + _SUBJECT_MOVED_DIRECTION + ","
                            " c.direction_id, ue.direction_id,"
                            " ic.scope_direction_id, ui.direction_id, us.direction_id,"
                            " ua.direction_id)")
# Подпись направления в строках и днях списков — по шкале, по которой оценён разговор:
# без неё критерии обзвона стояли бы под подписью «Основа», а прежние разговоры
# переведённого сотрудника — под его новым направлением.
_SUBJECT_DIRECTION_NAME = ("COALESCE(dq.name, (SELECT dv.name FROM directions dv"
                           f" WHERE dv.id = {_SUBJECT_MOVED_DIRECTION}), d.name)")
# У звонка из АТС оператор может быть не привязан к учётной записи — тогда
# остаётся только имя из АТС (так же поступает выборка random_call).
_SUBJECT_OPERATOR = ("COALESCE(uc.name, ue.name, COALESCE(ui.name, ic.operator_name),"
                     " COALESCE(us.name, cs.c2d_operator_name), ua.name)")
# Балл человека у субъекта, которого в журнале может не быть вовсе. У звонка из
# АТС оценка появляется позже и связывается через calls.imported_call_id — тогда
# в очереди сразу видно расхождение ИИ и человека; у переписки СЗоВ/ТЭЗ связь
# идёт через снапшот. NULL здесь значит «человек ещё не оценивал», и фронт это
# уже умеет показывать (так ведут себя эпизоды Верификаторов с самого начала).
# У звонка из АТС со своей шкалой в расчёт идёт только строка журнала той же
# шкалы (subjects.journal_same_scale_sql): балл по «Основе» рядом с баллом ИИ по
# шкале обзвона сравнивал бы несравнимое. И у любого субъекта, кроме звонка
# журнала, — только оценка по тем же критериям, что у оценки ИИ рядом
# (subjects.same_criteria_sql): после правки шкалы и «Переоценить» прежняя оценка
# человека относится к другой версии шкалы.
def _human_same_criteria(direction: str) -> str:
    return subjects_mod.same_criteria_sql(direction, "rc.payload->'criteria'")


# Строки журнала с пометкой ИИ (calls.ai_subject_kind, SZOV-7 — call_qa/ai_journal.py)
# — это сама оценка ИИ, перенесённая в качество: «баллом человека» они не бывают,
# иначе согласие ИИ↔человек считалось бы с самим собой. Переоценка такой строки
# человеком — строка без пометки, она человеческая.
_SUBJECT_HUMAN_SCORE = """COALESCE(c.score,
                 (SELECT hc.score FROM calls hc
                   WHERE rc.subject_kind = 'imported_call' AND hc.imported_call_id = ic.id
                     AND COALESCE(hc.is_draft, FALSE) = FALSE AND hc.ai_subject_kind IS NULL
                     AND """ + subjects_mod.journal_same_scale_sql("hc", "ic") + """
                     AND """ + _human_same_criteria("hc.direction_id") + """
                   ORDER BY hc.created_at DESC LIMIT 1),
                 (SELECT hc.score FROM calls hc
                   WHERE rc.subject_kind = 'c2d_snapshot' AND hc.c2d_snapshot_id = cs.id
                     AND COALESCE(hc.is_draft, FALSE) = FALSE AND hc.ai_subject_kind IS NULL
                     AND """ + _human_same_criteria("hc.direction_id") + """
                   ORDER BY hc.created_at DESC LIMIT 1),
                 (SELECT hc.score FROM c2d_chat_snapshots s
                   JOIN calls hc ON hc.c2d_snapshot_id = s.id
                  WHERE rc.subject_kind = 'wz_episode' AND s.source = 'wazzup'
                    AND s.wz_channel_id = e.channel_id AND s.wz_chat_id = e.chat_id
                    AND s.episode_start = e.started_at
                    AND COALESCE(hc.is_draft, FALSE) = FALSE AND hc.ai_subject_kind IS NULL
                    AND """ + _human_same_criteria("hc.direction_id") + """
                  ORDER BY hc.created_at DESC LIMIT 1),
                 (SELECT hc.score FROM c2d_chat_snapshots s
                   JOIN calls hc ON hc.c2d_snapshot_id = s.id
                  WHERE rc.subject_kind = 'ca_episode' AND s.source = 'chatapp'
                    AND s.wz_channel_id = ce.license_id::text || ':' || ce.messenger_type
                    AND s.wz_chat_id = ce.chat_id AND s.episode_start = ce.started_at
                    AND COALESCE(hc.is_draft, FALSE) = FALSE AND hc.ai_subject_kind IS NULL
                    AND """ + _human_same_criteria("hc.direction_id") + """
                  ORDER BY hc.created_at DESC LIMIT 1),
                 (SELECT hr.score FROM ai_human_reviews hr
                   WHERE hr.subject_kind = rc.subject_kind AND hr.call_id = rc.call_id
                     AND hr.score IS NOT NULL
                     AND """ + _human_same_criteria("hr.direction_id") + """
                   ORDER BY hr.updated_at DESC LIMIT 1))"""
# Последняя ветка COALESCE — «Моя оценка» из карточки (ai_human_reviews), полная,
# но не отправленная в журнал: человек оценил разговор целиком, и в списках это
# такая же оценка человека рядом с баллом ИИ. Строка журнала, если она есть,
# старше по приоритету — она и есть качество сотрудника.


# ── Время на экране: всегда Алматы ────────────────────────────────────────────
#
# Сервер и база живут в UTC (тот же разбор, что у ночных падений CI), а смотрят
# на раздел из Алматы — это UTC+5. Пока перевода не было, звонок, оценённый
# восемь минут назад, показывался «пять часов назад»: ровно на разницу поясов.
#
# Переводов ДВА, и путать их нельзя:
#   * timestamptz (ai_review_cache.created_at, episodes.ended_at) — момент
#     известен, нужен только показ: `AT TIME ZONE 'Asia/Almaty'`;
#   * исключение — imported_calls.datetime_raw: колонка timestamptz, но АТС
#     кладёт в неё стенные часы Алматы строкой «dd.mm.yyyy hh:mm:ss», и база
#     подписывает их ярлыком UTC. Перевод в Алматы добавлял ещё пять часов —
#     звонок 14:41 показывался как 19:42 (проверено по uniqueid Asterisk, ТЗ
#     #317). Здесь снимается только ярлык: `AT TIME ZONE 'UTC'` — ровно так
#     поле читает и журнал оценок (`ic.datetime_raw AT TIME ZONE 'UTC' =
#     c.appeal_date` в database.py);
#   * naive timestamp СТАРЫХ таблиц (calls.created_at с `DEFAULT
#     CURRENT_TIMESTAMP`) — там лежит стенное время сервера, то есть UTC: его
#     надо сперва объявить UTC и лишь потом перевести.
# Новые таблицы проекта пишут наивное время уже по Алматы
# (`DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')`, 161 место в
# database.py) — их переводить НЕ нужно, иначе уедет на пять часов в другую
# сторону. Отсюда и разнобой ниже: он не небрежность, а разные способы хранения.
def _local(expr: str) -> str:
    """timestamptz → местное время."""
    return f"({expr} AT TIME ZONE 'Asia/Almaty')"


# Маркетинговый отбор (ТЗ #317) живёт отдельным модулем: шесть его осей — это
# другая предметная область (сделка, а не сотрудник), и держать их правила здесь
# значило бы смешать «кто говорил» с «откуда пришёл лид» в одном файле на пять
# тысяч строк.
from .marketing import filters as mkt

# Готова ли схема модуля. Спрашиваем ОДИН раз на процесс: information_schema на
# каждый показ списка — это лишний round-trip ради ответа, который за время
# жизни процесса не меняется (таблицы разворачиваются на старте приложения).
_MARKETING_READY = None


def _marketing_ready(cur) -> bool:
    """Есть ли таблицы «Маркетингового мониторинга».

    Проверка нужна, потому что схема разворачивается под SAVEPOINT и имеет право
    не развернуться. Без неё первый же список раздела падал бы UndefinedTable —
    то есть отказ маркетингового модуля уносил бы всю «ИИ-оценку», а обещано
    обратное: раздел работает как раньше, просто без маркетингового отбора.
    """
    global _MARKETING_READY
    if _MARKETING_READY is None:
        try:
            from .marketing.schema import schema_is_ready
            _MARKETING_READY = bool(schema_is_ready(cur))
        except Exception:
            _MARKETING_READY = False
    return _MARKETING_READY


def _marketing_join(cur, filters=None, *, need_columns=False) -> str:
    """JOIN модуля — только когда он действительно нужен.

    Семь LEFT JOIN'ов в каждом запросе раздела (включая счётчики дашборда, где
    сделка не показывается и не фильтруется) — это плата ни за что. Поэтому
    связка прицепляется, если отбор её спрашивает или список показывает колонки
    сделки.
    """
    if not (need_columns or (filters or {}).get('marketing')):
        return ""
    return mkt.JOIN_SQL if _marketing_ready(cur) else ""


def _deal_row(values, offset):
    """Хвост строки списка → блок сделки для фронта. None — сделки нет.

    Отдельной функцией, потому что колонки одни и те же в двух списках, и
    разъехаться им нельзя: канал в очереди ревью обязан означать то же, что во
    вкладке «Звонки».
    """
    (deal_id, park, park_title, channel, channel_title, campaign, stage, reason, dup,
     responsible, lead_type, stage_at_call) = values[offset:offset + _DEAL_COLUMN_COUNT]
    if not deal_id:
        return None
    return {
        "id": deal_id,
        "park": park or "", "park_title": park_title or "",
        "channel": channel or "", "channel_title": channel_title or "",
        "campaign": campaign or "",
        "stage": stage or "", "reason": reason or "",
        # Сколько заявок делят этот номер. Связь по телефону у повторной заявки
        # всегда спорна, и человек должен видеть это, а не верить ей вслепую.
        "shared_phone": int(dup or 1),
        # Ответственный, тип лида и этап на момент разговора — для выгрузки:
        # она строится из этой же строки, и без них столбцы файла были пусты.
        "responsible": responsible or "", "lead_type": lead_type or "",
        "stage_at_call": stage_at_call or "",
    }


# Колонки сделки в списках. Порядок совпадает с разбором в _deal_row.
_DEAL_COLUMNS = (f", {mkt.DEAL_ID}, {mkt.PARK_CODE}, {mkt.PARK_TITLE},"
                 f" {mkt.CHANNEL_CODE}, {mkt.CHANNEL_TITLE}, {mkt.CAMPAIGN},"
                 f" {mkt.STAGE_CURRENT}, {mkt.REASON_CURRENT},"
                 " COALESCE(sd.dup_total, 1),"
                 f" {mkt.RESPONSIBLE_NAME}, {mkt.LEAD_TYPE}, {mkt.STAGE_AT_CALL}")
_DEAL_COLUMN_COUNT = 12

# Пустой хвост тех же колонок — когда схемы модуля нет. Так запрос и разбор
# строки остаются одной формы, а не двумя ветками на каждый список.
_DEAL_COLUMNS_EMPTY = ", NULL" * _DEAL_COLUMN_COUNT


def _local_from_utc(expr: str) -> str:
    """naive timestamp, записанный сервером по UTC → местное время."""
    return f"({expr} AT TIME ZONE 'UTC' AT TIME ZONE 'Asia/Almaty')"


_SUBJECT_DATETIME = (f"COALESCE(TO_CHAR({_local_from_utc('c.created_at')},'DD.MM HH24:MI'),"
                     " TO_CHAR(e.ended_at AT TIME ZONE 'Asia/Almaty','DD.MM HH24:MI'),"
                     " TO_CHAR(ic.datetime_raw AT TIME ZONE 'UTC','DD.MM HH24:MI'),"
                     " TO_CHAR(cs.day,'DD.MM'),"
                     " TO_CHAR(ce.ended_at AT TIME ZONE 'Asia/Almaty','DD.MM HH24:MI'))")


def _subject_kind_predicate(subject_kind, column: str = "rc.subject_kind"):
    """Фильтр по субъекту для списков: один вид, семейство вкладки или перечень.

    Всегда ANY(): вкладка «Оценки» просит СЕМЕЙСТВО `calls` (call + imported_call),
    потому что у СЗоВ и Тез КЦ звонок в разделе — это `imported_call`, а сравнение
    с одним видом оставляло их вкладку пустой при живых оценках."""
    kinds = subjects_mod.normalise_kinds(subject_kind)
    if not kinds:
        return "", ()
    return f" AND {column} = ANY(%s)", (kinds,)


# ── Фильтры списков: группа, сотрудник, направление, период, балл ─────────────
#
# ПРАВА фильтры не решают и решать не должны: предикат скоупа
# (_direction_predicate) стоит в том же WHERE, и любой фильтр добавляется к нему
# через AND, то есть может только СУЗИТЬ уже разрешённое. Подставленный чужой
# operator_id или group_id поэтому не показывает ничего, а не чужие строки.
# Исключение одно — направление: его нужно свести к СЕМЬЕ (живая строка шкалы +
# её архивные версии), иначе фильтр по направлению терял бы оценки, сделанные по
# прежней редакции шкалы, — ровно так же, как это делает _scoped_qa_family.

# id сотрудника у любого из пяти видов субъекта. У звонка из АТС оператор может
# быть не привязан к учётной записи — от него осталось только имя (см.
# _SUBJECT_OPERATOR). Фильтр по человеку такие строки отсекает, и это верно:
# выбрать в списке можно лишь того, кто заведён в портале.
_SUBJECT_OPERATOR_ID = ("COALESCE(c.operator_id, e.operator_user_id, ic.operator_id,"
                        " cs.operator_id, ce.operator_user_id)")

# День субъекта — РОВНО тот, что стоит в подписи строки (_SUBJECT_DATETIME), и с
# тем же переводом в Алматы. Считай фильтр время иначе, чем подпись, — человек
# выбирал бы «12 мая» и не находил карточку, на которой написано «12.05».
# Особенно у границы суток: по UTC разговор в 03:00 по Алматы — ещё вчерашний.
_SUBJECT_DAY = (f"COALESCE({_local_from_utc('c.created_at')}::date,"
                " (e.ended_at AT TIME ZONE 'Asia/Almaty')::date,"
                " (ic.datetime_raw AT TIME ZONE 'UTC')::date,"
                " cs.day,"
                " (ce.ended_at AT TIME ZONE 'Asia/Almaty')::date)")

# Кто завершил звонок «на сейчас» — та же вводная, что берёт оценка
# (subjects._load_call/_load_imported_call). Звонок журнала, у которого своей
# стороны нет, берёт её у связанного импорта, как и загрузчик карточки: иначе
# очередь и карточка расходились бы в пометке «устарела».
_SUBJECT_CALL_END_PARTY = (
    "COALESCE(NULLIF(c.call_end_party, 'unknown'), ic.call_end_party,"
    " (SELECT x.call_end_party FROM imported_calls x WHERE x.id = c.imported_call_id))")

# Балл ИИ лежит в JSON строкой. Проверка регуляркой — не украшение: у части
# карточек ai_score отсутствует или записан как 'null', и голый ::numeric ронял
# бы ВЕСЬ запрос ошибкой приведения, а не отсеивал одну строку.
_SUBJECT_AI_SCORE = (r"(CASE WHEN rc.payload->>'ai_score' ~ '^-?[0-9]+(\.[0-9]+)?$'"
                     r" THEN (rc.payload->>'ai_score')::numeric END)")

# «Спорные» (IC-351) — правило метки «Спорное» строки очереди (review_queue.is_disputed,
# при пороге метки — review_reasons → lowconf): хотя бы один критерий, оценённый по
# тексту разговора, с уверенностью ИИ не выше порога. Порог в процентах сравнивается
# умножением в numeric, а не делением: 0.55 * 100 и 55 равны точно, а у Python
# 0.55 <= 55 / 100 даёт то же самое, потому что обе стороны — одно и то же число.
# Отбор в SQL, а не в Python поверх выборки очереди: итоги дня («проверено X из Y»)
# считает отдельный запрос с этим же WHERE, и фильтр в одном Python развёл бы их
# со строками дня. CASE, а не AND: порядок условий в WHERE Postgres не обещает.
_DISPUTED_SQL = """ AND EXISTS (
        SELECT 1
          FROM jsonb_array_elements(CASE WHEN jsonb_typeof(rc.payload->'criteria') = 'array'
                                         THEN rc.payload->'criteria' ELSE '[]'::jsonb END) crit
         WHERE crit->>'source' = 'transcript'
           AND (CASE WHEN jsonb_typeof(crit->'conf') = 'number'
                     THEN (crit->>'conf')::numeric END) * 100 <= %s)"""

# Колонки group_id у сотрудника нет — есть история членств
# (group_operator_memberships), и «группа» всегда означает «на какую дату».
#
# В СПИСКАХ берём членство, пересекающее МЕСЯЦ разговора, — та же мерка, что у
# часов (database.MEMBERSHIP_MONTH_OVERLAP_SQL) и у обучений. «Текущая группа»
# была бы проще, но переезд одного человека переписывал бы прошлое: майские
# звонки уехали бы в июньскую группу, и два отчёта за май перестали бы
# сходиться. Месяц, а не день, — потому что дырка в членстве (человека завели в
# группу с опозданием) иначе выбрасывает его звонки из ЛЮБОЙ группы.
_MEMBERSHIP_OVERLAPS_MONTH_OF = (
    "gom.start_date <= (date_trunc('month', {day}) + INTERVAL '1 month - 1 day')::date"
    " AND (gom.end_date IS NULL OR gom.end_date >= date_trunc('month', {day})::date)")

# Группа субъекта — РОВНО ОДНА: сперва членство, покрывающее сам день, иначе
# ближайшее из пересекающих тот же месяц. Это правило учёта часов
# (database.MEMBERSHIP_DAY_DISTANCE_SQL), и здесь оно нужно по той же причине.
#
# Пока предикат просто спрашивал «есть ли у человека членство в этой группе»,
# сотрудник, сменивший группу посреди месяца, попадал в ОБЕ, и один и тот же
# разговор считался дважды: на проде у ОП выходило 122 по группам + 375 без
# группы = 497 против 490 всех оценок. Разрез, который не сходится с целым,
# читается как потерянные (или удвоенные) данные, и проверить его нечем.
_SUBJECT_GROUP_ID = """(SELECT gom.group_id
      FROM group_operator_memberships gom
     WHERE gom.operator_id = {op}
       AND gom.start_date <= (date_trunc('month', {day}) + INTERVAL '1 month - 1 day')::date
       AND (gom.end_date IS NULL OR gom.end_date >= date_trunc('month', {day})::date)
     ORDER BY CASE WHEN gom.start_date > {day} THEN gom.start_date - {day}
                   WHEN gom.end_date IS NOT NULL AND gom.end_date < {day}
                        THEN {day} - gom.end_date
                   ELSE 0 END,
              gom.start_date DESC, gom.id DESC
     LIMIT 1)"""

# А вот в СПРАВОЧНИКЕ фильтров рядом с фамилией стоит группа на сегодня: там это
# ответ на вопрос «кто где сейчас», а не разбор прошлого периода.
_MEMBERSHIP_TODAY = ("gom.start_date <= CURRENT_DATE"
                     " AND (gom.end_date IS NULL OR gom.end_date >= CURRENT_DATE)")


def normalise_list_filters(raw: dict | None) -> dict:
    """Фильтры списков раздела из запроса → проверенные значения нужных типов.

    Неверное значение — ValueError (ручка отвечает 400), а не «фильтр молча
    снят»: список без обещанного фильтра выглядит рабочим, только показывает
    чужие строки, и человек читает это как потерянные оценки."""
    raw = raw or {}
    out: dict = {}
    for key in ('direction_id', 'group_id', 'operator_id'):
        value = raw.get(key)
        if value in (None, '', 'all'):
            continue
        # «Без группы» — не пустой фильтр, а отдельная корзина. Операторов без
        # действующего членства на проде много, а у звонка из АТС учётной записи
        # может не быть вовсе (осталось только имя из телефонии): без этой
        # корзины такие строки просто пропадали бы из любого разреза по группам,
        # и сумма по группам не сходилась бы с общим числом оценок.
        if key == 'group_id' and str(value).strip().lower() == 'none':
            out[key] = 'none'
            continue
        try:
            out[key] = int(value)
        except (TypeError, ValueError):
            raise ValueError(f"{key}: ожидается число")
    for key in ('date_from', 'date_to'):
        value = str(raw.get(key) or '').strip()
        if not value:
            continue
        try:
            out[key] = date.fromisoformat(value)
        except ValueError:
            raise ValueError(f"{key}: ожидается дата в формате ГГГГ-ММ-ДД")
    if out.get('date_from') and out.get('date_to') and out['date_from'] > out['date_to']:
        # Перевёрнутый диапазон — опечатка, а не «ничего не нашлось»: пустой
        # список человек читает как «за этот период оценок нет».
        raise ValueError("начало периода позже его конца")
    reviewed = str(raw.get('reviewed') or '').strip().lower()
    if reviewed in ('yes', 'no'):
        out['reviewed'] = reviewed
    elif reviewed not in ('', 'all', 'any'):
        raise ValueError("reviewed: допустимы yes, no или пусто")
    for key in ('score_min', 'score_max'):
        value = raw.get(key)
        if value in (None, ''):
            continue
        try:
            out[key] = max(0, min(100, int(float(value))))
        except (TypeError, ValueError):
            raise ValueError(f"{key}: ожидается число от 0 до 100")
    if out.get('score_min') is not None and out.get('score_max') is not None \
            and out['score_min'] > out['score_max']:
        out['score_min'], out['score_max'] = out['score_max'], out['score_min']
    # «Спорные» (IC-351): disputed=yes — только разговоры, где ИИ не уверен хотя бы
    # в одном критерии, conf_max — порог его уверенности в процентах. Без числа —
    # порог самой метки «Спорное», выше него не поднимается (disputed_ceiling_pct).
    # Порог без disputed=yes ничего не отбирает: панель шлёт его только вместе.
    disputed = str(raw.get('disputed') or '').strip().lower()
    if disputed not in ('', 'yes', 'all', 'any'):
        raise ValueError("disputed: допустимы yes или пусто")
    ceiling = review_queue.disputed_ceiling_pct()
    conf_max = None
    if raw.get('conf_max') not in (None, ''):
        try:
            conf_max = int(float(raw.get('conf_max')))
        except (TypeError, ValueError, OverflowError):
            raise ValueError(f"conf_max: ожидается число от 0 до {ceiling}")
    if disputed == 'yes':
        out['conf_max'] = ceiling if conf_max is None else max(0, min(ceiling, conf_max))
    query = str(raw.get('q') or '').strip()
    if query:
        out['q'] = query[:120]

    # Маркетинговые оси (ТЗ #317) разбирает свой модуль и кладёт их ОТДЕЛЬНЫМ
    # ключом, а не вперемешку с остальными. Причина не в аккуратности: по
    # наличию этого ключа запрос решает, цеплять ли связку со сделкой, и
    # смешанный словарь пришлось бы просеивать по списку имён на каждом вызове.
    marketing = mkt.normalise(raw.get('marketing') if isinstance(raw.get('marketing'), dict)
                              else raw)
    if marketing:
        out['marketing'] = marketing
    return out


def _like_pattern(text: str) -> str:
    """Подстрока для ILIKE: собственные % и _ человека — это буквы, а не шаблон."""
    escaped = str(text).replace('\\', '\\\\').replace('%', r'\%').replace('_', r'\_')
    return f"%{escaped}%"


def _list_filters_predicate(cur, filters, allowed_direction_ids=None, department=None):
    """(sql, params) для фильтров списка; (None, ()) — «показывать нечего».

    Соглашение о (None, ()) то же, что у _direction_predicate: вызывающий отдаёт
    пустой список и ноль, не выполняя запрос."""
    filters = filters or {}
    if not filters:
        return "", ()
    sql = ""
    params: list = []

    direction_id = filters.get('direction_id')
    if direction_id is not None:
        allowed = set(_scoped_qa_family(cur, allowed_direction_ids, department=department))
        family = [i for i in _scope_family(cur, [direction_id]) if i in allowed]
        if not family:
            return None, ()
        # Фильтр — по шкале, по которой оценён разговор: выбранная шкала обзвона
        # иначе давала бы пусто (операторы обзвона числятся в «Основе»), а «Основа»
        # подмешивала бы звонки, оценённые по чужой шкале. Видимость решает не он, а
        # скоуп (_direction_predicate) — тот остаётся по направлению оператора.
        sql += f" AND {_SUBJECT_SCALE_DIRECTION} = ANY(%s)"
        params.append(family)

    group_id = filters.get('group_id')
    if group_id is not None:
        group_of = _SUBJECT_GROUP_ID.format(op=_SUBJECT_OPERATOR_ID, day=_SUBJECT_DAY)
        if group_id == 'none':
            # IS NULL верно и для строки БЕЗ учётной записи (звонок из АТС, у
            # которого осталось одно имя): подзапрос по NULL-оператору не вернёт
            # ничего, и такая строка попадает сюда — куда и должна.
            sql += f" AND {group_of} IS NULL"
        else:
            sql += f" AND {group_of} = %s"
            params.append(int(group_id))

    operator_id = filters.get('operator_id')
    if operator_id is not None:
        sql += f" AND {_SUBJECT_OPERATOR_ID} = %s"
        params.append(int(operator_id))

    if filters.get('date_from') is not None:
        sql += f" AND {_SUBJECT_DAY} >= %s"
        params.append(filters['date_from'])
    if filters.get('date_to') is not None:
        sql += f" AND {_SUBJECT_DAY} <= %s"
        params.append(filters['date_to'])

    reviewed = filters.get('reviewed')
    if reviewed == 'yes':
        sql += f" AND {_SUBJECT_HUMAN_SCORE} IS NOT NULL"
    elif reviewed == 'no':
        sql += f" AND {_SUBJECT_HUMAN_SCORE} IS NULL"

    if filters.get('score_min') is not None:
        sql += f" AND {_SUBJECT_AI_SCORE} >= %s"
        params.append(int(filters['score_min']))
    if filters.get('score_max') is not None:
        sql += f" AND {_SUBJECT_AI_SCORE} <= %s"
        params.append(int(filters['score_max']))

    if filters.get('conf_max') is not None:
        sql += _DISPUTED_SQL
        params.append(int(filters['conf_max']))

    query = filters.get('q')
    if query:
        # Ищем и по имени сотрудника, и по номеру субъекта: в разделе на карточку
        # ссылаются именно номером («посмотри звонок 40812»), и поиск, который его
        # не находит, человек считает сломанным.
        sql += f" AND ({_SUBJECT_OPERATOR} ILIKE %s OR rc.call_id::text = %s)"
        params.extend([_like_pattern(query), query])

    marketing = filters.get('marketing')
    if marketing:
        if not _marketing_ready(cur):
            # Схема модуля не развернулась, а отбор по каналу пришёл. Молча
            # показать всё — худшее из возможного: человек прочтёт список как
            # «по этому каналу разобрано вот столько». Честнее пустой результат,
            # тем же соглашением (None, ()), что и у остальных невыполнимых
            # условий раздела.
            return None, ()
        mkt_sql, mkt_params = mkt.predicate(
            marketing,
            operator_id_sql=_SUBJECT_OPERATOR_ID,
            group_of_person=lambda person: _SUBJECT_GROUP_ID.format(
                op=person, day=_SUBJECT_DAY),
        )
        sql += mkt_sql
        params.extend(mkt_params)

    return sql, tuple(params)


def _queue_items(cur, *, allowed_direction_ids=None, subject_kind=None, department=None,
                 filters=None, with_deals=True, day=None, slim=False):
    """Все открытые субъекты очереди (не больше _QUEUE_FETCH_CAP) в её порядке:
    сначала критичное, внутри — свежее. None — скоуп или фильтр невыполним.

    Один источник на список и на сводку по дням (review_queue_days): иначе карточка
    дня обещала бы «ждут 5», а раскрытый день показывал бы четыре строки. Отбор
    (WHERE) у всех режимов один и тот же; режимы меняют только то, ЧТО читается:

    * day — строки одного дня (QUEUE_NO_DAY — без даты), отобранные в SQL ДО
      потолка: экран дня не тянет всю очередь ради своих строк и не теряет их,
      когда очередь длиннее потолка;
    * slim — для сводки дней: без балла человека, отпечатка прогона и обоснований
      критериев (им сводка не пользуется), с потолком-страховкой _QUEUE_SUMMARY_CAP
      вместо рабочего _QUEUE_FETCH_CAP. Пометку «устарела» по таким строкам не
      считают — её считает только страница (_queue_page)."""
    scope_sql, scope_params = _direction_predicate(
        cur, allowed_direction_ids, department, _SUBJECT_DIRECTION)
    if scope_sql is None:
        return None
    kind_sql, kind_params = _subject_kind_predicate(subject_kind)
    filter_sql, filter_params = _list_filters_predicate(
        cur, filters, allowed_direction_ids, department)
    if filter_sql is None:
        return None
    day_sql, day_params = "", ()
    if day is not None:
        if day == QUEUE_NO_DAY:
            day_sql = f" AND {_SUBJECT_DAY} IS NULL"
        else:
            day_sql, day_params = f" AND {_SUBJECT_DAY} = %s", (day,)
    # Сделка показывается в строке очереди, а не только фильтрует: маркетолог
    # выбирает, что смотреть, именно по каналу и парку, и открывать карточку
    # ради этих двух слов — лишний шаг на каждой строке.
    # Сделка в строке — только тем, кому открыт модуль маркетинга
    # (`with_deals`, решает маршрут): остальным ни колонок, ни семи JOIN'ов.
    deal_join = _marketing_join(cur, filters, need_columns=with_deals)
    if slim:
        human_col, criteria_col, run_cols, breakdown_col, run_join, end_col = (
            "NULL", _CRITERIA_FOR_REASONS, "NULL::text, NULL::jsonb", "NULL::jsonb", "",
            "NULL::text")
    else:
        human_col, criteria_col, breakdown_col, end_col = (
            _SUBJECT_HUMAN_SCORE, "rc.payload->'criteria'", "rc.payload->'score_breakdown'",
            _SUBJECT_CALL_END_PARTY)
        run_cols = "run.evaluation_fingerprint::text, run.fingerprint_components"
        run_join = """
             LEFT JOIN LATERAL (
                 SELECT r.evaluation_fingerprint, r.fingerprint_components
                   FROM ai_evaluation_runs r
                  WHERE r.subject_kind = rc.subject_kind AND r.call_id = rc.call_id
                    AND r.status = 'succeeded'
                    AND r.run_kind IN ('standard','force','batch')
                  ORDER BY r.created_at DESC, r.id::text DESC
                  LIMIT 1
             ) run ON true"""
    # Подпись и направление строки (позиция 8 — по нему _flag_stale_evaluations
    # строит ожидаемый отпечаток) — по ШКАЛЕ: у звонка обзвона это его шкала, а
    # не «Основа» оператора, иначе каждая его оценка числилась бы устаревшей.
    cur.execute(
        f"""SELECT rc.call_id, {_SUBJECT_DIRECTION_NAME}, {_SUBJECT_OPERATOR},
                  {_SUBJECT_DATETIME}, {human_col},
                  {criteria_col}, rc.payload->'asr_mean_conf', rc.created_at,
                  {_SUBJECT_SCALE_DIRECTION}, {run_cols}, rc.subject_kind, rc.payload->'media',
                  rc.payload->'ai_score', {breakdown_col}, {_SUBJECT_DAY},
                  {_SUBJECT_OPERATOR_ID}, {end_col}"""
        + (_DEAL_COLUMNS if deal_join else _DEAL_COLUMNS_EMPTY) + """
             FROM ai_review_cache rc""" + _SUBJECT_JOIN + deal_join + """
             LEFT JOIN ai_evaluation_meta m
                    ON m.subject_kind = rc.subject_kind AND m.call_id = rc.call_id
                       AND m.model = rc.model""" + run_join + """
            WHERE rc.model = %s AND m.review_outcome IS NULL"""
        + _SUBJECT_EXISTS + scope_sql + kind_sql + filter_sql + day_sql + """
            ORDER BY rc.created_at DESC LIMIT %s""",
        (config.CLAUDE_MODEL, *scope_params, *kind_params, *filter_params, *day_params,
         _QUEUE_SUMMARY_CAP if slim else _QUEUE_FETCH_CAP),
    )
    # Сводка разбирает строки пачками: критерии строки нужны только на время
    # review_reasons, и держать разобранными все сразу — это сотни мегабайт на
    # длинной очереди в процессе, где живут ещё бот и планировщик.
    rows = _fetch_in_batches(cur) if slim else cur.fetchall()
    prio = review_queue.REASON_PRIORITY
    items = []
    for r in rows:
        reasons = review_queue.review_reasons(r[5] or [], r[6], r[12] or {}, subject_kind=r[11])
        breakdown = r[14] if isinstance(r[14], dict) else {}
        items.append({"id": r[0], "direction": r[1], "operator": r[2] or "—",
                      "datetime": r[3], "human_score": r[4], "reasons": reasons or ["ok"],
                      "subject": r[11] or config.SUBJECT_CALL,
                      # Балл ИИ и та его часть, которую ИИ не проверял: в очереди
                      # решают, что смотреть первым, и 90 из зачтённых баллов —
                      # совсем не то же самое, что 90 проверенных.
                      "ai_score": r[13],
                      "unchecked_weight": breakdown.get("unchecked_weight") or 0,
                      # День разговора — тот же, что у фильтра периода и подписи
                      # строки (_SUBJECT_DAY): по нему очередь раскладывается по дням.
                      # Без даты — тот же ключ, что у карточки «Без даты»: по нему
                      # фронт находит день проверенного разговора.
                      "day": r[15].isoformat() if r[15] else QUEUE_NO_DAY,
                      "deal": _deal_row(r, 18),
                      "_operator_id": r[16],
                      "_call_end_party": r[17],
                      "_sev": min((prio.index(x) for x in reasons), default=len(prio)),
                      "_ts": r[7], "_direction_id": r[8],
                      "_run_fp": r[9], "_run_components": r[10]})
    items.sort(key=lambda i: (i["_sev"], -(i["_ts"].timestamp() if i["_ts"] else 0)))
    return items


def _fetch_in_batches(cur, size: int = 2000):
    while True:
        batch = cur.fetchmany(size)
        if not batch:
            return
        yield from batch


_QUEUE_PRIVATE_KEYS = ("_sev", "_ts", "_direction_id", "_run_fp", "_run_components", "_operator_id",
                       "_call_end_party")


def review_queue_list(limit: int = 30, offset: int = 0, allowed_direction_ids=None,
                      subject_kind=None, department=None, filters=None,
                      with_deals=True) -> list[dict]:
    """Очередь ревью: ИИ-оценённые звонки (текущий тег модели), которые человек ещё не
    проверял. Причины считаются из сохранённой карточки; сортировка — сначала критичное,
    внутри — свежее; постранично (limit/offset) поверх глобального порядка. stale=True —
    сохранённая оценка не совпадает с актуальной конфигурацией (промпт/шкала/база
    знаний/RAG-режим изменились или immutable-прогона нет); открытие покажет прежнюю
    оценку с пометкой «устарела», переоценка — только кнопкой «Переоценить» (исключение —
    карточки без immutable-прогона: их открытие оценит звонок заново). Если миграция меты
    ещё не прошла — fallback на «последние звонки».

    Строки одного дня — тот же список с периодом «с этого дня по этот день»: так
    раскрывается карточка дня в очереди (review_queue_days)."""
    conn = None
    try:
        limit = max(1, min(int(limit), 200)); offset = max(0, int(offset))
        conn = config.connect_ro()
        cur = conn.cursor(); cur.execute("SET client_encoding TO 'UTF8'")
        items = _queue_items(cur, allowed_direction_ids=allowed_direction_ids,
                             subject_kind=subject_kind, department=department,
                             filters=filters, with_deals=with_deals)
        cur.close(); conn.close()
        if items is None:
            return []
        return _queue_page(items, offset, limit)
    except Exception as exc:
        if runtime_store.is_schema_compat_error(exc):
            # Режим совместимости отдаёт «последние звонки» и фильтров не знает
            # вовсе (_recent_calls_fallback игнорирует даже вид субъекта). Это
            # аварийный режим до миграции меты: показать список без обещанной
            # фильтрации честнее, чем пустой раздел, но полагаться на него нельзя.
            logging.warning("ai-qa: очередь работает в режиме совместимости без evaluation meta")
            return _recent_calls_fallback(limit, allowed_direction_ids, department)
        logging.exception("ai-qa: очередь ревью недоступна")
        raise
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def review_queue_count(allowed_direction_ids=None, subject_kind=None, department=None,
                       filters=None) -> int:
    """Сколько всего субъектов в очереди ревью (не проверены человеком) — для пагинации.

    Фильтры обязаны совпадать со списком до последнего условия: разошедшийся
    счётчик обещает «Показать ещё», после которого не приходит ни строки."""
    conn = None
    try:
        conn = config.connect_ro()
        cur = conn.cursor(); cur.execute("SET client_encoding TO 'UTF8'")
        scope_sql, scope_params = _direction_predicate(
            cur, allowed_direction_ids, department, _SUBJECT_DIRECTION)
        if scope_sql is None:
            cur.close(); conn.close()
            return 0
        kind_sql, kind_params = _subject_kind_predicate(subject_kind)
        filter_sql, filter_params = _list_filters_predicate(
            cur, filters, allowed_direction_ids, department)
        if filter_sql is None:
            cur.close(); conn.close()
            return 0
        cur.execute(
            """SELECT COUNT(*) FROM ai_review_cache rc""" + _SUBJECT_JOIN
            + _marketing_join(cur, filters) + """
                 LEFT JOIN ai_evaluation_meta m
                        ON m.subject_kind = rc.subject_kind AND m.call_id = rc.call_id
                           AND m.model = rc.model
                WHERE rc.model = %s AND m.review_outcome IS NULL"""
            + _SUBJECT_EXISTS + scope_sql + kind_sql + filter_sql,
            (config.CLAUDE_MODEL, *scope_params, *kind_params, *filter_params))
        n = cur.fetchone()[0]; cur.close(); conn.close()
        # Потолок тот же, что у списка: дальше _QUEUE_FETCH_CAP очередь физически
        # не листается (сортировка по критичности делается в Python над этой
        # выборкой). Пока счётчик считал без потолка, «Показать ещё (осталось
        # 2 400)» вело в пустоту — кнопка нажималась и не приносила ни строки.
        return min(int(n or 0), _QUEUE_FETCH_CAP)
    except Exception as exc:
        if runtime_store.is_schema_compat_error(exc):
            return 0
        logging.exception("ai-qa: счётчик очереди недоступен")
        return 0
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


_COMPAT_QUEUE_ROWS = 100  # «последние звонки» режима совместимости


def _queue_page(items: list[dict], offset: int, limit: int) -> list[dict]:
    """Страница очереди: пометка «устарела» и без служебных полей."""
    page = items[offset:offset + limit]
    _flag_stale_evaluations(page)
    for item in page:
        for key in _QUEUE_PRIVATE_KEYS:
            item.pop(key, None)
    return page


def _queue_score(value):
    """Балл ИИ из JSON карточки → число; мусор и 'null' — None."""
    try:
        return float(value) if value is not None and str(value).strip() not in ("", "null") else None
    except (TypeError, ValueError):
        return None



def review_queue_day(day: str, limit: int = 50, offset: int = 0, allowed_direction_ids=None,
                     subject_kind=None, department=None, filters=None,
                     with_deals=True) -> dict:
    """Строки одного дня очереди — карточка дня раскрывается ими.

    Отбор — тот же, что у сводки (_queue_items), плюс день разговора — тем же
    выражением _SUBJECT_DAY, по которому сводка раскладывает дни (у дня без даты —
    IS NULL), поэтому «ждут 5» на карточке дня совпадает с числом строк под ней.
    День отбирается в SQL ДО потолка выборки: иначе экран дня тянул бы всю очередь
    ради своих строк, а при очереди длиннее потолка показывал бы пустой день."""
    empty = {"items": [], "total": 0}
    if day != QUEUE_NO_DAY:
        try:
            date.fromisoformat(str(day))
        except ValueError:
            # Дня не бывает (2026-02-30): пустой день, а не 500 с куском SQL —
            # теперь день уходит в запрос, и Postgres отверг бы такую дату.
            return empty
    conn = None
    limit = max(1, min(int(limit), 200)); offset = max(0, int(offset))
    try:
        conn = config.connect_ro()
        cur = conn.cursor(); cur.execute("SET client_encoding TO 'UTF8'")
        items = _queue_items(cur, allowed_direction_ids=allowed_direction_ids,
                             subject_kind=subject_kind, department=department,
                             filters=filters, with_deals=with_deals, day=day)
        cur.close(); conn.close()
        if not items:
            return empty
        items = [item for item in items if (item.get("day") or QUEUE_NO_DAY) == day]
        # Внутри дня — сначала серьёзное, а дальше по времени разговора: день читают
        # сверху вниз, как ленту («09:23, 10:40»), а не в порядке, в каком их оценил ИИ.
        # Последний ключ — сам разговор: у переписок время в подписи — только дата, и
        # без него равные строки шли бы в порядке оценки ИИ, а его меняет «Переоценить»
        # — «Показать ещё» со смещением тогда пропускала бы или повторяла строки.
        items.sort(key=lambda item: (item["_sev"], str(item.get("datetime") or ""),
                                     str(item.get("subject") or ""), item.get("id") or 0))
        return {"items": _queue_page(items, offset, limit), "total": len(items)}
    except Exception as exc:
        if runtime_store.is_schema_compat_error(exc):
            if day != QUEUE_NO_DAY:
                return empty
            rows = _recent_calls_fallback(_COMPAT_QUEUE_ROWS, allowed_direction_ids, department)
            return {"items": rows[offset:offset + limit], "total": len(rows)}
        logging.exception("ai-qa: день очереди ревью недоступен")
        raise
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def review_queue_days(allowed_direction_ids=None, subject_kind=None, department=None,
                      filters=None) -> dict:
    """Очередь ревью по дням разговора — сводка для карточек дней.

    Строк дня здесь нет: день раскрывается review_queue_day. Сводка отвечает на два
    вопроса. Что ждёт человека — сколько, почему (причины очереди), по каким
    направлениям, сколько сотрудников и самый низкий балл ИИ среди ждущих. И каким
    был день целиком — сколько разговоров оценил ИИ, сколько из них уже проверено
    (из них с исправлениями ИИ), средние баллы ИИ и человека. Вторая половина
    считается по ВСЕМ оценённым разговорам дня тем же скоупом и фильтрами, иначе
    «проверено 2 из 5» не с чем было бы сравнить.

    День — день разговора (_SUBJECT_DAY), как у фильтра периода и подписи строки.
    Дни — только те, где кто-то ждёт проверки, от свежих к старым."""
    empty = {"days": [], "total": 0, "truncated": False}
    conn = None
    try:
        conn = config.connect_ro()
        cur = conn.cursor(); cur.execute("SET client_encoding TO 'UTF8'")
        items = _queue_items(cur, allowed_direction_ids=allowed_direction_ids,
                             subject_kind=subject_kind, department=department,
                             filters=filters, with_deals=False, slim=True)
        if not items:
            cur.close(); conn.close()
            return empty

        days: dict[str, dict] = {}
        for item in items:
            key = item.get("day") or QUEUE_NO_DAY
            day = days.setdefault(key, {"day": key, "open": 0, "reasons": Counter(),
                                        "directions": Counter(), "operators": set(),
                                        "scores": []})
            day["open"] += 1
            day["reasons"].update(item.get("reasons") or [])
            if item.get("direction"):
                day["directions"][item["direction"]] += 1
            day["operators"].add(item.get("_operator_id") or item.get("operator"))
            score = _queue_score(item.get("ai_score"))
            if score is not None:
                day["scores"].append(score)

        totals = {}
        dated = [key for key in days if key != QUEUE_NO_DAY]
        if dated:
            scope_sql, scope_params = _direction_predicate(
                cur, allowed_direction_ids, department, _SUBJECT_DIRECTION)
            kind_sql, kind_params = _subject_kind_predicate(subject_kind)
            filter_sql, filter_params = _list_filters_predicate(
                cur, filters, allowed_direction_ids, department)
            if scope_sql is not None and filter_sql is not None:
                cur.execute(
                    f"""SELECT day, COUNT(*),
                               COUNT(*) FILTER (WHERE outcome IS NOT NULL),
                               COUNT(*) FILTER (WHERE outcome = 'adjudicated'),
                               AVG(ai), AVG(human), COUNT(human), COUNT(ai)
                          FROM (SELECT {_SUBJECT_DAY} AS day, m.review_outcome AS outcome,
                                       {_SUBJECT_AI_SCORE} AS ai, {_SUBJECT_HUMAN_SCORE} AS human
                                  FROM ai_review_cache rc""" + _SUBJECT_JOIN
                    + _marketing_join(cur, filters) + """
                                  LEFT JOIN ai_evaluation_meta m
                                         ON m.subject_kind = rc.subject_kind AND m.call_id = rc.call_id
                                            AND m.model = rc.model
                                 WHERE rc.model = %s""" + _SUBJECT_EXISTS + scope_sql + kind_sql
                    + filter_sql + f""" AND {_SUBJECT_DAY} = ANY(%s::date[])) t
                         GROUP BY day""",
                    (config.CLAUDE_MODEL, *scope_params, *kind_params, *filter_params, dated))
                for (day, evaluated, reviewed, corrected, ai_avg, human_avg, human_n,
                     ai_n) in cur.fetchall():
                    totals[day.isoformat()] = {
                        "evaluated": int(evaluated or 0), "reviewed": int(reviewed or 0),
                        "corrected": int(corrected or 0),
                        "ai_avg": round(float(ai_avg), 1) if ai_avg is not None else None,
                        "human_avg": round(float(human_avg), 1) if human_avg is not None else None,
                        "human_n": int(human_n or 0),
                        # Сколько оценок дня с баллом ИИ: по нему экран пересчитывает
                        # средний, когда разговор исключают, не перечитывая очередь.
                        "ai_n": int(ai_n or 0),
                    }
        cur.close(); conn.close()

        prio = review_queue.REASON_PRIORITY
        out = []
        for key, day in days.items():
            total = totals.get(key) or {}
            scores = day["scores"]
            out.append({
                "day": key,
                "open": day["open"],
                "critical": day["reasons"].get("critical", 0),
                # Порядок — по серьёзности, как у меток строки.
                "reasons": {reason: day["reasons"][reason]
                            for reason in [*prio, "ok"] if day["reasons"].get(reason)},
                "directions": [{"name": name, "n": n} for name, n in day["directions"].most_common()],
                "operators": len(day["operators"]),
                "open_ai_min": round(min(scores)) if scores else None,
                # Без строки итогов (день без даты или сбой запроса) — хотя бы то,
                # что известно по ждущим: оценено не меньше, чем ждёт.
                "evaluated": total.get("evaluated", day["open"]),
                "reviewed": total.get("reviewed", 0),
                "corrected": total.get("corrected", 0),
                "ai_avg": total.get("ai_avg", round(sum(scores) / len(scores), 1) if scores else None),
                "ai_n": total.get("ai_n", len(scores)),
                "human_avg": total.get("human_avg"),
                "human_n": total.get("human_n", 0),
            })
        out.sort(key=lambda d: (d["day"] != QUEUE_NO_DAY, d["day"]), reverse=True)
        return {"days": out, "total": len(items), "truncated": len(items) >= _QUEUE_SUMMARY_CAP}
    except Exception as exc:
        if runtime_store.is_schema_compat_error(exc):
            # Без меты очередь не знает, что проверено. Пустая сводка читалась бы как
            # «Всё проверено» — честнее показать последние звонки, как прежний список,
            # одним днём «Без даты» (строки отдаст review_queue_day(QUEUE_NO_DAY)).
            logging.warning("ai-qa: очередь по дням в режиме совместимости без evaluation meta")
            rows = _recent_calls_fallback(_COMPAT_QUEUE_ROWS, allowed_direction_ids, department)
            if not rows:
                return empty
            directions = Counter(r["direction"] for r in rows if r.get("direction"))
            return {"days": [{
                "day": QUEUE_NO_DAY, "open": len(rows), "critical": 0, "reasons": {"new": len(rows)},
                "directions": [{"name": name, "n": n} for name, n in directions.most_common()],
                "operators": len({r.get("operator") for r in rows}), "open_ai_min": None,
                "evaluated": len(rows), "reviewed": 0, "corrected": 0,
                "ai_avg": None, "human_avg": None, "human_n": 0,
            }], "total": len(rows), "truncated": False, "compat": True}
        logging.exception("ai-qa: очередь ревью по дням недоступна")
        raise
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _recent_calls_fallback(limit: int, allowed_direction_ids=None, department=None) -> list[dict]:
    """Старое поведение очереди (до появления следа ревью): последние звонки с записью.

    Отдел здесь тоже нужен: без него режим совместимости показал бы звонки ОП
    тому, кто смотрит СЗоВ или Тез КЦ."""
    conn = config.connect_ro()
    cur = conn.cursor(); cur.execute("SET client_encoding TO 'UTF8'")
    family = _scoped_qa_family(cur, allowed_direction_ids, department=department)
    if not family:
        cur.close(); conn.close()
        return []
    cur.execute(
        f"""SELECT c.id, d.name, u.name,
                  TO_CHAR({_local_from_utc('c.created_at')},'DD.MM HH24:MI'), c.score
             FROM calls c
             LEFT JOIN directions d ON c.direction_id = d.id
             LEFT JOIN users u ON c.operator_id = u.id
            WHERE c.direction_id = ANY(%s) AND c.audio_path IS NOT NULL AND c.audio_path <> ''
              AND COALESCE(c.is_draft, FALSE) = FALSE AND c.ai_subject_kind IS NULL
            ORDER BY c.created_at DESC LIMIT %s""",
        (family, limit),
    )
    rows = cur.fetchall(); cur.close(); conn.close()
    return [{"id": r[0], "direction": r[1], "operator": r[2] or "—",
             "datetime": r[3], "human_score": r[4], "reasons": ["new"]} for r in rows]


def _direction_identity_context(direction_id: int) -> dict | None:
    """Направленческая часть evaluation identity, строго read-only (для очереди ревью).
    None — не удалось вычислить; очередь при этом не падает (stale останется None)."""
    from .rag import knowledge
    direction = criteria_mod.load_direction(int(direction_id))
    cc.apply_to_direction(direction)
    # rollout ключуется каноническим id (для архивной версии шкалы — id живой строки)
    rollout = _rag_rollout(int(direction["id"]), 0)  # bucket пер-звонковый, здесь не используется
    snapshot_hash = None
    department_code = None
    # Одно соединение на весь контекст: очередь строит его на каждое РАЗНОЕ
    # направление, и второе подключение ради одной строки справочника упиралось
    # бы в лимит соединений read-only роли.
    conn = config.connect_ro()
    try:
        snapshot_hash = knowledge.peek_knowledge_snapshot_hash(conn, direction=direction)
        department_code = _direction_department_code(int(direction["id"]), conn=conn)
    finally:
        conn.close()
    return {"direction": direction, "mode": rollout["mode"],
            "canary_percent": rollout["canary_percent"], "snapshot_hash": snapshot_hash,
            "department_code": department_code}


def _direction_department_code(direction_id: int, conn=None) -> str | None:
    """Код отдела направления. Нужен пометке «устарела»: prompt_hash зависит от
    отдела, и без него ожидаемый отпечаток не совпал бы ни с одним прогоном
    СЗоВ и Тез КЦ.

    Архивная версия шкалы сводится к живой строке: отдел живёт у неё, а у
    архивной копии может быть свой (перевешенный) department_id."""
    own_conn = conn is None
    if own_conn:
        conn = config.connect_ro()
    try:
        with conn.cursor() as cur:
            cur.execute("""SELECT lower(COALESCE(dep.code, ''))
                             FROM directions d
                             LEFT JOIN directions live
                                    ON live.id = COALESCE(d.canonical_id, d.id)
                             LEFT JOIN departments dep
                                    ON dep.id = COALESCE(live.department_id, d.department_id)
                            WHERE d.id = %s""", (int(direction_id),))
            row = cur.fetchone()
        return (row[0] or None) if row else None
    except Exception:
        logging.exception("ai-qa: не удалось определить отдел направления %s", direction_id)
        return None
    finally:
        if own_conn:
            conn.close()


def _flag_stale_evaluations(items: list[dict]) -> None:
    """Помечает элементы очереди, чья сохранённая оценка устарела относительно
    актуальной конфигурации ИИ.

    Открытие карточки (review_payload) отдаёт «свежий» кэш только при точном
    совпадении evaluation_fingerprint с актуальной конфигурацией; при несовпадении
    показывается прежняя оценка с пометкой «устарела» (переоценка — только кнопкой
    «Переоценить»). Здесь ожидаемый fingerprint восстанавливается без записи в БД:
    транскрипт-компонент берётся из последнего прогона (аудио и ASR-конфиг звонка
    неизменны в норме), сторона завершения звонка — «на сейчас» (её могут
    доуточнить после оценки), остальные — из текущего состояния направления.
    stale: True — карточка откроется с пометкой «оценка устарела»; False — кэш
    совпадёт; None — определить не удалось."""
    contexts: dict[int, dict | None] = {}
    for item in items:
        # Нет успешного immutable-прогона (карточка из старого кэша) —
        # открытие гарантированно запустит новую оценку.
        item["stale"] = True
        components = item.get("_run_components") or {}
        # У прогонов до учёта стороны завершения транскрипт-компонент и есть
        # отпечаток транскрипта; у новых он лежит отдельно (_evaluation_identity).
        transcript_identity = (components.get("source_transcript_hash")
                               or components.get("transcript_hash"))
        direction_id, run_fp = item.get("_direction_id"), item.get("_run_fp")
        if not (run_fp and transcript_identity and direction_id):
            continue
        # Ожидаемый отпечаток — по той же шкале, что берёт _evaluate_and_cache
        # (subjects.scale_direction_id). Своя шкала звонка из АТС уже подставлена в
        # SQL (_SUBJECT_SCALE_DIRECTION) и конечна; у переписки в строке направление
        # ОПЕРАТОРА, и поверх него действует чатовая карта (ТЭЗ: линия → «ТП чат»).
        # Пометки шкалы у переписки не бывает, поэтому карта на неё не ложится.
        direction_id = subjects_mod.scale_direction_id(
            {"kind": item.get("subject") or config.SUBJECT_CALL, "direction_id": direction_id})
        try:
            if direction_id not in contexts:
                try:
                    contexts[direction_id] = _direction_identity_context(direction_id)
                except Exception:
                    logging.exception(
                        "ai-qa: очередь — не удалось построить identity направления %s", direction_id)
                    contexts[direction_id] = None
            ctx = contexts[direction_id]
            if ctx is None:
                item["stale"] = None
                continue
            # тот же канонический id, что использует _evaluate_and_cache при открытии
            bucket = _canary_bucket(int(ctx["direction"]["id"]), item["id"],
                                    item.get("subject") or config.SUBJECT_CALL)
            use_rag = ctx["mode"] == "active" or (
                ctx["mode"] == "canary"
                and bucket < max(0, min(100, ctx["canary_percent"])))
            if use_rag and not ctx["snapshot_hash"]:
                continue  # снапшота под текущую шкалу ещё нет — прогон заведомо устарел
            expected, _, _ = _evaluation_identity(
                transcript_hash=transcript_identity, direction=ctx["direction"],
                knowledge_snapshot={"content_hash": ctx["snapshot_hash"]}, use_rag=use_rag,
                subject_kind=item.get("subject") or config.SUBJECT_CALL,
                department=ctx.get("department_code"),
                call_end_party=item.get("_call_end_party"))
            item["stale"] = expected != run_fp
        except Exception:
            logging.exception(
                "ai-qa: не удалось определить актуальность оценки звонка %s", item.get("id"))
            item["stale"] = None


def _download(audio_path: str, dest: str):
    from google.oauth2 import service_account
    from google.cloud import storage
    sa = config.google_sa_info()
    creds = service_account.Credentials.from_service_account_info(sa)
    bucket, blob = audio_path.split("/", 1)
    storage.Client(project=sa["project_id"], credentials=creds).bucket(bucket).blob(blob).download_to_filename(dest)


def _signed_url(audio_path):
    """Запись звонка для плеера карточки — с адреса портала (common/call_records.py)."""
    return call_records.link(audio_path, call_records.PAGE_LINK_SECONDS)


def _audio_object_fingerprint(call_id: int, audio_path: str) -> str:
    """Stable identity for the app's UUID-addressed, immutable audio objects.

    A remote metadata lookup before the cache lookup added latency and made the
    key change whenever GCS metadata was temporarily unavailable.  The upload
    contract already guarantees a new UUID path for new audio, so call + path is
    the exact durable identity used by ASR caching.
    """
    return runtime_store.audio_fingerprint(call_id=call_id, audio_path=audio_path)


def _slim_asr_tokens(tokens: list[dict]) -> list[dict]:
    fields = ("text", "speaker", "language", "confidence", "start_time_ms", "end_time_ms")
    return [{key: token.get(key) for key in fields if token.get(key) is not None}
            for token in tokens]


def current_rag_experiment_config() -> dict:
    """Canonical runtime contract an approvable paired experiment must freeze."""
    return {
        "version": 1,
        "model": config.CLAUDE_MODEL,
        "model_config": {
            "bulk": config.CLAUDE_MODEL_BULK,
            "hard": config.CLAUDE_MODEL_HARD,
            "effort": config.CLAUDE_EFFORT,
            "escalate_conf": config.ESCALATE_CONF,
        },
        "prompt_template_hash": content_hash(evaluator.build_system([])),
        "output_schema_hash": content_hash(evaluator._OUTPUT_SCHEMA),
        "retrieval_config": _retrieval_config(enabled=True),
    }


def _approved_experiment_state(cur, *, direction_id: int, experiment_id) -> dict:
    """Validate that a rollout approval still describes this direction's live snapshot."""
    if not experiment_id:
        return {"valid": False, "reason": "контрольная проверка не выбрана"}
    try:
        experiment_id = str(uuid.UUID(str(experiment_id)))
    except (ValueError, TypeError, AttributeError):
        return {"valid": False, "reason": "некорректный ID контрольной проверки"}
    cur.execute(
        """SELECT x.metrics,x.status,x.knowledge_snapshot_id,x.evaluation_config,
                  x.evaluation_config_hash,x.model,
                  (SELECT s.current_snapshot_id
                     FROM qa_knowledge_state s
                     JOIN qa_scale_revisions sr ON sr.id=s.scale_revision_id
                    WHERE s.direction_id=%s
                    ORDER BY sr.scale_revision DESC LIMIT 1),
                  (SELECT COUNT(*) FROM qa_gold_labels gl WHERE gl.gold_set_id=x.gold_set_id),
                  (SELECT COUNT(*) FROM qa_gold_labels gl
                    WHERE gl.gold_set_id=x.gold_set_id AND gl.direction_id<>%s)
             FROM qa_rag_experiments x WHERE x.id=%s""",
        (int(direction_id), int(direction_id), experiment_id),
    )
    row = cur.fetchone()
    if not row:
        return {"valid": False, "reason": "контрольная проверка не найдена"}
    (metrics, status, approved_snapshot, experiment_config, config_hash, experiment_model,
     current_snapshot, labels, foreign_labels) = row
    from .evaluation.benchmark import evaluate_quality_gates
    stored_quality = (metrics or {}).get("quality_gates") or {}
    report = (metrics or {}).get("report") or (metrics or {})
    recomputed_quality = evaluate_quality_gates(report)
    if (status != "succeeded" or not bool(stored_quality.get("passed"))
            or not recomputed_quality["passed"]):
        return {"valid": False, "reason": "контрольная проверка не прошла quality gates"}
    if not labels or foreign_labels:
        return {"valid": False, "reason": "контрольная выборка не привязана только к этому направлению"}
    expected_config = current_rag_experiment_config()
    expected_config_hash = content_hash(expected_config)
    if (str(experiment_model) != str(config.CLAUDE_MODEL)
            or content_hash(experiment_config or {}) != str(config_hash)
            or str(config_hash) != expected_config_hash):
        return {"valid": False, "reason": "конфигурация оценки изменилась после контрольной проверки",
                "evaluation_config_hash": str(config_hash),
                "current_evaluation_config_hash": expected_config_hash}
    if approved_snapshot is None or current_snapshot is None or int(approved_snapshot) != int(current_snapshot):
        return {"valid": False, "reason": "база знаний изменилась после контрольной проверки",
                "approved_snapshot_id": approved_snapshot, "current_snapshot_id": current_snapshot}
    return {"valid": True, "reason": None, "approved_snapshot_id": int(approved_snapshot),
            "current_snapshot_id": int(current_snapshot), "evaluation_config_hash": str(config_hash)}


def _bind_rollout_approval(gates: dict, approval: dict) -> dict:
    """Invalidate an experiment changed after it was explicitly approved for rollout."""
    if (approval.get("valid") and
            str((gates or {}).get("approved_evaluation_config_hash") or "") !=
            str(approval.get("evaluation_config_hash") or "")):
        return {**approval, "valid": False,
                "reason": "одобренная конфигурация experiment больше не совпадает"}
    return approval


def _canary_bucket(direction_id: int, call_id: int,
                   subject_kind: str = config.SUBJECT_CALL) -> int:
    """Детерминированная канарейка субъекта: одна формула для оценки и очереди ревью.

    Для звонков формула не меняется (иначе уже назначенные звонки перескочили бы
    между RAG-on и RAG-off на живом канареечном направлении); у других типов
    субъекта тип входит в хэш, потому что id пересекаются."""
    if subject_kind == config.SUBJECT_CALL:
        payload = {"call_id": int(call_id), "direction_id": int(direction_id)}
    else:
        payload = {"subject_kind": str(subject_kind), "subject_id": int(call_id),
                   "direction_id": int(direction_id)}
    return int(content_hash(payload)[:8], 16) % 100


def _rag_rollout(direction_id: int, call_id: int,
                 subject_kind: str = config.SUBJECT_CALL) -> dict:
    """Resolve DB-controlled rollout with a deterministic canary assignment."""
    mode, percent, source = config.RAG_MODE, config.RAG_CANARY_PERCENT, "environment"
    try:
        conn = config.connect_ro()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT rollout_mode,canary_percent,quality_gates,approved_experiment_id::text
                         FROM qa_rag_rollout_config WHERE direction_id=%s""",
                    (int(direction_id),),
                )
                row = cur.fetchone()
                if row:
                    mode, percent, source = str(row[0]), int(row[1]), "database"
                    gates, approved = row[2] or {}, row[3]
                    approval = _approved_experiment_state(
                        cur, direction_id=direction_id, experiment_id=approved)
                    approval = _bind_rollout_approval(gates, approval)
                else:
                    gates, approved = {}, None
                    approval = {"valid": False, "reason": "настройка rollout отсутствует"}
        finally:
            conn.close()
    except Exception as exc:
        logging.info("ai-qa: rollout config fallback for direction %s: %s", direction_id, exc)
        gates, approved = {}, None
        approval = {"valid": False, "reason": "не удалось проверить контрольную проверку"}
    if mode not in {"off", "shadow", "canary", "active"}:
        mode = "shadow"
    if mode in {"canary", "active"} and not approval["valid"]:
        manual = (gates or {}).get("manual_override")
        if manual:
            # Явное ручное включение суперадмином: RAG влияет на показываемую оценку
            # без paired experiment. Рантайм-предохранители сохраняются (в retrieval
            # участвуют только active+indexed правила с совпавшим контрактом эмбеддингов
            # и similarity ≥ порога; retrieval fail-closed; полный audit-trace).
            # Обратимо мгновенной сменой режима на shadow/off.
            approval = {"valid": True, "reason": None, "manual": True,
                        "override_by": manual.get("by"), "override_reason": manual.get("reason")}
        else:
            logging.warning("ai-qa: rollout for direction %s forced to shadow: %s",
                            direction_id, approval["reason"])
            mode, percent, source = "shadow", 0, "database-safe-fallback"
    bucket = _canary_bucket(direction_id, call_id, subject_kind)
    selected = mode == "active" or (mode == "canary" and bucket < max(0, min(100, percent)))
    return {"mode": mode, "canary_percent": percent, "canary_bucket": bucket,
            "rag_enabled": selected, "shadow_enabled": mode == "shadow",
            "source": source, "quality_gates": gates, "approved_experiment_id": approved,
            "approval": approval}


def _retrieval_config(*, enabled: bool) -> dict:
    from .embeddings.provider import configured_contract
    embedding_contract = configured_contract()
    return {
        "enabled": bool(enabled), "pipeline": RETRIEVAL_PIPELINE_VERSION,
        "embedding_provider": embedding_contract["provider"],
        "embedding_model": embedding_contract["model"],
        "embedding_dim": embedding_contract["dim"],
        "embedding_config_hash": embedding_contract["config_hash"],
        "embedding_config": embedding_contract["config"],
        "top_k": config.RETRIEVAL_TOP_K,
        "min_similarity": config.RETRIEVAL_MIN_SIMILARITY,
        "lexical_min_score": config.RETRIEVAL_LEXICAL_MIN_SCORE,
        "lexical_dense_margin": config.RETRIEVAL_LEXICAL_DENSE_MARGIN,
        "candidate_multiplier": config.RETRIEVAL_CANDIDATE_MULTIPLIER,
        "chunk_chars": config.EMBED_CHUNK_CHARS,
        "chunk_overlap": config.EMBED_CHUNK_OVERLAP,
        "max_chunks": config.EMBED_MAX_CHUNKS,
    }


def _evaluation_identity(*, transcript_hash: str, direction: dict,
                         knowledge_snapshot: dict, use_rag: bool,
                         subject_kind: str = config.SUBJECT_CALL,
                         department=None, call_end_party=None) -> tuple[str, dict, dict]:
    """Отпечаток оценки. prompt_hash считается от ТОГО ЖЕ промпта, который уйдёт
    в модель, — с видом субъекта и отделом.

    Раньше здесь звался build_system без аргументов, то есть отпечаток любого
    субъекта записывал промпт ЗВОНКА: воспроизводимость прогонов переписки была
    подписана чужим промптом. Для звонка отдела продаж значение не меняется
    (вид субъекта по умолчанию — звонок, отдел ОП даёт тот же текст), поэтому
    сохранённые оценки ОП остаются свежими; у 21 оценки переписок Верификаторов
    отпечаток сменится — карточка покажет бейдж «оценка устарела», переоценка
    по кнопке.

    transcript_hash — отпечаток самого транскрипта; сторону завершения звонка
    (call_end.py) он складывает с ним здесь, в одном месте для карточки, теневого
    прогона, пакета и очереди. Сам транскрипт-отпечаток остаётся в компонентах
    (source_transcript_hash) — по нему очередь пересчитывает ожидаемый отпечаток,
    когда сторона стала известна уже после оценки.

    Указания направления (direction['guidance']) и статьи вики, на которые
    ссылаются критерии (direction['wiki']), — часть системного промпта, и отпечаток
    считает их от того же словаря направления, что уходит в модель (build_eval_body):
    правка указаний или самой статьи в вики помечает оценки направления устаревшими."""
    party = (call_end.normalise_call_end_party(call_end_party)
             if subject_kind in config.AUDIO_SUBJECT_KINDS else "unknown")
    transcript_criteria = [c for c in direction["criteria"] if c.get("eval_source") == cc.TRANSCRIPT]
    model_config = {
        "bulk": config.CLAUDE_MODEL_BULK, "hard": config.CLAUDE_MODEL_HARD,
        "effort": config.CLAUDE_EFFORT, "escalate_conf": config.ESCALATE_CONF,
        # Поиск по вики перед оценкой (evaluation/wiki_lookup): его включение или
        # смена версии — другая оценка; сами выдержки в отпечаток не входят (они
        # разные у каждого разговора и лежат в трассе прогона).
        "wiki_search": wiki_lookup.VERSION if wiki_lookup.ENABLED else "off",
    }
    criterion_cfg = [{"criterion_id": c["criterion_id"], "eval_source": c.get("eval_source"),
                      "default_verdict": c.get("default_verdict")}
                     for c in direction["criteria"]]
    retrieval_cfg = _retrieval_config(enabled=use_rag)
    fingerprint, components = build_evaluation_fingerprint(
        transcript_hash=call_end.identity(transcript_hash, party), model=config.CLAUDE_MODEL,
        model_config=model_config,
        prompt_hash=content_hash(evaluator.build_system(
            transcript_criteria, subject_kind, department, guidance=direction.get("guidance"),
            wiki=direction.get("wiki"))),
        output_schema_hash=content_hash(evaluator._OUTPUT_SCHEMA),
        scale_hash=direction["scale_hash"],
        criterion_config_hash=content_hash(criterion_cfg),
        knowledge_snapshot_hash=(knowledge_snapshot["content_hash"] if use_rag else "rag-disabled"),
        retrieval_config=retrieval_cfg,
        evaluator_code_version=config.EVALUATOR_CODE_VERSION,
    )
    components["criterion_config"] = criterion_cfg
    components["source_transcript_hash"] = transcript_hash
    components["call_end_party"] = party
    return fingerprint, components, retrieval_cfg


def _evaluation_summary(*, run_id: str, fingerprint: str, knowledge_snapshot: dict,
                        trace: dict, rollout: dict, stale=False, wiki_trace=None) -> dict:
    criteria_trace = trace.get("criteria") or []
    wiki_trace = wiki_trace or {}
    return {
        "run_id": run_id, "fingerprint_short": fingerprint[:12],
        "knowledge_revision": knowledge_snapshot.get("knowledge_revision"),
        "retrieval_status": trace.get("status") or "unknown",
        "retrieved_count": sum(int(item.get("retrieved_count") or 0) for item in criteria_trace),
        "included_count": sum(int(item.get("included_count") or 0) for item in criteria_trace),
        "retrieval_ms": int(trace.get("latency_ms") or 0), "stale": bool(stale),
        "rollout_mode": rollout.get("mode"), "rag_enabled": rollout.get("rag_enabled"),
        # Поиск по вики: статус, сколько запросов задал оценщик и сколько выдержек прочёл.
        "wiki_status": wiki_trace.get("status") or "unknown",
        "wiki_queries": len(wiki_trace.get("queries") or []),
        "wiki_chunks": len(wiki_trace.get("chunks") or []),
        "wiki_ms": int(wiki_trace.get("latency_ms") or 0),
    }


def _hydrate_cached_card_binding(card: dict, cached_run: dict) -> bool:
    """Restore/verify binding metadata on rolling-deploy immutable payloads."""
    manifest = cached_run.get("scale_manifest") or []
    criteria = card.get("criteria") or []
    if (not cached_run.get("id") or cached_run.get("scale_revision_id") is None or
            not cached_run.get("evaluation_fingerprint") or not manifest or not criteria):
        return False
    scale_by_idx = {}
    for row in manifest:
        if not isinstance(row, dict):
            return False
        try:
            idx = int(row["criterion_idx"])
        except (KeyError, TypeError, ValueError):
            return False
        if idx in scale_by_idx or not row.get("criterion_id"):
            return False
        scale_by_idx[idx] = row
    seen = set()
    for criterion in criteria:
        if not isinstance(criterion, dict):
            return False
        try:
            idx = int(criterion.get("idx"))
        except (TypeError, ValueError):
            return False
        scale = scale_by_idx.get(idx)
        criterion_id = str((scale or {}).get("criterion_id") or "")
        if (not scale or idx in seen or
                (criterion.get("criterion_id") and
                 str(criterion["criterion_id"]) != criterion_id) or
                str(criterion.get("name") or "") != str(scale.get("criterion_name") or "") or
                criterion.get("source") != scale.get("eval_source")):
            return False
        seen.add(idx)
        criterion["criterion_id"] = criterion_id
    if seen != set(scale_by_idx):
        return False
    card["_evaluation_run_id"] = str(cached_run["id"])
    card["_scale_revision_id"] = int(cached_run["scale_revision_id"])
    card["_evaluation_fingerprint"] = str(cached_run["evaluation_fingerprint"])
    return True


def _norm_verdict(v):
    if v is None:
        return None
    s = str(v).strip().lower()
    if s in {"correct", "ok", "да", "верно", "true", "1"}:
        return "Correct"
    if s in {"incorrect", "error", "нет", "неверно", "false", "0"}:
        return "Incorrect"
    if s in {"deficiency", "недочет", "недочёт"}:
        return "Deficiency"
    if s in {"n/a", "na", "неприменимо", "-", ""}:
        return "N/A"
    return str(v)


def _human_display_verdict(v):
    """Человеческий вердикт для отображения в карточке: в отличие от _norm_verdict
    НЕ схлопывает «Критич. ошибку» (Error) в Incorrect — супервайзер видит её отдельно."""
    if v is None:
        return None
    s = str(v).strip().lower()
    if s == "error":
        return "Error"
    if s == "":
        return None
    return _norm_verdict(v)


# Где лежит человеческая оценка ЭТОГО субъекта. Ни у одного субъекта, кроме
# звонка журнала, id не равен calls.id — читать calls «по id субъекта» значит
# показать чужой звонок. Связь у каждого своя:
#   imported_call — calls.imported_call_id (звонок оценили после подтяжки); у
#                   звонка со своей шкалой — только строка той же шкалы
#                   (subjects.journal_same_scale_sql): оценка по «Основе» легла
#                   бы позиционно на критерии обзвона, а «Моя оценка» в журнал
#                   стала бы переоценкой чужой строки;
#   wz_episode / ca_episode — через снапшот переписки по ключу эпизода;
#   c2d_snapshot  — calls.c2d_snapshot_id прямо на этот снапшот.
#
# Строка журнала читается целиком — не только баллы: «Моя оценка» в карточке
# уходит в журнал переоценкой этой строки, и ей нужны те же реквизиты (оператор,
# номер, месяц, дата обращения, запись), что журнал пишет сам.
_JOURNAL_ROW_KEYS = ("scores", "criterion_comments", "score", "id", "evaluator_id",
                     "datetime", "evaluator", "operator_id", "phone_number", "month",
                     "appeal_date", "audio_path", "comment", "comment_visible_to_operator",
                     "question_resolved", "resolved_first_contact", "direction_id",
                     "ai_subject_kind")
_JOURNAL_ROW_COLUMNS = f"""c.scores, c.criterion_comments, c.score, c.id, c.evaluator_id,
                      TO_CHAR({_local_from_utc('c.created_at')}, 'DD.MM.YYYY HH24:MI'), ju.name,
                      c.operator_id, c.phone_number, c.month,
                      TO_CHAR(c.appeal_date, 'YYYY-MM-DD"T"HH24:MI:SS'), c.audio_path,
                      c.comment, COALESCE(c.comment_visible_to_operator, TRUE),
                      COALESCE(c.question_resolved, FALSE), c.resolved_first_contact,
                      c.direction_id, c.ai_subject_kind"""


def _journal_row_sql(include_ai: bool) -> dict:
    """Последняя строка журнала у субъекта — по виду субъекта.

    include_ai=False — «оценка человека» (карточка, согласие, «Моя оценка» как своя):
    строка с пометкой ИИ (SZOV-7) — это сама оценка ИИ, перенесённая в качество, и
    человеческой не считается. include_ai=True — для «Моей оценки» → «учитывать в
    качестве»: оценка человека ложится ПЕРЕОЦЕНКОЙ последней строки журнала, в том
    числе строки ИИ, — иначе две оценки одного разговора считались бы обе."""
    ai = "" if include_ai else " AND c.ai_subject_kind IS NULL"
    return {
        # У звонка журнала «человеческая оценка» — ПОСЛЕДНЯЯ ВЕРСИЯ: переоценка
        # кладётся новой строкой с previous_version_id на прежнюю, и читать надо
        # хвост цепочки, иначе после переоценки из карточки в ней оставалась бы
        # старая оценка. Глубина ограничена — цикл в данных не должен вешать запрос.
        # Строка ИИ субъектом-звонком не бывает (subjects._load_call), а переоценки
        # от неё — человеческие: фильтр пометки здесь не нужен.
        config.SUBJECT_CALL:
            f"""WITH RECURSIVE chain AS (
                    SELECT c0.id, 0 AS depth FROM calls c0 WHERE c0.id = %s
                    UNION ALL
                    SELECT n.id, chain.depth + 1
                      FROM calls n JOIN chain ON n.previous_version_id = chain.id
                     WHERE chain.depth < 32
                )
                SELECT {_JOURNAL_ROW_COLUMNS}
                  FROM chain JOIN calls c ON c.id = chain.id
                  LEFT JOIN users ju ON ju.id = c.evaluator_id
                 WHERE COALESCE(c.is_draft, FALSE) = FALSE
                 ORDER BY c.created_at DESC, c.id DESC LIMIT 1""",
        config.SUBJECT_IMPORTED_CALL:
            f"""SELECT {_JOURNAL_ROW_COLUMNS}
                 FROM calls c
                 JOIN imported_calls ic ON ic.id = c.imported_call_id
                 LEFT JOIN users ju ON ju.id = c.evaluator_id
                WHERE c.imported_call_id = %s AND COALESCE(c.is_draft, FALSE) = FALSE{ai}
                  AND {subjects_mod.journal_same_scale_sql('c', 'ic')}
                ORDER BY c.created_at DESC LIMIT 1""",
        config.SUBJECT_WZ_EPISODE:
            f"""SELECT {_JOURNAL_ROW_COLUMNS}
                 FROM wazzup_episodes e
                 JOIN c2d_chat_snapshots s
                   ON s.source = 'wazzup' AND s.wz_channel_id = e.channel_id
                      AND s.wz_chat_id = e.chat_id AND s.episode_start = e.started_at
                 JOIN calls c ON c.c2d_snapshot_id = s.id
                 LEFT JOIN users ju ON ju.id = c.evaluator_id
                WHERE e.id = %s AND COALESCE(c.is_draft, FALSE) = FALSE{ai}
                ORDER BY c.created_at DESC LIMIT 1""",
        config.SUBJECT_CA_EPISODE:
            f"""SELECT {_JOURNAL_ROW_COLUMNS}
                 FROM chatapp_episodes e
                 JOIN c2d_chat_snapshots s
                   ON s.source = 'chatapp'
                      AND s.wz_channel_id = e.license_id::text || ':' || e.messenger_type
                      AND s.wz_chat_id = e.chat_id AND s.episode_start = e.started_at
                 JOIN calls c ON c.c2d_snapshot_id = s.id
                 LEFT JOIN users ju ON ju.id = c.evaluator_id
                WHERE e.id = %s AND COALESCE(c.is_draft, FALSE) = FALSE{ai}
                ORDER BY c.created_at DESC LIMIT 1""",
        config.SUBJECT_C2D_SNAPSHOT:
            f"""SELECT {_JOURNAL_ROW_COLUMNS}
                 FROM calls c
                 LEFT JOIN users ju ON ju.id = c.evaluator_id
                WHERE c.c2d_snapshot_id = %s AND COALESCE(c.is_draft, FALSE) = FALSE{ai}
                ORDER BY c.created_at DESC LIMIT 1""",
    }


_HUMAN_REVIEW_SQL = _journal_row_sql(include_ai=False)
_JOURNAL_TARGET_SQL = _journal_row_sql(include_ai=True)


def journal_review_for_subject(subject_kind: str, call_id: int, *,
                               include_ai: bool = False) -> dict | None:
    """Строка журнала, которая считается оценкой человека у этого субъекта
    (см. _HUMAN_REVIEW_SQL), или None, если человек его в журнале не оценивал.

    include_ai=True — последняя строка журнала вообще, и строка ИИ тоже (у неё
    ключ 'ai_subject_kind' не пуст): по ней «Моя оценка» пишет переоценку."""
    sql = (_JOURNAL_TARGET_SQL if include_ai else _HUMAN_REVIEW_SQL).get(subject_kind)
    if sql is None:
        raise ValueError(f"нет запроса человеческой оценки для субъекта {subject_kind!r}")
    conn = config.connect_ro()
    try:
        cur = conn.cursor(); cur.execute("SET client_encoding TO 'UTF8'")
        cur.execute(sql, (int(call_id),))
        row = cur.fetchone(); cur.close()
    finally:
        conn.close()
    if not row:
        return None
    out = dict(zip(_JOURNAL_ROW_KEYS, row))
    if not isinstance(out.get("scores"), list):
        out["scores"] = None
    if not isinstance(out.get("criterion_comments"), list):
        out["criterion_comments"] = None
    return out


def _attach_scale(payload: dict) -> None:
    """Вес, описание и число недочёта критериев из ЖИВОЙ шкалы — для панели «Моя оценка».

    В immutable-карточке их нет (там только вердикты ИИ), а человеку, который
    оценивает сам, нужны и вес («12 pts», как в журнале), и текст критерия под
    «i». Размер шкалы отдаём отдельно: если критериев в карточке и в шкале
    разное число, карточка устарела относительно шкалы, и «Моя оценка» по ней
    легла бы в журнал со смещёнными баллами — фронт это блокирует."""
    criteria = payload.get("criteria") or []
    try:
        direction = criteria_mod.load_direction(int(payload["direction_id"]))
    except Exception:
        logging.exception("ai-qa: не удалось прочитать шкалу направления %s",
                          payload.get("direction_id"))
        return
    by_idx = {c["idx"]: c for c in direction["criteria"]}
    for c in criteria:
        meta = by_idx.get(c.get("idx"))
        if not meta:
            continue
        c["weight"] = meta.get("weight")
        c["description"] = meta.get("description") or ""
    payload["scale_size"] = len(direction["criteria"])
    # Набор кнопок у критерия задают его критичность и недочёт. Карточка берёт их из
    # снимка прогона, а сервер проверяет оценку по живой шкале: сняли критичность
    # без переименования — и «Критич. ошибка» из карточки отвергалась бы, а с ней и
    # подтверждение ИИ в том же сохранении. Такая шкала — тоже изменившаяся.
    def verdict_shape(c):
        return (bool(c.get("is_critical")), human_review_mod.has_deficiency(c))

    # Шкала субъекта могла уехать на другое направление после прогона (звонку после
    # оценки задали свою шкалу — qa_direction_id): критерии карточки со СВОЕЙ шкалой
    # сходятся, а «Моя оценка» сохраняется по действующей и ответила бы 409
    # scale_changed — уже после того, как человек проставил все критерии. Перевод
    # сотрудника шкалу оценённого разговора не уводит (subjects.scale_direction_id,
    # imported_call-23569, 18.12.2026). Вес и описание остаются от своей шкалы: по ним
    # карточку и читают до «Переоценить».
    current = payload.get("scale_direction_id")
    moved = current is not None and int(current) != int(direction["id"])
    payload["scale_moved"] = ({"from": direction.get("name"), "to": payload.get("scale_direction")}
                              if moved else None)
    payload["scale_changed"] = (
        moved
        or len(direction["criteria"]) != len(criteria)
        or any(by_idx.get(c.get("idx"), {}).get("name") not in (None, c.get("name"))
               for c in criteria)
        or any("is_critical" in c and c.get("idx") in by_idx
               and verdict_shape(by_idx[c["idx"]]) != verdict_shape(c)
               for c in criteria))
    # Число недочёта (сниженный вес, у критического — вычет из итога) — тоже из
    # живой шкалы, как вес: по ней сервер считает балл «Моей оценки», и с числом из
    # снимка прогона карточка показала бы один итог, а в журнал ушёл бы другой.
    # Только при той же форме критериев — иначе карточка и так ждёт «Переоценить».
    if not payload["scale_changed"]:
        for c in criteria:
            meta = by_idx.get(c.get("idx"))
            if meta and "deficiency" in c:
                c["deficiency"] = (meta.get("deficiency")
                                   if isinstance(meta.get("deficiency"), dict) else None)


def _criteria_names_by_direction(direction_ids) -> dict:
    """Имена критериев шкал по id строки directions — живой и архивной — одним запросом."""
    ids = sorted({int(d) for d in direction_ids if d is not None})
    if not ids:
        return {}
    conn = config.connect_ro()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, criteria FROM directions WHERE id = ANY(%s)", (ids,))
            return {int(direction_id): [c.get("name") for c in (criteria or []) if isinstance(c, dict)]
                    for direction_id, criteria in cur.fetchall()}
    finally:
        conn.close()


def _human_scale_check(payload: dict, criteria: list, subject_kind: str, *direction_ids):
    """Проверка «оценка человека по шкале direction_id сопоставима с этой карточкой»:
    те же критерии в том же порядке — как subjects.same_criteria_sql в списках.

    Вердикты человека лежат позиционно, а после правки шкалы и «Переоценить» карточка
    уже по новым критериям: прежняя оценка (её строка перевешена на архив шкалы) легла
    бы на чужие критерии. У звонка журнала оценка человека — сама строка, её не
    сверяем. Карточке без имён (human_review_state) имена даёт живая шкала."""
    if subject_kind == config.SUBJECT_CALL:
        return lambda direction_id: True
    by_idx = {c.get("idx"): c.get("name") for c in criteria if isinstance(c.get("idx"), int)}
    card = [by_idx.get(i) for i in range(len(by_idx))]
    live = None if card and all(name is not None for name in card) else payload.get("direction_id")
    try:
        names = _criteria_names_by_direction([*direction_ids, live])
    except Exception:
        logging.exception("ai-qa: не удалось сверить шкалу оценки человека %s %s",
                          subject_kind, payload.get("id"))
        return lambda direction_id: True
    if live is not None:
        card = names.get(int(live))
    if not card:
        return lambda direction_id: True
    return lambda direction_id: direction_id is None or names.get(int(direction_id)) == card


def _my_review(row: dict | None, journal: dict | None, reviewer_id: int):
    """«Моя оценка» этого проверяющего: своя строка ai_human_reviews, а без неё —
    строка журнала, если её сделал он же (тогда карточка показывает её как свою и
    правит переоценкой)."""
    if row:
        return human_review_mod.serialise(row)
    if journal and journal.get("evaluator_id") is not None \
            and int(journal["evaluator_id"]) == int(reviewer_id):
        out = human_review_mod.serialise({
            "id": None, "scores": journal.get("scores") or [],
            "criterion_comments": journal.get("criterion_comments") or [],
            "score": journal.get("score"), "comment": journal.get("comment"),
            "comment_visible_to_operator": journal.get("comment_visible_to_operator", True),
            "question_resolved": journal.get("question_resolved"),
            "resolved_first_contact": journal.get("resolved_first_contact"),
            "counted_in_quality": True, "journal_call_id": journal.get("id"),
            "updated_at": None,
        }, source="journal")
        out["updated_at"] = journal.get("datetime")
        return out
    return None


def _attach_human_review(payload: dict, reviewer_id=None) -> dict:
    """Дописывает в карточку пер-критерийную оценку человека из журнала
    (calls.scores / calls.criterion_comments), свежий итоговый балл, кто и когда
    оценил, а также «Мою оценку» проверяющего (reviewer_id) и вес/описание
    критериев шкалы. Всегда читается из БД на момент запроса и НЕ попадает в
    immutable-кэш: человеческая оценка живёт независимо от прогонов ИИ
    (супервайзер мог оценить звонок позже). Ошибки не роняют карточку.

    У эпизода чата id субъекта — это НЕ calls.id: человеческая оценка эпизода —
    обычная строка calls, привязанная через снапшот переписки
    (calls.c2d_snapshot_id -> c2d_chat_snapshots с source='wazzup'). Читать calls
    по id эпизода нельзя: это чужой звонок."""
    criteria = payload.get("criteria") or []
    call_id = payload.get("id")
    subject_kind = payload.get("subject_kind") or config.SUBJECT_CALL
    if not call_id or not criteria:
        return payload
    try:
        journal = journal_review_for_subject(subject_kind, call_id)
    except ValueError:
        logging.warning("ai-qa: нет запроса человеческой оценки для субъекта %s", subject_kind)
        return payload
    except Exception:
        logging.exception("ai-qa: не удалось загрузить оценку супервайзера для %s %s",
                          subject_kind, call_id)
        return payload
    own = None
    if reviewer_id is not None:
        try:
            own = human_review_mod.get_review(subject_kind, int(call_id), int(reviewer_id))
        except Exception:
            logging.exception("ai-qa: не удалось прочитать «Мою оценку» %s %s", subject_kind, call_id)
    comparable = _human_scale_check(payload, criteria, subject_kind,
                                    (journal or {}).get("direction_id"), (own or {}).get("direction_id"))
    # Оценка по прежней версии шкалы — только числом и подписью: её вердикты к этим
    # критериям не приложить, но проверяющий должен знать, что в журнале она есть
    # (сохранение «в качество» ляжет её переоценкой).
    previous = None
    if journal and not comparable(journal.get("direction_id")):
        previous = {"call_id": journal.get("id"), "score": journal.get("score"),
                    "evaluator": journal.get("evaluator") or "—", "datetime": journal.get("datetime")}
        journal = None
    if own and not comparable(own.get("direction_id")):
        own = None
    scores = journal.get("scores") if journal else None
    comments = journal.get("criterion_comments") if journal else None
    for c in criteria:
        idx = c.get("idx")
        raw = scores[idx] if scores is not None and isinstance(idx, int) and 0 <= idx < len(scores) else None
        comment = comments[idx] if comments is not None and isinstance(idx, int) and 0 <= idx < len(comments) else None
        c["human"] = _human_display_verdict(raw)
        c["human_comment"] = (str(comment).strip() or None) if comment is not None else None
    payload["human_score"] = (journal["score"] if journal
                              else None if previous else payload.get("human_score"))
    payload["previous_scale_review"] = previous
    payload["has_human_review"] = scores is not None
    payload["human_review"] = ({
        "call_id": journal.get("id"), "evaluator_id": journal.get("evaluator_id"),
        "evaluator": journal.get("evaluator") or "—", "datetime": journal.get("datetime"),
        "score": journal.get("score"),
        "is_mine": (reviewer_id is not None and journal.get("evaluator_id") is not None
                    and int(journal["evaluator_id"]) == int(reviewer_id)),
    } if journal else None)
    _attach_scale(payload)
    if reviewer_id is not None:
        payload["my_review"] = _my_review(own, journal, int(reviewer_id))
    # Оценка ИИ этого разговора уже в качестве оператора (SZOV-7): строка журнала с
    # пометкой ИИ — последняя версия. Карточке это нужно, чтобы подсказать: «учитывать
    # в качестве» поставит оценку человека вместо оценки ИИ, а без него в качестве ИИ.
    payload["ai_in_quality"] = None
    if not journal and subject_kind != config.SUBJECT_CALL:
        try:
            latest = journal_review_for_subject(subject_kind, call_id, include_ai=True)
        except Exception:
            logging.exception("ai-qa: не удалось проверить оценку ИИ в журнале %s %s",
                              subject_kind, call_id)
            latest = None
        if latest and latest.get("ai_subject_kind"):
            payload["ai_in_quality"] = {"call_id": latest.get("id"), "score": latest.get("score")}
    return payload


def _run_corrections(evaluation_run_id) -> set:
    """{(criterion_idx, вердикт)} — исправления ИИ, уже записанные разбором этого прогона."""
    if not evaluation_run_id:
        return set()
    conn = config.connect_ro()
    try:
        with conn.cursor() as cur:
            cur.execute("""SELECT criterion_idx, correct_verdict FROM qa_adjudication_cases
                            WHERE evaluation_run_id = %s AND case_status = 'verified'
                              AND criterion_idx IS NOT NULL""", (str(evaluation_run_id),))
            return {(int(row[0]), str(row[1])) for row in cur.fetchall()}
    finally:
        conn.close()


def _attach_ai_review(payload: dict) -> dict:
    """Разобран ли уже этот прогон ИИ человеком (confirmed / adjudicated).

    Оценка в карточке одна: человек соглашается с ИИ, ничего не меняя, или правит
    критерий. Сохранение отправляет его оценку и — пока прогон не разобран — итог
    ревью ИИ (подтверждение или исправления в черновики базы знаний). Разобранный
    прогон второй раз не принимается (_validated_adjudication_items), поэтому
    карточка должна знать это заранее, а не узнавать отказом. Связка та же, что у
    проверки разбора: мета прогона по его subject_kind/call_id/model. Ошибка не
    роняет карточку — без признака фронт считает прогон неразобранным, а повторный
    разбор всё равно отвергнет сервер."""
    payload["ai_review"] = None
    run_id = payload.get("_evaluation_run_id")
    if not run_id:
        return payload
    try:
        conn = config.connect_ro()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"""SELECT m.review_outcome,
                               TO_CHAR({_local('m.reviewed_at')}, 'DD.MM.YYYY HH24:MI'), u.name
                          FROM ai_evaluation_runs e
                          JOIN ai_evaluation_meta m
                            ON m.subject_kind = e.subject_kind AND m.call_id = e.call_id
                           AND m.model = e.model
                          LEFT JOIN users u ON u.id = m.reviewed_by
                         WHERE e.id = %s""", (str(run_id),))
                row = cur.fetchone()
        finally:
            conn.close()
    except Exception:
        logging.exception("ai-qa: не удалось прочитать итог ревью прогона %s", run_id)
        return payload
    if row and row[0]:
        # corrections — что из этого прогона уже в базе разборов: карточка не
        # предлагает «Правило для ИИ» второй раз и не шлёт их повторно.
        try:
            corrections = [{"idx": idx, "verdict": verdict}
                           for idx, verdict in sorted(_run_corrections(run_id))]
        except Exception:
            logging.exception("ai-qa: не удалось прочитать исправления прогона %s", run_id)
            corrections = []
        payload["ai_review"] = {"outcome": row[0], "reviewed_at": row[1],
                                "reviewer": row[2] or "—", "corrections": corrections}
    return payload


def human_review_state(subject_kind: str, call_id: int, direction_id: int,
                       criteria_count: int, reviewer_id) -> dict:
    """То же, что карточка получает при открытии, — после сохранения «Моей оценки»,
    чтобы фронт обновил бейджи и панель без повторного прогона карточки."""
    payload = {"id": int(call_id), "subject_kind": subject_kind, "direction_id": int(direction_id),
               "criteria": [{"idx": i} for i in range(int(criteria_count))]}
    _attach_human_review(payload, reviewer_id=reviewer_id)
    return {
        "human_score": payload.get("human_score"),
        "has_human_review": payload.get("has_human_review", False),
        "human_review": payload.get("human_review"),
        "previous_scale_review": payload.get("previous_scale_review"),
        "my_review": payload.get("my_review"),
        "ai_in_quality": payload.get("ai_in_quality"),
        "criteria": [{"idx": c["idx"], "human": c.get("human"),
                      "human_comment": c.get("human_comment")} for c in payload["criteria"]],
    }


def _normalise_legacy_ai_verdicts(card: dict) -> bool:
    """Прогоны до нормализации вердиктов модели (evaluator._collect_verdicts) могли
    нести «Error» — GLM писал его вне схемы по критическим критериям. Для ИИ это
    Incorrect, и балл такого прогона — 0: в immutable-снимке застыло число, которое
    _ai_score насчитал, не узнав критическую ошибку (звонок 5568: «ИИ: 59»).

    Правится только отдаваемая копия карточки; immutable-прогон не трогаем. Разбор
    это не ломает: сервер сверяет исправление с вердиктом из самого прогона, а
    карточка не присылает исправление там, где человек согласен с ИИ. Возвращает,
    было ли что поправить."""
    changed = False
    critical_error = False
    for c in card.get("criteria") or []:
        if c.get("ai") == "Error":
            c["ai"] = "Incorrect"
            changed = True
            critical_error = critical_error or bool(c.get("is_critical"))
    # Балла нет (None) — оценка неполная, его и не выдумываем.
    if critical_error and card.get("ai_score") not in (None, 0):
        card["ai_score"] = 0
    return changed


def _ai_score(direction: dict, result: dict):
    """Балл ИИ по той же формуле, что и человеческий (journalScore.js): критический
    Incorrect → 0; иначе сумма весов НЕкритических критериев со статусом Correct/N/A;
    Deficiency даёт частичный зачёт — вес недочёта из шкалы (criterion.deficiency.weight),
    а Deficiency по КРИТИЧЕСКОМУ критерию снимает с итога установленное в шкале число баллов
    (не ниже нуля). Критерии, которые ИИ не может проверить (system_api/manual → Pending),
    считаем зачётом (benefit of the doubt). Но Pending по TRANSCRIPT-критерию = модель не
    вернула вердикт даже после повтора — оценка неполная, балла нет (None): сбой не должен
    превращаться в незаслуженный зачёт."""
    rows = result.get("per_criterion", [])
    if any(r.get("source") == "transcript" and r.get("verdict") == "Pending" for r in rows):
        return None
    verdict = {r["idx"]: r["verdict"] for r in rows}
    crits = direction.get("criteria", [])
    for c in crits:
        # «Error» — вердикт вне схемы из старых прогонов (GLM): то же критическое нарушение.
        if c.get("is_critical") and verdict.get(c["idx"]) in ("Incorrect", "Error"):
            return 0
    total = 0.0
    penalty = 0.0
    for c in crits:
        v = verdict.get(c["idx"])
        if c.get("is_critical"):
            if v == "Deficiency":
                penalty += human_review_mod.critical_deficiency_penalty(c)
            continue
        if v in ("Correct", "N/A", "Pending"):
            total += (c.get("weight") or 0)
        elif v == "Deficiency":
            deficiency = c.get("deficiency") if isinstance(c.get("deficiency"), dict) else {}
            total += float(deficiency.get("weight") or 0)
    return round(max(0.0, total - penalty))


def _score_breakdown(direction: dict, result: dict) -> dict:
    """Из чего сложился балл ИИ: сколько веса он реально проверил, а сколько
    зачёл не проверяя.

    Балл намеренно даёт «benefit of the doubt» непроверяемым критериям
    (system_api/manual), но в карточке это не видно, а вес бывает решающим: у
    Верификаторов «Регистрация» — 30 из 100, и эти 30 начисляются всегда. Балл
    здесь НЕ меняется — только становится понятно, чего он стоит."""
    verdict = {r["idx"]: r for r in result.get("per_criterion", [])}
    verified = unchecked = 0.0
    unchecked_criteria = []
    for c in direction.get("criteria", []):
        if c.get("is_critical"):
            continue
        weight = float(c.get("weight") or 0)
        row = verdict.get(c["idx"]) or {}
        if row.get("verdict") == "Pending":
            unchecked += weight
            unchecked_criteria.append({"idx": c["idx"], "name": c.get("name"),
                                       "weight": c.get("weight"),
                                       "source": row.get("source")})
        else:
            verified += weight
    return {"verified_weight": round(verified), "unchecked_weight": round(unchecked),
            "unchecked": unchecked_criteria}


def _lines_from_tokens(toks: list[dict]) -> list[dict]:
    """Soniox tokens -> review lines with confidence and source time ranges.

    Time ranges are retained so a human-selected excerpt can be tied back to the
    audio instead of existing only as model-generated prose.

    Каждая реплика несёт исходную метку голоса (`spk`): кто из голосов оператор,
    окончательно решает карточка по ответу оценки (speaker_roles, review_payload).
    Подпись здесь — предварительная: оценки ещё нет, и голос выбирается по
    самопредставлению сотрудника, а без него — кто больше говорит.
    """
    lines, seg = [], []
    cur_sp = object()
    line_start = line_end = None

    def flush():
        if seg:
            line = {"spk": None if cur_sp is None else str(cur_sp), "seg": list(seg)}
            if line_start is not None:
                line["start_ms"] = line_start
            if line_end is not None:
                line["end_ms"] = line_end
            lines.append(line)

    for t in toks:
        sp = t.get("speaker")
        if sp != cur_sp:
            flush(); seg.clear(); cur_sp = sp
            line_start = t.get("start_time_ms")
            line_end = t.get("end_time_ms")
        else:
            if line_start is None:
                line_start = t.get("start_time_ms")
            if t.get("end_time_ms") is not None:
                line_end = t.get("end_time_ms")
        txt = t.get("text", ""); c = t.get("confidence")
        timing = {k: t.get(k) for k in ("start_time_ms", "end_time_ms") if t.get(k) is not None}
        if c is not None and c < config.ASR_CONF_HARD:
            seg.append({"t": txt, "c": round(c, 2), **timing})
        elif seg and "c" not in seg[-1] and not timing:
            seg[-1]["t"] += txt
        else:
            seg.append({"t": txt, **timing})
    flush()
    return speaker_roles.assign(lines, speaker_roles.resolve(lines))


def _attach_speaker_roles(payload: dict) -> dict:
    """Стороны звонка в карточке — по ответу оценки (speaker_roles).

    Поверх результата и вне immutable-кэша, как оценка человека: подпись реплики —
    это показ, а не часть прогона. Переписку не трогаем — у сообщения сторона
    известна по направлению."""
    if (payload.get("subject_kind") or config.SUBJECT_CALL) not in config.AUDIO_SUBJECT_KINDS:
        return payload
    lines = payload.get("transcript") or []
    roles = speaker_roles.resolve(lines, payload.get("criteria"))
    if roles is not None:
        payload["transcript"] = speaker_roles.assign(lines, roles)
        payload["speaker_roles"] = roles
    return payload


def _payload_reasons(payload: dict) -> list[str]:
    return review_queue.review_reasons(
        payload.get("criteria"), payload.get("asr_mean_conf"), payload.get("media") or {},
        subject_kind=payload.get("subject_kind"))


def _cache_get(call_id, model, subject_kind=config.SUBJECT_CALL):
    try:
        conn = config.connect_ro(); cur = conn.cursor()
        cur.execute("SELECT payload FROM ai_review_cache "
                    "WHERE subject_kind=%s AND call_id=%s AND model=%s",
                    (subject_kind, call_id, model))
        row = cur.fetchone(); cur.close(); conn.close()
        return row[0] if row else None
    except Exception:
        return None  # таблицы ещё нет


# Ключи карточки, которых в проекции ai_review_cache не держим: оттуда их не читает
# никто, а весили они больше половины строки (замер 19.10.2026: трасса ~35 тыс. символов,
# транскрипт ~28 тыс. на карточку, ~19 МБ прироста базы в сутки на всю ИИ-оценку).
# Трасса поиска правил и метаданные вызовов LLM хранятся один раз — в прогоне
# (ai_evaluation_runs.payload), оттуда их и читают карточка, разбор и кэш по отпечатку.
_PROJECTION_DROPPED_KEYS = ("_retrieval_trace", "_wiki_trace", "_llm_meta")


def _projection_payload(payload: dict) -> dict:
    """Карточка для проекции ai_review_cache — КОПИЯ, исходный dict не трогаем: после
    записи тот же payload уходит во фронт (api.py, свежая оценка)."""
    slim = {key: value for key, value in payload.items()
            if key not in _PROJECTION_DROPPED_KEYS}
    # Транскрипт хранится в ai_transcript_cache; сводка дня берёт его оттуда по
    # _transcript_cache_id (digest/data.py). Снимаем, только если ссылка есть, а
    # встроенного ASR старого кэша (_asm — путь миграции в _resolve_call_source) нет.
    cache_id = payload.get("_transcript_cache_id")
    if isinstance(cache_id, int) and not isinstance(cache_id, bool) and "_asm" not in payload:
        slim.pop("transcript", None)
    return slim


def _cache_put(call_id, model, payload, strict=False, subject_kind=config.SUBJECT_CALL):
    try:
        from psycopg2.extras import Json
        conn = config.connect_rw()
        with conn, conn.cursor() as cur:
            cur.execute(
                """INSERT INTO ai_review_cache (subject_kind, call_id, model, payload, created_at)
                   VALUES (%s,%s,%s,%s, now())
                   ON CONFLICT (subject_kind, call_id, model)
                   DO UPDATE SET payload=EXCLUDED.payload, created_at=now()""",
                (subject_kind, call_id, model, Json(_projection_payload(payload))))
        conn.close()
    except Exception:
        if strict:
            raise  # пакетная оценка: потеря результата недопустима — наверху ретрай
        pass  # карточка ревью: best-effort (нет RW/таблицы) — просто не кэшируем


# Что из карточки критерия кладём в журнал оценки (ai_evaluation_meta.per_criterion).
# Читает его только счёт доверия к ИИ (_reviewed_metrics: source, ai, idx). Полная карточка
# с цитатой и комментарием — оплаченный ответ модели — хранится один раз, в прогоне
# (ai_evaluation_runs.payload.criteria); третья её копия здесь весила ~4,6 КБ на строку.
_META_CRITERION_KEYS = ("idx", "criterion_id", "source", "ai", "is_critical")


def _meta_criteria(payload: dict) -> list:
    return [{key: item[key] for key in _META_CRITERION_KEYS if key in item}
            for item in (payload.get("criteria") or []) if isinstance(item, dict)]


def _meta_upsert(call_id, model, payload, subject_kind=config.SUBJECT_CALL):
    """Журнал оценки в ai_evaluation_meta: needs_review + причины из карточки.
    Новая оценка сбрасывает след ревью (переоценили → человек проверяет заново).
    Best-effort: без RW/миграции оценка важнее журнала."""
    try:
        from psycopg2.extras import Json
        reasons = _payload_reasons(payload)
        conn = config.connect_rw()
        with conn, conn.cursor() as cur:
            cur.execute(
                """INSERT INTO ai_evaluation_meta
                     (subject_kind, call_id, direction_id, model, per_criterion,
                      asr_mean_conf, needs_review, review_reasons)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (subject_kind, call_id, model) DO UPDATE SET
                     per_criterion=EXCLUDED.per_criterion, asr_mean_conf=EXCLUDED.asr_mean_conf,
                     needs_review=EXCLUDED.needs_review, review_reasons=EXCLUDED.review_reasons,
                     review_outcome=NULL, reviewed_by=NULL, reviewed_at=NULL, created_at=now()""",
                (subject_kind, call_id, payload.get("direction_id") or 0, model,
                 Json(_meta_criteria(payload)), payload.get("asr_mean_conf"),
                 bool(reasons), Json(reasons)))
        conn.close()
    except Exception:
        logging.exception("ai-qa: не удалось записать ai_evaluation_meta (%s %s)",
                          subject_kind, call_id)


def _record_review_outcome(call_id, outcome, reviewer_id=None, *, payload=None, model=None,
                           subject_kind=config.SUBJECT_CALL):
    """Фиксирует итог ревью («confirmed» — человек согласился, «adjudicated» — исправил):
    субъект уходит из очереди. Если меты ещё нет — создаём её из immutable карточки run."""
    try:
        from psycopg2.extras import Json
        model = model or config.CLAUDE_MODEL
        payload = payload or {}
        reasons = _payload_reasons(payload)
        conn = config.connect_rw()
        with conn, conn.cursor() as cur:
            cur.execute(
                """INSERT INTO ai_evaluation_meta
                     (subject_kind, call_id, direction_id, model, per_criterion, asr_mean_conf,
                      needs_review, review_reasons, review_outcome, reviewed_by, reviewed_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now())
                   ON CONFLICT (subject_kind, call_id, model) DO UPDATE SET
                     review_outcome=EXCLUDED.review_outcome,
                     reviewed_by=EXCLUDED.reviewed_by, reviewed_at=now()""",
                (subject_kind, call_id, payload.get("direction_id") or 0, model,
                 Json(_meta_criteria(payload)), payload.get("asr_mean_conf"),
                 bool(reasons), Json(reasons), outcome, reviewer_id))
        conn.close()
    except Exception:
        logging.exception("ai-qa: не удалось записать итог ревью (%s %s)",
                          subject_kind, call_id)


def _claim_review_outcome(cur, *, call_id: int, outcome: str, reviewer_id,
                          payload: dict, model: str,
                          subject_kind: str = config.SUBJECT_CALL,
                          allow_reviewed: bool = False) -> None:
    """Atomically claim one human review for the latest run under the subject lock.

    `allow_reviewed` — повторный разбор уже проверенного прогона: поверх прежнего
    итога ложится только исправление («подтверждена» → «исправлена»); второй
    подтверждения не бывает (его отвергает _validated_adjudication_items)."""
    reasons = _payload_reasons(payload)
    cur.execute(
        """INSERT INTO ai_evaluation_meta
                 (subject_kind,call_id,direction_id,model,per_criterion,asr_mean_conf,
                  needs_review,review_reasons,review_outcome,reviewed_by,reviewed_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now())
               ON CONFLICT (subject_kind,call_id,model) DO UPDATE SET
                 direction_id=EXCLUDED.direction_id,
                 per_criterion=EXCLUDED.per_criterion,
                 asr_mean_conf=EXCLUDED.asr_mean_conf,
                 needs_review=EXCLUDED.needs_review,
                 review_reasons=EXCLUDED.review_reasons,
                 review_outcome=EXCLUDED.review_outcome,
                 reviewed_by=EXCLUDED.reviewed_by,
                 reviewed_at=now()
               WHERE ai_evaluation_meta.review_outcome IS NULL
                  OR (%s AND EXCLUDED.review_outcome = 'adjudicated')
               RETURNING id""",
        (subject_kind, int(call_id), int(payload["direction_id"]), str(model),
         Json(_meta_criteria(payload)), payload.get("asr_mean_conf"),
         bool(reasons), Json(reasons), outcome, reviewer_id, bool(allow_reviewed)),
    )
    if not cur.fetchone():
        raise ValueError("эта evaluation_run уже проверена другим запросом")


# Параллельное открытие одной карточки (двойной клик, два админа) не должно оплачивать
# ASR+LLM дважды: тяжёлый путь сериализуется на субъект, второй запрос дожидается кэша.
# Ключ — пара (тип, id): у звонка и эпизода чата свои последовательности id.
# Защита в пределах процесса; при нескольких воркерах дубль остаётся возможен, но редок.
_inflight_guard = threading.Lock()
_inflight: dict[tuple[str, int], threading.Lock] = {}
_shadow_executor = ThreadPoolExecutor(
    max_workers=max(1, int(config.env("RAG_SHADOW_WORKERS", "2"))),
    thread_name_prefix="rag-shadow")
_shadow_guard = threading.Lock()
_shadow_inflight: set[tuple[str, int, str]] = set()
_reindex_executor = ThreadPoolExecutor(
    max_workers=max(1, int(config.env("RAG_REINDEX_WORKERS", "2"))),
    thread_name_prefix="rag-reindex")
_reindex_guard = threading.Lock()
_reindex_inflight: set[str] = set()


def _call_lock(call_id: int, subject_kind: str = config.SUBJECT_CALL) -> threading.Lock:
    with _inflight_guard:
        return _inflight.setdefault((subject_kind, int(call_id)), threading.Lock())


def _schedule_shadow_variant(**kwargs):
    subject_kind = kwargs.get("subject_kind") or config.SUBJECT_CALL
    key = (subject_kind, int(kwargs["call_id"]), str(kwargs["snapshot"]["content_hash"]))
    with _shadow_guard:
        if key in _shadow_inflight:
            return
        _shadow_inflight.add(key)

    def run():
        try:
            # Cross-worker serialization and the cache re-check inside the job
            # prevent duplicate shadow spend when several users open one card.
            with runtime_store.distributed_call_lock(
                    kwargs["call_id"], subject_kind=subject_kind) as lock_acquired:
                if not lock_acquired:
                    logging.error("ai-qa: shadow run skipped because advisory lock is unavailable")
                    return
                _run_shadow_variant(**kwargs)
        finally:
            with _shadow_guard:
                _shadow_inflight.discard(key)
    _shadow_executor.submit(run)


def review_payload(call_id: int, refresh: bool = False,
                   subject_kind: str = config.SUBJECT_CALL, reviewer_id=None) -> dict:
    """Return a reproducible evaluation, independently caching the transcript and LLM/RAG.

    The immutable cache key includes prompt, scale, criterion configuration,
    retrieval settings and the knowledge snapshot.  ``refresh`` creates another
    immutable run with the same fingerprint; it never overwrites audit history.

    Opening a card never re-evaluates a subject that already has a succeeded run:
    a fingerprint mismatch serves the latest run flagged ``_stale`` instead, and
    a fresh run is started only via ``refresh=True`` (кнопка «Переоценить») or
    when the subject has no succeeded runs at all.

    ``subject_kind`` — 'call' (аудиозвонок) или 'wz_episode' (эпизод переписки
    Wazzup у Верификаторов). Отличается только источник текста; шкала, отпечатки,
    очередь ревью и разборы — общие.
    """
    call_id = int(call_id)
    subject_kind = subjects_mod.normalise_kind(subject_kind)
    with _call_lock(call_id, subject_kind):
        with runtime_store.distributed_call_lock(
                call_id, subject_kind=subject_kind) as lock_acquired:
            if not lock_acquired:
                raise RuntimeError("не удалось заблокировать субъект для безопасной оценки")
            payload = _evaluate_and_cache(call_id, config.CLAUDE_MODEL, refresh,
                                         subject_kind=subject_kind)
    # Оценка ИИ в качестве оператора (SZOV-7): строка журнала разговора догоняет
    # его последнюю оценку — новую, «Переоценить», ночную выборку и проекцию после
    # правки старого прогона. Сбой здесь оценку не роняет: догонит расписание.
    if subject_kind != config.SUBJECT_CALL:
        from . import ai_journal
        ai_journal.sync_subject_safely(subject_kind, call_id)
    # Пер-критерийная оценка человека, «Моя оценка» проверяющего, итог ревью
    # прогона и стороны звонка — поверх результата, вне immutable-кэша.
    _attach_human_review(payload, reviewer_id=reviewer_id)
    _attach_speaker_roles(payload)
    return _attach_ai_review(payload)


def _resolve_call_source(subject: dict, model: str, may_transcribe=None) -> dict:
    """Транскрипт звонка: immutable-кэш ASR, иначе GCS → Soniox → кэш. Слабую запись
    повторно распознаёт Gemini (asr/second_pass.py) — тогда источник оценки она.

    may_transcribe() — будет ли сейчас считаться оценка: платный второй проход
    делается только тогда, готовая расшифровка берётся из кэша всегда."""
    call_id, audio_path = subject["id"], subject["audio_path"]
    # Вид субъекта — у самого субъекта: тем же путём читается и звонок из АТС
    # (imported_calls), и он обязан ключевать свой транскрипт своим видом,
    # иначе поделил бы кэш со звонком журнала того же номера.
    subject_kind = subject["kind"]
    audio_fp = _audio_object_fingerprint(call_id, audio_path)
    asr_cfg = runtime_store.asr_config()
    asr_cfg_hash = content_hash(asr_cfg)
    transcript_record = None
    try:
        transcript_record = runtime_store.get_transcript(
            call_id=call_id, audio_fingerprint_value=audio_fp, asr_provider="soniox",
            asr_model=config.SONIOX_MODEL, asr_config_hash=asr_cfg_hash,
            subject_kind=subject_kind)
    except runtime_store.RuntimeSchemaUnavailable:
        if config.RAG_TRACE_REQUIRED:
            raise RuntimeError("схема immutable ASR/evaluation cache не применена")

    if transcript_record:
        asm = {"text": transcript_record["text"],
               "languages": transcript_record.get("languages") or {},
               "mean_conf": transcript_record.get("mean_conf"),
               "low_conf_spans": transcript_record.get("low_conf_spans") or []}
        lines = speaker_roles.with_speaker_ids(transcript_record.get("segments"),
                                               transcript_record.get("tokens"))
        transcript_cache_id = transcript_record["id"]
        transcript_hash = transcript_record["transcript_hash"]
        duration_ms = transcript_record.get("duration_ms")
    else:
        # Rolling-deploy migration path: reuse the old embedded ASR artifact once,
        # then write it into the dedicated immutable transcript cache.
        legacy = _cache_get(call_id, model, subject_kind)
        legacy_asm = (legacy or {}).get("_asm") if (legacy or {}).get("_audio_path") == audio_path else None
        if legacy_asm and legacy_asm.get("text"):
            asm = legacy_asm
            lines = (legacy or {}).get("transcript") or []
            tokens = None
        else:
            with tempfile.TemporaryDirectory() as td:
                dest = os.path.join(td, "audio.mp3")
                _download(audio_path, dest)
                got = soniox.transcribe_file_full(dest)
            raw_tokens, asr_meta = got["tokens"], got["meta"]
            full = soniox.assemble(raw_tokens, asr_meta)
            asm = {"text": full["text"], "languages": full["languages"],
                   "mean_conf": full["mean_conf"], "low_conf_spans": full["low_conf_spans"],
                   "duration_ms": full.get("duration_ms"), "audio_events": full.get("audio_events"),
                   "asr_meta": asr_meta}
            lines = _lines_from_tokens(raw_tokens)
            tokens = _slim_asr_tokens(raw_tokens)
        transcript_hash = content_hash(asm["text"])
        # длительность: биллинговая от вендора, иначе по последнему токену
        duration_ms = asm.get("duration_ms") or max(
            (int(token.get("end_time_ms") or 0) for token in (tokens or [])), default=None)
        try:
            transcript_cache_id = runtime_store.put_transcript(
                call_id=call_id, audio_fingerprint_value=audio_fp, asr_provider="soniox",
                asr_model=config.SONIOX_MODEL, asr_config_hash=asr_cfg_hash,
                transcript_hash=transcript_hash, text=asm["text"], segments=lines,
                tokens=tokens, payload={"asr_config": asr_cfg, "asr_meta": asm.get("asr_meta"),
                                        "audio_events": asm.get("audio_events")},
                languages=asm.get("languages"), mean_conf=asm.get("mean_conf"),
                low_conf_spans=asm.get("low_conf_spans"), duration_ms=duration_ms,
                subject_kind=subject_kind)
        except runtime_store.RuntimeSchemaUnavailable:
            if config.RAG_TRACE_REQUIRED:
                raise RuntimeError("не удалось сохранить immutable ASR artifact")
            transcript_cache_id = None
    source = {"asm": asm, "lines": lines, "transcript_cache_id": transcript_cache_id,
              "transcript_hash": transcript_hash, "source_identity": audio_fp,
              "source_model": config.SONIOX_MODEL, "source_config": asr_cfg, "asr": None,
              "duration_ms": duration_ms,
              "extra": {"call_end_party": subject.get("call_end_party") or "unknown"}}
    second = second_pass.resolve(
        call_id=call_id, subject_kind=subject_kind, audio_path=audio_path,
        audio_fingerprint=audio_fp,
        first={"mean_conf": asm.get("mean_conf"), "text": asm["text"],
               "duration_ms": duration_ms, "transcript_cache_id": transcript_cache_id},
        may_transcribe=may_transcribe or (lambda: False), download=_download)
    if second:
        source.update(second)
    return source


def _will_evaluate(call_id: int, subject_kind: str, refresh: bool) -> bool:
    """Будет ли сейчас считаться оценка: «Переоценить» либо у субъекта ещё нет
    успешного прогона. Открытие карточки с готовой оценкой её не пересчитывает — и
    платное повторное распознавание под него не запускается."""
    if refresh:
        return True
    try:
        return not runtime_store.latest_evaluation_fingerprint(call_id, subject_kind)
    except runtime_store.RuntimeSchemaUnavailable:
        return False


def _resolve_wz_episode_source(subject: dict, model: str, may_transcribe=None) -> dict:
    """Транскрипт эпизода чата: заглушки вложений заменяются их содержанием.

    Расшифровки картинок/голосовых входят в идентичность транскрипта, поэтому
    появление описания даёт НОВЫЙ прогон, а не тихо переиспользованный кэш.
    Когда сырые сообщения уже удалил 45-дневный ретеншн, переиспользуется ранее
    заморожённый транскрипт (он богаче заглушек эпизода).

    may_transcribe — общий с звонком параметр источника; у переписки повторно
    распознавать нечего, он не используется."""
    episode_id = subject["id"]
    subject_kind = subject["kind"]
    try:
        prepared = subjects_mod.prepare_wz_transcript(subject)
    except subjects_mod.SubjectNotEvaluable:
        # Ни сырых сообщений, ни снапшота. У эпизода Wazzup на этот случай есть
        # заморожённый транскрипт, у ChatApp и Chat2Desk — нет, и без запаса
        # УЖЕ ОЦЕНЁННАЯ карточка перестала бы открываться навсегда: сообщения
        # ChatApp живут 45 дней, а снапшот появляется только если чат брали в
        # журнал. Запас — immutable-транскрипт: он писался при первой оценке и
        # переживает любой ретеншн. Ничего не нашли — отказ, как и был.
        frozen = None
        try:
            frozen = runtime_store.get_latest_transcript(
                call_id=episode_id, subject_kind=subject_kind,
                asr_provider=subjects_mod.chat_source_provider(subject_kind, subject.get("source")))
        except runtime_store.RuntimeSchemaUnavailable:
            frozen = None
        if not frozen:
            raise
        stored = frozen.get("payload") or {}
        asm = {"text": frozen["text"], "languages": {}, "mean_conf": None,
               "low_conf_spans": []}
        media_stats = stored.get("media_stats") or {"total": 0, "ready": 0, "failed": 0}
        return {"asm": asm, "lines": frozen.get("segments") or [],
                "transcript_cache_id": frozen["id"],
                "transcript_hash": frozen["transcript_hash"],
                # Идентичность источника берём из ПЕЙЛОАДА прогона: сама строка
                # кэша её колонкой не отдаёт (_TRANSCRIPT_COLUMNS), а чатовый
                # писатель кладёт source_identity в payload именно на этот случай.
                "source_identity": stored.get("source_identity") or frozen["transcript_hash"],
                "source_model": subjects_mod.WZ_SOURCE_MODEL,
                "source_config": stored.get("source_config") or {},
                "extra": {"media": dict(media_stats, source="expired"),
                          "chat": _chat_extra(subject)}}
    source_identity = prepared["source_identity"]
    cfg, cfg_hash = prepared["source_config"], prepared["source_config_hash"]
    transcript_record = None
    try:
        transcript_record = runtime_store.get_transcript(
            call_id=episode_id, audio_fingerprint_value=source_identity,
            asr_provider=prepared["provider"], asr_model=prepared["model"],
            asr_config_hash=cfg_hash, subject_kind=subject_kind)
        if transcript_record is None and prepared["media_source"] == "expired":
            transcript_record = runtime_store.get_latest_transcript(
                call_id=episode_id, subject_kind=subject_kind,
                asr_provider=prepared["provider"])
    except runtime_store.RuntimeSchemaUnavailable:
        if config.RAG_TRACE_REQUIRED:
            raise RuntimeError("схема immutable ASR/evaluation cache не применена")

    if transcript_record:
        text = transcript_record["text"]
        lines = transcript_record.get("segments") or []
        transcript_cache_id = transcript_record["id"]
        transcript_hash = transcript_record["transcript_hash"]
        stored = transcript_record.get("payload") or {}
        media_source = stored.get("media_source") or prepared["media_source"]
        media_stats = stored.get("media_stats") or prepared["media_stats"]
        source_identity = stored.get("source_identity") or source_identity
        cfg = stored.get("source_config") or cfg
    else:
        text, lines = prepared["text"], prepared["lines"]
        media_source, media_stats = prepared["media_source"], prepared["media_stats"]
        transcript_hash = content_hash(text)
        try:
            transcript_cache_id = runtime_store.put_transcript(
                call_id=episode_id, audio_fingerprint_value=source_identity,
                asr_provider=prepared["provider"], asr_model=prepared["model"],
                asr_config_hash=cfg_hash, transcript_hash=transcript_hash, text=text,
                segments=lines, tokens=None,
                payload={"source_config": cfg, "media_source": media_source,
                         "media_stats": media_stats, "source_identity": source_identity},
                languages=None, mean_conf=None, low_conf_spans=None, duration_ms=None,
                subject_kind=subject_kind)
        except runtime_store.RuntimeSchemaUnavailable:
            if config.RAG_TRACE_REQUIRED:
                raise RuntimeError("не удалось сохранить immutable транскрипт эпизода")
            transcript_cache_id = None

    asm = {"text": text, "languages": {}, "mean_conf": None, "low_conf_spans": []}
    return {"asm": asm, "lines": lines, "transcript_cache_id": transcript_cache_id,
            "transcript_hash": transcript_hash, "source_identity": source_identity,
            "source_model": prepared["model"], "source_config": cfg,
            "extra": {"media": dict(media_stats, source=media_source),
                      "chat": _chat_extra(subject)}}


def _chat_extra(subject: dict) -> dict:
    """Шапка переписки для карточки. У заявки Chat2Desk эпизодных полей нет —
    ни границ эпизода, ни доли ответов, — поэтому собираем то, что есть, а не
    падаем на отсутствующем ключе."""
    started, ended = subject.get("started_at"), subject.get("ended_at")
    out = {"source": subject["kind"],
           "channel_id": subject.get("channel_id"),
           "chat_id": subject.get("chat_id"),
           "chat_type": subject.get("chat_type") or subject.get("transport"),
           "contact_name": subject.get("contact_name"),
           "contact_phone": subject.get("contact_phone"),
           "started_at": started.isoformat() if started is not None else None,
           "ended_at": ended.isoformat() if ended is not None else None,
           "messages_count": subject.get("messages_count"),
           "inbound_count": subject.get("inbound_count"),
           "operator_share": subject.get("operator_share"),
           "human_outbound_count": subject.get("human_outbound_count"),
           "force_closed": subject.get("force_closed"),
           "authors": subject.get("authors") or []}
    if subject["kind"] == config.SUBJECT_C2D_SNAPSHOT:
        out["request_id"] = subject.get("request_id")
        out["dialog_id"] = subject.get("dialog_id")
        out["channel_name"] = subject.get("channel_name")
        day = subject.get("day")
        out["day"] = day.isoformat() if day is not None else None
        if subject.get("source") == config.SYN_SNAPSHOT_SOURCE:
            # Эпизод Syntony (SZOV-9): шапке карточки — откуда чат, заявки у него нет.
            out["snapshot_source"] = config.SYN_SNAPSHOT_SOURCE
    return out


# Звонок из АТС читается тем же путём, что и звонок из журнала: запись уже лежит
# в GCS, распознаёт её тот же Soniox. Переписка ChatApp/Chat2Desk — тем же путём,
# что эпизод Wazzup: отличается только СБОРКА сообщений (см. subjects.chat_messages),
# а кэш транскрипта, вложения и идентичность общие.
_SOURCE_RESOLVERS = {config.SUBJECT_CALL: _resolve_call_source,
                     config.SUBJECT_IMPORTED_CALL: _resolve_call_source,
                     config.SUBJECT_WZ_EPISODE: _resolve_wz_episode_source,
                     config.SUBJECT_C2D_SNAPSHOT: _resolve_wz_episode_source,
                     config.SUBJECT_CA_EPISODE: _resolve_wz_episode_source}


def _evaluate_and_cache(call_id: int, model: str, refresh: bool,
                        subject_kind: str = config.SUBJECT_CALL) -> dict:
    """Общий хвост оценки для любого субъекта: шкала → знания → отпечаток →
    кэш/переоценка → прогон модели → immutable-запись → карточка."""
    subject = subjects_mod.load(subject_kind, call_id)
    subjects_mod.require_evaluable(subject)
    # Шкала может лежать НЕ на направлении оператора: у звонка обзвона она задана
    # самой строке (imported_calls.qa_direction_id), у переписки ТЭЗ — чатовой
    # картой («ТП линия» → «ТП чат», как у человеческой оценки «Случайного чата»).
    # Правило одно на карточку, очередь, «Мою оценку» и пакет — иначе они расходятся
    # в пометке «устарела» и в 409 scale_changed. «Нет направления» — только когда
    # нет и шкалы: своя шкала звонка не зависит от того, заведён ли оператор.
    direction_id = subjects_mod.scale_direction_id(subject)
    if direction_id is None:
        raise ValueError("у субъекта нет направления — нет мониторинговой шкалы")
    source = _SOURCE_RESOLVERS[subject_kind](
        subject, model, may_transcribe=lambda: _will_evaluate(call_id, subject_kind, refresh))
    # До кэша оценок, а не только до модели: готовая оценка секундной записи тоже не
    # показывается — иначе убранная из очереди вернулась бы первым же открытием карточки.
    subjects_mod.require_recording_length(source.get("duration_ms"))
    asm, lines = source["asm"], source["lines"]
    transcript_cache_id = source["transcript_cache_id"]
    transcript_hash = source["transcript_hash"]

    direction = criteria_mod.load_direction(direction_id)
    cc.apply_to_direction(direction)
    # Дальше работаем с каноническим id направления: у старого звонка direction_id
    # может указывать на архивную версию шкалы — критерии берутся из неё (баллы
    # позиционные), а rollout/знания/прогоны ключуются живой строкой направления.
    direction_id = int(direction["id"])
    # Отдел для промпта считаем ТОЙ ЖЕ функцией, что и пометка «устарела»
    # (_direction_identity_context), и от КАНОНИЧЕСКОГО направления. Иначе два
    # места считали бы отдел по-разному — у архивной строки шкалы department_id
    # может отличаться, — и каждая карточка показывалась бы устаревшей.
    department_code = _direction_department_code(direction_id) or subject.get("department_code")
    from .rag import knowledge
    knowledge_conn = config.connect_rw()
    try:
        with knowledge_conn:
            knowledge_ctx = knowledge.ensure_knowledge_context(knowledge_conn, direction=direction)
    finally:
        knowledge_conn.close()
    scale_revision_id = knowledge_ctx["scale_revision_id"]
    snapshot = knowledge_ctx["snapshot"]
    rollout = _rag_rollout(direction_id, call_id, subject_kind)
    primary_use_rag = bool(rollout["rag_enabled"])
    transcript_identity = transcript_fingerprint(
        audio_fingerprint=source["source_identity"], asr_model=source["source_model"],
        asr_config=source["source_config"], transcript=asm["text"])
    # Кто завершил звонок — данные телефонии, вводная наравне с транскриптом.
    call_end_party = subject.get("call_end_party")
    # И когда: конец звонка по голосам и время до отбоя (конец записи). Только по
    # расшифровке Soniox — у второго прохода Gemini время реплик грубее, по отрезкам, —
    # и только в отделах, где «конец записи = отбой» сверен (call_end.TIMELINE_DEPARTMENTS).
    call_end_timeline = (call_end.timeline(lines, source.get("duration_ms"))
                         if subject_kind in config.AUDIO_SUBJECT_KINDS and not source.get("asr")
                         and department_code in call_end.TIMELINE_DEPARTMENTS
                         else None)
    fingerprint, fingerprint_components, retrieval_cfg = _evaluation_identity(
        transcript_hash=transcript_identity, direction=direction,
        knowledge_snapshot=snapshot, use_rag=primary_use_rag,
        subject_kind=subject_kind, department=department_code,
        call_end_party=call_end_party)
    audio_path = subject.get("audio_path")

    if not refresh:
        try:
            cached_run = runtime_store.get_cached_evaluation(
                call_id=call_id, evaluation_fingerprint=fingerprint,
                subject_kind=subject_kind)
        except runtime_store.RuntimeSchemaUnavailable:
            cached_run = None
            if config.RAG_TRACE_REQUIRED:
                raise RuntimeError("схема immutable evaluation cache не применена")
        serving_stale = False
        if cached_run:
            cached = dict(cached_run["payload"] or {})
            cached["criteria"] = [dict(item) for item in (cached.get("criteria") or [])]
            if (not cached_run.get("is_latest") or
                    not _hydrate_cached_card_binding(cached, cached_run)):
                cached_run = None
        if not cached_run:
            # Сохранённая оценка не совпала с актуальной конфигурацией (или прогона
            # под текущий fingerprint нет). Открытие карточки НЕ переоценивает субъект:
            # отдаём последний прогон с пометкой «оценка устарела», пересчёт — только
            # явной кнопкой «Переоценить» (refresh=True). Свежая оценка при открытии
            # запускается лишь когда успешных прогонов у субъекта нет вовсе.
            try:
                latest_run = runtime_store.get_latest_evaluation(
                    call_id=call_id, subject_kind=subject_kind)
            except runtime_store.RuntimeSchemaUnavailable:
                latest_run = None
            if latest_run:
                cached = dict(latest_run["payload"] or {})
                cached["criteria"] = [dict(item) for item in (cached.get("criteria") or [])]
                if _hydrate_cached_card_binding(cached, latest_run):
                    cached_run = latest_run
                    serving_stale = (
                        str(latest_run.get("evaluation_fingerprint")) != str(fingerprint))
                else:
                    logging.info(
                        "ai-qa: latest run %s payload is incompatible; evaluating a fresh run",
                        latest_run.get("id"))
        if cached_run:
            transcript_cached = (
                runtime_store.get_transcript_by_id(cached_run["transcript_cache_id"])
                if cached_run["transcript_cache_id"] is not None else None)
            if transcript_cached:
                cached["transcript"] = speaker_roles.with_speaker_ids(
                    transcript_cached.get("segments"), transcript_cached.get("tokens"))
                cached["asr"] = second_pass.card_note(transcript_cached.get("payload"))
                cached["languages"] = transcript_cached.get("languages") or cached.get("languages") or {}
                cached["asr_mean_conf"] = transcript_cached.get("mean_conf") or 0
            cached["_transcript_cache_id"] = cached_run["transcript_cache_id"]
            if not serving_stale:
                # У устаревшего прогона свой транскрипт-компонент — не подменяем его
                # хэшем текущей конфигурации ASR.
                cached["_transcript_hash"] = transcript_hash
            cached["_audio_path"] = audio_path
            cached["_cached"] = True
            cached["_stale"] = serving_stale
            cached["subject_kind"] = subject_kind
            if serving_stale and isinstance(cached.get("evaluation"), dict):
                cached["evaluation"]["stale"] = True
            cached["audio_url"] = _signed_url(audio_path)
            # Свежие данные субъекта (вложения, доля ответов, ссылки на медиа)
            # живут вне immutable-кэша: карточка должна показывать их «на сейчас».
            for key, value in (source.get("extra") or {}).items():
                cached[key] = value
            cached["eligibility"] = subjects_mod.eligibility(subject)["detail"]
            # Момент разговора — тоже «на сейчас», а не из снимка оценки: у
            # звонков из АТС, оценённых до исправления пояса (ТЗ #317, сверка
            # 24.09), в снимке застыло время на пять часов позже настоящего.
            if subject.get("datetime"):
                cached["datetime"] = subject.get("datetime")
            if rollout["shadow_enabled"] and not serving_stale:
                _schedule_shadow_variant(
                    call_id=call_id, subject_kind=subject_kind,
                    direction_id=direction_id, direction=direction, asm=asm,
                    transcript_cache_id=transcript_cache_id, transcript_hash=transcript_hash,
                    transcript_identity=transcript_identity,
                    scale_revision_id=scale_revision_id, snapshot=snapshot,
                    primary_run_id=cached_run["id"], pair_id=cached_run.get("pair_id"),
                    refresh=False, department=department_code,
                    call_end_party=call_end_party, call_end_timeline=call_end_timeline)
            legacy_fixed = _normalise_legacy_ai_verdicts(cached)
            # Keep the legacy queue projection available, but adjudication itself
            # is bound only to the immutable run metadata hydrated above. Прогон с
            # «Error» заодно чинит свою проекцию: списки и очередь читают балл оттуда.
            if legacy_fixed or not _cache_get(call_id, model, subject_kind):
                _cache_put(call_id, model, cached, subject_kind=subject_kind)
            cached["rag_now"] = _rag_now(rollout)
            _attach_current_scale(cached, direction)
            return cached

    # Пометка для ревьюера: звонок уже оценивался, но пригодного immutable-прогона
    # не нашлось (карточка из старого кэша до immutable-хранилища либо повреждённый
    # payload) — это переоценка устаревшей оценки, а не первая оценка звонка.
    # Штатное несовпадение fingerprint сюда не попадает: такие карточки открываются
    # без переоценки (см. ветку serving_stale выше).
    previous_evaluation_stale = False
    if not refresh:
        try:
            prior_fp = runtime_store.latest_evaluation_fingerprint(call_id, subject_kind)
        except runtime_store.RuntimeSchemaUnavailable:
            prior_fp = None
        previous_evaluation_stale = (bool(prior_fp)
                                     or bool(_cache_get(call_id, model, subject_kind)))

    crit_meta = {c["idx"]: c for c in direction["criteria"]}
    run_id = runtime_store.new_run_id()
    pair_id = runtime_store.new_run_id() if rollout["shadow_enabled"] else None
    started_at = runtime_store.now_utc()
    try:
        result = evaluator.evaluate(
            asm["text"], direction, asr_low_spans=asm["low_conf_spans"],
            use_rag=primary_use_rag, knowledge_snapshot_id=snapshot["id"],
            subject_kind=subject_kind, department=department_code,
            call_end_party=fingerprint_components["call_end_party"], subject_id=call_id,
            call_end_timeline=call_end_timeline)
        completed_at = runtime_store.now_utc()
    except Exception as exc:
        completed_at = runtime_store.now_utc()
        # The evaluator may fail after retrieval (for example at the LLM call).
        # Without a completed trace we must not classify that as a retrieval outage.
        failure_payload = {"id": subject["id"], "direction_id": direction_id,
                           "subject_kind": subject_kind}
        try:
            runtime_store.save_evaluation_run(
                run_id=run_id, call_id=call_id, direction_id=direction_id,
                subject_kind=subject_kind,
                transcript_cache_id=transcript_cache_id, transcript_hash=transcript_hash,
                evaluation_fingerprint=fingerprint,
                fingerprint_components=fingerprint_components,
                run_kind="force" if refresh else "standard", model=model,
                model_config_hash=content_hash(fingerprint_components["model_config"]),
                prompt_hash=fingerprint_components["prompt_hash"],
                output_schema_hash=fingerprint_components["output_schema_hash"],
                output_schema_version="ai-qa-evaluation-v2",
                criteria_hash=direction["scale_hash"],
                criterion_config_hash=fingerprint_components["criterion_config_hash"],
                scale_revision_id=scale_revision_id, knowledge_snapshot_id=snapshot["id"],
                knowledge_revision=snapshot["knowledge_revision"],
                retrieval_config=retrieval_cfg, status="failed", per_criterion=[],
                payload=failure_payload, started_at=started_at, completed_at=completed_at,
                pair_id=pair_id,
                error_code=type(exc).__name__, error_message=str(exc)[:2000])
        except Exception:
            logging.exception("ai-qa: failed to persist failed evaluation run %s", run_id)
        raise

    criteria = []
    for v in result["per_criterion"]:
        cm = crit_meta.get(v["idx"], {})
        criteria.append({
            "idx": v["idx"], "criterion_id": cm.get("criterion_id"),
            "name": v["name"], "is_critical": bool(cm.get("is_critical")),
            "deficiency": cm.get("deficiency") if isinstance(cm.get("deficiency"), dict) else None,
            "source": v["source"], "ai": v["verdict"], "conf": v["confidence"],
            "evidence": v["evidence_quote"], "comment": v["comment"], "model": v.get("model"),
        })

    payload = {
        "id": subject["id"], "subject_kind": subject_kind,
        # Подпись — направления ШКАЛЫ, если звонок оценён по своей: по payload->>'direction'
        # дашборд группирует критерии, и критерии обзвона иначе встали бы под «Основой».
        # Так же и у переоценки разговора переведённого сотрудника — по прежней оценке.
        "direction_id": direction_id,
        "direction": subjects_mod.scale_direction_name(subject),
        "operator": subject.get("operator") or "—", "datetime": subject.get("datetime"),
        "human_score": subject.get("human_score"),
        "languages": asm["languages"], "asr_mean_conf": asm["mean_conf"] or 0,
        "asr": source.get("asr"),
        "transcript": lines, "criteria": criteria,
        "ai_score": _ai_score(direction, result),
        "score_breakdown": _score_breakdown(direction, result),
        "_audio_path": audio_path,
        "_transcript_cache_id": transcript_cache_id,
        "_transcript_hash": transcript_hash,
        "_evaluation_run_id": run_id,
        "_scale_revision_id": scale_revision_id,
        "_knowledge_snapshot_id": snapshot["id"],
        "_evaluation_fingerprint": fingerprint,
        "_pair_id": pair_id,
        "_retrieval_trace": result.get("retrieval_trace") or {},
        "_wiki_trace": result.get("wiki_trace") or {},
        "wiki_sources": result.get("wiki_sources") or [],
        "_llm_meta": result.get("_llm_meta") or {},
        "_previous_evaluation_stale": previous_evaluation_stale,
    }
    payload["evaluation"] = _evaluation_summary(
        run_id=run_id, fingerprint=fingerprint, knowledge_snapshot=snapshot,
        trace=payload["_retrieval_trace"], rollout=rollout,
        wiki_trace=payload["_wiki_trace"])
    for key, value in (source.get("extra") or {}).items():
        payload[key] = value

    # Keep ASR in ai_transcript_cache.  The immutable evaluation row stores only
    # references and evaluation output; the compatibility pointer remains a
    # hydrated card for the current frontend/review validator.
    persisted_payload = dict(payload)
    persisted_payload.pop("transcript", None)
    persisted_payload.pop("_audio_path", None)
    runtime_store.save_evaluation_run(
        run_id=run_id, call_id=call_id, direction_id=direction_id,
        subject_kind=subject_kind,
        transcript_cache_id=transcript_cache_id, transcript_hash=transcript_hash,
        evaluation_fingerprint=fingerprint, fingerprint_components=fingerprint_components,
        run_kind="force" if refresh else "standard", model=model,
        model_config_hash=content_hash(fingerprint_components["model_config"]),
        prompt_hash=fingerprint_components["prompt_hash"],
        output_schema_hash=fingerprint_components["output_schema_hash"],
        output_schema_version="ai-qa-evaluation-v2", criteria_hash=direction["scale_hash"],
        criterion_config_hash=fingerprint_components["criterion_config_hash"],
        scale_revision_id=scale_revision_id, knowledge_snapshot_id=snapshot["id"],
        knowledge_revision=snapshot["knowledge_revision"], retrieval_config=retrieval_cfg,
        status="succeeded", per_criterion=result.get("per_criterion") or [],
        payload=persisted_payload, started_at=started_at, completed_at=completed_at,
        pair_id=pair_id, llm_meta=result.get("_llm_meta"))

    if rollout["shadow_enabled"]:
        _schedule_shadow_variant(
            call_id=call_id, subject_kind=subject_kind,
            direction_id=direction_id, direction=direction, asm=asm,
            transcript_cache_id=transcript_cache_id, transcript_hash=transcript_hash,
            transcript_identity=transcript_identity,
            scale_revision_id=scale_revision_id, snapshot=snapshot,
            primary_run_id=run_id, pair_id=pair_id, refresh=refresh,
            department=department_code, call_end_party=call_end_party,
            call_end_timeline=call_end_timeline)

    _cache_put(call_id, model, payload, subject_kind=subject_kind)
    _meta_upsert(call_id, model, payload, subject_kind=subject_kind)
    payload["_cached"] = False
    payload["audio_url"] = _signed_url(audio_path)
    payload["eligibility"] = subjects_mod.eligibility(subject)["detail"]
    payload["rag_now"] = _rag_now(rollout)
    _attach_current_scale(payload, direction)
    return payload


def _attach_current_scale(card: dict, direction: dict) -> None:
    """Действующая шкала субъекта — по ней сохраняется «Моя оценка»
    (subjects.scale_direction_id, канонический id).

    Карточка из прежнего прогона несёт шкалу, по которой оценивал ИИ, а действующая
    могла с тех пор уехать на другое направление — звонку задали свою шкалу (перевод
    сотрудника её не меняет: шкала оценённого разговора — его оценки). Сверку с ней
    делает _attach_scale. Как rag_now — «на сейчас»: ни в immutable-прогон, ни в
    проекцию ai_review_cache не пишется."""
    card["scale_direction_id"] = int(direction["id"])
    card["scale_direction"] = direction.get("name")


def _rag_now(rollout: dict) -> dict:
    """Как направление оценивается СЕЙЧАС — для обещаний карточки «ИИ учтёт».

    В прогоне режим застыл на момент оценки (у пакетного — просто «batch»), а
    исправление попадёт в оценки по сегодняшнему режиму. В кэш не пишется.
    auto_activation — включит ли сохранение правило само (_activation_voids_approval)."""
    return {"mode": rollout.get("mode"),
            "auto_activation": not _activation_voids_approval(rollout)}


def _run_shadow_variant(*, call_id: int, direction_id: int, direction: dict, asm: dict,
                        transcript_cache_id, transcript_hash: str, transcript_identity: str,
                        scale_revision_id: int,
                        snapshot: dict, primary_run_id: str, pair_id: str | None,
                        refresh: bool, subject_kind: str = config.SUBJECT_CALL,
                        department=None, call_end_party=None, call_end_timeline=None):
    """Best-effort paired RAG-on run; it never changes the user-facing verdict."""
    fingerprint, components, retrieval_cfg = _evaluation_identity(
        transcript_hash=transcript_identity, direction=direction,
        knowledge_snapshot=snapshot, use_rag=True,
        subject_kind=subject_kind, department=department,
        call_end_party=call_end_party)
    if not refresh:
        try:
            if runtime_store.get_cached_evaluation(
                    call_id=call_id, evaluation_fingerprint=fingerprint,
                    run_kinds=("shadow",), subject_kind=subject_kind):
                return
        except Exception:
            pass
    run_id = runtime_store.new_run_id()
    started = runtime_store.now_utc()
    try:
        result = evaluator.evaluate(
            asm["text"], direction, asr_low_spans=asm.get("low_conf_spans") or [],
            use_rag=True, knowledge_snapshot_id=snapshot["id"],
            subject_kind=subject_kind, department=department,
            call_end_party=components["call_end_party"], subject_id=call_id,
            call_end_timeline=call_end_timeline)
        completed = runtime_store.now_utc()
        shadow_payload = {
            "id": call_id, "subject_kind": subject_kind, "direction_id": direction_id,
            "criteria": result.get("per_criterion") or [],
            "overall_comment": result.get("overall_comment"),
            "_primary_run_id": primary_run_id,
            "_pair_id": pair_id,
            "_retrieval_trace": result.get("retrieval_trace") or {},
            "_wiki_trace": result.get("wiki_trace") or {},
            "wiki_sources": result.get("wiki_sources") or [],
            "_llm_meta": result.get("_llm_meta") or {},
        }
        runtime_store.save_evaluation_run(
            run_id=run_id, call_id=call_id, direction_id=direction_id,
            subject_kind=subject_kind,
            transcript_cache_id=transcript_cache_id, transcript_hash=transcript_hash,
            evaluation_fingerprint=fingerprint, fingerprint_components=components,
            run_kind="shadow", model=config.CLAUDE_MODEL,
            model_config_hash=content_hash(components["model_config"]),
            prompt_hash=components["prompt_hash"],
            output_schema_hash=components["output_schema_hash"],
            output_schema_version="ai-qa-evaluation-v2", criteria_hash=direction["scale_hash"],
            criterion_config_hash=components["criterion_config_hash"],
            scale_revision_id=scale_revision_id, knowledge_snapshot_id=snapshot["id"],
            knowledge_revision=snapshot["knowledge_revision"], retrieval_config=retrieval_cfg,
            status="succeeded", per_criterion=result.get("per_criterion") or [],
            payload=shadow_payload, started_at=started, completed_at=completed,
            pair_id=pair_id, primary_run_id=primary_run_id,
            llm_meta=result.get("_llm_meta"))
    except Exception as exc:
        logging.exception("ai-qa: shadow RAG run failed for %s %s", subject_kind, call_id)
        completed = runtime_store.now_utc()
        try:
            runtime_store.save_evaluation_run(
                run_id=run_id, call_id=call_id, direction_id=direction_id,
                subject_kind=subject_kind,
                transcript_cache_id=transcript_cache_id, transcript_hash=transcript_hash,
                evaluation_fingerprint=fingerprint, fingerprint_components=components,
                run_kind="shadow", model=config.CLAUDE_MODEL,
                model_config_hash=content_hash(components["model_config"]),
                prompt_hash=components["prompt_hash"],
                output_schema_hash=components["output_schema_hash"],
                output_schema_version="ai-qa-evaluation-v2", criteria_hash=direction["scale_hash"],
                criterion_config_hash=components["criterion_config_hash"],
                scale_revision_id=scale_revision_id, knowledge_snapshot_id=snapshot["id"],
                knowledge_revision=snapshot["knowledge_revision"], retrieval_config=retrieval_cfg,
                status="failed", per_criterion=[],
                payload={"id": call_id, "subject_kind": subject_kind,
                         "_primary_run_id": primary_run_id,
                         "_retrieval_trace": {"status": "degraded", "errors": [str(exc)]}},
                started_at=started, completed_at=completed,
                pair_id=pair_id, primary_run_id=primary_run_id,
                error_code=type(exc).__name__, error_message=str(exc)[:2000])
        except Exception:
            logging.exception("ai-qa: failed to persist shadow failure for call %s", call_id)


def criteria_config_get(direction_id: int) -> dict:
    """Критерии направления с текущим источником оценки (таблица + эвристика)."""
    d = criteria_mod.load_direction(direction_id)
    cc.apply_to_direction(d)
    return {
        "direction_id": d["id"], "name": d["name"],
        "scale_hash": d.get("scale_hash"),
        "criteria": [{"idx": c["idx"], "criterion_id": c.get("criterion_id"), "name": c["name"],
                      "is_critical": bool(c["is_critical"]), "source": c["eval_source"]}
                     for c in d["criteria"]],
    }


def criteria_config_set(direction_id: int, items: list[dict]) -> int:
    """Атомарно сохраняет классификацию текущей шкалы по stable criterion_id."""
    direction = criteria_mod.load_direction(int(direction_id))
    cc.apply_to_direction(direction)
    requested = list(items or [])
    if not requested:
        return 0

    by_idx = {c["idx"]: c for c in direction["criteria"]}
    by_id = {str(c["criterion_id"]): c for c in direction["criteria"]}
    overrides, seen = {}, set()
    for item in requested:
        supplied_id = str(item.get("criterion_id") or "").strip()
        supplied_idx = int(item["criterion_idx"])
        criterion = by_id.get(supplied_id) if supplied_id else by_idx.get(supplied_idx)
        if criterion is None:
            identity = supplied_id or supplied_idx
            raise ValueError(f"критерий {identity} отсутствует в текущей шкале")
        if supplied_id and supplied_idx != int(criterion["idx"]):
            raise ValueError(
                f"criterion_idx {supplied_idx} не соответствует criterion_id {supplied_id!r} "
                "в текущей шкале")
        criterion_id = str(criterion["criterion_id"])
        if criterion_id in seen:
            raise ValueError(f"критерий {criterion_id!r} указан повторно")
        if item.get("eval_source") not in cc.SOURCES:
            raise ValueError(f"неизвестный источник: {item.get('eval_source')}")
        seen.add(criterion_id)
        overrides[criterion_id] = item["eval_source"]

    complete = []
    for criterion in direction["criteria"]:
        criterion_id = str(criterion["criterion_id"])
        source = overrides.get(criterion_id, criterion.get("eval_source"))
        criterion["eval_source"] = source
        complete.append({
            "criterion_idx": int(criterion["idx"]),
            "criterion_id": criterion_id,
            "eval_source": source,
        })

    from .rag import knowledge
    conn = config.connect_rw()
    try:
        scale_revision_id = None
        try:
            scale_revision_id = knowledge.sync_scale_revision(
                conn, direction_id=direction["id"],
                scale_hash=direction.get("scale_hash") or "",
                criteria=direction["criteria"],
            )
        except Exception as exc:
            # During a rolling migration the immutable scale tables may not yet
            # exist.  Data/constraint failures are never treated as compatibility.
            if getattr(exc, "pgcode", None) not in {"42P01", "42703"}:
                raise
            conn.rollback()
            logging.warning("ai-qa: scale revision schema is not available yet; "
                            "saving legacy criterion config")
        cc.replace_config(direction["id"], scale_revision_id, complete, conn=conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return len(requested)


# ── Указания направления для ИИ (qa_direction_guidance) ───────────────────────
#
# Правила шкалы и справка по процессу, которые не помещаются в описание одного
# критерия. Уходят блоком в конец системного промпта (evaluator.build_system) и
# входят в prompt_hash: сохранение помечает оценки направления устаревшими, пересчёт —
# кнопкой «Переоценить». Предел длины — чтобы справка оставалась справкой: GLM
# кэширует системный блок, но каждая тысяча знаков всё равно едет в каждую оценку.
GUIDANCE_MAX_CHARS = 12000


def _canonical_direction_id(cur, direction_id) -> int:
    """Живая строка направления: указания, как и критерии, хранятся у неё, а архивная
    версия шкалы читает их оттуда (criteria.load_direction)."""
    cur.execute("SELECT COALESCE(canonical_id, id) FROM directions WHERE id = %s",
                (int(direction_id),))
    row = cur.fetchone()
    if not row:
        raise ValueError(f"направление {direction_id} не найдено")
    return int(row[0])


def direction_guidance_get(direction_id: int) -> dict:
    """{direction_id, guidance, updated_at, updated_by, max_length}; указаний нет —
    guidance ''. Таблицы ещё нет (42P01) — тоже «указаний нет», как в load_direction."""
    conn = config.connect_ro()
    try:
        cur = conn.cursor(); cur.execute("SET client_encoding TO 'UTF8'")
        canonical = _canonical_direction_id(cur, direction_id)
        try:
            cur.execute(
                f"""SELECT g.guidance, TO_CHAR({_local('g.updated_at')}, 'DD.MM.YYYY HH24:MI'),
                           u.name
                      FROM qa_direction_guidance g
                      LEFT JOIN users u ON u.id = g.updated_by
                     WHERE g.direction_id = %s""", (canonical,))
            row = cur.fetchone()
        except Exception as exc:
            if getattr(exc, "pgcode", None) != "42P01":
                raise
            row = None
        cur.close()
    finally:
        conn.close()
    return {"direction_id": canonical, "guidance": (row[0] or "") if row else "",
            "updated_at": row[1] if row else None, "updated_by": row[2] if row else None,
            "max_length": GUIDANCE_MAX_CHARS}


def direction_guidance_set(direction_id: int, guidance, user_id) -> dict:
    """Сохраняет указания направления; пустой текст их удаляет. Возвращает то же, что
    direction_guidance_get.

    Текст хранится в том виде, в каком уйдёт в промпт (evaluator._guidance_text:
    единые переводы строк, без пустых краёв): иначе пробел в конце менял бы
    prompt_hash, не меняя ничего для человека."""
    if guidance is not None and not isinstance(guidance, str):
        raise ValueError("guidance: ожидается текст")
    text = evaluator._guidance_text(guidance)
    if len(text) > GUIDANCE_MAX_CHARS:
        raise ValueError(f"указания длиннее {GUIDANCE_MAX_CHARS} знаков — сократите текст")
    conn = config.connect_rw()
    try:
        with conn, conn.cursor() as cur:
            canonical = _canonical_direction_id(cur, direction_id)
            if text:
                cur.execute(
                    """INSERT INTO qa_direction_guidance (direction_id, guidance, updated_by, updated_at)
                       VALUES (%s, %s, %s, now())
                       ON CONFLICT (direction_id) DO UPDATE SET
                         guidance = EXCLUDED.guidance, updated_by = EXCLUDED.updated_by,
                         updated_at = now()""",
                    (canonical, text, int(user_id) if user_id is not None else None))
            else:
                cur.execute("DELETE FROM qa_direction_guidance WHERE direction_id = %s",
                            (canonical,))
    finally:
        conn.close()
    return direction_guidance_get(canonical)


def _rules_of_deals_predicate(cur, marketing):
    """(sql, params): правило каталога выведено из разговора, чья сделка подходит.

    Путь: версия правила → исходный разбор (qa_adjudication_cases) → разговор →
    связка со сделкой. Подзапрос НЕкоррелированный (IN по id версии): внутри
    него живут те же псевдонимы, что у списков (rc, c, e, ic…), а снаружи
    каталог тоже назван `c` — коррелированный EXISTS путал бы их.
    Модуль не развернулся — правило не подходит ни одно (пусто, а не всё).
    """
    if not _marketing_ready(cur):
        return "FALSE", []
    mkt_sql, mkt_params = mkt.predicate(
        marketing,
        operator_id_sql=_SUBJECT_OPERATOR_ID,
        group_of_person=lambda person: _SUBJECT_GROUP_ID.format(op=person, day=_SUBJECT_DAY),
    )
    return ("c.rule_version_id IN (SELECT rc.version_id::text FROM ("
            " SELECT v.id AS version_id, COALESCE(ac.subject_kind, 'call') AS subject_kind,"
            " ac.call_id FROM qa_policy_rule_versions v"
            " JOIN qa_adjudication_cases ac ON ac.id = v.source_case_id) rc"
            + _SUBJECT_JOIN + mkt.JOIN_SQL + " WHERE TRUE" + mkt_sql + ")",
            list(mkt_params))


# День разбора — день создания правила по Алматы (created_at — timestamptz).
# Тот же день стоит подписью в карточке «Базы разборов»: считай фильтр периода
# день иначе, чем подпись, человек выбирал бы «10 ноября» и не находил карточку
# с датой 10.11 (разбор в полночь по Алматы — ещё вчера по UTC).
_RULE_DAY = "(c.created_at AT TIME ZONE 'Asia/Almaty')::date"


def adjudications_list(direction=None, q=None, *, status=None, index_status=None,
                       page=1, page_size=20, allowed_direction_ids=None,
                       department=None, filters=None, date_from=None, date_to=None) -> dict:
    """Server-paginated policy catalog with explicit health/degraded states.

    `filters` — отбор панели «ИИ-оценки». Из него здесь действуют ТОЛЬКО
    маркетинговые оси (ТЗ #317, п. 2.1: новый набор фильтров доступен и в
    «Базе разборов»): правило попадает в выдачу, если разговор, из которого
    его вывели, связан со сделкой нужного канала, парка, этапа… Сотрудник и
    балл к правилу не относятся — у каталога свои фильтры.

    `date_from`/`date_to` — период раздела (задача #389): правила, разобранные
    в эти дни (день создания разбора по Алматы, как подпись даты в карточке).
    Период сужает и счётчики статусов: «Ждут проверки» рядом со списком за
    неделю — это ждущие из той же недели. Состояние индекса (knowledge/health)
    остаётся по всей базе: это готовность базы на сегодня, а не история."""
    # Переиндексацию НЕ пинаем из GET-каталога: она дёргается при постановке задачи
    # (queue_reindex_adjudication) и сама себя перезапускает по Timer, пока очередь не
    # опустеет. Иначе каждый показ страницы/буква в поиске открывали бы RW-соединение
    # и платный embedding как побочный эффект чтения (в т.ч. падение на RO-репликах).
    page = max(1, int(page or 1))
    page_size = max(1, min(100, int(page_size or 20)))
    offset = (page - 1) * page_size
    from .embeddings.provider import configured_contract
    embedding_contract = configured_contract()
    conn = None
    try:
        conn = config.connect_ro(); cur = conn.cursor()
        cur.execute("SET client_encoding TO 'UTF8'")
        where, params = ["1=1"], []
        scope_family = None
        if allowed_direction_ids is not None or department:
            # Правила каталога ключуются каноническим id направления. Отдел
            # сужает так же, как в остальных выборках раздела: правило — это
            # политика оценки направления, и главе СЗоВ каталог Тез КЦ не нужен.
            scope_family = [int(x) for x in
                            _scoped_qa_family(cur, allowed_direction_ids, department=department)]
            where.append("c.direction_id = ANY(%s)")
            params.append(scope_family or [-1])
        # Период — как скоуп, а не как фасет: он сужает и счётчики статусов.
        period_where, period_params = [], []
        if date_from is not None:
            period_where.append(f"{_RULE_DAY} >= %s")
            period_params.append(date_from)
        if date_to is not None:
            period_where.append(f"{_RULE_DAY} <= %s")
            period_params.append(date_to)
        where.extend(period_where)
        params.extend(period_params)
        if direction and direction != "all":
            if str(direction).isdigit():
                where.append("c.direction_id=%s"); params.append(int(direction))
            else:
                where.append("c.direction_name=%s"); params.append(direction)
        if status and status != "all":
            where.append("c.rule_status=%s"); params.append(status)
        else:
            # Удалённые (deprecated) скрыты из каталога по умолчанию: у них отдельная
            # вкладка «Удалённые», которая запрашивает их явным status='deprecated'.
            where.append("c.rule_status IS DISTINCT FROM 'deprecated'")
        if index_status and index_status != "all":
            if index_status in ("indexed", "ready"):
                where.append("(c.index_status='ready' AND c.embedding_provider=%s AND "
                             "c.embedding_model=%s AND c.embedding_dim=%s AND "
                             "c.embedding_config_hash=%s)")
                params.extend([embedding_contract["provider"], embedding_contract["model"],
                               embedding_contract["dim"], embedding_contract["config_hash"]])
            elif index_status == "stale":
                where.append("(c.index_status='ready' AND (c.embedding_provider=%s AND "
                             "c.embedding_model=%s AND c.embedding_dim=%s AND "
                             "c.embedding_config_hash=%s) IS NOT TRUE)")
                params.extend([embedding_contract["provider"], embedding_contract["model"],
                               embedding_contract["dim"], embedding_contract["config_hash"]])
            else:
                normalized = "error" if index_status == "failed" else index_status
                where.append("c.index_status=%s"); params.append(normalized)
        if q:
            pattern = f"%{str(q).strip()}%"
            where.append("(c.criterion_name ILIKE %s OR c.situation ILIKE %s OR "
                         "c.excerpt ILIKE %s OR c.reason ILIKE %s OR c.not_covered ILIKE %s)")
            params.extend([pattern] * 5)
        marketing = (filters or {}).get('marketing')
        if marketing:
            rule_sql, rule_params = _rules_of_deals_predicate(cur, marketing)
            where.append(rule_sql)
            params.extend(rule_params)
        predicate = " AND ".join(where)
        cur.execute(
            f"""SELECT c.rule_id,c.direction_id,c.direction_name,c.criterion_name,
                       c.ai_verdict,c.correct_verdict,c.excerpt,c.reason,c.not_covered,
                       c.situation,c.rule_status,c.index_status,c.embedding_model,
                       c.embedding_provider,c.embedding_dim,c.rule_version,c.content_hash,
                       c.included_count,u.name,c.created_at,c.updated_at,c.index_error,
                       c.verified_excerpt,c.evidence_status,c.rule_version_id,
                       c.embedding_config_hash,COUNT(*) OVER(),
                       c.review_corrected_count,
                       TO_CHAR({_RULE_DAY}, 'DD.MM.YYYY')
                  FROM qa_policy_rule_catalog c
                  LEFT JOIN users u ON u.id=c.created_by
                 WHERE {predicate}
                 ORDER BY c.updated_at DESC,c.rule_id
                 LIMIT %s OFFSET %s""",
            params + [page_size, offset],
        )
        rows = cur.fetchall()
        # Повторы — разборы, которые при сохранении оказались дублем ДЕЙСТВУЮЩЕГО
        # правила и привязаны к нему (call_qa/rag/similar.py): ИИ ошибся снова,
        # хотя правило у него уже было. Один запрос на страницу каталога.
        repeats = {}
        canonical_ids = [row[0] for row in rows if not str(row[0]).startswith("legacy:")]
        if canonical_ids:
            cur.execute(
                """SELECT metadata->>'duplicate_of_rule_id', COUNT(*)
                     FROM qa_adjudication_cases
                    WHERE metadata->>'duplicate_of_rule_id' = ANY(%s)
                    GROUP BY 1""", (canonical_ids,))
            repeats = {rule_id: int(count) for rule_id, count in cur.fetchall()}
        if rows:
            total = int(rows[0][26])
        else:
            cur.execute(f"SELECT COUNT(*) FROM qa_policy_rule_catalog c WHERE {predicate}", params)
            total = int(cur.fetchone()[0])
        items = [{
            "id": row[0], "direction_id": row[1], "direction": row[2] or "—",
            "criterion": row[3] or "—", "criterion_name": row[3] or "—",
            "ai": row[4], "ai_verdict": row[4], "correct": row[5],
            "correct_verdict": row[5], "excerpt": row[6] or "", "reason": row[7] or "",
            "not_covered": row[8], "situation": row[9], "rule_status": row[10],
            "index_status": ("indexed" if row[11] == "ready" and
                             (row[13], row[12], row[14], row[25]) ==
                             (embedding_contract["provider"], embedding_contract["model"],
                              embedding_contract["dim"], embedding_contract["config_hash"])
                             else ("stale" if row[11] == "ready" else row[11])),
            "embedding_model": row[12], "embedding_provider": row[13],
            "embedding_dim": row[14], "rule_version": row[15], "content_hash": row[16],
            "exposure_count": int(row[17] or 0), "use_count": int(row[17] or 0),
            "by": row[18] or "—", "created_at": row[19], "updated_at": row[20],
            "date": row[28] or "—",
            "index_error": row[21], "verified_excerpt": bool(row[22]),
            "evidence_status": row[23], "rule_version_id": row[24],
            "embedding_config_hash": row[25],
            # Сколько раз по критерию правила ИИ исправляли ПОСЛЕ того, как оно
            # ушло ему в промпт (qa_policy_rule_metrics, _record_rule_review_feedback).
            "corrected_after_count": int(row[27] or 0),
            "repeat_count": repeats.get(row[0], 0),
        } for row in rows]

        # Скоуп фасетов — только по направлениям (и отделу): фильтр по статусу
        # или по строке поиска из фасетов вычитать нельзя, иначе счётчики
        # перестанут показывать, что ещё можно выбрать.
        facet_predicate, facet_params = "1=1", []
        if scope_family is not None:
            facet_predicate = "c.direction_id = ANY(%s)"
            facet_params = [scope_family or [-1]]
        if period_where:
            facet_predicate = " AND ".join([facet_predicate, *period_where])
            facet_params = [*facet_params, *period_params]
        facets = {}
        for name, column in (("directions", "direction_name"),
                             ("statuses", "rule_status")):
            cur.execute(
                f"""SELECT c.{column},COUNT(*) FROM qa_policy_rule_catalog c
                     WHERE {facet_predicate}
                     GROUP BY c.{column} ORDER BY c.{column} NULLS LAST""",
                tuple(facet_params))
            facets[name] = [{"value": value or "unknown", "label": value or "—", "count": int(count)}
                            for value, count in cur.fetchall()]
        cur.execute(
            f"""SELECT CASE
                         WHEN c.index_status='ready' AND c.embedding_provider=%s
                          AND c.embedding_model=%s AND c.embedding_dim=%s
                          AND c.embedding_config_hash=%s THEN 'ready'
                         WHEN c.index_status='ready' THEN 'stale'
                         ELSE coalesce(c.index_status,'unknown') END AS effective_status,
                      COUNT(*)
                 FROM qa_policy_rule_catalog c
                WHERE {facet_predicate}
                GROUP BY effective_status ORDER BY effective_status""",
            (embedding_contract["provider"], embedding_contract["model"],
             embedding_contract["dim"], embedding_contract["config_hash"], *facet_params))
        facets["index_statuses"] = [
            {"value": value, "label": value, "count": int(count)}
            for value, count in cur.fetchall()]
        cur.execute(
            """WITH scoped_rules AS (
                        SELECT * FROM qa_policy_rules
                         WHERE (%s::int[] IS NULL OR direction_id = ANY(%s))),
                    scoped_knowledge AS (
                        SELECT * FROM qa_knowledge_state
                         WHERE (%s::int[] IS NULL OR direction_id = ANY(%s)))
               SELECT (SELECT COALESCE(MAX(current_revision),0) FROM scoped_knowledge),
                      (SELECT COUNT(*) FROM scoped_rules WHERE rule_status='active'),
                      (SELECT COUNT(DISTINCT r.id) FROM scoped_rules r
                        JOIN qa_policy_rule_versions v ON v.id=r.current_version_id
                        JOIN qa_policy_rule_embeddings e
                          ON e.rule_version_id=v.id AND e.index_status='ready'
                        JOIN qa_embedding_models m ON m.id=e.embedding_model_id
                       WHERE r.rule_status='active' AND m.embedding_provider=%s
                         AND m.embedding_model=%s AND m.embedding_dim=%s
                         AND m.config_hash=%s),
                      (SELECT MAX(updated_at) FROM scoped_knowledge),
                      %s""",
            (scope_family, scope_family, scope_family, scope_family,
             embedding_contract["provider"], embedding_contract["model"],
             embedding_contract["dim"], embedding_contract["config_hash"],
             embedding_contract["model"]))
        state = cur.fetchone()
        active_count, indexed_count = int(state[1] or 0), int(state[2] or 0)
        degraded = active_count > indexed_count
        health = {"status": "degraded" if degraded else "healthy", "ok": not degraded,
                  "degraded": degraded,
                  "message": (f"{active_count-indexed_count} active rules are not indexed"
                              if degraded else "Knowledge index is ready")}
        knowledge_payload = {
            "revision": int(state[0] or 0), "active_count": active_count,
            "indexed_count": indexed_count, "updated_at": state[3],
            "embedding_model": state[4],
        }
        cur.close(); conn.close(); conn = None
        return {"items": items, "total": total, "page": page, "page_size": page_size,
                "facets": facets, "knowledge": knowledge_payload, "health": health}
    except Exception as exc:
        logging.exception("ai-qa: policy catalog load failed")
        if runtime_store.is_schema_compat_error(exc):
            try:
                # Legacy does not support modern lifecycle/index/deal filters.
                # Do not return a broader catalog under an apparently applied filter.
                if (status not in (None, "all") or index_status not in (None, "all")
                        or (filters or {}).get('marketing')
                        or date_from is not None or date_to is not None):
                    raise RuntimeError("Для выбранных фильтров требуется актуальная схема каталога")
                return _legacy_adjudications_page(
                    direction=direction, q=q, page=page, page_size=page_size,
                    allowed_direction_ids=allowed_direction_ids, department=department)
            except Exception:
                logging.exception("ai-qa: legacy policy catalog fallback failed")
        return {"items": [], "total": 0, "page": page, "page_size": page_size,
                "facets": {"directions": [], "statuses": [], "index_statuses": []},
                "knowledge": {},
                "health": {"status": "error", "ok": False, "degraded": True,
                           "message": "Не удалось загрузить базу знаний",
                           "detail": f"{type(exc).__name__}: {str(exc)[:300]}"}}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _legacy_adjudications_page(*, direction=None, q=None, page=1, page_size=20,
                              allowed_direction_ids=None, department=None) -> dict:
    conn = config.connect_ro()
    try:
        with conn.cursor() as cur:
            sql = """SELECT a.id,d.name,a.criterion_name,a.ai_verdict,a.correct_verdict,
                            a.excerpt,a.reason,a.use_count,u.name,a.created_at,
                            a.not_covered,a.situation,COUNT(*) OVER()
                       FROM qa_adjudications a
                       LEFT JOIN directions d ON d.id=a.direction_id
                       LEFT JOIN users u ON u.id=a.created_by
                      WHERE a.is_active"""
            params = []
            if allowed_direction_ids is not None or department:
                family = _scoped_qa_family(cur, allowed_direction_ids, department=department)
                sql += " AND a.direction_id = ANY(%s)"
                params.append(family or [-1])
            if direction and direction != "all":
                if str(direction).isdigit():
                    sql += " AND a.direction_id=%s"; params.append(int(direction))
                else:
                    sql += " AND d.name=%s"; params.append(direction)
            if q:
                pattern = f"%{q}%"
                sql += " AND (a.criterion_name ILIKE %s OR a.excerpt ILIKE %s OR " \
                       "a.reason ILIKE %s OR a.situation ILIKE %s OR a.not_covered ILIKE %s)"
                params.extend([pattern] * 5)
            sql += " ORDER BY a.created_at DESC LIMIT %s OFFSET %s"
            params.extend([page_size, (page - 1) * page_size])
            cur.execute(sql, params)
            rows = cur.fetchall()
        items = [{"id": f"legacy:{row[0]}", "direction": row[1], "criterion": row[2],
                  "ai": row[3], "correct": row[4], "excerpt": row[5], "reason": row[6],
                  "use_count": int(row[7] or 0), "by": row[8] or "—",
                  "date": row[9].strftime("%d.%m.%Y") if row[9] else "—",
                  "not_covered": row[10], "situation": row[11],
                  "source_type": "legacy", "rule_status": "quarantined", "index_status": "unindexed"}
                 for row in rows]
        return {"items": items, "total": int(rows[0][12]) if rows else 0,
                "page": page, "page_size": page_size,
                "facets": {"directions": [], "statuses": [], "index_statuses": []},
                "knowledge": {},
                "health": {"status": "degraded", "ok": False, "degraded": True,
                           "message": "Работает legacy-каталог; завершите миграцию схемы"}}
    finally:
        conn.close()


def _ai_qa_allowed_direction_ids(department=None) -> list[int]:
    """Направления, доступные разделу ИИ-оценки: семья ВСЕХ оцениваемых отделов.

    Это ПИСАТЕЛЬСКИЙ allowlist: по нему отсекается сохранение разбора и настройка
    RAG-rollout. Раньше здесь был литеральный список [72,73,74], из-за которого
    «Верификатор» (71) получал 400 на сохранении разбора; после расширения раздела
    на СЗоВ и Тез КЦ ту же 400 получили бы все их направления."""
    conn = config.connect_ro()
    try:
        with conn.cursor() as cur:
            return config.ai_qa_direction_id_family(
                cur, [department] if department else None)
    except Exception:
        logging.exception("ai-qa: не удалось получить allowlist направлений")
        return list(config.OP_DIRECTION_IDS)
    finally:
        conn.close()


def _ai_qa_live_direction_ids(department=None) -> list[int]:
    """Только живые (канонические) направления оцениваемых отделов — для админских
    списков (настройка критериев, RAG-rollout)."""
    codes = [config.normalise_department_code(department)] if department else list(
        config.DEPARTMENT_CODES)
    conn = config.connect_ro()
    try:
        with conn.cursor() as cur:
            cur.execute("SET client_encoding TO 'UTF8'")
            cur.execute("""SELECT d.id FROM directions d
                             JOIN departments dep ON dep.id = d.department_id
                            WHERE lower(COALESCE(dep.code, '')) = ANY(%s)
                              AND d.canonical_id IS NULL
                              AND COALESCE(d.is_active, TRUE)""",
                        (codes,))
            ids = [int(r[0]) for r in cur.fetchall()]
        return ids or _live_directions_fallback(codes)
    except Exception:
        logging.exception("ai-qa: не удалось получить список живых направлений")
        return _live_directions_fallback(codes)
    finally:
        conn.close()


def _live_directions_fallback(codes) -> list[int]:
    """Аварийный список направлений — ТОЛЬКО для отдела продаж.

    Литералы 72/73/74 выписаны когда-то под ОП, и подставлять их любому другому
    отделу нельзя: у СЗоВ или Тез КЦ это чужие направления, по которым можно
    сохранить настройку. Честный пустой список лучше чужого непустого."""
    if config.OP_DEPARTMENT_CODE in (codes or []):
        return list(config.OP_DIRECTION_IDS)
    return []


def rag_rollout_get(department=None) -> dict:
    conn = config.connect_ro()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT d.id,d.name,coalesce(r.rollout_mode,%s),
                          coalesce(r.canary_percent,%s),r.quality_gates,
                          r.approved_experiment_id::text,r.updated_at
                     FROM directions d
                     LEFT JOIN qa_rag_rollout_config r ON r.direction_id=d.id
                    WHERE d.id=ANY(%s) ORDER BY d.name""",
                (config.RAG_MODE, config.RAG_CANARY_PERCENT, _ai_qa_live_direction_ids(department)))
            rows = cur.fetchall()
            items = []
            for row in rows:
                approval = _approved_experiment_state(
                    cur, direction_id=row[0], experiment_id=row[5])
                configured_mode = str(row[2])
                gates = row[4] or {}
                manual = gates.get("manual_override") or None
                if configured_mode in ("canary", "active"):
                    approval = _bind_rollout_approval(gates, approval)
                live = approval["valid"] or bool(manual)
                effective_mode = (configured_mode if configured_mode not in ("canary", "active")
                                  or live else "shadow")
                items.append({"direction_id": row[0], "direction": row[1],
                              "mode": configured_mode, "effective_mode": effective_mode,
                              "canary_percent": row[3], "quality_gates": gates,
                              "approved_experiment_id": row[5], "approval_valid": approval["valid"],
                              "approval_reason": approval["reason"], "updated_at": row[6],
                              "manual_override": bool(manual),
                              "manual_reason": (manual or {}).get("reason")})
        return {"items": items}
    finally:
        conn.close()


def rag_rollout_set(*, direction_id: int, mode: str, canary_percent=0,
                    approved_experiment_id=None, manual_override=False,
                    override_reason=None, actor_id=None) -> dict:
    mode = str(mode or "").strip().lower()
    if mode not in ("off", "shadow", "canary", "active"):
        raise ValueError("недопустимый режим RAG rollout")
    direction_id = int(direction_id)
    if direction_id not in set(_ai_qa_allowed_direction_ids()):
        raise ValueError("направление не входит в AI QA")
    percent = max(0, min(100, int(canary_percent or 0)))
    if mode == "canary" and not (1 <= percent <= 99):
        raise ValueError("для canary укажите процент от 1 до 99")
    if mode == "active":
        percent = 100
    if approved_experiment_id:
        try:
            approved_experiment_id = str(uuid.UUID(str(approved_experiment_id)))
        except (ValueError, TypeError, AttributeError):
            raise ValueError("некорректный ID контрольной проверки") from None
    conn = config.connect_rw()
    try:
        with conn:
            with conn.cursor() as cur:
                gates = {"alarm_precision_gain_pp": 10, "max_recall_drop_pp": 2,
                         "max_false_hit_rate": .05, "max_p95_retrieval_ms": 500,
                         "min_pairs": 30}
                approval = _approved_experiment_state(
                    cur, direction_id=direction_id,
                    experiment_id=approved_experiment_id)
                if mode in ("canary", "active"):
                    if approved_experiment_id and approval["valid"]:
                        gates.update({
                            "approved_knowledge_snapshot_id": approval["approved_snapshot_id"],
                            "approved_evaluation_config_hash": approval["evaluation_config_hash"],
                        })
                    elif manual_override:
                        # Осознанное включение без эксперимента: пишем, кто и почему,
                        # чтобы решение было отслеживаемым и обратимым.
                        gates["manual_override"] = {
                            "by": actor_id,
                            "reason": (str(override_reason or "").strip()
                                       or "ручное включение RAG без paired experiment")[:500],
                            "at": runtime_store.now_utc().isoformat(),
                        }
                    elif not approved_experiment_id:
                        raise ValueError("для включения влияния RAG нужен одобренный paired "
                                         "experiment либо явное ручное включение (manual_override)")
                    else:
                        raise ValueError(f"rollout оставлен в безопасном режиме: {approval['reason']}")
                cur.execute(
                    """INSERT INTO qa_rag_rollout_config
                           (direction_id,rollout_mode,canary_percent,quality_gates,
                            approved_experiment_id,updated_by,updated_at)
                         VALUES (%s,%s,%s,%s,%s,%s,now())
                         ON CONFLICT (direction_id) DO UPDATE SET
                           rollout_mode=EXCLUDED.rollout_mode,
                           canary_percent=EXCLUDED.canary_percent,
                           quality_gates=EXCLUDED.quality_gates,
                           approved_experiment_id=EXCLUDED.approved_experiment_id,
                           updated_by=EXCLUDED.updated_by,updated_at=now()
                         RETURNING updated_at""",
                    (direction_id, mode, percent, Json(gates),
                     approved_experiment_id, actor_id))
                updated_at = cur.fetchone()[0]
        return {"direction_id": direction_id, "mode": mode, "canary_percent": percent,
                "approved_experiment_id": approved_experiment_id,
                "approval_valid": approval["valid"],
                "approval_reason": approval["reason"], "updated_at": updated_at}
    finally:
        conn.close()


def _adjudication_exists(call_id, direction_id, criterion_idx, correct_verdict,
                         subject_kind=config.SUBJECT_CALL) -> bool:
    """Повторное сохранение того же разбора (карточку открыли дважды) не должно плодить
    дубли в RAG: одинаковые прецеденты вытесняют из top-K разнообразные."""
    try:
        conn = config.connect_ro(); cur = conn.cursor()
        cur.execute(
            """SELECT 1 FROM qa_adjudications
                WHERE subject_kind=%s AND call_id=%s AND direction_id=%s
                  AND criterion_idx=%s AND correct_verdict=%s
                  AND is_active
                LIMIT 1""",
            (subject_kind, call_id, direction_id, criterion_idx, correct_verdict))
        row = cur.fetchone(); cur.close(); conn.close()
        return row is not None
    except Exception:
        return False


def _payload_transcript_text(payload: dict) -> str:
    authoritative_text = payload.get("_authoritative_transcript_text")
    if authoritative_text is not None:
        return str(authoritative_text)
    transcript_cache_id = payload.get("_transcript_cache_id")
    if transcript_cache_id is not None:
        try:
            record = runtime_store.get_transcript_by_id(int(transcript_cache_id))
            if record and record.get("text"):
                return str(record["text"])
        except Exception:
            logging.exception("ai-qa: failed to load authoritative transcript %s",
                              transcript_cache_id)
    asm = payload.get("_asm") or {}
    if asm.get("text"):
        return str(asm["text"])
    lines = []
    for line in payload.get("transcript") or []:
        text = "".join(str(seg.get("t") or "") for seg in (line.get("seg") or []))
        if text.strip():
            lines.append(text.strip())
    return "\n".join(lines)


def _validated_adjudication_items(call_id, direction_id, items, *,
                                  evaluation_run_id=None, scale_revision_id=None,
                                  evaluation_fingerprint=None,
                                  subject_kind=config.SUBJECT_CALL) -> tuple[dict, list[dict]]:
    """Validate corrections against the exact immutable card shown in the UI."""
    try:
        call_id = int(call_id)
        requested_direction = int(direction_id)
        requested_scale = int(scale_revision_id)
    except (TypeError, ValueError):
        raise ValueError("неверные id субъекта, direction_id или scale_revision_id")
    subject_kind = subjects_mod.normalise_kind(subject_kind)
    if not evaluation_run_id:
        raise ValueError("evaluation_run_id обязателен; переоткройте карточку")
    if not evaluation_fingerprint:
        raise ValueError("evaluation_fingerprint обязателен; переоцените карточку")

    source = runtime_store.get_adjudication_source(str(evaluation_run_id))
    if not source:
        raise ValueError("указанная immutable evaluation_run не найдена")
    if source.get("status") != "succeeded" or source.get("run_kind") not in {
            "standard", "force", "batch"}:
        raise ValueError("evaluation_run не является успешной пользовательской оценкой")
    if not source.get("is_latest"):
        raise ValueError("оценка устарела: звонок уже переоценён; запустите переоценку карточки")
    # Проверенный прогон второй раз не ПОДТВЕРЖДАЮТ, а исправить ИИ можно и после
    # проверки (решение владельца 14.10.2026: «Сформулировать с ИИ» не только в
    # очереди ревью) — исправление уходит в базу разборов, как и при первом ревью.
    if source.get("review_outcome") and not items:
        raise ValueError("эта evaluation_run уже проверена")
    if call_id != int(source["call_id"]):
        raise ValueError("id субъекта не совпадает с evaluation_run")
    run_subject_kind = source.get("subject_kind") or config.SUBJECT_CALL
    if subject_kind != run_subject_kind:
        raise ValueError("тип субъекта не совпадает с evaluation_run")
    if requested_direction != int(source["direction_id"]):
        raise ValueError("направление не совпадает с evaluation_run")
    if source.get("scale_revision_id") is None or requested_scale != int(source["scale_revision_id"]):
        raise ValueError("scale_revision_id не совпадает с evaluation_run")
    if str(evaluation_fingerprint) != str(source["evaluation_fingerprint"]):
        raise ValueError("evaluation_fingerprint не совпадает с evaluation_run")
    if requested_direction not in set(_ai_qa_allowed_direction_ids()):
        raise ValueError("направление не разрешено для AI QA")

    transcript_record = source.get("transcript")
    if (not transcript_record or not transcript_record.get("text") or
            str(transcript_record.get("transcript_hash")) != str(source.get("transcript_hash")) or
            content_hash(str(transcript_record.get("text"))) != str(source.get("transcript_hash"))):
        raise ValueError("immutable transcript отсутствует или не совпадает с evaluation_run")
    scale_revision = source.get("scale")
    if (not scale_revision or int(scale_revision["id"]) != requested_scale or
            int(scale_revision["direction_id"]) != requested_direction):
        raise ValueError("immutable scale revision отсутствует или не совпадает с evaluation_run")

    payload = dict(source.get("payload") or {})
    embedded_checks = (
        ("_evaluation_run_id", str(source["id"])),
        ("_scale_revision_id", str(requested_scale)),
        ("_evaluation_fingerprint", str(source["evaluation_fingerprint"])),
        ("_transcript_hash", str(source["transcript_hash"])),
    )
    for field, expected in embedded_checks:
        if payload.get(field) is not None and str(payload[field]) != expected:
            raise ValueError(f"повреждённый evaluation_run: поле {field} не совпадает")
    if payload.get("id") is not None and int(payload["id"]) != call_id:
        raise ValueError("повреждённый evaluation_run: call_id в payload не совпадает")
    if (payload.get("direction_id") is not None and
            int(payload["direction_id"]) != requested_direction):
        raise ValueError("повреждённый evaluation_run: direction_id в payload не совпадает")

    payload.update({
        "id": call_id, "direction_id": requested_direction,
        "_evaluation_run_id": str(source["id"]),
        "_scale_revision_id": requested_scale,
        "_evaluation_fingerprint": str(source["evaluation_fingerprint"]),
        "_transcript_cache_id": int(transcript_record["id"]),
        "_transcript_hash": str(source["transcript_hash"]),
        "_authoritative_transcript_text": str(transcript_record["text"]),
        "transcript": transcript_record.get("segments") or [],
        "_evaluation_model": source.get("model"),
    })

    scale_by_id = {}
    scale_by_idx = {}
    for criterion in scale_revision.get("criteria") or []:
        criterion_id = str(criterion.get("criterion_id") or "")
        idx = int(criterion["criterion_idx"])
        if not criterion_id or criterion_id in scale_by_id or idx in scale_by_idx:
            raise ValueError("immutable scale revision содержит неоднозначные критерии")
        scale_by_id[criterion_id] = criterion
        scale_by_idx[idx] = criterion
    if not scale_by_id:
        raise ValueError("immutable scale revision не содержит критериев")

    card_by_id = {}
    card_by_idx = {}
    for card in payload.get("criteria") or []:
        criterion_id = str(card.get("criterion_id") or "")
        try:
            idx = int(card.get("idx"))
        except (TypeError, ValueError):
            raise ValueError("evaluation_run содержит критерий без стабильного idx")
        scale = scale_by_id.get(criterion_id)
        if (not criterion_id or not scale or int(scale["criterion_idx"]) != idx or
                criterion_id in card_by_id or idx in card_by_idx):
            raise ValueError("evaluation_run не совпадает со своей immutable scale revision")
        if (card.get("source") != scale.get("eval_source") or
                str(card.get("name") or "") != str(scale.get("criterion_name") or "")):
            raise ValueError("evaluation_run содержит устаревший источник или имя критерия")
        card_by_id[criterion_id] = card
        card_by_idx[idx] = card
    if set(card_by_id) != set(scale_by_id):
        raise ValueError("evaluation_run содержит неполный набор критериев immutable scale revision")

    transcript = _payload_transcript_text(payload)
    clean_items = []
    seen_ids = set()
    for raw in items or []:
        if not isinstance(raw, dict):
            raise ValueError("каждое исправление должно быть JSON-объектом")
        criterion_id = str(raw.get("criterion_id") or "").strip()
        try:
            idx = int(raw.get("criterion_idx"))
        except (TypeError, ValueError):
            raise ValueError("неверный criterion_idx")
        if not criterion_id:
            raise ValueError(f"criterion_id обязателен для критерия {idx}")
        if criterion_id in seen_ids:
            raise ValueError(f"критерий {criterion_id} передан несколько раз")
        seen_ids.add(criterion_id)
        scale = scale_by_id.get(criterion_id)
        card = card_by_id.get(criterion_id)
        if (not scale or not card or int(scale["criterion_idx"]) != idx or
                int(card["idx"]) != idx):
            raise ValueError(
                f"критерий {criterion_id} / idx {idx} устарел или не совпадает с evaluation_run")
        if card.get("source") != cc.TRANSCRIPT or scale.get("eval_source") != cc.TRANSCRIPT:
            raise ValueError(f"критерий {criterion_id} не оценивается по транскрипту")
        verdict = str(raw.get("correct_verdict") or "").strip()
        if verdict not in VALID_VERDICTS:
            raise ValueError(f"недопустимый вердикт для критерия {criterion_id}")
        if verdict == "Deficiency" and not scale.get("deficiency"):
            raise ValueError(
                f"для критерия {criterion_id} недочёт не предусмотрен шкалой — "
                "вердикт «Недочёт» недоступен")
        if verdict == card.get("ai"):
            raise ValueError(f"критерий {criterion_id} не содержит исправления вердикта")
        reason = str(raw.get("reason") or "").strip()
        if not reason:
            raise ValueError(f"укажите правило/обоснование для критерия {criterion_id}")
        evidence_status, start, end = validate_evidence(
            transcript,
            excerpt=raw.get("excerpt"),
            evidence_status=raw.get("evidence_status"),
            excerpt_verified=bool(raw.get("excerpt_verified")),
        )
        canonical_excerpt = (transcript[start:end] if evidence_status == "verified"
                             and start is not None and end is not None else "")
        clean_items.append({
            "criterion_idx": idx,
            "criterion_id": criterion_id,
            "criterion_name": scale["criterion_name"],
            "ai_verdict": card.get("ai"),
            "correct_verdict": verdict,
            "reason": reason,
            "situation": str(raw.get("situation") or "").strip() or None,
            "not_covered": str(raw.get("not_covered") or "").strip() or None,
            "excerpt": canonical_excerpt.strip(),
            "excerpt_verified": evidence_status == "verified",
            "evidence_status": evidence_status,
            "excerpt_start": start,
            "excerpt_end": end,
        })
    payload["_review_outcome"] = source.get("review_outcome")
    return payload, clean_items


def _evidence_time_range(payload: dict, excerpt: str) -> tuple[int | None, int | None]:
    """Map a verified UI excerpt to the retained ASR token/line time range."""
    if not excerpt:
        return None, None
    text_parts, ranges, position = [], [], 0
    for line_index, line in enumerate(payload.get("transcript") or []):
        if line_index:
            text_parts.append("\n"); position += 1
        line_start_position = position
        for segment in line.get("seg") or []:
            value = str(segment.get("t") or "")
            start, end = position, position + len(value)
            if value:
                ranges.append((start, end, segment.get("start_time_ms", line.get("start_ms")),
                               segment.get("end_time_ms", line.get("end_ms"))))
            text_parts.append(value); position = end
        if position == line_start_position:
            value = str(line.get("text") or "")
            text_parts.append(value)
            ranges.append((position, position + len(value), line.get("start_ms"), line.get("end_ms")))
            position += len(value)
    offsets = locate_excerpt("".join(text_parts), excerpt)
    if not offsets:
        return None, None
    start, end = offsets
    touched = [(start_ms, end_ms) for left, right, start_ms, end_ms in ranges
               if right > start and left < end]
    starts = [int(item[0]) for item in touched if item[0] is not None]
    ends = [int(item[1]) for item in touched if item[1] is not None]
    return (min(starts) if starts else None, max(ends) if ends else None)


def _record_rule_review_feedback(evaluation_run_id, *, corrected_criterion_ids: set[str],
                                 confirmed: bool):
    if not evaluation_run_id:
        return
    try:
        conn = config.connect_rw()
        with conn, conn.cursor() as cur:
            if confirmed:
                cur.execute(
                    """UPDATE qa_policy_rule_metrics m
                          SET review_confirmed_count=review_confirmed_count+1,updated_at=now()
                         FROM (SELECT DISTINCT h.rule_id
                                 FROM qa_retrieval_hits h
                                 JOIN qa_retrieval_runs rr ON rr.id=h.retrieval_run_id
                                WHERE rr.evaluation_run_id=%s AND h.included
                                  AND h.rule_id IS NOT NULL) used
                        WHERE m.rule_id=used.rule_id""", (str(evaluation_run_id),))
            elif corrected_criterion_ids:
                cur.execute(
                    """UPDATE qa_policy_rule_metrics m
                          SET review_corrected_count=review_corrected_count+1,updated_at=now()
                         FROM (SELECT DISTINCT h.rule_id
                                 FROM qa_retrieval_hits h
                                 JOIN qa_retrieval_runs rr ON rr.id=h.retrieval_run_id
                                WHERE rr.evaluation_run_id=%s AND h.included
                                  AND h.rule_id IS NOT NULL
                                  AND h.criterion_id=ANY(%s)) used
                        WHERE m.rule_id=used.rule_id""",
                    (str(evaluation_run_id), list(corrected_criterion_ids)))
        conn.close()
    except Exception:
        logging.exception("ai-qa: failed to record rule review feedback for run %s",
                          evaluation_run_id)


def save_adjudications(call_id, direction_id, items, reviewer_id=None, *,
                       evaluation_run_id=None, scale_revision_id=None,
                       evaluation_fingerprint=None,
                       subject_kind=config.SUBJECT_CALL) -> dict:
    """Записать разборы человека и сразу включить их правила в оценку.

    Возвращает {"saved", "activated", "pending_index", "rules"}: фронт говорит
    проверяющему, попал ли разбор в следующую оценку прямо сейчас или ждёт
    индекса (тогда его включит фоновая переиндексация)."""
    try:
        locked_call_id = int(call_id)
    except (TypeError, ValueError):
        raise ValueError("неверный id субъекта")
    subject_kind = subjects_mod.normalise_kind(subject_kind)
    # The same cross-worker lock is used by refresh/batch publication.  A run
    # therefore cannot become stale between validation and the case commit.
    with runtime_store.distributed_call_lock(
            locked_call_id, subject_kind=subject_kind) as lock_acquired:
        if not lock_acquired:
            raise RuntimeError("не удалось заблокировать evaluation_run для безопасного разбора")
        result = _save_adjudications_locked(
            locked_call_id, direction_id, items, reviewer_id=reviewer_id,
            evaluation_run_id=evaluation_run_id,
            scale_revision_id=scale_revision_id,
            evaluation_fingerprint=evaluation_fingerprint,
            subject_kind=subject_kind)
    # Исправления модератора — итог оценки разговора: строка ИИ в журнале (SZOV-7)
    # берёт поправленные вердикты (ai_journal.final_verdicts).
    if subject_kind != config.SUBJECT_CALL:
        from . import ai_journal
        ai_journal.sync_subject_safely(subject_kind, locked_call_id)
    return result


def _save_adjudications_locked(call_id, direction_id, items, reviewer_id=None, *,
                               evaluation_run_id=None, scale_revision_id=None,
                               evaluation_fingerprint=None,
                               subject_kind=config.SUBJECT_CALL) -> dict:
    payload, validated = _validated_adjudication_items(
        call_id, direction_id, items or [], evaluation_run_id=evaluation_run_id,
        scale_revision_id=scale_revision_id,
        evaluation_fingerprint=evaluation_fingerprint,
        subject_kind=subject_kind)
    authoritative_direction = int(payload["direction_id"])
    authoritative_scale_revision = int(payload["_scale_revision_id"])
    transcript = _payload_transcript_text(payload)
    transcript_hash = str(payload["_transcript_hash"])
    outcome = "adjudicated" if (items or []) else "confirmed"
    reviewed_before = bool(payload.get("_review_outcome"))
    if reviewed_before:
        # Прогон уже проверен: карточка открыта из «Звонков», «Чатов» или поиска, и в
        # её оценке человека лежат и прежние исправления. Те, что уже в базе разборов
        # этого прогона (тот же критерий, тот же вердикт), второй раз правилами не
        # становятся — иначе каждое сохранение плодило бы дубли.
        known = _run_corrections(payload.get("_evaluation_run_id"))
        validated = [item for item in validated
                     if (item["criterion_idx"], item["correct_verdict"]) not in known]
        if not validated:
            return {"saved": 0, "activated": 0, "pending_index": 0, "linked": 0,
                    "rag_mode": _rag_rollout(authoritative_direction, int(call_id),
                                             subject_kind)["mode"],
                    "auto_activation": True, "rules": [], "already": True}

    # External embedding work happens before the short DB transaction.  A
    # provider outage still creates a visible draft with index_status=error; it
    # can never silently enter active retrieval.
    documents, meanings = [], []
    from .rag import knowledge
    from .rag import similar as similar_mod
    for item in validated:
        documents.append(knowledge.rule_document_text(
            situation=item.get("situation"), excerpt=item.get("excerpt"),
            rule_text=item.get("reason")))
        meanings.append(similar_mod.meaning_text(item.get("reason")))
    vectors, meaning_vectors, embedding_meta, embedding_error = [], [], None, None
    if documents:
        try:
            from .embeddings.provider import get_provider
            provider = get_provider()
            # Вектор поиска (ситуация + цитата) и вектор текста правила — одним
            # обращением: второй нужен проверке «такой разбор уже был?».
            combined = similar_mod.embed_texts(documents + meanings)
            vectors, meaning_vectors = combined[:len(documents)], combined[len(documents):]
            embedding_meta = provider.metadata
        except Exception as exc:
            embedding_error = f"{type(exc).__name__}: {str(exc)[:1000]}"
            embedding_meta = {
                "provider": config.EMBEDDINGS_PROVIDER,
                "model": (config.SELFHOST_EMBED_MODEL if config.EMBEDDINGS_PROVIDER == "selfhost"
                          else config.VERTEX_EMBED_MODEL),
                "dim": config.EMBED_DIM,
            }

    # «Такой разбор уже был?» — до записи: поиск читает своим соединением, а
    # недостающие векторы старых правил досчитывает вне транзакции разбора.
    # Сбой поиска разбор не останавливает: тогда он просто станет новым правилом.
    # Если общий вызов эмбеддинга или проверка прошлого пункта уже упали, к
    # провайдеру больше не ходим: повторы под блокировкой звонка только растянули
    # бы сбой — сравнение идёт по словам.
    similar_found = []
    embed_ok = embedding_error is None
    for index, item in enumerate(validated):
        try:
            found = similar_mod.find_similar(
                direction_id=authoritative_direction, criterion_id=item["criterion_id"],
                text=item["reason"], correct_verdict=item["correct_verdict"],
                vector=meaning_vectors[index] if meaning_vectors else None,
                embed=embed_ok)
        except Exception:
            logging.exception("ai-qa: проверка на дубль разбора не удалась (%s)",
                              item["criterion_id"])
            found = {"items": [], "degraded": True}
        embed_ok = embed_ok and not found.get("provider_failed")
        similar_found.append(found)
    trace = payload.get("_retrieval_trace") or {}
    # Привязка — только к правилу, которое ИИ в ЭТОЙ оценке получил (трасса
    # прогона из базы). Не дошедшее до промпта правило на таких разговорах не
    # срабатывает: нужно новое — из этого разговора.
    targets = {index: similar_mod.duplicate_target(
                   similar_found[index], correct_verdict=item["correct_verdict"],
                   linkable_ids=_prompt_rule_ids(trace, item["criterion_id"]))
               for index, item in enumerate(validated)}

    conn = config.connect_rw()
    saved = 0
    created = []
    linked = []
    try:
        with conn:
            with conn.cursor() as cur:
                _claim_review_outcome(
                    cur, call_id=int(call_id), outcome=outcome,
                    reviewer_id=reviewer_id, payload=payload,
                    model=payload.get("_evaluation_model") or config.CLAUDE_MODEL,
                    subject_kind=subject_kind, allow_reviewed=reviewed_before)
            # Цели привязки — под блокировку ДО строки модели эмбеддингов: правка
            # правила администратором берёт их в том же порядке (правило, потом
            # модель), и встречных ожиданий не бывает.
            still_valid = {}
            for target in sorted((t for t in targets.values() if t),
                                 key=lambda t: str(t["rule_id"])):
                if target["rule_id"] not in still_valid:
                    still_valid[target["rule_id"]] = _lock_link_target(conn, target)
            # Свои прежние правила из этого же разговора по критерию: повторный
            # разбор правит последнее, а не ложится копией рядом. Блокировка — до
            # строки модели эмбеддингов, в том же порядке, что у цели привязки.
            own_rules = [_own_review_rules(conn, subject_kind=subject_kind, call_id=int(call_id),
                                           direction_id=authoritative_direction,
                                           criterion_id=item["criterion_id"],
                                           reviewer_id=reviewer_id)
                         for item in validated]
            text_model_id = None
            if meaning_vectors and embedding_meta:
                text_model_id = knowledge.ensure_embedding_model(
                    conn, provider=embedding_meta["provider"], model=embedding_meta["model"],
                    embedding_dim=embedding_meta["dim"])
            republish = False
            for index, item in enumerate(validated):
                start_ms, end_ms = _evidence_time_range(payload, item["excerpt"])
                found = similar_found[index]
                duplicate = targets[index]
                if duplicate and not still_valid.get(duplicate["rule_id"]):
                    duplicate = None    # выключили или переписали, пока сохраняли
                own = own_rules[index]
                own_target = own[0] if own else None
                same_as_own = own_target is not None and _same_rule_content(own_target, item)
                if own_target is not None:
                    duplicate = None
                case_metadata = {"source": "ai_qa_review_v2",
                                 "similar": similar_mod.summary(found, target=duplicate)}
                if duplicate:
                    # Разбор — повтор правила, которое ИИ получил и всё равно
                    # ошибся: оно ложится к правилу свидетельством этой ошибки.
                    case_metadata["duplicate_of_rule_id"] = duplicate["rule_id"]
                elif same_as_own:
                    case_metadata["duplicate_of_rule_id"] = own_target["rule_id"]
                elif own_target is not None:
                    case_metadata["revises_rule_id"] = own_target["rule_id"]
                case_id = knowledge.create_adjudication_case(
                    conn, direction_id=authoritative_direction,
                    criterion_id=item["criterion_id"], criterion_idx=item["criterion_idx"],
                    criterion_name=item["criterion_name"],
                    scale_revision_id=authoritative_scale_revision,
                    call_id=int(call_id), subject_kind=subject_kind,
                    evaluation_run_id=payload.get("_evaluation_run_id"),
                    ai_verdict=item["ai_verdict"], correct_verdict=item["correct_verdict"],
                    evidence_excerpt=item["excerpt"], evidence_status=item["evidence_status"],
                    evidence_start_offset=item["excerpt_start"],
                    evidence_end_offset=item["excerpt_end"], evidence_start_ms=start_ms,
                    evidence_end_ms=end_ms, transcript_hash=transcript_hash,
                    situation=item.get("situation"), reason=item["reason"],
                    not_covered=item.get("not_covered"), case_status="verified",
                    created_by=reviewer_id, verified_by=reviewer_id,
                    metadata=case_metadata)
                with conn.cursor() as cur:
                    cur.execute(
                        """SELECT r.id::text FROM qa_policy_rules r
                            JOIN qa_policy_rule_versions v ON v.rule_id=r.id
                           WHERE v.source_case_id=%s LIMIT 1""", (case_id,))
                    existing_rule = cur.fetchone()
                if existing_rule:
                    continue
                if same_as_own:
                    linked.append({"rule_id": own_target["rule_id"],
                                   "criterion_id": item["criterion_id"],
                                   "status": "linked", "ready": True, "score": 1.0})
                    saved += 1
                    continue
                if duplicate:
                    linked.append({"rule_id": duplicate["rule_id"],
                                   "criterion_id": item["criterion_id"],
                                   "status": "linked", "ready": True,
                                   "score": duplicate["score"]})
                    saved += 1
                    continue
                rule = None
                if own_target is not None:
                    rule = _revise_own_rule(conn, own_target, item, actor_id=reviewer_id)
                    if rule is not None:
                        # Прежние попытки того же разговора выводятся из оценки: их
                        # место заняла эта версия.
                        for stale in own[1:]:
                            knowledge.transition_policy_rule(
                                conn, rule_id=stale["rule_id"], to_status="deprecated",
                                actor_id=reviewer_id, reason=_OWN_RULE_REVISION_REASON,
                                publish_snapshot=False)
                        knowledge.release_auto_activation(
                            conn, rule_ids=[stale["rule_id"] for stale in own[1:]])
                        republish = republish or any(
                            row["rule_status"] == "active" for row in own)
                if rule is None:
                    rule = knowledge.create_draft_policy_rule(
                        conn, case_id=case_id, direction_id=authoritative_direction,
                        criterion_id=item["criterion_id"], criterion_idx=item["criterion_idx"],
                        criterion_name=item["criterion_name"], situation=item.get("situation"),
                        rule_text=item["reason"], correct_verdict=item["correct_verdict"],
                        not_covered=item.get("not_covered"), excerpt=item["excerpt"] or None,
                        verified_excerpt=item["excerpt_verified"],
                        evidence_status=item["evidence_status"],
                        evidence_start_offset=item["excerpt_start"],
                        evidence_end_offset=item["excerpt_end"], created_by=reviewer_id,
                        # auto_activate: правило без готового вектора включит в оценку
                        # фоновая переиндексация, как только вектор посчитается.
                        metadata={"source": "ai_qa_review_v2", "auto_activate": True})
                if embedding_error:
                    knowledge.mark_rule_index_error(
                        conn, rule_version_id=rule["rule_version_id"],
                        provider=embedding_meta["provider"], model=embedding_meta["model"],
                        embedding_dim=embedding_meta["dim"], error=embedding_error)
                else:
                    knowledge.record_rule_embedding(
                        conn, rule_version_id=rule["rule_version_id"],
                        provider=embedding_meta["provider"], model=embedding_meta["model"],
                        embedding_dim=embedding_meta["dim"], embedding=vectors[index])
                    if text_model_id is not None:
                        # Вектор текста нового правила — сразу в кэш: следующая
                        # проверка на дубль по этому критерию его не пересчитает.
                        # Кэш — приставка к разбору, а не его часть: под точкой
                        # сохранения его сбой не откатывает сам разбор.
                        with conn.cursor() as cur:
                            cur.execute("SAVEPOINT rule_text_vector")
                            try:
                                similar_mod.save_vector(cur, text_model_id, item["reason"],
                                                        meaning_vectors[index])
                                cur.execute("RELEASE SAVEPOINT rule_text_vector")
                            except Exception:
                                cur.execute("ROLLBACK TO SAVEPOINT rule_text_vector")
                                logging.warning("ai-qa: вектор текста правила не сохранён",
                                                exc_info=True)
                created.append({"rule_id": rule["rule_id"],
                                "criterion_id": item["criterion_id"],
                                "ready": not embedding_error,
                                "revised": rule.get("rule_version", 1) > 1})
                saved += 1
            if republish:
                # Действовавшие версии ушли в черновик или из оценки — снимок теряет
                # их сразу, а новую версию включит _activate_review_rules ниже.
                knowledge.publish_direction_snapshots(
                    conn, direction_id=authoritative_direction, created_by=reviewer_id,
                    reason=_OWN_RULE_REVISION_REASON)
    finally:
        conn.close()

    _record_rule_review_feedback(
        payload.get("_evaluation_run_id"),
        corrected_criterion_ids={item["criterion_id"] for item in validated},
        confirmed=not validated)
    # Разбор уже записан; включение в оценку — отдельный шаг. Его сбой не должен
    # отнимать у проверяющего сохранённое: правило останется черновиком и будет
    # видно в «Базе разборов», а не исчезнет вместе с разбором.
    rollout = _rag_rollout(authoritative_direction, int(call_id), subject_kind)
    auto_activation = not _activation_voids_approval(rollout)
    activated = set()
    if validated and auto_activation:
        # Любой разбор с исправлениями заодно подбирает застрявшие черновики
        # направления — даже без своих готовых правил (только привязки, нет вектора).
        activated = _activate_review_rules(
            authoritative_direction, [rule["rule_id"] for rule in created if rule["ready"]],
            reviewer_id)
    for rule in created:
        rule["status"] = "active" if rule["rule_id"] in activated else "draft"
        if not rule["ready"]:
            try:
                queue_reindex_adjudication(rule["rule_id"], actor_id=reviewer_id)
            except Exception:
                logging.exception("ai-qa: не удалось поставить правило %s на переиндексацию",
                                  rule["rule_id"])
    # rag_mode — услышит ли разбор ИИ вообще: при shadow/off направление
    # оценивается без базы разборов, и обещать «учтёт» было бы неправдой.
    # auto_activation=False — правила ждут администратора (контрольная проверка).
    return {"saved": saved,
            "activated": sum(1 for rule in created if rule["status"] == "active"),
            "pending_index": sum(1 for rule in created if not rule["ready"]),
            "linked": len(linked),
            "rag_mode": rollout["mode"],
            "auto_activation": auto_activation,
            "rules": created + linked}


_OWN_RULE_REVISION_REASON = "повторный разбор того же разговора"

# Свои прежние правила проверяющего из ЭТОГО разговора по критерию, новые сверху.
# Повторный разбор того же разговора правит последнее (новая версия правила), а
# остальные выводит из оценки: на звонке 11457 три попытки модератора за 20 минут
# легли тремя правилами, и копии теснили друг друга в тройке поиска (23.10.2026).
# Правило, которое после него правил кто-то другой (администратор в «Базе
# разборов»), не трогаем: тогда разбор ляжет новым правилом, как раньше.
_OWN_REVIEW_RULES_SQL = """
SELECT r.id::text, r.rule_status, r.current_version_id, v.situation, v.rule_text,
       v.not_covered, v.correct_verdict, v.excerpt
  FROM qa_policy_rules r
  JOIN qa_policy_rule_versions v ON v.id = r.current_version_id
  JOIN qa_adjudication_cases c ON c.id = v.source_case_id
 WHERE c.subject_kind = %s AND c.call_id = %s AND c.created_by = %s
   AND v.created_by = %s
   AND r.direction_id = %s AND r.criterion_id = %s
   AND r.rule_status IN ('active', 'draft')
 ORDER BY r.created_at DESC, r.id
   FOR UPDATE OF r
"""

_OWN_REVIEW_RULE_KEYS = ("rule_id", "rule_status", "version_id", "situation", "rule_text",
                         "not_covered", "correct_verdict", "excerpt")


def _own_review_rules(conn, *, subject_kind, call_id, direction_id, criterion_id,
                      reviewer_id) -> list[dict]:
    """Свои действующие правила проверяющего из разговора по критерию (под блокировкой)."""
    if reviewer_id is None:
        return []
    with conn.cursor() as cur:
        cur.execute(_OWN_REVIEW_RULES_SQL, (
            str(subject_kind), int(call_id), int(reviewer_id), int(reviewer_id),
            int(direction_id), str(criterion_id)))
        return [dict(zip(_OWN_REVIEW_RULE_KEYS, row)) for row in cur.fetchall()]


def _rule_situation(item: dict) -> str:
    """Ситуация правила из разбора — так же, как её достраивает create_draft_policy_rule."""
    return str(item.get("situation") or item.get("excerpt") or item.get("reason") or "").strip()


def _same_rule_content(rule: dict, item: dict) -> bool:
    """Разбор повторяет правило слово в слово (пробелы не в счёт)."""
    from .rag import similar as similar_mod
    norm = similar_mod.meaning_text
    return (norm(rule["rule_text"]) == norm(item["reason"])
            and norm(rule["situation"]) == norm(_rule_situation(item))
            and norm(rule["not_covered"]) == norm(item.get("not_covered"))
            and str(rule["correct_verdict"]) == str(item["correct_verdict"])
            and norm(rule["excerpt"]) == norm(item.get("excerpt")))


def _revise_own_rule(conn, own: dict, item: dict, *, actor_id) -> dict | None:
    """Новая версия своего правила из этого разговора; включится, как новое правило
    разбора, когда будет вектор (отметка auto_activate). None — у правила уже была
    версия с таким содержимым или его успели изменить: тогда разбор ляжет новым
    правилом, как раньше."""
    import psycopg2
    from .rag import knowledge
    changes = {
        "situation": _rule_situation(item), "rule_text": item["reason"],
        "not_covered": item.get("not_covered"), "correct_verdict": item["correct_verdict"],
        "excerpt": item["excerpt"] or None, "verified_excerpt": item["excerpt_verified"],
        "evidence_status": item["evidence_status"],
        "evidence_start_offset": item["excerpt_start"],
        "evidence_end_offset": item["excerpt_end"],
    }
    with conn.cursor() as cur:
        cur.execute("SAVEPOINT revise_own_rule")
    try:
        rule = knowledge.revise_policy_rule(
            conn, rule_id=own["rule_id"], changes=changes, actor_id=actor_id,
            reason=_OWN_RULE_REVISION_REASON, expected_version_id=own["version_id"],
            publish_snapshot=False)
        with conn.cursor() as cur:
            cur.execute("""UPDATE qa_policy_rules
                              SET metadata = metadata || '{"auto_activate": true}'::jsonb
                            WHERE id = %s""", (own["rule_id"],))
            cur.execute("RELEASE SAVEPOINT revise_own_rule")
        return rule
    except (psycopg2.IntegrityError, knowledge.KnowledgeConflict,
            knowledge.KnowledgeValidationError):
        with conn.cursor() as cur:
            cur.execute("ROLLBACK TO SAVEPOINT revise_own_rule")
        logging.warning("ai-qa: правило %s не переписано повторным разбором — будет новым",
                        own["rule_id"], exc_info=True)
        return None


def _prompt_rule_ids(trace, criterion_id) -> set[str]:
    """Правила, которые ИИ в этой оценке получил по критерию (трасса прогона)."""
    return {str(item.get("rule_id")) for item in (trace or {}).get("candidates") or []
            if item.get("included") and item.get("rule_id")
            and str(item.get("criterion_id")) == str(criterion_id)}


def _lock_link_target(conn, target: dict) -> bool:
    """Цель привязки всё ещё та, с которой сравнивали, — и останется ею до конца
    транзакции разбора: действует, тот же текст и тот же вердикт (сравнение шло
    по чтению до транзакции, а правило могли выключить или переписать)."""
    from .rag import similar as similar_mod
    with conn.cursor() as cur:
        cur.execute(
            """SELECT r.rule_status, v.rule_text, v.correct_verdict
                 FROM qa_policy_rules r
                 JOIN qa_policy_rule_versions v ON v.id = r.current_version_id
                WHERE r.id = %s
                  FOR SHARE OF r""", (str(target["rule_id"]),))
        row = cur.fetchone()
    return (bool(row) and row[0] == "active"
            and similar_mod.text_hash(row[1]) == similar_mod.text_hash(target.get("rule_text"))
            and str(row[2]) == str(target.get("correct_verdict")))


def _activation_voids_approval(rollout: dict) -> bool:
    """Самовключение правила сняло бы направлению одобрение контрольной проверки.

    Направление, включённое по контрольной проверке (а не вручную), держит
    одобрение ровно на своём снимке базы знаний: новый снимок его аннулирует, и
    _rag_rollout молча переводит направление в shadow — один разбор выключил бы
    базу разборов целиком. Такие правила ждут администратора черновиками (на
    01.10.2026 все десять направлений включены вручную — это страховка)."""
    approval = rollout.get("approval") or {}
    return (rollout.get("mode") in {"canary", "active"} and bool(approval.get("valid"))
            and not approval.get("manual"))


# Черновики разборов, ждущие самовключения: вектор готов, а включение тогда не
# удалось. Их подбирает следующий разбор направления с исправлениями — иначе они
# остались бы черновиками навсегда (переиндексация готовый вектор не трогает).
# Отметку под блокировкой строки перепроверяет activate_rules(auto=True).
_PENDING_AUTO_RULES_SQL = """
SELECT r.id::text FROM qa_policy_rules r
 WHERE r.direction_id = %s AND r.rule_status = 'draft'
   AND r.metadata->>'auto_activate' = 'true'
   AND EXISTS (SELECT 1 FROM qa_policy_rule_embeddings e
                 JOIN qa_embedding_models m ON m.id = e.embedding_model_id
                WHERE e.rule_version_id = r.current_version_id
                  AND e.index_status = 'ready' AND e.embedding IS NOT NULL
                  AND m.embedding_provider = %s AND m.embedding_model = %s
                  AND m.embedding_dim = %s AND m.config_hash = %s)
 ORDER BY r.created_at
 LIMIT 50
"""


def _activate_review_rules(direction_id, rule_ids, actor_id) -> set[str]:
    """Включить свежие правила разбора в следующую оценку направления.

    Шкала берётся та же, что возьмёт оценка: load_direction + apply_to_direction
    от канонического id (payload прогона уже несёт канонический). Заодно
    включаются черновики, которым это не удалось раньше (_PENDING_AUTO_RULES_SQL).
    Возвращает id своих правил (rule_ids), которые теперь действуют, — по базе,
    а не по пачке: своё правило мог раньше включить подбор соседнего разбора.
    Пусто — не вышло, правило остаётся черновиком, причина в логе."""
    from .rag import knowledge
    from .embeddings.provider import configured_contract
    rule_ids = [str(rule_id) for rule_id in rule_ids or ()]
    try:
        direction = criteria_mod.load_direction(int(direction_id))
        cc.apply_to_direction(direction)
        contract = configured_contract()
        conn = config.connect_rw()
        try:
            with conn:
                with conn.cursor() as cur:
                    cur.execute(_PENDING_AUTO_RULES_SQL, (
                        int(direction_id), contract["provider"], contract["model"],
                        int(contract["dim"]), contract["config_hash"]))
                    pending = [row[0] for row in cur.fetchall()]
                knowledge.activate_rules(
                    conn, direction=direction, rule_ids=[*rule_ids, *pending],
                    actor_id=actor_id, auto=True,
                    reason="разбор из карточки: применяется в следующих оценках")
                if not rule_ids:
                    return set()
                with conn.cursor() as cur:
                    cur.execute("""SELECT id::text FROM qa_policy_rules
                                    WHERE id = ANY(%s::uuid[]) AND rule_status = 'active'""",
                                (rule_ids,))
                    return {row[0] for row in cur.fetchall()}
        finally:
            conn.close()
    except Exception:
        logging.exception("ai-qa: правила разбора %s не включены в оценку направления %s",
                          rule_ids, direction_id)
        return set()


# Нынешнее состояние правил из промпта прогона. Текст — НЕ отсюда: что ИИ
# получил, лежит в трассе прогона (правило могли с тех пор переписать).
_PROMPT_RULES_SQL = """SELECT r.id::text, r.rule_status, COALESCE(m.included_count, 0),
                              COALESCE(m.review_corrected_count, 0), u.name, r.created_at
                         FROM qa_policy_rules r
                         LEFT JOIN qa_policy_rule_metrics m ON m.rule_id = r.id
                         LEFT JOIN users u ON u.id = r.created_by
                        WHERE r.id = ANY(%s::uuid[])"""

# Статус каждого правила критерия на момент оценки — последнее событие до её
# начала. Правила, созданного позже, здесь нет вовсе.
_STATUS_AT_RUN_SQL = """SELECT DISTINCT ON (e.rule_id) e.rule_id::text, e.to_status
                          FROM qa_policy_rule_events e
                          JOIN qa_policy_rules r ON r.id = e.rule_id
                         WHERE r.direction_id = %s AND r.criterion_id = %s
                           AND e.to_status IS NOT NULL AND e.created_at <= %s
                         ORDER BY e.rule_id, e.created_at DESC, e.id DESC"""

# Правила критерия, к началу оценки опубликованные в какой-нибудь снимок ТОЙ ЖЕ
# ревизии шкалы. Действовавшее правило не из этого списка — сбой публикации; а
# из списка, но не в снимке прогона — оценка взяла снимок раньше (пакетная
# фиксирует его один раз на направление, ещё до разбора записей).
_PUBLISHED_BEFORE_RUN_SQL = """SELECT DISTINCT x.rule_id::text
                                 FROM qa_knowledge_snapshot_rules x
                                 JOIN qa_knowledge_snapshots k ON k.id = x.snapshot_id
                                WHERE k.direction_id = %s AND k.scale_revision_id = %s
                                  AND k.created_at <= %s AND x.criterion_id = %s"""


def _uuid_strings(values) -> list[str]:
    """Только настоящие uuid: у исторических разборов в трассе id вида legacy:N."""
    out = []
    for value in values:
        try:
            out.append(str(uuid.UUID(str(value))))
        except (TypeError, ValueError, AttributeError):
            continue
    return out


def _rule_run_state(rule_id, *, candidates, in_snapshot, rag_enabled,
                    trace_status, status_at_run=None, published_before=None,
                    threshold=None) -> dict:
    """Дошло ли правило до ИИ в ЭТОЙ оценке, а если нет — почему.

    Это и есть ответ на «нормально ли ИИ использует разборы»: правило, которое
    было в промпте, а ИИ всё равно ошибся, — вопрос к модели; правило, которое до
    промпта не дошло, — вопрос к поиску, к режиму направления или к тому, что
    его включили позже. missing_from_snapshot — правило действовало, а ни в один
    снимок ревизии шкалы этой оценки к её началу не попало: это сбой публикации
    (так в 72 правила ложились в чужую ревизию), а не «включили позже».
    not_retrieved — правило было в базе оценки, но в окно поиска не вошло:
    другие правила критерия ближе к разговору. threshold — порог ЭТОГО прогона
    (из трассы); сходство округляется вниз, чтобы «0,68 ниже порога 0,68» не было.
    Код описывает только этот прогон; нынешний статус правила карточка берёт
    отдельно."""
    threshold = float(config.RETRIEVAL_MIN_SIMILARITY if threshold is None else threshold)
    seen = candidates.get(str(rule_id))
    similarity = (math.floor(float(seen["similarity"]) * 10000) / 10000
                  if seen and seen.get("similarity") is not None else None)
    if not rag_enabled:
        code = "rag_off"
    elif trace_status == "degraded":
        code = "retrieval_failed"
    elif seen and seen.get("included"):
        code = "included"
    elif seen:
        code = {"top_k_exceeded": "top_k",
                "duplicate_rule": "duplicate"}.get(seen.get("reject_reason"), "below_threshold")
    elif str(rule_id) in in_snapshot:
        code = "not_retrieved"
    elif ((status_at_run or {}).get(str(rule_id)) == "active"
          and str(rule_id) not in (published_before or ())):
        code = "missing_from_snapshot"
    else:
        code = "inactive_at_run"
    return {"code": code, "similarity": similarity, "threshold": threshold}


def adjudication_similar(*, call_id, subject_kind=config.SUBJECT_CALL, evaluation_run_id,
                         criterion_id, text="", correct_verdict=None,
                         authorize=None) -> dict:
    """Подсказка проверяющему, который исправляет ИИ по критерию.

    Два вопроса в одном ответе:
      * «такой разбор уже был?» — правила того же критерия, повторяющие то, что
        человек сейчас пишет (call_qa/rag/similar.py, пороги там измерены);
      * «что ИИ знал, когда ошибся?» — правила, которые в ЭТОЙ оценке ушли в
        промпт по этому критерию (текст — как его получил ИИ), и для каждого
        найденного — дошёл ли он до ИИ, а если нет, то почему.
    Трасса берётся из неизменяемого прогона в базе, а не из того, что прислал
    фронт. duplicate_of — правило, к которому разбор привяжется при сохранении:
    дубль с тем же вердиктом, который ИИ в этой оценке получил.

    authorize(direction_id) — проверка доступа к направлению ПРОГОНА (а не
    нынешнему направлению разговора): правила показываются именно его. Ложь —
    PermissionError до любой работы с правилами."""
    from .rag import similar as similar_mod
    subject_kind = subjects_mod.normalise_kind(subject_kind)
    try:
        run_uuid = str(uuid.UUID(str(evaluation_run_id)))
    except (TypeError, ValueError, AttributeError):
        raise ValueError("некорректный evaluation_run_id") from None
    criterion_id = str(criterion_id or "").strip()
    if not criterion_id:
        raise ValueError("criterion_id обязателен")
    conn = config.connect_ro()
    try:
        with conn.cursor() as cur:
            cur.execute("SET client_encoding TO 'UTF8'")
            cur.execute(
                """SELECT direction_id, call_id, COALESCE(subject_kind, 'call'),
                          knowledge_snapshot_id,
                          COALESCE((retrieval_config->>'enabled')::boolean, false),
                          payload->'_retrieval_trace', started_at, scale_revision_id,
                          retrieval_config->>'min_similarity'
                     FROM ai_evaluation_runs WHERE id = %s""", (run_uuid,))
            row = cur.fetchone()
            if not row:
                raise ValueError("оценка не найдена")
            (direction_id, run_call_id, run_subject, snapshot_id, rag_enabled, trace,
             started_at, scale_revision_id, run_threshold) = row
            if int(run_call_id) != int(call_id) or run_subject != subject_kind:
                raise ValueError("оценка относится к другому разговору")
            if authorize is not None and not authorize(int(direction_id)):
                raise PermissionError("направление оценки вне вашего доступа")
            trace = trace or {}
            candidates = {str(c.get("rule_id")): c for c in trace.get("candidates") or []
                          if str(c.get("criterion_id")) == criterion_id and c.get("rule_id")}
            in_snapshot = set()
            if snapshot_id is not None:
                cur.execute("""SELECT rule_id::text FROM qa_knowledge_snapshot_rules
                                WHERE snapshot_id = %s AND criterion_id = %s""",
                            (int(snapshot_id), criterion_id))
                in_snapshot = {r[0] for r in cur.fetchall()}
            status_at_run, published_before = {}, set()
            if started_at is not None:
                cur.execute(_STATUS_AT_RUN_SQL, (int(direction_id), criterion_id, started_at))
                status_at_run = {r[0]: r[1] for r in cur.fetchall()}
                if scale_revision_id is not None:
                    cur.execute(_PUBLISHED_BEFORE_RUN_SQL, (
                        int(direction_id), int(scale_revision_id), started_at, criterion_id))
                    published_before = {r[0] for r in cur.fetchall()}
            prompt_ids = _uuid_strings(
                rid for rid, c in candidates.items() if c.get("included"))
            current = {}
            if prompt_ids:
                cur.execute(_PROMPT_RULES_SQL, (prompt_ids,))
                current = {r[0]: r for r in cur.fetchall()}
    finally:
        conn.close()

    prompt_rules = {}
    for rule_id in prompt_ids:
        seen, now = candidates.get(rule_id) or {}, current.get(rule_id)
        if not now:
            continue
        prompt_rules[rule_id] = {
            "rule_id": rule_id, "rule_status": now[1], "criterion_id": criterion_id,
            "rule_text": seen.get("reason"), "situation": seen.get("situation"),
            "correct_verdict": seen.get("correct_verdict"),
            "included_count": int(now[2]), "corrected_after_count": int(now[3]),
            "author": now[4], "created_at": now[5].isoformat() if now[5] else None,
            "score": None, "verdict": "in_prompt", "found_by": [],
            "same_verdict": (correct_verdict is None
                             or str(seen.get("correct_verdict")) == str(correct_verdict))}

    found = similar_mod.find_similar(
        direction_id=int(direction_id), criterion_id=criterion_id, text=text,
        correct_verdict=correct_verdict)
    trace_status = str(trace.get("status") or "")
    # Порог — тот, с которым шёл этот прогон: настройку с тех пор могли поменять.
    threshold = (trace.get("config") or {}).get("min_similarity")
    if threshold is None:
        threshold = run_threshold
    state = dict(candidates=candidates, in_snapshot=in_snapshot,
                 rag_enabled=bool(rag_enabled), trace_status=trace_status,
                 status_at_run=status_at_run, published_before=published_before,
                 threshold=None if threshold is None else float(threshold))
    duplicate = similar_mod.duplicate_target(
        found, correct_verdict=correct_verdict, linkable_ids=prompt_ids)
    items = [{**item, "run": _rule_run_state(item["rule_id"], **state)}
             for item in similar_mod.shown_items(found, target=duplicate)]
    shown = {item["rule_id"] for item in items}
    for rule_id in prompt_ids:
        if rule_id in prompt_rules and rule_id not in shown:
            items.append({**prompt_rules[rule_id],
                          "run": _rule_run_state(rule_id, **state)})
    return {
        "items": items,
        "duplicate_of": duplicate["rule_id"] if duplicate else None,
        "degraded": bool(found.get("degraded")),
        "run": {"rag_enabled": bool(rag_enabled), "status": trace_status or None,
                "included": len(prompt_ids)},
    }


def _clean_adjudication_patch(body: dict) -> dict:
    """Патч правки разбора: только разрешённые поля, с валидацией.
    correct_verdict — из фиксированного словаря; reason (правило) не может стать пустым;
    необязательные текстовые поля пустая строка очищает в NULL."""
    from .rag.store import EDITABLE_ADJ_FIELDS
    if not isinstance(body, dict):
        raise ValueError("тело запроса должно быть JSON-объектом")
    patch = {}
    for key in (*EDITABLE_ADJ_FIELDS, "rule_status"):
        if key not in body:
            continue
        val = body[key]
        if val is not None and not isinstance(val, str):
            raise ValueError(f"поле {key} должно быть строкой")
        val = val.strip() if isinstance(val, str) else val
        if key == "rule_status":
            if val not in ("draft", "active", "deprecated", "quarantined"):
                raise ValueError("недопустимый статус правила")
            patch[key] = val
        elif key == "correct_verdict":
            if val not in ("Correct", "Incorrect", "N/A", "Deficiency"):
                raise ValueError("недопустимый вердикт")
            patch[key] = val
        elif key == "reason":
            if not val:
                raise ValueError("правило (reason) не может быть пустым")
            patch[key] = val
        else:
            patch[key] = val or None
    if not patch:
        raise ValueError("нет полей для изменения")
    return patch


def _legacy_adjudication_id(value) -> int | None:
    raw = str(value)
    if raw.startswith("legacy:"):
        raw = raw.split(":", 1)[1]
    return int(raw) if raw.isdigit() else None


def _migrate_legacy_adjudication(legacy_id: int, actor_id=None) -> dict:
    """Explicitly turn one reviewed legacy row into a canonical no-evidence draft.

    This is intentionally an administrator action rather than an automatic DDL
    backfill: old rows have no trustworthy transcript offsets.  Their historical
    excerpt is retained only as the applicability situation, never relabelled as
    verified evidence.
    """
    from .rag import knowledge, store
    if actor_id is None:
        raise ValueError("legacy migration requires an authenticated reviewer")

    conn = config.connect_ro()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT direction_id,criterion_idx,criterion_name,call_id,excerpt,
                          ai_verdict,correct_verdict,reason,not_covered,situation,created_by,
                          canonical_rule_id::text,subject_kind
                     FROM qa_adjudications WHERE id=%s""", (int(legacy_id),))
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        raise KeyError(str(legacy_id))
    if row[11]:
        return {"rule_id": row[11], "rule_status": "draft", "already_migrated": True}

    direction = criteria_mod.load_direction(int(row[0]))
    cc.apply_to_direction(direction)
    criterion = next((item for item in direction["criteria"] if int(item["idx"]) == int(row[1])), None)
    if criterion is None:
        raise ValueError("legacy-критерий отсутствует в текущей шкале; сопоставьте его вручную")
    situation = str(row[9] or row[4] or row[7] or "").strip()
    document = knowledge.rule_document_text(
        situation=situation, excerpt=None, rule_text=row[7])
    embedding_result = embedding_error = None
    try:
        embedding_result = store.embed_document_text(document, strict=True)
    except Exception as exc:
        embedding_error = f"{type(exc).__name__}: {str(exc)[:1000]}"

    conn = config.connect_rw()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT canonical_rule_id::text FROM qa_adjudications WHERE id=%s FOR UPDATE",
                    (int(legacy_id),))
                mapped = cur.fetchone()
                if mapped and mapped[0]:
                    return {"rule_id": mapped[0], "rule_status": "draft",
                            "already_migrated": True}
            knowledge_ctx = knowledge.ensure_knowledge_context(conn, direction=direction,
                                                                created_by=actor_id)
            case_id = knowledge.create_adjudication_case(
                conn, direction_id=direction["id"], criterion_id=criterion["criterion_id"],
                criterion_idx=criterion["idx"], criterion_name=criterion.get("name"),
                scale_revision_id=knowledge_ctx["scale_revision_id"], call_id=row[3],
                subject_kind=row[12] or config.SUBJECT_CALL,
                ai_verdict=row[5], correct_verdict=row[6], evidence_excerpt="",
                evidence_status="no_evidence", reason=row[7], situation=situation,
                not_covered=row[8], case_status="verified", created_by=actor_id or row[10],
                verified_by=actor_id, legacy_adjudication_id=int(legacy_id),
                metadata={"source": "legacy_admin_migration_v2"},
            )
            rule = knowledge.create_draft_policy_rule(
                conn, case_id=case_id, direction_id=direction["id"],
                criterion_id=criterion["criterion_id"], criterion_idx=criterion["idx"],
                criterion_name=criterion.get("name"), situation=situation,
                rule_text=row[7], correct_verdict=row[6], not_covered=row[8], excerpt=None,
                verified_excerpt=False, evidence_status="no_evidence",
                created_by=actor_id or row[10], metadata={"source": "legacy_admin_migration_v2"},
            )
            if embedding_result:
                meta = embedding_result["provider"]
                knowledge.record_rule_embedding(
                    conn, rule_version_id=rule["rule_version_id"], provider=meta["provider"],
                    model=meta["model"], embedding_dim=meta["dim"],
                    embedding=embedding_result["vector"])
            else:
                provider = config.EMBEDDINGS_PROVIDER
                model = (config.SELFHOST_EMBED_MODEL if provider == "selfhost"
                         else config.VERTEX_EMBED_MODEL)
                knowledge.mark_rule_index_error(
                    conn, rule_version_id=rule["rule_version_id"], provider=provider,
                    model=model, embedding_dim=config.EMBED_DIM,
                    error=embedding_error or "embedding unavailable")
            with conn.cursor() as cur:
                cur.execute(
                    """UPDATE qa_adjudications
                          SET canonical_case_id=%s,canonical_rule_id=%s,updated_by=%s,updated_at=now()
                        WHERE id=%s""",
                    (case_id, rule["rule_id"], actor_id, int(legacy_id)))
        return {"rule_id": rule["rule_id"], "rule_status": "draft",
                "index_status": "ready" if embedding_result else "error"}
    finally:
        conn.close()


def _canonical_rule_source(rule_id: str) -> dict | None:
    conn = config.connect_ro()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT r.direction_id,r.rule_status,r.current_version_id,v.situation,
                          v.rule_text,v.not_covered,v.correct_verdict,v.excerpt,
                          v.verified_excerpt,v.evidence_status,v.evidence_start_offset,
                          v.evidence_end_offset,v.content_hash::text
                     FROM qa_policy_rules r
                     JOIN qa_policy_rule_versions v ON v.id=r.current_version_id
                    WHERE r.id=%s""", (str(rule_id),))
            row = cur.fetchone()
            if not row:
                return None
            keys = ("direction_id", "rule_status", "rule_version_id", "situation",
                    "rule_text", "not_covered", "correct_verdict", "excerpt",
                    "verified_excerpt", "evidence_status", "evidence_start_offset",
                    "evidence_end_offset", "content_hash")
            return dict(zip(keys, row))
    finally:
        conn.close()


def update_adjudication(adj_id, body: dict, actor_id=None) -> bool:
    """Immutable canonical revision + optional lifecycle transition."""
    from .rag import knowledge, store
    if not isinstance(body, dict):
        raise ValueError("тело запроса должно быть JSON-объектом")
    expected_version_id = body.get("expected_rule_version_id")
    expected_content_hash = str(body.get("expected_content_hash") or "").strip()
    patch = _clean_adjudication_patch(body)
    legacy_id = _legacy_adjudication_id(adj_id)
    target_status = patch.pop("rule_status", None)
    if legacy_id is not None:
        if target_status == "deprecated":
            return store.delete_adjudication(legacy_id)
        if target_status == "draft":
            try:
                migrated = _migrate_legacy_adjudication(legacy_id, actor_id=actor_id)
            except KeyError:
                return False
            if patch:
                migrated_source = _canonical_rule_source(migrated["rule_id"])
                return update_adjudication(migrated["rule_id"], {
                    **patch,
                    "expected_rule_version_id": migrated_source["rule_version_id"],
                    "expected_content_hash": migrated_source["content_hash"],
                }, actor_id=actor_id)
            return True
        if target_status == "active":
            raise ValueError(
                "сначала переведите legacy-разбор в draft: это явно мигрирует его как no_evidence; затем активируйте canonical-правило")
        if target_status not in (None, "quarantined"):
            raise ValueError("legacy rule must be migrated before this lifecycle transition")
        return store.update_adjudication(legacy_id, patch) if patch else True

    source = _canonical_rule_source(str(adj_id))
    if source is None:
        return False
    if expected_version_id is None or not expected_content_hash:
        raise ValueError("версия правила не передана; обновите каталог и повторите")
    try:
        version_matches = int(expected_version_id) == int(source["rule_version_id"])
    except (TypeError, ValueError):
        raise ValueError("некорректная версия правила") from None
    if not version_matches or expected_content_hash != str(source["content_hash"]):
        raise knowledge.KnowledgeConflict(
            "правило уже изменено другим пользователем; обновите каталог и повторите")
    version_changes = dict(patch)
    version_changes.pop("situation_tag", None)  # legacy-only field
    if "reason" in version_changes:
        version_changes["rule_text"] = version_changes.pop("reason")
    version_changes = {key: value for key, value in version_changes.items()
                       if source.get(key) != value}
    embedding_result, embedding_error = None, None
    if version_changes:
        merged = {**source, **version_changes}
        document = knowledge.rule_document_text(
            situation=merged.get("situation"), excerpt=merged.get("excerpt"),
            rule_text=merged.get("rule_text"))
        try:
            from .rag.store import embed_document_text
            embedding_result = embed_document_text(document, strict=True)
        except Exception as exc:
            embedding_error = f"{type(exc).__name__}: {str(exc)[:1000]}"
    if version_changes and embedding_error and source["rule_status"] == "active":
        raise store.AdjudicationEmbeddingUnavailable(
            "embedding недоступен; активная версия и её рабочий индекс оставлены без изменений")

    activation_blocked = False
    conn = config.connect_rw()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT id FROM qa_scale_revisions WHERE direction_id=%s
                        ORDER BY scale_revision DESC LIMIT 1""", (source["direction_id"],))
                scale_row = cur.fetchone()
            scale_revision_id = int(scale_row[0]) if scale_row else None
            current_status = source["rule_status"]
            version_id = int(source["rule_version_id"])
            # Правило взял в руки администратор: самовключение разбора больше не
            # действует, иначе выключенный им черновик включился бы снова.
            knowledge.release_auto_activation(conn, rule_ids=[str(adj_id)])
            if version_changes:
                revised = knowledge.revise_policy_rule(
                    conn, rule_id=str(adj_id), changes=version_changes, actor_id=actor_id,
                    reason="edited in RAG administration",
                    expected_version_id=source["rule_version_id"],
                    publish_snapshot=not (target_status == "active"))
                version_id = revised["rule_version_id"]
                current_status = "draft"
                if embedding_result:
                    meta = embedding_result["provider"]
                    knowledge.record_rule_embedding(
                        conn, rule_version_id=version_id, provider=meta["provider"],
                        model=meta["model"], embedding_dim=meta["dim"],
                        embedding=embedding_result["vector"])
                else:
                    meta = {"provider": config.EMBEDDINGS_PROVIDER,
                            "model": (config.SELFHOST_EMBED_MODEL
                                      if config.EMBEDDINGS_PROVIDER == "selfhost"
                                      else config.VERTEX_EMBED_MODEL),
                            "dim": config.EMBED_DIM}
                    knowledge.mark_rule_index_error(
                        conn, rule_version_id=version_id, provider=meta["provider"],
                        model=meta["model"], embedding_dim=meta["dim"],
                        error=embedding_error or "embedding unavailable")
                    if target_status == "active":
                        activation_blocked = True
                        target_status = None
            if target_status == "active" and current_status in ("deprecated", "quarantined"):
                knowledge.transition_policy_rule(
                    conn, rule_id=str(adj_id), to_status="draft", actor_id=actor_id,
                    reason="returned to draft before activation",
                    expected_status=current_status, version_id=version_id,
                    scale_revision_id=scale_revision_id, expected_version_id=version_id)
                current_status = "draft"
            if target_status is not None and target_status != current_status:
                knowledge.transition_policy_rule(
                    conn, rule_id=str(adj_id), to_status=target_status, actor_id=actor_id,
                    reason="lifecycle changed in RAG administration",
                    expected_status=current_status, version_id=version_id,
                    scale_revision_id=scale_revision_id, expected_version_id=version_id)
        if activation_blocked:
            raise store.AdjudicationEmbeddingUnavailable(
                "изменения сохранены как draft, но embedding недоступен; выполните reindex и активируйте правило")
        return True
    finally:
        conn.close()


def delete_adjudication(adj_id, actor_id=None) -> bool:
    """Soft-deprecate a rule while retaining every version and audit event."""
    from .rag import knowledge, store
    legacy_id = _legacy_adjudication_id(adj_id)
    if legacy_id is not None:
        return store.delete_adjudication(legacy_id)
    source = _canonical_rule_source(str(adj_id))
    if source is None:
        return False
    conn = config.connect_rw()
    try:
        with conn:
            knowledge.transition_policy_rule(
                conn, rule_id=str(adj_id), to_status="deprecated", actor_id=actor_id,
                reason="deprecated in RAG administration",
                expected_status=source["rule_status"],
                version_id=source["rule_version_id"],
                expected_version_id=source["rule_version_id"])
        return True
    finally:
        conn.close()


def reindex_adjudication(adj_id, actor_id=None) -> dict:
    """Synchronously rebuild the current rule-version embedding, with visible status."""
    from .rag import knowledge, store
    if _legacy_adjudication_id(adj_id) is not None:
        raise ValueError("сначала мигрируйте legacy-разбор в версионируемое правило")
    source = _canonical_rule_source(str(adj_id))
    if source is None:
        raise KeyError(str(adj_id))
    from .embeddings.provider import configured_contract
    configured_meta = configured_contract()
    check = config.connect_ro()
    try:
        with check.cursor() as cur:
            cur.execute(
                """SELECT 1 FROM qa_policy_rule_embeddings e
                    JOIN qa_embedding_models m ON m.id=e.embedding_model_id
                   WHERE e.rule_version_id=%s AND e.index_status='ready'
                     AND m.embedding_provider=%s AND m.embedding_model=%s
                     AND m.embedding_dim=%s AND m.config_hash=%s LIMIT 1""",
                (source["rule_version_id"], configured_meta["provider"],
                 configured_meta["model"], configured_meta["dim"],
                 configured_meta["config_hash"]))
            if cur.fetchone():
                return {"rule_id": str(adj_id), "index_status": "indexed",
                        "embedding_model": configured_meta["model"],
                        "embedding_dim": configured_meta["dim"], "already_ready": True}
    finally:
        check.close()
    document = knowledge.rule_document_text(
        situation=source.get("situation"), excerpt=source.get("excerpt"),
        rule_text=source.get("rule_text"))
    try:
        embedded = store.embed_document_text(document, strict=True)
    except Exception as exc:
        meta = configured_meta
        conn = config.connect_rw()
        try:
            with conn:
                knowledge.mark_rule_index_error(
                    conn, rule_version_id=source["rule_version_id"],
                    provider=meta["provider"], model=meta["model"],
                    embedding_dim=meta["dim"], error=str(exc))
        finally:
            conn.close()
        raise store.AdjudicationEmbeddingUnavailable(str(exc)) from exc
    meta = embedded["provider"]
    # Черновик разбора из карточки (auto_activate) включается в оценку, как только
    # готов вектор. Шкалу читаем ДО записи: load_direction ходит своим RO-соединением.
    live_direction = None
    if (source.get("rule_status") == "draft" and not _activation_voids_approval(
            _rag_rollout(int(source["direction_id"]), 0))):
        live_direction = criteria_mod.load_direction(int(source["direction_id"]))
        cc.apply_to_direction(live_direction)
    conn = config.connect_rw()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT direction_id,rule_status,current_version_id,metadata
                         FROM qa_policy_rules WHERE id=%s FOR UPDATE""", (str(adj_id),))
                live = cur.fetchone()
            if not live or int(live[2]) != int(source["rule_version_id"]):
                raise knowledge.KnowledgeConflict(
                    "rule version changed while its embedding was being computed")
            model_id = knowledge.ensure_embedding_model(
                conn, provider=meta["provider"], model=meta["model"],
                embedding_dim=meta["dim"], config=meta.get("config"))
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT id,index_status FROM qa_policy_rule_embeddings
                        WHERE rule_version_id=%s AND embedding_model_id=%s""",
                    (source["rule_version_id"], model_id))
                existing = cur.fetchone()
            if not existing or existing[1] != "ready":
                knowledge.record_rule_embedding(
                    conn, rule_version_id=source["rule_version_id"],
                    provider=meta["provider"], model=meta["model"],
                    embedding_dim=meta["dim"], embedding=embedded["vector"],
                    config=meta.get("config"))
            if live[1] == "active":
                knowledge.publish_direction_snapshots(
                    conn, direction_id=int(live[0]), created_by=actor_id,
                    reason="active rule reindexed")
            elif (live[1] == "draft" and live_direction is not None
                  and (live[3] or {}).get("auto_activate")):
                # auto: не вышло включить — вектор всё равно сохраняется.
                if knowledge.activate_rules(
                        conn, direction=live_direction, rule_ids=[str(adj_id)],
                        actor_id=actor_id, auto=True,
                        reason="разбор из карточки: вектор готов, применяется в оценках"):
                    return {"rule_id": str(adj_id), "index_status": "indexed",
                            "rule_status": "active",
                            "embedding_model": meta["model"], "embedding_dim": meta["dim"]}
        return {"rule_id": str(adj_id), "index_status": "indexed",
                "embedding_model": meta["model"], "embedding_dim": meta["dim"]}
    finally:
        conn.close()


def queue_reindex_adjudication(adj_id, actor_id=None) -> dict:
    """Persist an idempotent reindex job; the in-process worker is only an accelerator."""
    from .rag import knowledge
    from .embeddings.provider import configured_contract
    rule_id = str(adj_id)
    if _legacy_adjudication_id(rule_id) is not None:
        raise ValueError("сначала мигрируйте legacy-разбор в версионируемое правило")
    source = _canonical_rule_source(rule_id)
    if source is None:
        raise KeyError(rule_id)
    meta = configured_contract()
    job_id = None
    conn = config.connect_rw()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT current_version_id FROM qa_policy_rules
                        WHERE id=%s FOR UPDATE""", (rule_id,))
                live = cur.fetchone()
            if not live:
                raise KeyError(rule_id)
            if int(live[0]) != int(source["rule_version_id"]):
                raise knowledge.KnowledgeConflict("rule version changed before reindex was queued")
            model_id = knowledge.ensure_embedding_model(
                conn, provider=meta["provider"], model=meta["model"],
                embedding_dim=meta["dim"], config=meta["config"])
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT index_status FROM qa_policy_rule_embeddings
                        WHERE rule_version_id=%s AND embedding_model_id=%s""",
                    (source["rule_version_id"], model_id))
                row = cur.fetchone()
            if row and row[0] == "ready":
                return {"rule_id": rule_id, "index_status": "indexed", "already_ready": True}
            knowledge.mark_rule_index_pending(
                conn, rule_version_id=source["rule_version_id"],
                provider=meta["provider"], model=meta["model"], embedding_dim=meta["dim"],
                config=meta["config"])
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT id::text FROM qa_reindex_jobs
                        WHERE rule_version_id=%s AND embedding_model_id=%s
                          AND job_status IN ('queued','running')
                        ORDER BY created_at DESC LIMIT 1""",
                    (source["rule_version_id"], model_id))
                existing_job = cur.fetchone()
                if existing_job:
                    job_id = existing_job[0]
                else:
                    cur.execute(
                        """INSERT INTO qa_reindex_jobs
                               (rule_id,rule_version_id,embedding_model_id,requested_by)
                             VALUES (%s,%s,%s,%s) RETURNING id::text""",
                        (rule_id, source["rule_version_id"], model_id, actor_id))
                    job_id = cur.fetchone()[0]
    finally:
        conn.close()
    _kick_reindex_worker()
    return {"rule_id": rule_id, "job_id": job_id, "index_status": "pending",
            "queued": True}


def _claim_reindex_job() -> dict | None:
    """Claim one durable job across all web/worker processes."""
    conn = config.connect_rw()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    """UPDATE qa_reindex_jobs
                          SET job_status='queued',locked_at=NULL,locked_by=NULL,updated_at=now(),
                              last_error=coalesce(last_error,'') || ' [worker lease expired]'
                        WHERE job_status='running' AND locked_at < now()-interval '20 minutes'""")
                cur.execute(
                    """SELECT id::text,rule_id::text,requested_by,attempts
                         FROM qa_reindex_jobs
                        WHERE job_status='queued' AND available_at<=now()
                        ORDER BY available_at,created_at
                        FOR UPDATE SKIP LOCKED LIMIT 1""")
                row = cur.fetchone()
                if not row:
                    return None
                worker = f"pid:{os.getpid()}"
                cur.execute(
                    """UPDATE qa_reindex_jobs
                          SET job_status='running',attempts=attempts+1,locked_at=now(),
                              locked_by=%s,updated_at=now()
                        WHERE id=%s""", (worker, row[0]))
                return {"id": row[0], "rule_id": row[1], "requested_by": row[2],
                        "attempts": int(row[3]) + 1}
    finally:
        conn.close()


def _finish_reindex_job(job: dict, error: Exception | None = None) -> None:
    conn = config.connect_rw()
    try:
        with conn:
            with conn.cursor() as cur:
                if error is None:
                    cur.execute(
                        """UPDATE qa_reindex_jobs
                              SET job_status='succeeded',completed_at=now(),updated_at=now(),
                                  locked_at=NULL,locked_by=NULL,last_error=NULL
                            WHERE id=%s""", (job["id"],))
                elif job["attempts"] >= config.RAG_REINDEX_MAX_ATTEMPTS:
                    cur.execute(
                        """UPDATE qa_reindex_jobs
                              SET job_status='failed',completed_at=now(),updated_at=now(),
                                  locked_at=NULL,locked_by=NULL,last_error=%s
                            WHERE id=%s""", (str(error)[:2000], job["id"]))
                else:
                    delay_seconds = min(1800, 30 * (2 ** max(0, job["attempts"] - 1)))
                    cur.execute(
                        """UPDATE qa_reindex_jobs
                              SET job_status='queued',available_at=now()+(%s*interval '1 second'),
                                  updated_at=now(),locked_at=NULL,locked_by=NULL,last_error=%s
                            WHERE id=%s""",
                        (delay_seconds, str(error)[:2000], job["id"]))
    finally:
        conn.close()


def _drain_reindex_jobs() -> None:
    try:
        while True:
            job = _claim_reindex_job()
            if not job:
                return
            try:
                reindex_adjudication(job["rule_id"], actor_id=job["requested_by"])
            except Exception as exc:
                logging.exception("ai-qa: durable reindex job %s failed", job["id"])
                _finish_reindex_job(job, exc)
                if job["attempts"] < config.RAG_REINDEX_MAX_ATTEMPTS:
                    delay = min(1800, 30 * (2 ** max(0, job["attempts"] - 1)))
                    timer = threading.Timer(delay, _kick_reindex_worker)
                    timer.daemon = True
                    timer.start()
            else:
                _finish_reindex_job(job)
    except Exception:
        logging.exception("ai-qa: durable reindex worker unavailable")
    finally:
        with _reindex_guard:
            _reindex_inflight.discard("durable-worker")


def _kick_reindex_worker() -> None:
    with _reindex_guard:
        if "durable-worker" in _reindex_inflight:
            return
        _reindex_inflight.add("durable-worker")
    _reindex_executor.submit(_drain_reindex_jobs)


def refine_adjudication(body: dict, *, transcript=None) -> dict:
    """ИИ-подсказка формулировки разбора (человек редактирует и сохраняет сам).
    transcript — текст разговора (run_transcript_text): правило пишется по нему."""
    from .rag import refine as rag_refine
    return rag_refine.refine_adjudication(
        direction_id=body["direction_id"], criterion_idx=body["criterion_idx"],
        criterion_name=body.get("criterion_name"),
        ai_verdict=body.get("ai_verdict"), ai_comment=body.get("ai_comment"),
        correct_verdict=body["correct_verdict"], reason=body.get("reason", ""),
        excerpt=body.get("excerpt"), transcript=transcript)


def run_transcript_text(call_id, subject_kind, evaluation_run_id) -> str | None:
    """Текст разговора, который видела оценка (транскрипт прогона). Прогон должен
    быть прогоном ЭТОГО разговора: id прогона приходит с клиента, и чужой текст
    по нему не отдаём. Нет прогона или транскрипта — None."""
    try:
        run_id = str(uuid.UUID(str(evaluation_run_id)))
    except (TypeError, ValueError, AttributeError):
        return None
    conn = config.connect_ro()
    try:
        with conn.cursor() as cur:
            cur.execute("""SELECT transcript_cache_id FROM ai_evaluation_runs
                            WHERE id = %s AND call_id = %s AND subject_kind = %s""",
                        (run_id, int(call_id), str(subject_kind)))
            row = cur.fetchone()
    finally:
        conn.close()
    if not row or row[0] is None:
        return None
    record = runtime_store.get_transcript_by_id(int(row[0]))
    return str(record["text"]) if record and record.get("text") else None


def _pick_filters_predicate(filters, *, operator_col, day_expr, direction_expr):
    """(sql, params) для ПОДБОРА звонка/переписки с учётом отбора панели.

    Отдельно от _list_filters_predicate: там один общий блок джойнов на все пять
    видов субъекта, а здесь у каждого пула свои таблицы и свои имена колонок.
    Общего кода между ними — одни только правила, и они продублированы бы всё
    равно; зато так подбор нельзя случайно оставить без фильтра, забыв колонку.

    Берём ровно те оси, которые СУЖАЮТ КРУГ РАЗГОВОРОВ: сотрудник, группа,
    направление и период. Балл ИИ и «есть ли оценка человека» сюда не идут:
    подбор ищет звонок, которого ИИ ещё не видел, — балла у него нет, а пул
    выбирается по наличию человеческой оценки самой логикой подбора. Поиск по
    имени тоже не идёт: сотрудника здесь выбирают селектором."""
    filters = filters or {}
    sql = ""
    params: list = []
    operator_id = filters.get('operator_id')
    if operator_id is not None:
        sql += f" AND {operator_col} = %s"
        params.append(int(operator_id))
    group_id = filters.get('group_id')
    if group_id is not None:
        # Та же «ровно одна группа», что у списков: подбор обязан брать из того
        # же множества, которое человек видит в списке под фильтром.
        group_of = _SUBJECT_GROUP_ID.format(op=operator_col, day=day_expr)
        if group_id == 'none':
            sql += f" AND {group_of} IS NULL"
        else:
            sql += f" AND {group_of} = %s"
            params.append(int(group_id))
    direction_id = filters.get('direction_id')
    if direction_id is not None:
        # Сравниваем с КАНОНИЧЕСКИМ id (direction_expr — уже
        # COALESCE(d.canonical_id, d.id)): у направления бывают архивные версии
        # шкалы, и сравнение с сырым direction_id теряло бы разговоры, которые
        # оценивались по прежней редакции.
        sql += f" AND {direction_expr} = %s"
        params.append(int(direction_id))
    if filters.get('date_from') is not None:
        sql += f" AND {day_expr} >= %s"
        params.append(filters['date_from'])
    if filters.get('date_to') is not None:
        sql += f" AND {day_expr} <= %s"
        params.append(filters['date_to'])
    return sql, tuple(params)


def random_call(allowed_direction_ids=None, department=None, filters=None) -> dict:
    """Случайный звонок с записью — для оценки ИИ.

    Два пула, в этом порядке:

    1. Звонок из АТС, которого НЕТ в журнале оценок (`imported_calls` — то, что
       подтянула кнопка «Случайный звонок» журнала: СЗоВ через Oktell, Тез КЦ
       через Binotel). У этих отделов подтяжка возможна и без оценки, и именно
       неоценённые звонки нужны в первую очередь: оценка ИИ там единственная.
    2. Звонок, уже оценённый человеком (`calls`) — тогда в карточке сразу видно
       расхождение ИИ и супервайзера. Для ОП это единственный пул: строк в
       imported_calls у отдела продаж нет вовсе.

    Внутри каждого пула сначала берутся ещё не оценённые ИИ — каждый вызов даёт
    новый сигнал за те же деньги."""
    # Отдел по умолчанию — продажи, как и у выбора переписки (и как было до
    # появления трёх отделов): «отдел не задан» не должно молча означать
    # «смешать все три».
    code = config.normalise_department_code(department) or config.OP_DEPARTMENT_CODE
    conn = config.connect_ro()
    cur = conn.cursor(); cur.execute("SET client_encoding TO 'UTF8'")
    try:
        id_family = _scoped_qa_family(cur, allowed_direction_ids, department=code)
        if not id_family:
            raise ValueError("нет звонков с записью по вашим направлениям")

        # ── пул 1: звонок из АТС без оценки в журнале ──────────────────────────
        # «Нет в журнале» проверяем И по связи calls.imported_call_id, И по
        # статусу строки: связь — точный признак, статус — то, что видит журнал,
        # и расхождение между ними не должно выдавать оценённый звонок за новый.
        # Условие наличия записи вынесено параметром: последним делом тем же
        # запросом проверяется ОБРАТНОЕ (звонки без записи), и вырезать условие
        # из готовой строки было бы миной — молча сломается от любой правки SQL.
        # Круг звонков — по направлению оператора (это видимость), а подпись и
        # отбор панели по направлению — по шкале звонка: у звонка обзвона она своя.
        imported = """SELECT ic.id, COALESCE(dq.name, d.name), COALESCE(u.name, ic.operator_name),
                             TO_CHAR(ic.datetime_raw AT TIME ZONE 'UTC',
                                     'DD.MM HH24:MI')
                        FROM imported_calls ic
                        JOIN users u ON u.id = ic.operator_id
                        LEFT JOIN directions d
                               ON d.id = COALESCE(ic.scope_direction_id, u.direction_id)
                        LEFT JOIN directions dq ON dq.id = ic.qa_direction_id
                       WHERE COALESCE(ic.scope_direction_id, u.direction_id) = ANY(%s)
                         AND COALESCE(ic.status, '') <> 'evaluated'
                         AND NOT EXISTS (SELECT 1 FROM calls c
                                          WHERE c.imported_call_id = ic.id
                                            AND COALESCE(c.is_draft, FALSE) = FALSE
                                            AND c.ai_subject_kind IS NULL)
                         AND """ + test_keys.sql_not_test(
                             "COALESCE(NULLIF(ic.phone_normalized, ''), ic.phone_number)")
        # Исключённый («Исключить оценку») второй раз не предлагается — и после
        # смены модели тоже: проверка «не оценён текущей моделью» ниже его не видит.
        imported += " AND " + _not_excluded_sql("'imported_call'", "ic.id")
        with_audio = " AND ic.audio_path IS NOT NULL AND ic.audio_path <> ''"
        without_audio = " AND (ic.audio_path IS NULL OR ic.audio_path = '')"
        # Отбор панели сужает и подбор: кнопка «Оценить случайный звонок» при
        # выбранном сотруднике обязана брать ЕГО звонок, иначе панель фильтров
        # рядом с кнопкой выглядит как настройка, которую кнопка игнорирует.
        imported_pick, imported_pick_params = _pick_filters_predicate(
            filters, operator_col="ic.operator_id",
            day_expr="(ic.datetime_raw AT TIME ZONE 'UTC')::date",
            direction_expr="COALESCE(dq.canonical_id, dq.id, d.canonical_id, d.id)")
        imported = imported + imported_pick
        # Запись короче нижней границы карточка не оценит (subjects.require_recording_length),
        # и предлагать такой звонок — тупик: вместо оценки человек получит отказ. Длину
        # записи знает только её расшифровка, поэтому отсекается уже распознанное.
        cur.execute(imported + with_audio + """ AND NOT EXISTS (SELECT 1 FROM ai_review_cache rc
                                                    WHERE rc.subject_kind = 'imported_call'
                                                      AND rc.call_id = ic.id
                                                      AND rc.model = %s)
                                   AND NOT EXISTS (SELECT 1 FROM ai_transcript_cache tc
                                                    WHERE tc.subject_kind = 'imported_call'
                                                      AND tc.call_id = ic.id
                                                      AND tc.duration_ms > 0
                                                      AND tc.duration_ms < %s)
                                   ORDER BY random() LIMIT 1""",
                    (id_family, *imported_pick_params, config.CLAUDE_MODEL,
                     int(config.AI_QA_MIN_RECORDING_S * 1000)))
        row = cur.fetchone()
        if row:
            return {"id": row[0], "direction": row[1], "operator": row[2] or "—",
                    "datetime": row[3], "human_score": None,
                    "subject": config.SUBJECT_IMPORTED_CALL,
                    "in_journal": False}

        # ── пул 2: звонок, оценённый человеком ────────────────────────────────
        base = f"""SELECT c.id, d.name, u.name,
                    TO_CHAR({_local_from_utc('c.created_at')},'DD.MM HH24:MI'), c.score
                    FROM calls c
                    LEFT JOIN directions d ON c.direction_id = d.id
                    LEFT JOIN users u ON c.operator_id = u.id
                   WHERE c.direction_id = ANY(%s) AND c.audio_path IS NOT NULL
                     AND c.audio_path <> ''
                     AND COALESCE(c.is_draft, FALSE) = FALSE AND c.score IS NOT NULL"""
        # Строка ИИ журнала (SZOV-7) — это сама оценка ИИ звонка из АТС: субъектом
        # «звонок журнала» она не бывает, иначе ИИ оценивал бы собственную оценку.
        base += " AND c.ai_subject_kind IS NULL"
        base += " AND " + test_keys.sql_not_test('c.phone_number')
        # Исключённый звонок («Исключить оценку») второй раз не предлагается — ни сам,
        # ни как звонок из АТС, у которого потом появилась оценка в журнале: это один
        # и тот же разговор (см. проверку двух видов ниже).
        base += " AND " + _not_excluded_sql("'call'", "c.id")
        base += (" AND (c.imported_call_id IS NULL OR "
                 + _not_excluded_sql("'imported_call'", "c.imported_call_id") + ")")
        journal_pick, journal_pick_params = _pick_filters_predicate(
            filters, operator_col="c.operator_id",
            # Тот же перевод, что в подписи и в фильтре списка: у calls время
            # наивное и записано сервером по UTC (см. _local_from_utc).
            day_expr=f"{_local_from_utc('c.created_at')}::date",
            direction_expr="COALESCE(d.canonical_id, d.id)")
        base = base + journal_pick
        # Оценённый ИИ ищем по ОБОИМ видам субъекта: тот же физический звонок
        # мог быть оценён как imported_call (до появления оценки в журнале), и
        # без второго условия он вернулся бы вторым субъектом — две оценки одного
        # разговора и двойной счёт в метриках.
        cur.execute(base + """ AND NOT EXISTS (SELECT 1 FROM ai_review_cache rc
                                                WHERE rc.subject_kind = 'call'
                                                  AND rc.call_id = c.id AND rc.model = %s)
                               AND NOT EXISTS (SELECT 1 FROM ai_review_cache rc2
                                                WHERE rc2.subject_kind = 'imported_call'
                                                  AND rc2.call_id = c.imported_call_id
                                                  AND rc2.model = %s)
                               ORDER BY random() LIMIT 1""",
                    (id_family, *journal_pick_params,
                     config.CLAUDE_MODEL, config.CLAUDE_MODEL))
        row = cur.fetchone()
        if not row:
            cur.execute(base + " ORDER BY random() LIMIT 1",
                        (id_family, *journal_pick_params))
            row = cur.fetchone()
        if row:
            return {"id": row[0], "direction": row[1], "operator": row[2] or "—",
                    "datetime": row[3], "human_score": row[4],
                    "subject": config.SUBJECT_CALL, "in_journal": True}

        # Оба пула пусты — но у неоценённого пула ещё оставались строки БЕЗ
        # записи, и сказать про них честно полезнее, чем «звонков нет».
        cur.execute(imported + without_audio + " ORDER BY random() LIMIT 1",
                    (id_family, *imported_pick_params))
        if cur.fetchone():
            raise ValueError("у подтянутых звонков ещё нет аудиозаписи — "
                             "она докачивается, попробуйте позже")
        # С отбором «пусто» значит другое: звонки есть, но не под этот фильтр.
        # Общий текст отправлял бы человека искать поломку вместо того, чтобы
        # снять лишний фильтр.
        if filters:
            raise ValueError("под выбранные фильтры нет звонков, пригодных для оценки — "
                             "снимите часть фильтров или расширьте период")
        raise ValueError("нет звонков с записью, пригодных для оценки")
    finally:
        cur.close(); conn.close()


# ── Точечный подбор: по номеру телефона, сотруднику и периоду ─────────────────
#
# «Случайный звонок» отвечает на вопрос «дай что-нибудь оценить», а здесь
# человек ищет КОНКРЕТНЫЙ разговор: клиент пожаловался, назвал номер — надо
# найти этот звонок или чат и оценить его. Ищем в СВОИХ данных: журнал,
# подтянутые из АТС звонки, эпизоды переписки; у отдела продаж ещё и касания
# CDR (звонки, которых в портале пока нет — запись принесёт мост по заказу).
# В сами АТС СЗоВ/Тез КЦ по номеру не ходим: их выборка идёт от сотрудника,
# это делает подтяжка «Из АТС» с параметром phone (маршрут pull-call).

FIND_LIMIT_MAX = 100


def phone_digits(value) -> str:
    """Цифры номера; «8XXXXXXXXXX» → «7XXXXXXXXXX» (казахстанская запись)."""
    digits = re.sub(r"\D", "", str(value or ""))
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    return digits


def phone_suffix(value) -> str:
    """Хвост номера для сравнения: последние 10 цифр — без кода страны, потому
    что в разных источниках он записан по-разному («+7», «7», «8», без кода)."""
    digits = phone_digits(value)
    return digits[-10:] if len(digits) > 10 else digits


# regexp_replace прямо в SQL: в calls.phone_number лежат и «+7 (777) …», и
# «chat_12345» у чатов, и голые цифры; сравнивать можно только цифры с цифрами.
_DIGITS_SQL = "regexp_replace(COALESCE({col}, ''), '\\D', '', 'g')"


def _find_ai_lateral(kind: str, id_expr: str) -> str:
    return f"""LEFT JOIN LATERAL (
                     SELECT rc.payload->>'ai_score' AS ai
                       FROM ai_review_cache rc
                      WHERE rc.subject_kind = '{kind}' AND rc.call_id = {id_expr}
                      ORDER BY rc.created_at DESC LIMIT 1
                 ) ai ON TRUE"""


def _score_int(value):
    try:
        return round(float(value)) if value is not None and str(value) != "null" else None
    except (TypeError, ValueError):
        return None


def _find_predicates(*, phone_col, operator_col, day_expr, suffix, operator_id,
                     date_from, date_to) -> tuple[str, list]:
    sql, params = "", []
    if suffix:
        sql += f" AND {phone_col} LIKE %s"
        params.append("%" + suffix)
    if operator_id is not None:
        sql += f" AND {operator_col} = %s"
        params.append(int(operator_id))
    if date_from:
        sql += f" AND {day_expr} >= %s"
        params.append(date_from)
    if date_to:
        sql += f" AND {day_expr} <= %s"
        params.append(date_to)
    return sql, params


def _find_journal_calls(cur, family, suffix, operator_id, date_from, date_to, limit):
    # Дата разговора — appeal_date (её вводит журнал), а не момент оценки:
    # человек ищет по дню звонка. У старых строк appeal_date пуст — тогда
    # берём дату оценки, она обычно того же дня.
    when = f"COALESCE(c.appeal_date, {_local_from_utc('c.created_at')})"
    where, params = _find_predicates(
        phone_col=_DIGITS_SQL.format(col="c.phone_number"), operator_col="c.operator_id",
        day_expr=f"{when}::date", suffix=suffix, operator_id=operator_id,
        date_from=date_from, date_to=date_to)
    cur.execute(
        f"""SELECT c.id, u.name, c.operator_id, d.name,
                   TO_CHAR({when}, 'DD.MM.YYYY HH24:MI'), {when} AS ts,
                   c.phone_number, c.score, ai.ai, c.audio_path
              FROM calls c
              LEFT JOIN users u ON u.id = c.operator_id
              LEFT JOIN directions d ON d.id = c.direction_id
              {_find_ai_lateral(config.SUBJECT_CALL, 'c.id')}
             WHERE c.direction_id = ANY(%s)
               AND c.audio_path IS NOT NULL AND c.audio_path <> ''
               AND COALESCE(c.is_draft, FALSE) = FALSE
               -- Строка ИИ журнала (SZOV-7) — оценка звонка из АТС, не звонок.
               AND c.ai_subject_kind IS NULL
               -- Звонок, оценённый ИИ ещё как строка АТС (imported_call), в
               -- разделе живёт под тем видом — покажем его оттуда, не дважды.
               AND NOT EXISTS (SELECT 1 FROM ai_review_cache rc2
                                WHERE rc2.subject_kind = 'imported_call'
                                  AND rc2.call_id = c.imported_call_id)"""
        + where + " ORDER BY ts DESC NULLS LAST LIMIT %s",
        (family, *params, limit))
    return [{"subject": config.SUBJECT_CALL, "id": r[0], "operator": r[1] or "—",
             "operator_id": r[2], "direction": r[3] or "—", "datetime": r[4], "_ts": r[5],
             "phone": r[6], "human_score": r[7], "ai_score": _score_int(r[8]),
             "audio": "ready" if r[9] else "none", "in_journal": True}
            for r in cur.fetchall()]


def _find_imported_calls(cur, family, suffix, operator_id, date_from, date_to, limit):
    when = "(ic.datetime_raw AT TIME ZONE 'UTC')"
    where, params = _find_predicates(
        phone_col=f"COALESCE(ic.phone_normalized, {_DIGITS_SQL.format(col='ic.phone_number')})",
        operator_col="ic.operator_id", day_expr=f"{when}::date", suffix=suffix,
        operator_id=operator_id, date_from=date_from, date_to=date_to)
    # Подпись — шкала звонка, балл человека — строка журнала той же шкалы: у звонка
    # обзвона оценка по «Основе» рядом с баллом ИИ по его шкале ничего не значит.
    cur.execute(
        f"""SELECT ic.id, COALESCE(u.name, ic.operator_name), ic.operator_id,
                   COALESCE(dq.name, d.name),
                   TO_CHAR({when}, 'DD.MM.YYYY HH24:MI'), {when} AS ts,
                   ic.phone_number, hc.score, ai.ai, ic.audio_path, ic.duration_sec
              FROM imported_calls ic
              JOIN users u ON u.id = ic.operator_id
              LEFT JOIN directions d
                     ON d.id = COALESCE(ic.scope_direction_id, u.direction_id)
              LEFT JOIN directions dq ON dq.id = ic.qa_direction_id
              LEFT JOIN LATERAL (
                  SELECT c.score FROM calls c
                   WHERE c.imported_call_id = ic.id AND COALESCE(c.is_draft, FALSE) = FALSE
                     AND c.ai_subject_kind IS NULL
                     AND {subjects_mod.journal_same_scale_sql('c', 'ic')}
                   ORDER BY c.created_at DESC LIMIT 1
              ) hc ON TRUE
              {_find_ai_lateral(config.SUBJECT_IMPORTED_CALL, 'ic.id')}
             WHERE COALESCE(ic.scope_direction_id, u.direction_id) = ANY(%s)
               -- Оценённый в журнале звонок показывает строка журнала — кроме
               -- случая, когда ИИ уже оценил его как звонок из АТС: тогда его
               -- карточка живёт здесь, а оценка человека подтянется через связь.
               AND (hc.score IS NULL OR ai.ai IS NOT NULL)"""
        + where + " ORDER BY ts DESC NULLS LAST LIMIT %s",
        (family, *params, limit))
    return [{"subject": config.SUBJECT_IMPORTED_CALL, "id": r[0], "operator": r[1] or "—",
             "operator_id": r[2], "direction": r[3] or "—", "datetime": r[4], "_ts": r[5],
             "phone": r[6], "human_score": r[7], "ai_score": _score_int(r[8]),
             "audio": "ready" if r[9] else "pending",
             "talk_seconds": int(r[10]) if r[10] is not None else None,
             "in_journal": r[7] is not None}
            for r in cur.fetchall()]


def _find_cdr_touches(cur, family, suffix, operator_id, date_from, date_to, limit):
    """Звонки отдела продаж, которых в портале ещё нет: касания CDR с разговором
    и записью. Оператор — по внутреннему номеру касания (users.sip_number), как на
    табло ОП; принадлежность записи проверяется правилом моста, чтобы не открыть
    супервайзеру чужой разговор."""
    from cdr import touches as cdr_touches
    where, params = _find_predicates(
        phone_col="t.phone", operator_col="u.id", day_expr="t.call_day", suffix=suffix,
        operator_id=operator_id, date_from=date_from, date_to=date_to)
    cur.execute(
        f"""SELECT t.linkedid, t.phone, t.ext, t.started_at, t.call_type, t.talk_seconds,
                   t.recording_url, u.id, u.name, d.name,
                   TO_CHAR(t.started_at, 'DD.MM.YYYY HH24:MI')
              FROM cdr_touches t
              JOIN LATERAL (
                  SELECT us.id, us.name, us.direction_id FROM users us
                   WHERE btrim(COALESCE(us.sip_number, '')) = t.ext
                     AND COALESCE(us.status, '') NOT IN ('fired', 'dismissal')
                   ORDER BY us.id LIMIT 1
              ) u ON TRUE
              LEFT JOIN directions d ON d.id = u.direction_id
             WHERE t.talk_seconds > 0 AND COALESCE(t.recording_url, '') <> ''
               AND t.call_type IN (%s, %s)
               AND u.direction_id = ANY(%s)
               AND NOT EXISTS (SELECT 1 FROM imported_calls ic WHERE ic.external_id = t.linkedid)"""
        + where + " ORDER BY t.started_at DESC LIMIT %s",
        (cdr_touches.TYPE_IN, cdr_touches.TYPE_OUT, family, *params, limit))
    items = []
    for r in cur.fetchall():
        phone = str(r[1] or "")
        items.append({
            "subject": "cdr_touch", "id": r[0], "linkedid": r[0], "ext": r[2],
            "operator": r[8] or "—", "operator_id": r[7], "direction": r[9] or "—",
            "datetime": r[10], "_ts": r[3],
            "phone": ("7" + phone) if len(phone) == 10 else phone,
            "call_type": "in" if r[4] == cdr_touches.TYPE_IN else "out",
            "talk_seconds": int(r[5] or 0), "human_score": None, "ai_score": None,
            "audio": "remote", "in_journal": False,
            "recording_trusted": bool(cdr_touches.recording_belongs_to(r[6], r[2], phone, r[0])),
        })
    return items


def _find_episodes(cur, kind, family, suffix, operator_id, date_from, date_to, limit):
    """Эпизоды Wazzup (ОП) и ChatApp (Тез КЦ): таблицы построены одним билдером."""
    if kind == config.SUBJECT_WZ_EPISODE:
        table, source, channel = "wazzup_episodes", "wazzup", "e.channel_id"
    else:
        table, source = "chatapp_episodes", "chatapp"
        channel = "e.license_id::text || ':' || e.messenger_type"
    when = "(e.ended_at AT TIME ZONE 'Asia/Almaty')"
    where, params = _find_predicates(
        phone_col=_DIGITS_SQL.format(col="e.contact_phone"), operator_col="e.operator_user_id",
        day_expr=f"{when}::date", suffix=suffix, operator_id=operator_id,
        date_from=date_from, date_to=date_to)
    cur.execute(
        f"""SELECT e.id, u.name, e.operator_user_id, d.name,
                   TO_CHAR({when}, 'DD.MM.YYYY HH24:MI'), {when} AS ts,
                   e.contact_phone, e.contact_name, e.messages_count, e.operator_share,
                   hs.score, ai.ai
              FROM {table} e
              JOIN users u ON u.id = e.operator_user_id
              LEFT JOIN directions d ON d.id = u.direction_id
              LEFT JOIN LATERAL (
                  SELECT hc.score FROM c2d_chat_snapshots s
                    JOIN calls hc ON hc.c2d_snapshot_id = s.id
                   WHERE s.source = '{source}' AND s.wz_channel_id = {channel}
                     AND s.wz_chat_id = e.chat_id AND s.episode_start = e.started_at
                     AND COALESCE(hc.is_draft, FALSE) = FALSE AND hc.ai_subject_kind IS NULL
                   ORDER BY hc.created_at DESC LIMIT 1
              ) hs ON TRUE
              {_find_ai_lateral(kind, 'e.id')}
             WHERE u.direction_id = ANY(%s) AND e.kind = 'dialog'"""
        + where + " ORDER BY e.ended_at DESC LIMIT %s",
        (family, *params, limit))
    return [{"subject": kind, "id": r[0], "operator": r[1] or "—", "operator_id": r[2],
             "direction": r[3] or "—", "datetime": r[4], "_ts": r[5],
             "phone": r[6], "contact": r[7], "messages_count": r[8],
             "operator_share": round(float(r[9]) * 100) if r[9] is not None else None,
             "human_score": r[10], "ai_score": _score_int(r[11]),
             "in_journal": r[10] is not None}
            for r in cur.fetchall()]


def _find_c2d_snapshots(cur, family, suffix, operator_id, date_from, date_to, limit):
    """Снимки переписки: заявки Chat2Desk (СЗоВ) и эпизоды Syntony (СЗоВ и ОП). Сырых
    сообщений Chat2Desk локально нет, субъект — снапшот. У эпизода Syntony есть начало и доля
    ответов оператора — их и показываем (у заявки — только день)."""
    where, params = _find_predicates(
        phone_col=_DIGITS_SQL.format(col="cs.client_phone"), operator_col="cs.operator_id",
        day_expr="cs.day", suffix=suffix, operator_id=operator_id,
        date_from=date_from, date_to=date_to)
    started = "(cs.episode_start AT TIME ZONE 'Asia/Almaty')"
    cur.execute(
        f"""SELECT cs.id, COALESCE(u.name, cs.c2d_operator_name), cs.operator_id, d.name,
                   COALESCE(TO_CHAR({started}, 'DD.MM.YYYY HH24:MI'), TO_CHAR(cs.day, 'DD.MM.YYYY')),
                   COALESCE({started}, cs.day::timestamp) AS ts,
                   cs.client_phone, cs.client_name, cs.messages_count, hs.score, ai.ai,
                   cs.request_id,
                   CASE WHEN cs.source = 'syntony'
                        THEN (cs.request_payload->>'operator_share')::float END
              FROM c2d_chat_snapshots cs
              LEFT JOIN users u ON u.id = cs.operator_id
              LEFT JOIN directions d ON d.id = u.direction_id
              LEFT JOIN LATERAL (
                  SELECT hc.score FROM calls hc
                   WHERE hc.c2d_snapshot_id = cs.id AND COALESCE(hc.is_draft, FALSE) = FALSE
                     AND hc.ai_subject_kind IS NULL
                   ORDER BY hc.created_at DESC LIMIT 1
              ) hs ON TRUE
              {_find_ai_lateral(config.SUBJECT_C2D_SNAPSHOT, 'cs.id')}
             WHERE cs.source IN ('chat2desk', 'syntony') AND u.direction_id = ANY(%s)"""
        + where + " ORDER BY cs.day DESC, cs.id DESC LIMIT %s",
        (family, *params, limit))
    return [{"subject": config.SUBJECT_C2D_SNAPSHOT, "id": r[0], "operator": r[1] or "—",
             "operator_id": r[2], "direction": r[3] or "—", "datetime": r[4], "_ts": r[5],
             "phone": r[6], "contact": r[7], "messages_count": r[8],
             "human_score": r[9], "ai_score": _score_int(r[10]), "request_id": r[11],
             "operator_share": round(float(r[12]) * 100) if r[12] is not None else None,
             "in_journal": r[9] is not None}
            for r in cur.fetchall()]


def find_subjects(*, family, department=None, allowed_direction_ids=None, phone=None,
                  operator_id=None, date_from=None, date_to=None, limit=40) -> dict:
    """Конкретный звонок или переписка по номеру телефона, сотруднику и периоду.

    `family` — 'calls' или 'chats' (что ищем — вкладка). Хотя бы одно из
    «номер»/«сотрудник» обязательно: период сам по себе вернул бы весь отдел.
    Номер сравнивается по последним десяти цифрам (код страны в источниках
    пишут по-разному), четырёх цифр хватает для поиска по хвосту.

    Возвращает {items, truncated}: строки разных источников слиты и отсортированы
    по времени разговора; `subject` каждой говорит, как её открывать
    ('cdr_touch' — сначала подтянуть звонок из CDR маршрутом pull-call)."""
    family = str(family or "calls").strip().lower()
    if family not in config.SUBJECT_FAMILIES:
        raise ValueError("укажите, что ищем: calls или chats")
    suffix = phone_suffix(phone)
    if phone and len(suffix) < 4:
        raise ValueError("укажите не меньше четырёх цифр номера")
    if not suffix and operator_id is None:
        raise ValueError("укажите номер телефона или сотрудника")
    limit = max(1, min(int(limit or 40), FIND_LIMIT_MAX))
    code = config.normalise_department_code(department) or config.OP_DEPARTMENT_CODE
    conn = config.connect_ro()
    cur = conn.cursor(); cur.execute("SET client_encoding TO 'UTF8'")
    try:
        id_family = _scoped_qa_family(cur, allowed_direction_ids, department=code)
        if not id_family:
            return {"items": [], "truncated": False, "family": family, "department": code}
        args = (cur, id_family, suffix, operator_id, date_from, date_to, limit)
        items: list[dict] = []
        if family == "calls":
            items += _find_journal_calls(*args)
            items += _find_imported_calls(*args)
            if code == config.OP_DEPARTMENT_CODE:
                items += _find_cdr_touches(*args)
        else:
            # Все виды переписки отдела: у ОП — снимки Syntony и прежние эпизоды Wazzup
            # (переписку до перехода тоже ищут — оценить или открыть оценку).
            for kind in config.chat_subject_kinds(code):
                if kind == config.SUBJECT_C2D_SNAPSHOT:
                    items += _find_c2d_snapshots(*args)
                else:
                    items += _find_episodes(cur, kind, *args[1:])
        # Исключённый разговор поиск находит — его ищут, чтобы вернуть, — но
        # помечает: иначе человек оценивал бы заново то, что уже признали ненужным.
        excluded = excluded_keys(cur, [(item.get("subject"), item.get("id")) for item in items])
        for item in items:
            item["excluded"] = (item.get("subject"), item.get("id")) in excluded
    finally:
        cur.close(); conn.close()

    def sort_key(item):
        ts = item.get("_ts")
        if ts is None:
            return 0.0
        if getattr(ts, "tzinfo", None) is None:
            return ts.timestamp() if hasattr(ts, "timestamp") else 0.0
        return ts.timestamp()
    items.sort(key=sort_key, reverse=True)
    truncated = len(items) > limit
    for item in items:
        item.pop("_ts", None)
    return {"items": items[:limit], "truncated": truncated, "family": family,
            "department": code}


def random_chat_episode(allowed_direction_ids=None, department=None, filters=None) -> dict:
    """Случайная переписка, пригодная для оценки, из источника выбранного отдела.

    Источник у отдела ровно один (config.CHAT_SUBJECT_BY_DEPARTMENT): Тез КЦ —
    эпизоды ChatApp, СЗоВ и ОП (Верификаторы, с 17.11.2026, IC-362) — снимки
    эпизодов Syntony (у СЗоВ до 20.11 — заявки Chat2Desk; у ОП до ноября были
    эпизоды Wazzup). «Пригодная» у эпизодных источников значит атрибуцию одному
    оператору не ниже порога доли ответов; у Chat2Desk доли ответов не бывает
    (заявка закреплена за одним оператором), и вместо неё отсекается ручная
    передача чата посреди заявки — см. subjects._c2d_eligibility.

    Сначала берём ещё не оценённые ИИ — каждый вызов даёт новый сигнал за те же
    деньги."""
    code = config.normalise_department_code(department) or config.OP_DEPARTMENT_CODE
    subject_kind = config.chat_subject_kind(code)
    if not subject_kind:
        raise ValueError(f"у отдела «{code}» нет источника переписки для оценки")
    conn = config.connect_ro()
    cur = conn.cursor(); cur.execute("SET client_encoding TO 'UTF8'")
    try:
        family = subjects_mod.chat_direction_family(cur, code)
        if not family:
            raise ValueError(f"у отдела «{code}» не найдено чатовых направлений")
        if allowed_direction_ids is not None:
            allowed = set(_scope_family(cur, allowed_direction_ids))
            family = [i for i in family if i in allowed]
            if not family:
                raise ValueError("чаты этого отдела вне ваших направлений")
        base, params = _CHAT_CANDIDATE_SQL[subject_kind](family)
        # Подбор идёт по тому же отбору, что и список: сотрудник и направление у
        # всех трёх источников берутся одинаково (общий JOIN users/directions),
        # день — из карты, потому что у заявки Chat2Desk это дата, а у эпизодов
        # момент завершения.
        pick_sql, pick_params = _pick_filters_predicate(
            filters, operator_col="u.id",
            day_expr=_CHAT_CANDIDATE_DAY[subject_kind],
            direction_expr="COALESCE(d.canonical_id, d.id)")
        base, params = base + pick_sql, (*params, *pick_params)
        # Переписку, которую признали ненужной, «Случайный чат» не предлагает — и после
        # смены модели тоже: «не оценена текущей моделью» её не видит.
        base += " AND " + _not_excluded_sql(f"'{subject_kind}'", "t.id")
        cur.execute(base + f""" AND NOT EXISTS (SELECT 1 FROM ai_review_cache rc
                                                 WHERE rc.subject_kind = '{subject_kind}'
                                                   AND rc.call_id = t.id AND rc.model = %s)
                                ORDER BY random() LIMIT 1""",
                    (*params, config.CLAUDE_MODEL))
        row = cur.fetchone()
        if not row:
            cur.execute(base + " ORDER BY random() LIMIT 1", params)
            row = cur.fetchone()
    finally:
        cur.close(); conn.close()
    if not row:
        if filters:
            raise ValueError("под выбранные фильтры нет переписок, пригодных для оценки — "
                             "снимите часть фильтров или расширьте период")
        raise ValueError("нет переписок, пригодных для оценки "
                         "(нужна работа одного оператора и достаточная длина)")
    return {"id": row[0], "direction": row[1], "operator": row[2] or "—",
            "datetime": row[3], "human_score": None,
            "subject": subject_kind,
            "operator_share": row[4], "human_outbound_count": row[5],
            "in_journal": False}


# Переписка с номером из «Реестра тестовых номеров» (test_numbers) в пулы не идёт:
# ни в ежедневную выборку, ни в «Случайный чат», ни в счётчики пригодности. Номера
# Wazzup и ChatApp — одни цифры (сверено на проде 09.10.2026). Шаблоны с {alias}:
# у пула и у счётчиков алиасы разные.
_WZ_NOT_TEST = test_keys.sql_not_test(test_keys.wazzup_phone_sql('{alias}'), digits=True)
_CA_NOT_TEST = test_keys.sql_not_test('{alias}.contact_phone', digits=True)
_C2D_NOT_TEST = test_keys.sql_not_test_any(
    '{alias}.client_phone',
    '(SELECT r.assigned_phone FROM c2d_requests r WHERE r.request_id = {alias}.request_id)',
    digits=True)


def _wz_candidates(family):
    """Кандидаты-эпизоды Wazzup. Алиас t — общий для всех источников: постфикс
    запроса (исключение уже оценённых) один на всех."""
    return ("""SELECT t.id, d.name, u.name,
                      TO_CHAR(t.ended_at AT TIME ZONE 'Asia/Almaty','DD.MM HH24:MI'),
                      t.operator_share, t.human_outbound_count
                 FROM wazzup_episodes t
                 JOIN users u ON u.id = t.operator_user_id
                 LEFT JOIN directions d ON d.id = u.direction_id
                WHERE t.kind = 'dialog' AND u.direction_id = ANY(%s)
                  AND t.operator_share >= %s AND t.human_outbound_count >= %s
                  AND """ + _WZ_NOT_TEST.format(alias='t'),
            (family, config.WZ_MIN_OPERATOR_SHARE, config.WZ_MIN_OPERATOR_MESSAGES))


# «Текст эпизода ChatApp ещё можно собрать»: сырые сообщения ИЛИ снапшот.
# Заморожённого транскрипта у chatapp_episodes нет, поэтому предлагать эпизод
# без источника текста значит выдать ошибку вместо оценки. Фрагмент общий с
# пакетным прогоном (batch_eval), иначе их гейты разъедутся.
CA_TEXT_AVAILABLE_SQL = """(EXISTS (SELECT 1 FROM chatapp_messages m
                                    WHERE m.license_id = {alias}.license_id
                                      AND m.messenger_type = {alias}.messenger_type
                                      AND m.chat_id = {alias}.chat_id
                                      AND m.dt >= {alias}.started_at
                                      AND m.dt <= {alias}.ended_at)
                         OR EXISTS (SELECT 1 FROM c2d_chat_snapshots s
                                     WHERE s.source = 'chatapp'
                                       AND s.wz_channel_id = {alias}.license_id::text || ':'
                                                             || {alias}.messenger_type
                                       AND s.wz_chat_id = {alias}.chat_id
                                       AND s.episode_start = {alias}.started_at))"""

# «Эпизод ChatApp уже оценён человеком в журнале» — через снапшот эпизода.
CA_IN_JOURNAL_SQL = """EXISTS (SELECT 1 FROM c2d_chat_snapshots s
                                JOIN calls c ON c.c2d_snapshot_id = s.id
                               WHERE s.source = 'chatapp'
                                 AND s.wz_channel_id = {alias}.license_id::text || ':'
                                                       || {alias}.messenger_type
                                 AND s.wz_chat_id = {alias}.chat_id
                                 AND s.episode_start = {alias}.started_at
                                 AND COALESCE(c.is_draft, FALSE) = FALSE
                                 AND c.ai_subject_kind IS NULL)"""


def _ca_candidates(family):
    """Кандидаты-эпизоды ChatApp (Тез КЦ).

    Дополнительно требуем, чтобы текст ещё был откуда собрать: сырые сообщения
    или снапшот. Замороженного транскрипта у chatapp_episodes нет, и эпизод без
    сообщений оценить нечем — предлагать его значит выдать ошибку вместо оценки."""
    return ("""SELECT t.id, d.name, u.name,
                      TO_CHAR(t.ended_at AT TIME ZONE 'Asia/Almaty','DD.MM HH24:MI'),
                      t.operator_share, t.human_outbound_count
                 FROM chatapp_episodes t
                 JOIN users u ON u.id = t.operator_user_id
                 LEFT JOIN directions d ON d.id = u.direction_id
                WHERE t.kind = 'dialog' AND u.direction_id = ANY(%s)
                  AND t.operator_share >= %s AND t.human_outbound_count >= %s
                  AND """ + CA_TEXT_AVAILABLE_SQL.format(alias="t") + """
                  AND NOT """ + CA_IN_JOURNAL_SQL.format(alias="t") + """
                  AND """ + _CA_NOT_TEST.format(alias='t'),
            (family, config.CA_MIN_OPERATOR_SHARE, config.CA_MIN_OPERATOR_MESSAGES))


def _c2d_candidates(family):
    """Кандидаты-снимки: заявки Chat2Desk (СЗоВ) и эпизоды Syntony (СЗоВ, ОП) —
    только уже снятые снапшоты; отдел — по направлению сотрудника (family).

    Сырых сообщений Chat2Desk локально нет, а месячная квота их API почти
    выедена, поэтому пул это готовые снапшоты БЕЗ оценки в журнале (на проде
    07.09.2026 — 1841 штука). Отсекаем заявки, которые вели несколько человек:
    признак — ответ оператора ДО системной строки «Чат передан…»; строку
    автоназначения передачей не считаем, это первичная выдача заявки.
    Тот же гейт повторён в subjects._c2d_eligibility (там он объясняет отказ).
    У эпизода Syntony — начало и доля ответов оператора, как у эпизода Wazzup."""
    return ("""SELECT t.id, d.name, COALESCE(u.name, t.c2d_operator_name),
                      COALESCE(TO_CHAR(t.episode_start AT TIME ZONE 'Asia/Almaty', 'DD.MM HH24:MI'),
                               TO_CHAR(t.day,'DD.MM.YYYY')),
                      CASE WHEN t.source = 'syntony'
                           THEN (t.request_payload->>'operator_share')::double precision END,
                      """ + _C2D_OPERATOR_MESSAGES_SQL + """::int
                 FROM c2d_chat_snapshots t
                 JOIN users u ON u.id = t.operator_id
                 LEFT JOIN directions d ON d.id = u.direction_id
                WHERE t.source IN ('chat2desk', 'syntony') AND u.direction_id = ANY(%s)
                  AND """ + _C2D_OPERATOR_MESSAGES_SQL + """ >= %s
                  AND NOT """ + _C2D_SPLIT_SQL + """
                  AND NOT EXISTS (SELECT 1 FROM calls c
                                   WHERE c.c2d_snapshot_id = t.id
                                     AND COALESCE(c.is_draft, FALSE) = FALSE
                                     AND c.ai_subject_kind IS NULL)
                  AND """ + _C2D_NOT_TEST.format(alias='t'),
            (family, config.C2D_MIN_OPERATOR_MESSAGES))


_CHAT_CANDIDATE_SQL = {
    config.SUBJECT_WZ_EPISODE: _wz_candidates,
    config.SUBJECT_CA_EPISODE: _ca_candidates,
    config.SUBJECT_C2D_SNAPSHOT: _c2d_candidates,
}

# Дата переписки у каждого источника своя (у заявки Chat2Desk это день, у
# эпизодов — момент завершения в UTC). Сотрудник и направление, наоборот, у всех
# трёх берутся одинаково — `u`/`d` из общего JOIN, — поэтому в отдельной карте
# только день. Каждый вид субъекта обязан быть здесь: забытый остался бы без
# фильтра по периоду молча, показывая «не подошло» на пустом месте.
_CHAT_CANDIDATE_DAY = {
    config.SUBJECT_WZ_EPISODE: "(t.ended_at AT TIME ZONE 'Asia/Almaty')::date",
    config.SUBJECT_CA_EPISODE: "(t.ended_at AT TIME ZONE 'Asia/Almaty')::date",
    config.SUBJECT_C2D_SNAPSHOT: "t.day",
}


def chat_eligibility_overview(allowed_direction_ids=None, department=None) -> dict:
    """Сколько переписок можно оценить, а сколько отсеивает гейт атрибуции.

    Нужно, чтобы гейт не выглядел «оценок почему-то нет»: видно, что чаты есть,
    но их вели несколько человек. Источник и сам гейт зависят от отдела
    (config.CHAT_SUBJECT_BY_DEPARTMENT), поэтому и считается по-разному: у
    эпизодных источников — по доле ответов, у Chat2Desk — по ручной передаче."""
    code = config.normalise_department_code(department) or config.OP_DEPARTMENT_CODE
    subject_kind = config.chat_subject_kind(code)
    if not subject_kind:
        return {"available": False, "directions": []}
    conn = config.connect_ro()
    cur = conn.cursor(); cur.execute("SET client_encoding TO 'UTF8'")
    try:
        family = subjects_mod.chat_direction_family(cur, code)
        if allowed_direction_ids is not None:
            allowed = set(_scope_family(cur, allowed_direction_ids))
            family = [i for i in family if i in allowed]
        if not family:
            return {"available": False, "directions": []}
        if subject_kind == config.SUBJECT_C2D_SNAPSHOT:
            counts = _c2d_eligibility_counts(cur, family)
        else:
            counts = _episode_eligibility_counts(cur, family, subject_kind)
        # Живые направления вперёд: у СЗоВ в семье 23 архивные версии «Чат
        # менеджера», и списком из них подпись под счётчиками была бы нечитаемой.
        cur.execute("""SELECT id, name FROM directions
                        WHERE id = ANY(%s) AND canonical_id IS NULL ORDER BY name""",
                    (family,))
        directions = [{"id": r[0], "name": r[1]} for r in cur.fetchall()]
        if not directions:
            cur.execute("SELECT id, name FROM directions WHERE id = ANY(%s) ORDER BY name",
                        (family,))
            directions = [{"id": r[0], "name": r[1]} for r in cur.fetchall()]
    except Exception:
        logging.exception("ai-qa: не удалось посчитать пригодность чатов")
        return {"available": False, "directions": []}
    finally:
        cur.close(); conn.close()
    return dict(counts, available=True, directions=directions,
                department=code, subject=subject_kind)


def _episode_eligibility_counts(cur, family, subject_kind) -> dict:
    """Счётчики пригодности эпизодных источников (Wazzup, ChatApp)."""
    is_wz = subject_kind == config.SUBJECT_WZ_EPISODE
    table = "wazzup_episodes" if is_wz else "chatapp_episodes"
    min_share = config.WZ_MIN_OPERATOR_SHARE if is_wz else config.CA_MIN_OPERATOR_SHARE
    min_messages = (config.WZ_MIN_OPERATOR_MESSAGES if is_wz
                    else config.CA_MIN_OPERATOR_MESSAGES)
    # «Можно оценить» обязано совпадать с пулом, из которого берётся случайная
    # переписка, иначе сводка обещает больше, чем даёт кнопка. У ChatApp сверх
    # порога атрибуции пул сужают ещё два условия: текст ещё можно собрать
    # (заморожённого транскрипта у эпизода нет) и переписки нет в журнале.
    extra = ""
    if not is_wz:
        extra = (" AND " + CA_TEXT_AVAILABLE_SQL.format(alias="e")
                 + " AND NOT " + CA_IN_JOURNAL_SQL.format(alias="e"))
    cur.execute(
        """SELECT COUNT(*) AS dialogs,
                  COUNT(*) FILTER (WHERE e.operator_user_id IS NULL) AS unattributed,
                  COUNT(*) FILTER (WHERE e.operator_user_id IS NOT NULL
                                     AND e.operator_share < %s) AS multi_operator,
                  COUNT(*) FILTER (WHERE e.operator_share >= %s
                                     AND e.human_outbound_count >= %s""" + extra + """) AS evaluable,
                  COUNT(*) FILTER (WHERE e.operator_share >= %s
                                     AND e.human_outbound_count >= %s
                                     AND EXISTS (SELECT 1 FROM ai_review_cache rc
                                                  WHERE rc.subject_kind = %s
                                                    AND rc.call_id = e.id
                                                    AND rc.model = %s)) AS evaluated
             FROM """ + table + """ e
             LEFT JOIN users u ON u.id = e.operator_user_id
            WHERE e.kind = 'dialog'
              AND (u.direction_id = ANY(%s) OR e.operator_user_id IS NULL)
              AND """ + (_WZ_NOT_TEST if is_wz else _CA_NOT_TEST).format(alias='e'),
        (min_share, min_share, min_messages, min_share, min_messages,
         subject_kind, config.CLAUDE_MODEL, family))
    row = cur.fetchone() or (0, 0, 0, 0, 0)
    return {"min_operator_share_pct": round(min_share * 100),
            "min_operator_messages": min_messages,
            "dialogs": int(row[0] or 0), "unattributed": int(row[1] or 0),
            "multi_operator": int(row[2] or 0), "evaluable": int(row[3] or 0),
            "evaluated": int(row[4] or 0)}


# Заявку вели несколько человек, если ответ оператора был ДО системной строки
# «Чат передан…», не помеченной автоназначением. Автоназначение — первичная
# выдача заявки, и считать его передачей значило бы отсечь почти весь пул
# (на проде 07.09.2026 таких строк 1690 из 1877).
#
# Проценты в LIKE удвоены (%%): строка склеивается в запрос, который исполняется
# С параметрами, а psycopg2 в таком запросе считает одиночный % началом
# подстановки. Оба потребителя — выборка кандидата и счётчики — параметры передают.
#
# Эпизод Syntony (SZOV-9) лежит в той же таблице, но устроен как эпизод Wazzup: автор есть у
# каждого ответа, и «вели несколько человек» — это доля ответов оцениваемого ниже порога
# (config.SYN_MIN_OPERATOR_SHARE), а объём — все ответы сотрудников. Оба числа посчитаны при
# заморозке и лежат в request_payload — ленту JSON на каждой строке пула не разбираем.
_C2D_SPLIT_SQL = """(CASE WHEN t.source = 'syntony'
                        THEN COALESCE((t.request_payload->>'operator_share')::float, 0)
                             < """ + repr(float(config.SYN_MIN_OPERATOR_SHARE)) + """ - 1e-9
                        ELSE EXISTS (
                        SELECT 1
                          FROM jsonb_array_elements(t.messages) WITH ORDINALITY AS x(m, ord)
                         WHERE x.m->>'type' = 'system'
                           AND lower(x.m->>'text') LIKE 'чат передан%%'
                           AND lower(x.m->>'text') NOT LIKE '%%автоназначен%%'
                           AND EXISTS (
                                 SELECT 1
                                   FROM jsonb_array_elements(t.messages)
                                        WITH ORDINALITY AS y(m2, ord2)
                                  WHERE y.m2->>'type' = 'to_client' AND y.ord2 < x.ord))
                    END)"""

_C2D_OPERATOR_MESSAGES_SQL = """(CASE WHEN t.source = 'syntony'
                                  THEN COALESCE((t.request_payload->>'human_outbound_count')::int, 0)
                                  ELSE (SELECT COUNT(*) FROM jsonb_array_elements(t.messages) m
                                         WHERE m->>'type' = 'to_client')
                              END)"""


def _c2d_eligibility_counts(cur, family) -> dict:
    """Счётчики пригодности переписки СЗоВ: заявки Chat2Desk и эпизоды Syntony.

    `multi_operator` у заявки Chat2Desk — ручная передача чата после ответов
    оператора (доли ответов у заявки нет), у эпизода Syntony (с 20.11.2026,
    SZOV-9) — доля ответов оцениваемого ниже порога. С переходом на Syntony
    переписка СЗоВ — чаты с автором у каждого ответа, поэтому порог доли
    (min_operator_share_pct) отдаётся и здесь: экран объясняет им, какие чаты
    можно оценить.

    «Можно оценить» обязано совпадать с ПУЛОМ, из которого берётся случайная
    заявка (_c2d_candidates), иначе сводка обещает больше, чем даёт кнопка. Пул
    вычитает заявки, уже оценённые человеком в журнале, — счётчик считал их
    заодно и завышал число (на 08.09.2026: 1870 обещанных против 1708 реальных).
    У эпизодов ChatApp то же условие уже учтено."""
    cur.execute(
        """SELECT COUNT(*) AS chats,
                  COUNT(*) FILTER (WHERE s.operator_id IS NULL) AS unattributed,
                  COUNT(*) FILTER (WHERE s.split) AS multi_operator,
                  COUNT(*) FILTER (WHERE NOT s.split AND s.op_msgs >= %s
                                     AND NOT s.in_journal) AS evaluable,
                  COUNT(*) FILTER (WHERE NOT s.split AND s.op_msgs >= %s
                                     AND NOT s.in_journal AND s.ai_done) AS evaluated
             FROM (
               SELECT t.id, t.operator_id,
                      """ + _C2D_OPERATOR_MESSAGES_SQL + """ AS op_msgs,
                      """ + _C2D_SPLIT_SQL + """ AS split,
                      EXISTS (SELECT 1 FROM calls c WHERE c.c2d_snapshot_id = t.id
                                AND COALESCE(c.is_draft, FALSE) = FALSE
                                AND c.ai_subject_kind IS NULL) AS in_journal,
                      EXISTS (SELECT 1 FROM ai_review_cache rc
                               WHERE rc.subject_kind = 'c2d_snapshot'
                                 AND rc.call_id = t.id AND rc.model = %s) AS ai_done
                 FROM c2d_chat_snapshots t
                 LEFT JOIN users u ON u.id = t.operator_id
                WHERE t.source IN ('chat2desk', 'syntony')
                  AND (u.direction_id = ANY(%s) OR t.operator_id IS NULL)
                  AND """ + _C2D_NOT_TEST.format(alias='t') + """
             ) s""",
        (config.C2D_MIN_OPERATOR_MESSAGES, config.C2D_MIN_OPERATOR_MESSAGES,
         config.CLAUDE_MODEL, family))
    row = cur.fetchone() or (0, 0, 0, 0, 0)
    return {"min_operator_messages": config.C2D_MIN_OPERATOR_MESSAGES,
            "min_operator_share_pct": round(config.SYN_MIN_OPERATOR_SHARE * 100),
            "dialogs": int(row[0] or 0), "unattributed": int(row[1] or 0),
            "multi_operator": int(row[2] or 0), "evaluable": int(row[3] or 0),
            "evaluated": int(row[4] or 0)}


def filter_options(allowed_direction_ids=None, department=None, subject_kind=None) -> dict:
    """Что предложить в фильтрах раздела: направления, группы и сотрудники.

    Один справочник на два места — панель фильтров и диалог «Из АТС», — и это
    намеренно. Общие ручки портала (/api/groups, /api/admin/users) живут по
    своим правам: часть зрителей раздела (наблюдатель «Маркетинга», whitelist по
    id, СВ) до них не допущена вовсе, и панель фильтров у них была бы пустой при
    полном списке оценок. Здесь тот же скоуп, что у самих списков, — направления
    зрителя ∩ выбранный отдел, — поэтому предложить фильтр по чужому человеку
    ручка физически не может.

    Рядом с каждым сотрудником стоит число его оценок: выпадающий список из
    полусотни фамилий без него — это список, в котором не видно, кого вообще
    есть смысл выбирать. По той же причине уволенные показываются, только если
    оценки у них остались: иначе фильтр по человеку молча давал бы пусто.

    `can_pull` повторяет условия _ai_qa_department_operator_candidates: у
    диалога подтяжки и у случайного перебора должен быть ОДИН круг людей, иначе
    выбранный руками человек получал бы отказ там, где кнопка «наугад» работает.
    """
    conn = None
    try:
        conn = config.connect_ro()
        cur = conn.cursor(); cur.execute("SET client_encoding TO 'UTF8'")
        family = _scoped_qa_family(cur, allowed_direction_ids, department=department)
        if not family:
            cur.close(); conn.close()
            return {"directions": [], "groups": [], "operators": []}

        # ТОЛЬКО живые направления — то же определение, что у админских списков
        # (_ai_qa_live_direction_ids): canonical_id IS NULL И is_active.
        #
        # Семья, по которой режется раздел, намеренно включает архивные версии
        # шкалы — оценки, сделанные по прежней редакции, обязаны находиться. Но
        # ВЫБИРАТЬ архивную версию человеку незачем, и группировки по
        # каноническому id тут мало: старый механизм версий заводил новую строку
        # на каждую правку, и у 41 архивной строки СЗоВ canonical_id не проставлен
        # вовсе — каждая становилась отдельным пунктом. В списке выходило
        # семнадцать «Модераторов» подряд, причём у этого направления нет ни одной
        # действующей строки: оно давно закрыто.
        #
        # Фильтр от этого не теряет оценки: выбранный живой id раскрывается в свою
        # семью (_scope_family: id = ANY OR canonical_id = ANY), а направление
        # субъекта у СЗоВ и Тез КЦ берётся у оператора (users.direction_id), где
        # всегда стоит живая строка.
        cur.execute(
            """SELECT d.id, d.name
                 FROM directions d
                WHERE d.id = ANY(%s)
                  AND d.canonical_id IS NULL
                  AND COALESCE(d.is_active, TRUE)
                ORDER BY d.name""", (family,))
        directions = [{"id": int(r[0]), "name": r[1] or "—"} for r in cur.fetchall()]
        # Какими из них размечены звонки из АТС (imported_calls.qa_direction_id) — по
        # частичному индексу, одна проба на направление. Нужно пометке scale_only ниже.
        marked: set[int] = set()
        if directions:
            cur.execute(
                """SELECT d.id
                     FROM directions d
                    WHERE d.id = ANY(%s)
                      AND EXISTS (SELECT 1 FROM imported_calls ic
                                   WHERE ic.qa_direction_id IN (
                                       SELECT x.id FROM directions x
                                        WHERE x.id = d.id OR x.canonical_id = d.id))""",
                ([item["id"] for item in directions],))
            marked = {int(r[0]) for r in cur.fetchall()}

        # Сколько оценок у каждого — по той же последней оценке субъекта, что
        # показывает список, и в том же скоупе. Вид субъекта берём из вкладки:
        # на вкладке звонков число чатов рядом с фамилией только сбивало бы.
        scope_sql, scope_params = _direction_predicate(
            cur, allowed_direction_ids, department, _SUBJECT_DIRECTION)
        counts: dict[int, int] = {}
        if scope_sql is not None:
            kind_sql, kind_params = _subject_kind_predicate(subject_kind)
            cur.execute(
                f"""SELECT {_SUBJECT_OPERATOR_ID} AS op_id, COUNT(*)
                      FROM (SELECT DISTINCT ON (rc.subject_kind, rc.call_id)
                                   rc.subject_kind, rc.call_id, rc.created_at, rc.payload
                              FROM ai_review_cache rc
                             ORDER BY rc.subject_kind, rc.call_id, rc.created_at DESC) rc"""
                + _SUBJECT_JOIN + " WHERE TRUE" + _SUBJECT_EXISTS + scope_sql + kind_sql
                + f" GROUP BY {_SUBJECT_OPERATOR_ID}",
                (*scope_params, *kind_params))
            counts = {int(r[0]): int(r[1]) for r in cur.fetchall() if r[0] is not None}

        # Люди отдела — и те, чьи разговоры лежат в отделе, хотя сами они в чужом
        # направлении: в базу удалённого КЦ звонят фронт-офисы и удалённые операторы,
        # а их звонки — разговоры «Обзвона — подписания АВР» (imported_calls.
        # scope_direction_id, SZOV-2). Без них фильтр «Сотрудник» не предлагал бы
        # человека, чьи оценки стоят в списке.
        cur.execute(
            f"""SELECT u.id, u.name, COALESCE(d.canonical_id, d.id), d.name,
                       g.id, g.name, COALESCE(u.status, ''), COALESCE(u.role, ''),
                       (COALESCE(btrim(u.sip_number), '') <> ''),
                       COALESCE(d.calculation_model_code, '')
                  FROM users u
                  JOIN directions d ON d.id = u.direction_id
                  LEFT JOIN LATERAL (
                      SELECT gr.id, gr.name
                        FROM group_operator_memberships gom
                        JOIN groups gr ON gr.id = gom.group_id
                       WHERE gom.operator_id = u.id AND {_MEMBERSHIP_TODAY}
                       ORDER BY gom.start_date DESC, gom.id DESC
                       LIMIT 1
                  ) g ON TRUE
                 WHERE COALESCE(d.canonical_id, d.id) = ANY(%s) OR u.id = ANY(%s)
                 ORDER BY u.name""", (family, sorted(counts)))
        people = cur.fetchall()
        cur.close(); conn.close()

        own_family = {int(x) for x in family}
        guests: set[int] = set()
        operators = []
        for row in people:
            user_id = int(row[0])
            fired = row[6] in ('fired', 'dismissal')
            evaluations = counts.get(user_id, 0)
            if fired and not evaluations:
                continue
            # Чужой человек (его оценки здесь только звонками базы удалённого КЦ) — не
            # для «Из АТС»: подтяжка ищет звонки в АТС ЕГО отдела, а не этого.
            own = row[2] is not None and int(row[2]) in own_family
            if not own:
                guests.add(user_id)
            operators.append({
                "id": user_id, "name": row[1] or "—",
                "direction_id": int(row[2]) if row[2] is not None else None,
                "direction": row[3] or "—",
                "group_id": int(row[4]) if row[4] is not None else None,
                "group": row[5],
                "evaluations": evaluations,
                "fired": fired,
                "has_sip": bool(row[8]),
                "can_pull": (own and not fired and row[7] == 'operator'
                             and row[6] in ('working', '') and row[9] != 'chat_manager'),
            })

        groups: dict[int, dict] = {}
        for person in operators:
            group_id = person["group_id"]
            # Группы чужих людей (фронт-офисов на обзвоне удалённого КЦ) в группы
            # отдела не идут: в фильтре СЗоВ стояли бы группы чужого отдела.
            if group_id is None or person["id"] in guests:
                continue
            entry = groups.setdefault(group_id, {"id": group_id, "name": person["group"] or "—",
                                                 "operators": 0, "evaluations": 0})
            entry["operators"] += 1
            entry["evaluations"] += person["evaluations"]

        # scale_only — шкала без своих людей: ею размечены звонки, а действующих
        # операторов на направлении нет (операторы обзвона остаются в «Основе»). Фронт
        # по этой пометке не сужает список сотрудников направлением и не шлёт его в
        # «Из АТС»: иначе выбор такой шкалы давал бы пустой список людей и «нет
        # кандидатов», хотя её звонки в списках есть.
        staffed = {int(row[2]) for row in people
                   if row[2] is not None and row[7] == 'operator'
                   and row[6] not in ('fired', 'dismissal')}
        for item in directions:
            item["scale_only"] = item["id"] in marked and item["id"] not in staffed
        return {"directions": directions,
                "groups": sorted(groups.values(), key=lambda g: g["name"]),
                "operators": operators}
    except Exception:
        logging.exception("ai-qa: справочник фильтров недоступен")
        raise
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def evaluations_count(allowed_direction_ids=None, subject_kind=None, department=None,
                      filters=None) -> int:
    """Сколько всего звонков оценено ИИ (в рамках доступных направлений) — для пагинации.

    Считает по ТОЙ ЖЕ последней оценке субъекта, что показывает список
    (DISTINCT ON вместо простого DISTINCT). Пока здесь стоял DISTINCT по всем
    строкам кэша, фильтр по баллу мог совпасть со СТАРОЙ оценкой звонка и
    прибавить к счётчику строку, которой в списке нет."""
    conn = None
    try:
        conn = config.connect_ro()
        cur = conn.cursor(); cur.execute("SET client_encoding TO 'UTF8'")
        scope_sql, scope_params = _direction_predicate(
            cur, allowed_direction_ids, department, _SUBJECT_DIRECTION)
        if scope_sql is None:
            cur.close(); conn.close()
            return 0
        kind_sql, kind_params = _subject_kind_predicate(subject_kind)
        filter_sql, filter_params = _list_filters_predicate(
            cur, filters, allowed_direction_ids, department)
        if filter_sql is None:
            cur.close(); conn.close()
            return 0
        cur.execute(
            """SELECT COUNT(*) FROM (
                   SELECT rc.subject_kind, rc.call_id
                     FROM (SELECT DISTINCT ON (rc.subject_kind, rc.call_id)
                                  rc.subject_kind, rc.call_id, rc.created_at, rc.payload
                             FROM ai_review_cache rc
                            ORDER BY rc.subject_kind, rc.call_id, rc.created_at DESC) rc"""
            + _SUBJECT_JOIN + _marketing_join(cur, filters)
            + " WHERE TRUE" + _SUBJECT_EXISTS + scope_sql + kind_sql + filter_sql + ") t",
            (*scope_params, *kind_params, *filter_params))
        n = cur.fetchone()[0]; cur.close(); conn.close()
        return int(n or 0)
    except Exception:
        logging.exception("ai-qa evaluations count failed")
        raise
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def evaluations_list(limit=100, offset=0, allowed_direction_ids=None,
                     subject_kind=None, department=None, filters=None,
                     max_limit=500, with_deals=True) -> list[dict]:
    """Уже оценённые ИИ звонки (из кэша) — реальные данные, пусто пока ничего не оценено.
    Один звонок = одна строка (последняя оценка), иначе звонки, оценённые несколькими
    версиями модели, дублировались в списке. Сортировка — сначала новые; поддержана
    постраничная выдача (limit/offset)."""
    conn = None
    try:
        # Потолок страницы списка — 500; выгрузка просит больше явно (max_limit),
        # иначе файл молча обрывался на 500 строках при потолке выгрузки 5000.
        limit = max(1, min(int(limit), int(max_limit)))
        offset = max(0, int(offset))
        conn = config.connect_ro()
        cur = conn.cursor(); cur.execute("SET client_encoding TO 'UTF8'")
        scope_sql, scope_params = _direction_predicate(
            cur, allowed_direction_ids, department, _SUBJECT_DIRECTION)
        if scope_sql is None:
            cur.close(); conn.close()
            return []
        kind_sql, kind_params = _subject_kind_predicate(subject_kind)
        filter_sql, filter_params = _list_filters_predicate(
            cur, filters, allowed_direction_ids, department)
        if filter_sql is None:
            cur.close(); conn.close()
            return []
        # Сделка в строке — только тем, кому открыт модуль маркетинга.
        deal_join = _marketing_join(cur, filters, need_columns=with_deals)
        cur.execute(
            f"""SELECT rc.call_id, {_SUBJECT_DIRECTION_NAME}, {_SUBJECT_OPERATOR},
                      TO_CHAR({_local('rc.created_at')},'DD.MM HH24:MI'), {_SUBJECT_HUMAN_SCORE},
                      rc.payload->>'ai_score' AS ai, rc.subject_kind,
                      {_SUBJECT_DATETIME}"""
            + (_DEAL_COLUMNS if deal_join else _DEAL_COLUMNS_EMPTY) + """
                 FROM (SELECT DISTINCT ON (rc.subject_kind, rc.call_id)
                              rc.subject_kind, rc.call_id, rc.created_at, rc.payload
                         FROM ai_review_cache rc
                        ORDER BY rc.subject_kind, rc.call_id, rc.created_at DESC) rc"""
            + _SUBJECT_JOIN + deal_join + " WHERE TRUE" + _SUBJECT_EXISTS + scope_sql + kind_sql
            + filter_sql + """
                ORDER BY rc.created_at DESC LIMIT %s OFFSET %s""",
            (*scope_params, *kind_params, *filter_params, limit, offset))
        rows = cur.fetchall(); cur.close(); conn.close()
        # `datetime` — момент ОЦЕНКИ, `subject_datetime` — когда состоялся сам
        # разговор. Раньше в списке стояло только первое, и человек, отобравший
        # период, видел рядом с фильтром «12.05» дату, которая к его выбору
        # отношения не имеет: фильтр считает по дате разговора (_SUBJECT_DAY).
        return [{"id": r[0], "direction": r[1], "operator": r[2] or "—",
                 "datetime": r[3], "human": r[4],
                 "ai": round(float(r[5])) if r[5] is not None else None,
                 "subject": r[6] or config.SUBJECT_CALL,
                 "subject_datetime": r[7], "deal": _deal_row(r, 8)} for r in rows]
    except Exception:
        logging.exception("ai-qa evaluations failed")
        raise
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


# ── «Звонки» и «Чаты» по дням разговора ───────────────────────────────────────
#
# Владелец 02.10.2026: вкладки оценённого перевести «на такой же формат, как
# очередь ревью» — дни по месяцам, по нажатию экран дня со списком. Отбор тот же,
# что у плоского списка (evaluations_list): последняя оценка субъекта, скоуп,
# отдел, вид субъекта и фильтры панели. Иначе «оценено 30» на строке дня не
# сошлось бы с тридцатью строками экрана дня.

# Критическое — по тому же правилу, что метка очереди (review_queue.review_reasons):
# критерий транскрипта, критический, вердикт «Неверно» (или Error — так GLM изредка
# пишет его вне схемы). Считается в SQL, а не в Python: сводке дней не нужны сами
# критерии, только признак, и тянуть ради него карточки целиком незачем.
_SUBJECT_CRITICAL = """EXISTS (SELECT 1 FROM jsonb_array_elements(
        CASE WHEN jsonb_typeof(rc.payload->'criteria') = 'array'
             THEN rc.payload->'criteria' ELSE '[]'::jsonb END) cr
     WHERE cr->>'source' = 'transcript' AND lower(COALESCE(cr->>'is_critical', '')) = 'true'
       AND cr->>'ai' IN ('Incorrect', 'Error'))"""

_LATEST_EVALUATIONS = """(SELECT DISTINCT ON (rc.subject_kind, rc.call_id)
                                rc.subject_kind, rc.call_id, rc.model, rc.created_at, rc.payload
                           FROM ai_review_cache rc
                          ORDER BY rc.subject_kind, rc.call_id, rc.created_at DESC) rc"""

_EVAL_META_JOIN = """
                 LEFT JOIN ai_evaluation_meta m
                        ON m.subject_kind = rc.subject_kind AND m.call_id = rc.call_id
                           AND m.model = rc.model"""

EVAL_DAY_MAX = 200


def _evaluations_where(cur, allowed_direction_ids, subject_kind, department, filters):
    """WHERE оценённого — общий для сводки дней и экрана дня. None — показывать нечего."""
    scope_sql, scope_params = _direction_predicate(
        cur, allowed_direction_ids, department, _SUBJECT_DIRECTION)
    if scope_sql is None:
        return None
    kind_sql, kind_params = _subject_kind_predicate(subject_kind)
    filter_sql, filter_params = _list_filters_predicate(
        cur, filters, allowed_direction_ids, department)
    if filter_sql is None:
        return None
    return (" WHERE TRUE" + _SUBJECT_EXISTS + scope_sql + kind_sql + filter_sql,
            (*scope_params, *kind_params, *filter_params))


def evaluations_days(allowed_direction_ids=None, subject_kind=None, department=None,
                     filters=None, without_trigger_picks=False) -> dict:
    """Оценённое ИИ по дням разговора — сводка каждого дня для строк списка дней.

    День — день разговора (_SUBJECT_DAY), как у очереди и фильтра периода. Строка
    дня отвечает на то же, что строка очереди, только про всё оценённое: сколько
    оценено, сколько из них критических, сколько уже проверено людьми (и в скольких
    ИИ поправили), средние баллы ИИ и человека, кто работал.

    without_trigger_picks — для списка дней «Сводки»: её цифры считаются по случайной
    выборке, без звонков, взятых по триггеру фрода (SZOV-2), и строка дня обязана
    совпасть с экраном дня. В «Звонках» такие звонки — обычные строки списка."""
    empty = {"days": [], "total": 0, "excluded": 0}
    conn = None
    try:
        conn = config.connect_ro()
        cur = conn.cursor(); cur.execute("SET client_encoding TO 'UTF8'")
        where = _evaluations_where(cur, allowed_direction_ids, subject_kind, department, filters)
        if where is None:
            cur.close(); conn.close()
            return empty
        where_sql, where_params = where
        if without_trigger_picks:
            where_sql += " AND " + _SUBJECT_NOT_TRIGGER_PICK
        cur.execute(
            f"""SELECT day, COUNT(*),
                       COUNT(*) FILTER (WHERE outcome IS NOT NULL OR human IS NOT NULL),
                       COUNT(*) FILTER (WHERE outcome = 'adjudicated'),
                       COUNT(*) FILTER (WHERE critical),
                       AVG(ai), AVG(human), COUNT(human), COUNT(DISTINCT who),
                       array_agg(direction)
                  FROM (SELECT {_SUBJECT_DAY} AS day, m.review_outcome AS outcome,
                               {_SUBJECT_AI_SCORE} AS ai, {_SUBJECT_HUMAN_SCORE} AS human,
                               {_SUBJECT_CRITICAL} AS critical,
                               COALESCE({_SUBJECT_OPERATOR_ID}::text, {_SUBJECT_OPERATOR}) AS who,
                               {_SUBJECT_DIRECTION_NAME} AS direction
                          FROM {_LATEST_EVALUATIONS}"""
            + _SUBJECT_JOIN + _marketing_join(cur, filters) + _EVAL_META_JOIN
            + where_sql + """) t
                 GROUP BY day""",
            where_params)
        rows = cur.fetchall()
        # Сколько под тем же отбором исключено: экран пишет «· N исключено» и по
        # нажатию открывает их список — иначе исключённую по ошибке оценку было бы
        # не найти и не вернуть.
        excluded = _excluded_total(cur, allowed_direction_ids, subject_kind, department, filters)
        cur.close(); conn.close()
        out = []
        total = 0
        for (day, evaluated, reviewed, corrected, critical, ai_avg, human_avg, human_n, operators,
             directions) in rows:
            total += int(evaluated or 0)
            counted = Counter(name for name in (directions or []) if name)
            out.append({
                "day": day.isoformat() if day else QUEUE_NO_DAY,
                "evaluated": int(evaluated or 0), "reviewed": int(reviewed or 0),
                "corrected": int(corrected or 0), "critical": int(critical or 0),
                "ai_avg": round(float(ai_avg), 1) if ai_avg is not None else None,
                "human_avg": round(float(human_avg), 1) if human_avg is not None else None,
                "human_n": int(human_n or 0), "operators": int(operators or 0),
                "directions": [{"name": name, "n": n} for name, n in counted.most_common()],
            })
        out.sort(key=lambda d: (d["day"] != QUEUE_NO_DAY, d["day"]), reverse=True)
        return {"days": out, "total": total, "excluded": excluded}
    except Exception:
        logging.exception("ai-qa: оценённое по дням недоступно")
        raise
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def evaluations_day(day: str, limit: int = 50, offset: int = 0, allowed_direction_ids=None,
                    subject_kind=None, department=None, filters=None,
                    with_deals=True) -> dict:
    """Разговоры одного дня оценённого — строки экрана дня «Звонков» и «Чатов».

    Форма строки — как у очереди (QueueList рисует обе): время, сотрудник,
    метки, баллы ИИ и человека. Метки — только те, что меняют взгляд на разговор
    (критическое, плохой звук, нечитаемое вложение): «Спорное» и «Данные ПО» —
    причины ОЧЕРЕДИ, а здесь уже оценённое, и на каждой строке ОП они были бы
    шумом. Порядок — сначала критическое, дальше по времени разговора; последний
    ключ — сам субъект, чтобы «Показать ещё» не теряла и не повторяла строк."""
    empty = {"items": [], "total": 0}
    if day != QUEUE_NO_DAY:
        try:
            date.fromisoformat(str(day))
        except ValueError:
            return empty
    limit = max(1, min(int(limit), EVAL_DAY_MAX)); offset = max(0, int(offset))
    conn = None
    try:
        conn = config.connect_ro()
        cur = conn.cursor(); cur.execute("SET client_encoding TO 'UTF8'")
        where = _evaluations_where(cur, allowed_direction_ids, subject_kind, department, filters)
        if where is None:
            cur.close(); conn.close()
            return empty
        where_sql, where_params = where
        if day == QUEUE_NO_DAY:
            day_sql, day_params = f" AND {_SUBJECT_DAY} IS NULL", ()
        else:
            day_sql, day_params = f" AND {_SUBJECT_DAY} = %s", (day,)
        deal_join = _marketing_join(cur, filters, need_columns=with_deals)
        cur.execute(
            f"""SELECT rc.call_id, {_SUBJECT_DIRECTION_NAME}, {_SUBJECT_OPERATOR}, {_SUBJECT_DATETIME},
                       {_SUBJECT_HUMAN_SCORE}, rc.payload->>'ai_score', rc.subject_kind,
                       {_CRITERIA_FOR_REASONS}, rc.payload->'asr_mean_conf', rc.payload->'media',
                       rc.payload->'score_breakdown'->'unchecked_weight', m.review_outcome,
                       TO_CHAR({_local('rc.created_at')},'DD.MM HH24:MI')"""
            + (_DEAL_COLUMNS if deal_join else _DEAL_COLUMNS_EMPTY)
            + f" FROM {_LATEST_EVALUATIONS}" + _SUBJECT_JOIN + deal_join + _EVAL_META_JOIN
            + where_sql + day_sql,
            (*where_params, *day_params))
        rows = cur.fetchall(); cur.close(); conn.close()
        items = []
        for r in rows:
            reasons = review_queue.review_reasons(r[7] or [], r[8], r[9] or {}, subject_kind=r[6])
            loud = [reason for reason in reasons if reason in _EVAL_ROW_REASONS]
            items.append({
                "id": r[0], "direction": r[1], "operator": r[2] or "—", "datetime": r[3],
                "human_score": r[4], "ai_score": _queue_score(r[5]),
                "subject": r[6] or config.SUBJECT_CALL, "reasons": loud,
                "unchecked_weight": int(_queue_score(r[10]) or 0),
                "reviewed": bool(r[11]) or r[4] is not None, "outcome": r[11],
                "evaluated_at": r[12], "day": day, "deal": _deal_row(r, 13),
            })
        items.sort(key=lambda item: ("critical" not in item["reasons"],
                                     str(item.get("datetime") or ""),
                                     str(item.get("subject") or ""), item.get("id") or 0))
        for item in items:
            if item["ai_score"] is not None:
                item["ai_score"] = round(item["ai_score"])
        return {"items": items[offset:offset + limit], "total": len(items)}
    except Exception:
        logging.exception("ai-qa: день оценённого недоступен")
        raise
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


# Метки строки оценённого (см. evaluations_day): только меняющие взгляд на разговор.
_EVAL_ROW_REASONS = ("critical", "asr", "media")


# ── Исключённые оценки (call_qa.exclusions) ──────────────────────────────────
#
# Окно «Исключённые» на вкладках «Звонки» и «Чаты»: что исключили, почему и
# кто, с возможностью вернуть. Отбор — тот же, что у самого списка (скоуп,
# отдел, вид субъекта, фильтры панели), только наоборот по исключению: окно
# обязано показывать ровно то, что пропало из списка под тем же отбором.

_EXCLUSION_JOIN = """
                 JOIN ai_qa_exclusions ex
                   ON ex.subject_kind = rc.subject_kind AND ex.call_id = rc.call_id
                  AND ex.restored_at IS NULL"""

EXCLUDED_PAGE_MAX = 100


def _excluded_where(cur, allowed_direction_ids, subject_kind, department, filters):
    """WHERE исключённых. None — показывать нечего (скоуп или отбор невыполним)."""
    scope_sql, scope_params = _direction_predicate(
        cur, allowed_direction_ids, department, _SUBJECT_DIRECTION)
    if scope_sql is None:
        return None
    kind_sql, kind_params = _subject_kind_predicate(subject_kind)
    filter_sql, filter_params = _list_filters_predicate(
        cur, filters, allowed_direction_ids, department)
    if filter_sql is None:
        return None
    return (" WHERE TRUE" + _SUBJECT_PRESENT + scope_sql + kind_sql + filter_sql,
            (*scope_params, *kind_params, *filter_params))


def _excluded_total(cur, allowed_direction_ids, subject_kind, department, filters) -> int:
    where = _excluded_where(cur, allowed_direction_ids, subject_kind, department, filters)
    if where is None:
        return 0
    where_sql, where_params = where
    cur.execute(f"SELECT COUNT(*) FROM {_LATEST_EVALUATIONS}" + _SUBJECT_JOIN
                + _marketing_join(cur, filters) + _EXCLUSION_JOIN + where_sql, where_params)
    return int(cur.fetchone()[0] or 0)


def excluded_list(limit: int = 50, offset: int = 0, allowed_direction_ids=None, subject_kind=None,
                  department=None, filters=None, category=None) -> dict:
    """Исключённые оценки — свежие сверху.

    `category` — id категории, 'none' (без категории) или пусто (все). Счётчики
    категорий (`categories`) — по тому же отбору без фильтра категории: это
    переключатели над списком, и число рядом с каждым — сколько он покажет."""
    from . import exclusions
    empty = {"items": [], "total": 0, "categories": [], "uncategorized": 0}
    limit = max(1, min(int(limit), EXCLUDED_PAGE_MAX)); offset = max(0, int(offset))
    category_sql, category_params = "", ()
    if category not in (None, "", "all"):
        if str(category).strip().lower() == "none":
            category_sql = " AND ex.category_id IS NULL"
        else:
            try:
                category_sql, category_params = " AND ex.category_id = %s", (int(category),)
            except (TypeError, ValueError):
                raise ValueError("category: ожидается id категории или none")
    conn = None
    try:
        conn = config.connect_ro()
        cur = conn.cursor(); cur.execute("SET client_encoding TO 'UTF8'")
        where = _excluded_where(cur, allowed_direction_ids, subject_kind, department, filters)
        if where is None:
            return empty
        where_sql, where_params = where
        base = (f" FROM {_LATEST_EVALUATIONS}" + _SUBJECT_JOIN + _marketing_join(cur, filters)
                + _EXCLUSION_JOIN + """
                 LEFT JOIN ai_qa_exclusion_categories cat ON cat.id = ex.category_id""")
        cur.execute("SELECT ex.category_id, MIN(cat.title), COUNT(*)" + base + where_sql
                    + " GROUP BY ex.category_id ORDER BY COUNT(*) DESC, MIN(cat.title)",
                    where_params)
        facets = cur.fetchall()
        cur.execute(
            f"""SELECT rc.call_id, rc.subject_kind, {_SUBJECT_DIRECTION_NAME}, {_SUBJECT_OPERATOR},
                       {_SUBJECT_DATETIME},
                       {_SUBJECT_DAY}, {_SUBJECT_AI_SCORE},
                       ex.id, ex.category_id, cat.title, ex.category_source, ex.reason,
                       eu.name, TO_CHAR(ex.excluded_at AT TIME ZONE 'Asia/Almaty', 'DD.MM HH24:MI'),
                       ex.categorize_attempts, ex.excluded_by, COUNT(*) OVER ()"""
            + base + """
                 LEFT JOIN users eu ON eu.id = ex.excluded_by""" + where_sql + category_sql + """
                ORDER BY ex.excluded_at DESC, ex.id DESC
                LIMIT %s OFFSET %s""",
            (*where_params, *category_params, limit, offset))
        rows = cur.fetchall()
        items = [{
            "id": r[0], "subject": r[1] or config.SUBJECT_CALL, "direction": r[2],
            "operator": r[3] or "—", "datetime": r[4],
            "day": r[5].isoformat() if r[5] else QUEUE_NO_DAY,
            "ai_score": round(float(r[6])) if r[6] is not None else None,
            "exclusion": {
                "id": int(r[7]),
                "category_id": int(r[8]) if r[8] is not None else None,
                "category": r[9] or None, "category_source": r[10], "reason": r[11] or "",
                "excluded_by": r[12] or None, "excluded_at": r[13],
                "excluded_by_id": int(r[15]) if r[15] is not None else None,
                "category_pending": r[8] is None
                    and int(r[14] or 0) < exclusions.CATEGORIZE_MAX_ATTEMPTS,
            },
        } for r in rows]
        total = int(rows[0][16]) if rows else 0
        if not rows and offset:
            # Страница за краем (список сдвинулся, пока его листали) — общее число
            # всё равно нужно, иначе «Показать ещё» спряталась бы навсегда.
            cur.execute("SELECT COUNT(*)" + base + where_sql + category_sql,
                        (*where_params, *category_params))
            total = int(cur.fetchone()[0] or 0)
        cur.close()
        return {
            "items": items, "total": total,
            "categories": [{"id": int(cid), "title": title, "count": int(n)}
                           for cid, title, n in facets if cid is not None],
            "uncategorized": sum(int(n) for cid, _title, n in facets if cid is None),
        }
    except Exception:
        logging.exception("ai-qa: список исключённых недоступен")
        raise
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def excluded_keys(cur, keys) -> set:
    """Какие из пар (вид, id) сейчас исключены — для пометки в результатах поиска."""
    pairs = [(str(kind), int(call_id)) for kind, call_id in keys
             if kind in config.SUBJECT_KINDS and call_id is not None]
    if not pairs:
        return set()
    cur.execute("""SELECT x.subject_kind, x.call_id
                     FROM ai_qa_exclusions x
                     JOIN unnest(%s::text[], %s::bigint[]) AS k(subject_kind, call_id)
                       ON k.subject_kind = x.subject_kind AND k.call_id = x.call_id
                    WHERE x.restored_at IS NULL""",
                ([kind for kind, _ in pairs], [call_id for _, call_id in pairs]))
    return {(row[0], int(row[1])) for row in cur.fetchall()}


_VERDICTS = ("Correct", "Deficiency", "Incorrect", "N/A")


def _rate(hits, total):
    """{pct, hits, total} или None, если событий не было (не рисуем выдуманный 0%)."""
    return {"pct": round(100 * hits / total), "hits": hits, "total": total} if total else None


def _verdict_metrics(rows) -> dict:
    """Метрики доверия по «сырому» эталону — человеческим оценкам calls.scores.

    rows: (criteria, scores, direction), criteria — в форме карточки ревью.
    Считает матрицу «человек × ИИ» и три главных вопроса:
      alarm_precision — когда ИИ ставит Incorrect, как часто человек согласен;
      recall          — какую долю человеческих нарушений ИИ поймал;
      correct_reliability — когда ИИ ставит Correct, как часто человек согласен.
    «Deficiency» (частичный зачёт) — полноправный вердикт обеих сторон и входит
    в матрицу; счётчик deficiency оставлен в ответе (=0) для совместимости."""
    matrix = {h: {a: 0 for a in _VERDICTS} for h in _VERDICTS}
    per = {}
    deficiency = 0
    for criteria, scores, direction in rows:
        for crit in criteria or []:
            if crit.get("source") != "transcript":
                continue
            idx, ai = crit.get("idx"), crit.get("ai")
            if ai not in _VERDICTS:
                continue  # Pending/сбой — не вердикт
            raw = scores[idx] if isinstance(scores, list) and idx is not None and idx < len(scores) else None
            hv = _norm_verdict(raw)
            if hv not in _VERDICTS:
                continue
            matrix[hv][ai] += 1
            d = per.setdefault((direction or "—", crit.get("name") or f"#{idx}"),
                               {"n": 0, "match": 0, "alarms": 0, "alarm_hits": 0, "misses": 0})
            d["n"] += 1
            if hv == ai:
                d["match"] += 1
            if ai == "Incorrect":
                d["alarms"] += 1
                if hv == "Incorrect":
                    d["alarm_hits"] += 1
            elif hv == "Incorrect":
                d["misses"] += 1  # человек видит нарушение, ИИ — нет

    tot = sum(matrix[h][a] for h in _VERDICTS for a in _VERDICTS)
    by_criterion = [
        {"direction": dr, "name": nm, "n": d["n"], "v": round(100 * d["match"] / d["n"]),
         "alarms": d["alarms"], "alarm_hits": d["alarm_hits"],
         "false_alarms": d["alarms"] - d["alarm_hits"], "misses": d["misses"]}
        for (dr, nm), d in per.items()]
    return {
        "total": tot,
        "agreement": round(100 * sum(matrix[v][v] for v in _VERDICTS) / tot) if tot else None,
        "alarm_precision": _rate(matrix["Incorrect"]["Incorrect"],
                                 sum(matrix[h]["Incorrect"] for h in _VERDICTS)),
        "recall": _rate(matrix["Incorrect"]["Incorrect"],
                        sum(matrix["Incorrect"][a] for a in _VERDICTS)),
        "correct_reliability": _rate(matrix["Correct"]["Correct"],
                                     sum(matrix[h]["Correct"] for h in _VERDICTS)),
        "matrix": matrix,
        "deficiency": deficiency,
        "by_criterion": by_criterion,
    }


def _reviewed_metrics(cur, subject_keys=None):
    """«Чистый» эталон: только звонки, где человек нажал «Подтвердить»/«Сохранить разбор».
    confirmed — все вердикты ИИ одобрены; adjudicated — исправленные критерии берём из
    qa_adjudications, неисправленные считаются одобренными. None — миграции меты ещё нет.

    `subject_keys` — множество (вид, id) из отбора панели: с ним считаются только
    эти разговоры. None — без отбора, как прежде."""
    if subject_keys is not None and not subject_keys:
        return {"confirmed": 0, "adjudicated": 0, "endorsed": 0, "corrected": 0,
                "alarm_precision": None}
    try:
        if subject_keys is None:
            # Без отбора — без разговоров с номерами «Реестра тестовых номеров» и без
            # исключённых оценок (отбор панели собран через _SUBJECT_EXISTS и их уже
            # не содержит).
            cur.execute("""SELECT call_id, review_outcome, per_criterion, subject_kind
                             FROM ai_evaluation_meta m
                            WHERE review_outcome IS NOT NULL AND model = %s
                              AND NOT EXISTS (
                                  SELECT 1 FROM ai_review_cache rc""" + _SUBJECT_JOIN + """
                                   WHERE rc.subject_kind = COALESCE(m.subject_kind, 'call')
                                     AND rc.call_id = m.call_id
                                     AND NOT """ + _SUBJECT_NOT_TEST + """)
                              AND """ + _not_excluded_sql("COALESCE(m.subject_kind, 'call')",
                                                          "m.call_id"),
                        (config.CLAUDE_MODEL,))
        else:
            # Отбор — в самом запросе: per_criterion тяжёлый, и тащить его по
            # всем проверенным разговорам ради десятка из отбора — секунды
            # передачи (замер 24.09: 6–10 с из Алматы до базы во Франкфурте).
            kinds = sorted(subject_keys)
            cur.execute("""SELECT m.call_id, m.review_outcome, m.per_criterion, m.subject_kind
                             FROM ai_evaluation_meta m
                             JOIN unnest(%s::text[], %s::bigint[]) AS k(subject_kind, call_id)
                               ON k.call_id = m.call_id
                              AND k.subject_kind = COALESCE(m.subject_kind, %s)
                            WHERE m.review_outcome IS NOT NULL AND m.model = %s""",
                        ([kind for kind, _ in kinds], [int(call_id) for _, call_id in kinds],
                         config.SUBJECT_CALL, config.CLAUDE_MODEL))
        # Совместимость с БД до миграции subject_kind: строка без типа = звонок.
        rows = [tuple(r) + (config.SUBJECT_CALL,) if len(r) == 3 else tuple(r)
                for r in cur.fetchall()]

    except Exception:
        return None  # колонок ещё нет — появятся после деплоя (миграция на старте)
    out = {"confirmed": 0, "adjudicated": 0, "endorsed": 0, "corrected": 0, "alarm_precision": None}
    if not rows:
        return out
    corr = {}
    try:
        # Исправления могут быть и от ревью до появления следа — ключ call+criterion этого не различает,
        # для точности тревог это безопасно (исправление = человек не согласен).
        # Деактивированные RAG-правила остаются следом ревью. Если по тому же критерию
        # разбор создавали повторно, человеческим эталоном считаем самый свежий.
        cur.execute("""SELECT DISTINCT ON (subject_kind, call_id, criterion_idx)
                              subject_kind, call_id, criterion_idx, correct_verdict
                         FROM (
                              SELECT subject_kind,call_id,criterion_idx,correct_verdict,
                                     created_at,id::text AS id
                                FROM qa_adjudication_cases
                               WHERE case_status='verified' AND call_id=ANY(%s)
                              UNION ALL
                              SELECT subject_kind,call_id,criterion_idx,correct_verdict,
                                     created_at,id::text
                                FROM qa_adjudications
                               WHERE call_id=ANY(%s)
                         ) corrections
                        ORDER BY subject_kind, call_id, criterion_idx, created_at DESC, id DESC""",
                    ([r[0] for r in rows], [r[0] for r in rows]))
        corr = {}
        for row in cur.fetchall():
            if len(row) == 3:  # БД до миграции subject_kind
                corr[(config.SUBJECT_CALL, row[0], row[1])] = row[2]
            else:
                corr[(row[0] or config.SUBJECT_CALL, row[1], row[2])] = row[3]
    except Exception:
        pass
    alarms = alarm_hits = 0
    for call_id, outcome, crits, subject_kind in rows:
        subject_kind = subject_kind or config.SUBJECT_CALL
        out["confirmed" if outcome == "confirmed" else "adjudicated"] += 1
        for c in crits or []:
            if c.get("source") != "transcript" or c.get("ai") not in _VERDICTS:
                continue
            # confirmed означает, что в ТЕКУЩЕМ ревью человек одобрил все verdict'ы ИИ;
            # старые разборы того же субъекта не должны превращать это ревью в исправленное.
            hv = (c.get("ai") if outcome == "confirmed"
                  else corr.get((subject_kind, call_id, c.get("idx")), c.get("ai")))
            out["endorsed" if hv == c.get("ai") else "corrected"] += 1
            if c.get("ai") == "Incorrect":
                alarms += 1
                if hv == "Incorrect":
                    alarm_hits += 1
    out["alarm_precision"] = _rate(alarm_hits, alarms)
    return out


def _rag_observability(cur, date_from=None, date_to=None) -> dict:
    """Operational SLOs plus the latest leakage-safe paired experiment report.

    Запуски поиска — за последние 30 дней, а при выбранном периоде раздела
    (задача #389) — за его дни по Алматы. Устаревшие оценки, раскатка и
    эксперимент — состояние на сегодня, от периода не зависят."""
    out = {"status": "ready", "runs": 0, "degraded_runs": 0, "no_match_runs": 0,
           "retrieved": 0, "included": 0, "retrieval_p50_ms": None,
           "retrieval_p95_ms": None, "stale_evaluations": 0,
           "rollout": [], "experiment": None}
    runs_where, runs_params = [], []
    if date_from is not None:
        runs_where.append("(created_at AT TIME ZONE 'Asia/Almaty')::date >= %s")
        runs_params.append(date_from)
    if date_to is not None:
        runs_where.append("(created_at AT TIME ZONE 'Asia/Almaty')::date <= %s")
        runs_params.append(date_to)
    if not runs_where:
        runs_where.append("created_at>now()-interval '30 days'")
    cur.execute(
        """SELECT COUNT(*),COUNT(*) FILTER (WHERE status='failed'),
                  COUNT(*) FILTER (WHERE status='succeeded' AND included_count=0),
                  COALESCE(SUM(candidate_count),0),COALESCE(SUM(included_count),0),
                  percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms),
                  percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms)
             FROM qa_retrieval_runs WHERE """ + " AND ".join(runs_where), tuple(runs_params))
    row = cur.fetchone()
    out.update({"runs": int(row[0] or 0), "degraded_runs": int(row[1] or 0),
                "no_match_runs": int(row[2] or 0), "retrieved": int(row[3] or 0),
                "included": int(row[4] or 0),
                "retrieval_p50_ms": round(float(row[5]), 1) if row[5] is not None else None,
                "retrieval_p95_ms": round(float(row[6]), 1) if row[6] is not None else None})
    cur.execute(
        """SELECT COUNT(*)
             FROM ai_evaluation_runs e
             JOIN qa_knowledge_state s ON s.direction_id=e.direction_id
                                      AND s.scale_revision_id=e.scale_revision_id
            WHERE e.status='succeeded' AND e.run_kind IN ('standard','force')
              AND COALESCE((e.retrieval_config->>'enabled')::boolean,false)
              AND e.knowledge_snapshot_id IS DISTINCT FROM s.current_snapshot_id""")
    out["stale_evaluations"] = int(cur.fetchone()[0] or 0)
    cur.execute(
        """SELECT direction_id,rollout_mode,canary_percent,quality_gates,
                  approved_experiment_id::text,updated_at
             FROM qa_rag_rollout_config ORDER BY direction_id""")
    rollout_rows = cur.fetchall()
    for row in rollout_rows:
        approval = _approved_experiment_state(
            cur, direction_id=row[0], experiment_id=row[4])
        configured_mode = str(row[1])
        if configured_mode in ("canary", "active"):
            approval = _bind_rollout_approval(row[3] or {}, approval)
        effective_mode = (configured_mode if configured_mode not in ("canary", "active")
                          or approval["valid"] else "shadow")
        out["rollout"].append({
            "direction_id": row[0], "mode": effective_mode,
            "configured_mode": configured_mode, "canary_percent": row[2],
            "quality_gates": row[3] or {}, "approved_experiment_id": row[4],
            "approval_valid": approval["valid"], "approval_reason": approval["reason"],
            "updated_at": row[5],
        })
    if out["degraded_runs"]:
        out["status"] = "degraded"
    try:
        cur.execute(
            """SELECT x.id::text,x.metrics,x.status,x.completed_at
                 FROM qa_rag_experiments x
                WHERE x.status='succeeded' ORDER BY x.completed_at DESC NULLS LAST LIMIT 1""")
        experiment = cur.fetchone()
        if experiment:
            out["experiment"] = {"id": experiment[0], "metrics": experiment[1] or {},
                                 "status": experiment[2], "completed_at": experiment[3]}
    except Exception:
        pass
    return out


# Сырой эталон: последняя оценка каждого субъекта (без дублей по тегам
# моделей), сопоставленная с оценкой ЧЕЛОВЕКА.
#
# Человеческая оценка лежит у каждого вида субъекта в своём месте, и
# перечислять надо ВСЕ: вид, забытый здесь, просто не попадает в согласие
# ИИ↔человек — молча, без ошибки. Так и было со звонками из АТС и
# перепиской СЗоВ/ТЭЗ: оценка человека появлялась позже, но в метрику
# не входила никогда. Сверка позиционная (scores[idx]), поэтому у звонка из
# АТС со своей шкалой берётся только строка журнала той же шкалы, а у всех,
# кроме звонка журнала, — только оценка по тем же критериям, что у прогона.
_RAW_BENCHMARK_SQL = """SELECT t.criteria, COALESCE(c.scores, hwz.scores, himp.scores,
                                           hc2d.scores, hca.scores, hrv.scores), t.direction
                 FROM (SELECT DISTINCT ON (rc.subject_kind, rc.call_id)
                              rc.subject_kind, rc.call_id,
                              rc.payload->'criteria' AS criteria,
                              rc.payload->>'direction' AS direction
                         FROM ai_review_cache rc
                        ORDER BY rc.subject_kind, rc.call_id, rc.created_at DESC) t
                 LEFT JOIN calls c
                        ON t.subject_kind = 'call' AND c.id = t.call_id
                           AND c.ai_subject_kind IS NULL
                 LEFT JOIN wazzup_episodes e
                        ON t.subject_kind = 'wz_episode' AND e.id = t.call_id
                 LEFT JOIN imported_calls ic
                        ON t.subject_kind = 'imported_call' AND ic.id = t.call_id
                 LEFT JOIN c2d_chat_snapshots cs
                        ON t.subject_kind = 'c2d_snapshot' AND cs.id = t.call_id
                 LEFT JOIN chatapp_episodes ce
                        ON t.subject_kind = 'ca_episode' AND ce.id = t.call_id
                 LEFT JOIN users ue ON ue.id = e.operator_user_id
                 LEFT JOIN users ui ON ui.id = ic.operator_id
                 LEFT JOIN users us ON us.id = cs.operator_id
                 LEFT JOIN users ua ON ua.id = ce.operator_user_id
                 LEFT JOIN LATERAL (
                     SELECT hcalls.scores
                       FROM c2d_chat_snapshots s
                       JOIN calls hcalls ON hcalls.c2d_snapshot_id = s.id
                      WHERE e.id IS NOT NULL AND s.source = 'wazzup'
                        AND s.wz_channel_id = e.channel_id AND s.wz_chat_id = e.chat_id
                        AND s.episode_start = e.started_at
                        AND COALESCE(hcalls.is_draft, FALSE) = FALSE
                        AND hcalls.ai_subject_kind IS NULL
                        AND """ + subjects_mod.same_criteria_sql("hcalls.direction_id", "t.criteria") + """
                      ORDER BY hcalls.created_at DESC LIMIT 1
                 ) hwz ON true
                 LEFT JOIN LATERAL (
                     SELECT hcalls.scores FROM calls hcalls
                      WHERE ic.id IS NOT NULL AND hcalls.imported_call_id = ic.id
                        AND COALESCE(hcalls.is_draft, FALSE) = FALSE
                        AND hcalls.ai_subject_kind IS NULL
                        AND """ + subjects_mod.journal_same_scale_sql("hcalls", "ic") + """
                        AND """ + subjects_mod.same_criteria_sql("hcalls.direction_id", "t.criteria") + """
                      ORDER BY hcalls.created_at DESC LIMIT 1
                 ) himp ON true
                 LEFT JOIN LATERAL (
                     SELECT hcalls.scores FROM calls hcalls
                      WHERE cs.id IS NOT NULL AND hcalls.c2d_snapshot_id = cs.id
                        AND COALESCE(hcalls.is_draft, FALSE) = FALSE
                        AND hcalls.ai_subject_kind IS NULL
                        AND """ + subjects_mod.same_criteria_sql("hcalls.direction_id", "t.criteria") + """
                      ORDER BY hcalls.created_at DESC LIMIT 1
                 ) hc2d ON true
                 LEFT JOIN LATERAL (
                     SELECT hcalls.scores
                       FROM c2d_chat_snapshots s
                       JOIN calls hcalls ON hcalls.c2d_snapshot_id = s.id
                      WHERE ce.id IS NOT NULL AND s.source = 'chatapp'
                        AND s.wz_channel_id = ce.license_id::text || ':' || ce.messenger_type
                        AND s.wz_chat_id = ce.chat_id AND s.episode_start = ce.started_at
                        AND COALESCE(hcalls.is_draft, FALSE) = FALSE
                        AND hcalls.ai_subject_kind IS NULL
                        AND """ + subjects_mod.same_criteria_sql("hcalls.direction_id", "t.criteria") + """
                      ORDER BY hcalls.created_at DESC LIMIT 1
                 ) hca ON true
                 -- «Моя оценка» из карточки (ai_human_reviews): полная оценка
                 -- человека, не отправленная в журнал, — такой же эталон для
                 -- согласия ИИ↔человек. Строка журнала, если она есть, старше.
                 LEFT JOIN LATERAL (
                     SELECT hr.scores FROM ai_human_reviews hr
                      WHERE hr.subject_kind = t.subject_kind AND hr.call_id = t.call_id
                        AND hr.score IS NOT NULL
                        AND """ + subjects_mod.same_criteria_sql("hr.direction_id", "t.criteria") + """
                      ORDER BY hr.updated_at DESC LIMIT 1
                 ) hrv ON true
                WHERE COALESCE(c.scores, hwz.scores, himp.scores,
                               hc2d.scores, hca.scores, hrv.scores) IS NOT NULL
                  AND """ + _SUBJECT_NOT_TEST + """
                  AND """ + _not_excluded_sql("t.subject_kind", "t.call_id")


def _fill_verdict_stats(cur, out, m):
    """Метрики сырого эталона и «где отрабатывать» — в ответ дашборда."""
    for k in ("agreement", "alarm_precision", "recall", "correct_reliability", "matrix", "deficiency"):
        out[k] = m[k]
    out["by_criterion"] = sorted([r for r in m["by_criterion"] if r["n"] >= 3], key=lambda x: x["v"])
    # «Где отрабатывать»: критерии, генерирующие ложные тревоги и пропуски.
    out["focus"] = sorted([r for r in m["by_criterion"] if r["false_alarms"] or r["misses"]],
                          key=lambda x: -(x["false_alarms"] + x["misses"]))[:10]
    try:  # сколько правил (разборов) уже накоплено по каждому проблемному критерию
        cur.execute("""SELECT COALESCE(direction_name, '—'),criterion_name,COUNT(*)
                         FROM qa_active_policy_rules GROUP BY 1,2""")
        rules = {(r[0], r[1]): r[2] for r in cur.fetchall()}
        for r in out["focus"]:
            r["rules"] = rules.get((r["direction"], r["name"]), 0)
    except Exception:
        pass


def _fill_rag_stats(cur, out, filters=None):
    try:
        out["rag"] = _rag_observability(cur, (filters or {}).get('date_from'),
                                        (filters or {}).get('date_to'))
    except Exception:
        logging.exception("ai-qa RAG observability unavailable")
        out["rag"] = {"status": "error"}


def _filtered_stats(cur, out, allowed_direction_ids, department, filters):
    """Дашборд по отбору панели: те же разговоры, что показал бы список.

    Набор субъектов считается ОДНИМ подзапросом — тем же предикатом, что у
    списков (`_list_filters_predicate`), — и к нему прикладывается каждая
    метрика. Свой разбор фильтров здесь дал бы «на Обзоре 12, во вкладке 14»
    на одном и том же отборе.
    """
    scope_sql, scope_params = _direction_predicate(
        cur, allowed_direction_ids, department, _SUBJECT_DIRECTION)
    filter_sql, filter_params = (_list_filters_predicate(
        cur, filters, allowed_direction_ids, department) if scope_sql is not None else (None, ()))
    if scope_sql is None or filter_sql is None:
        # Отбор заведомо пуст (чужое направление, модуль не развернулся):
        # нули, а не общесистемные цифры под чужим фильтром.
        out["reviewed"] = _reviewed_metrics(cur, subject_keys=set())
        _fill_rag_stats(cur, out, filters)
        return out
    # Набор разговоров — как у «Звонков»: отбор проверяется на ПОСЛЕДНЕЙ оценке
    # субъекта (DISTINCT ON), а не на любой строке кэша. Иначе звонок, который
    # старая модель оценила на 40, а новая на 85, попадал бы в «Обзор» при
    # «балл до 50», хотя список его не показывает.
    subjects_sql = ("""SELECT rc.subject_kind, rc.call_id
                         FROM (SELECT DISTINCT ON (rc.subject_kind, rc.call_id)
                                      rc.subject_kind, rc.call_id, rc.created_at, rc.payload
                                 FROM ai_review_cache rc
                                ORDER BY rc.subject_kind, rc.call_id, rc.created_at DESC) rc"""
                    + _SUBJECT_JOIN + _marketing_join(cur, filters)
                    + " WHERE TRUE" + _SUBJECT_EXISTS + scope_sql + filter_sql)
    subjects_params = (*scope_params, *filter_params)

    cur.execute(subjects_sql, subjects_params)
    keys = {(row[0] or config.SUBJECT_CALL, row[1]) for row in cur.fetchall()}
    # «Оценено» — разговоров, а не строк кэша: столько же покажет «Звонки» и
    # «Чаты» с тем же отбором («Показано N из M»).
    out["evaluated"] = len(keys)
    try:
        # Очередь — тем же отбором, что счётчик вкладки «Очередь ревью»
        # (review_queue_count): на строке текущей модели. Без его потолка:
        # «Обзор» показывает настоящий размер очереди, как и без отбора.
        cur.execute(
            "SELECT COUNT(*) FROM ai_review_cache rc" + _SUBJECT_JOIN + _marketing_join(cur, filters)
            + """ LEFT JOIN ai_evaluation_meta m
                         ON m.subject_kind = rc.subject_kind AND m.call_id = rc.call_id
                            AND m.model = rc.model
                 WHERE rc.model = %s AND m.review_outcome IS NULL"""
            + _SUBJECT_EXISTS + scope_sql + filter_sql,
            (config.CLAUDE_MODEL, *subjects_params))
        out["queue"] = int(cur.fetchone()[0] or 0)
    except Exception as exc:
        # До миграции меты очереди по отбору не посчитать; ноль честнее, чем
        # «последние звонки» без фильтра под выставленным отбором.
        if not runtime_store.is_schema_compat_error(exc):
            raise
        cur.connection.rollback()
        cur.execute("SET client_encoding TO 'UTF8'")
    cur.execute(_RAW_BENCHMARK_SQL
                + f" AND (t.subject_kind, t.call_id) IN ({subjects_sql})", subjects_params)
    _fill_verdict_stats(cur, out, _verdict_metrics(cur.fetchall()))
    out["reviewed"] = _reviewed_metrics(cur, subject_keys=keys)
    _fill_rag_stats(cur, out, filters)
    return out


def stats(allowed_direction_ids=None, department=None, filters=None) -> dict:
    """Метрики доверия для дашборда. Два эталона: «сырой» (человеческие оценки из
    calls.scores — много данных, но Correct в форме — дефолт) и «чистый» (итоги ревью —
    мало, но человек реально смотрел). Пустые места — честно null/[], без выдуманных цифр.
    При заданном скоупе (СВ) или выбранном в селекторе отделе очередь/оценённые/сырой
    эталон считаются только по их направлениям; операционные метрики reviewed/rag
    остаются общесистемными.

    `filters` — отбор панели (ТЗ #317, п. 2.1: фильтры доступны и на «Обзоре»).
    С ним оценённые, очередь, сырой эталон и «проверено человеком» считаются
    ровно по тем разговорам, что показал бы список с тем же отбором; блок RAG
    остаётся общесистемным — это здоровье базы знаний, а не разговоров."""
    out = {"queue": 0, "evaluated": 0, "agreement": None, "by_criterion": [], "focus": [],
           "alarm_precision": None, "recall": None, "correct_reliability": None,
           "matrix": None, "deficiency": 0, "reviewed": None, "rag": None}
    conn = None
    try:
        conn = config.connect_ro()
        cur = conn.cursor(); cur.execute("SET client_encoding TO 'UTF8'")
        if filters:
            return _filtered_stats(cur, out, allowed_direction_ids, department, filters)
        scope_family = None
        if allowed_direction_ids is not None or department:
            scope_family = _scoped_qa_family(cur, allowed_direction_ids, department=department)
        # «Оценено» — РАЗГОВОРОВ, как в списках «Звонки»/«Чаты», а не строк кэша:
        # разговор, оценённый двумя версиями модели, лежит в кэше дважды. Так же
        # считает и «Обзор» под отбором (_filtered_stats) — иначе выставленный
        # фильтр «уменьшал» бы число, даже ничего не отсекая.
        cur.execute("SELECT COUNT(DISTINCT (rc.subject_kind, rc.call_id)) FROM ai_review_cache rc"
                    + _SUBJECT_JOIN + f" WHERE TRUE{_SUBJECT_EXISTS}"
                    + (f" AND {_SUBJECT_DIRECTION} = ANY(%s)" if scope_family is not None else ""),
                    ((scope_family or [-1],) if scope_family is not None else ()))
        out["evaluated"] = cur.fetchone()[0]
        try:  # реальный размер очереди ревью; до миграции — свежие звонки, как раньше
            meta_join = """
                 LEFT JOIN ai_evaluation_meta m
                        ON m.subject_kind = rc.subject_kind AND m.call_id = rc.call_id
                           AND m.model = rc.model"""
            if scope_family is not None:
                cur.execute("SELECT COUNT(*) FROM ai_review_cache rc" + _SUBJECT_JOIN + meta_join
                            + " WHERE rc.model = %s AND m.review_outcome IS NULL"
                            + _SUBJECT_EXISTS + f" AND {_SUBJECT_DIRECTION} = ANY(%s)",
                            (config.CLAUDE_MODEL, scope_family or [-1]))
            else:
                cur.execute("SELECT COUNT(*) FROM ai_review_cache rc" + _SUBJECT_JOIN + meta_join
                            + " WHERE rc.model = %s AND m.review_outcome IS NULL AND "
                            + _SUBJECT_NOT_TEST + " AND " + _SUBJECT_NOT_EXCLUDED,
                            (config.CLAUDE_MODEL,))
            out["queue"] = cur.fetchone()[0]
        except Exception:
            family = _scoped_qa_family(cur, allowed_direction_ids, department=department)
            cur.execute(
                """SELECT COUNT(*) FROM calls
                    WHERE direction_id = ANY(%s) AND audio_path IS NOT NULL AND audio_path <> ''
                      AND COALESCE(is_draft, FALSE) = FALSE AND ai_subject_kind IS NULL
                      AND created_at > NOW() - INTERVAL '7 days'""",
                (family or [-1],))
            out["queue"] = cur.fetchone()[0]

        cur.execute(
            _RAW_BENCHMARK_SQL
            + (f" AND {_SUBJECT_DIRECTION} = ANY(%s)"
               if scope_family is not None else ""),
            ((scope_family or [-1],) if scope_family is not None else ()))
        _fill_verdict_stats(cur, out, _verdict_metrics(cur.fetchall()))
        out["reviewed"] = _reviewed_metrics(cur)
        _fill_rag_stats(cur, out)
        cur.close(); conn.close()
    except Exception:
        logging.exception("ai-qa stats failed")
        raise
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return out


# ── Маркетинговый мониторинг: справочник осей и сделка карточки ──────────────

# Перечни вариантов маркетинговых фильтров — этапы, причины и ответственные — общие для
# всех зрителей: это все значения по всем сделкам воронки. Пересчитывать их по всей таблице
# на каждое открытие панели стоило ~3 с базы (замер 15–19.10.2026: ~950 с за 4 дня, 7%
# времени базы). Строки держим 10 минут; новый этап или причина из CRM появятся в списке
# с этой задержкой. Число разговоров у каждого значения считается каждый раз заново — оно
# зависит от зрителя и его отборов и в кэш не идёт.
_MARKETING_LISTS_TTL_SECONDS = 600
_marketing_lists_cache: dict = {}
_marketing_lists_lock = threading.Lock()


def _marketing_list_rows(cur, key, sql, params=(), version=None):
    """Строки общего перечня из кэша процесса; `version` — дешёвый отпечаток данных,
    при смене которого кэш сбрасывается раньше срока (сопоставление ответственных)."""
    now = time.monotonic()
    with _marketing_lists_lock:
        hit = _marketing_lists_cache.get(key)
    if hit and hit[1] == version and now - hit[0] < _MARKETING_LISTS_TTL_SECONDS:
        return hit[2]
    cur.execute(sql, params)
    rows = cur.fetchall()
    with _marketing_lists_lock:
        _marketing_lists_cache[key] = (now, version, rows)
    return rows


def marketing_options(allowed_direction_ids=None, department=None,
                      subject_kind=None) -> dict:
    """Что предложить в маркетинговых фильтрах: парки, каналы, этапы, причины, люди.

    Списки — ПОЛНЫЕ справочники, как требует ТЗ (ФТ-05: «значения из
    справочника», ФТ-08: «полный список этапов воронки», ФТ-09: «справочник
    причин из amoCRM»): парки и каналы — из словаря модуля, этапы, причины и
    ответственные — из всех сделок воронки. Прежняя редакция показывала лишь
    то, что уже встретилось у связанных разборов, и при семи связях на проде
    список этапов состоял из трёх строк из шестнадцати.

    Рядом с каждым значением — ЧИСЛО разборов в скоупе зрителя (направления ∩
    отдел): по нему видно, что выбирать имеет смысл. Значения с нулём идут
    ниже, но в списке остаются.

    Пустой ответ (`available: false`) — законное состояние: схема модуля могла
    не развернуться, а у отдела могло не быть сделок вовсе (СЗоВ, Тез КЦ).
    Панель тогда не рисует маркетинговый блок, вместо пяти пустых селекторов.
    """
    conn = None
    empty = {"available": False, "parks": [], "channels": [], "stages": [],
             "reasons": [], "handlers": [], "stage_history_since": None}
    if department and department not in mkt.DEAL_DEPARTMENTS:
        return empty
    try:
        conn = config.connect_ro()
        cur = conn.cursor(); cur.execute("SET client_encoding TO 'UTF8'")
        if not _marketing_ready(cur):
            cur.close(); conn.close()
            return empty
        family = _scoped_qa_family(cur, allowed_direction_ids, department=department)
        kind_sql, kind_params = _subject_kind_predicate(subject_kind)

        # Основание счётчиков — последняя оценка субъекта, ровно та, что
        # показывает список. Считать по всем строкам кэша нельзя: звонок,
        # переоценённый трижды, прибавил бы к своему каналу три разбора.
        base = ("""FROM (SELECT DISTINCT ON (rc.subject_kind, rc.call_id)
                               rc.subject_kind, rc.call_id, rc.created_at, rc.payload
                          FROM ai_review_cache rc
                         ORDER BY rc.subject_kind, rc.call_id, rc.created_at DESC) rc"""
                + _SUBJECT_JOIN + mkt.JOIN_SQL
                + f" WHERE TRUE{_SUBJECT_EXISTS} AND {_SUBJECT_DIRECTION} = ANY(%s)"
                + kind_sql + f" AND {mkt.DEAL_LINKED}")
        base_params = (family or [-1], *kind_params)

        def counted(columns, extra="", extra_params=()):
            """Число связанных разборов по сочетанию выражений `columns`."""
            groups = ", ".join(str(index + 1) for index in range(len(columns)))
            cur.execute(f"SELECT {', '.join(columns)}, COUNT(*) {base}{extra}"
                        f" GROUP BY {groups}", (*base_params, *extra_params))
            return cur.fetchall()

        def by_value(expression, extra="", extra_params=()):
            return {row[0]: int(row[1]) for row in counted([expression], extra, extra_params)}

        def ordered(items):
            """Сначала то, что есть в разборах, по убыванию; дальше — справочник."""
            return sorted(items, key=lambda item: (-item["calls"], item.get("_rank", 0)))

        def strip(items):
            for item in items:
                item.pop("_rank", None)
            return items

        # ── Парки и каналы — словарь модуля ────────────────────────────────
        def dictionary(kind, code_expr):
            calls = by_value(code_expr)
            cur.execute("""SELECT code, title FROM qa_marketing_dict
                            WHERE kind = %s AND NOT is_hidden
                            ORDER BY sort_order, lower(title)""", (kind,))
            items = [{"code": code, "title": title or code, "calls": calls.get(code, 0),
                      "_rank": rank} for rank, (code, title) in enumerate(cur.fetchall())]
            known = {item["code"] for item in items}
            # Код связки, которого нет в словаре (строка скрыта), — всё равно
            # значение: иначе разборы с ним не нашлись бы ни одним фильтром.
            items += [{"code": code, "title": code, "calls": count, "_rank": 10 ** 6}
                      for code, count in calls.items() if code and code not in known]
            items = ordered(items)
            # «Не определено» — последней строкой, как в перечне ФТ-05/ФТ-06.
            items.append({"code": mkt.NONE_BUCKET, "title": "Не определено",
                          "calls": calls.get('', 0)})
            return strip(items)

        parks = dictionary('park', mkt.PARK_CODE)
        channels = dictionary('channel', mkt.CHANNEL_CODE)
        for channel in channels:
            channel["campaigns"] = []

        # Кампания — ВТОРОЙ уровень канала, а не самостоятельный список: одно и
        # то же имя кампании встречается у разных каналов, и плоский перечень
        # «utm_campaign» ничего не отвечает на вопрос «что дал TikTok». Здесь
        # только кампании с разборами: у amoCRM их тысячи, и почти все — числа.
        by_channel = {item["code"]: item for item in channels}
        for channel_code, campaign, count in counted(
                [mkt.CHANNEL_CODE, mkt.CAMPAIGN], f" AND {mkt.CAMPAIGN} <> ''"):
            owner = by_channel.get(channel_code or mkt.NONE_BUCKET)
            if owner is not None:
                owner["campaigns"].append({"value": campaign, "calls": int(count)})
        for channel in channels:
            channel["campaigns"].sort(key=lambda item: (-item["calls"], item["value"]))

        # ── Этапы — все этапы воронок отдела ───────────────────────────────
        # Перечень один на оба режима: переключатель «сейчас / на момент
        # разговора» меняет не перечень этапов, а то, откуда берётся ответ.
        stage_calls = by_value(mkt.STAGE_CURRENT)
        stage_rows = _marketing_list_rows(
            cur, "stages",
            """SELECT stage, SUM(n) FROM (
                   SELECT btrim(stage_raw) AS stage, COUNT(*) AS n FROM op_funnel_leads
                    WHERE btrim(COALESCE(stage_raw, '')) <> '' GROUP BY 1
                   UNION ALL
                   SELECT btrim(stage_raw), 0 FROM op_funnel_lead_stages
                    WHERE btrim(COALESCE(stage_raw, '')) <> '' GROUP BY 1
               ) s GROUP BY stage""")
        stages = ordered([{"value": value, "calls": stage_calls.get(value, 0),
                           "lost": mkt.is_lost_stage(value), "_rank": -int(freq or 0)}
                          for value, freq in stage_rows])
        strip(stages)

        # ── Причины отказа — справочник из сделок + «Причина не указана» ───
        # Счётчик — только у сделок в этапе «Закрыто-нереализовано»: причина
        # выбирается лишь вместе с ним (ФТ-09), и «не указана» у открытой
        # сделки — это не пропуск менеджера, а отсутствие отказа.
        lost_sql, lost_params = mkt.lost_stage_sql(mkt.STAGE_CURRENT)
        reason_calls = by_value(mkt.REASON_CURRENT, f" AND {lost_sql}", lost_params)
        reason_rows = _marketing_list_rows(
            cur, "reasons",
            """SELECT btrim(reason_raw), COUNT(*) FROM op_funnel_leads
                WHERE btrim(COALESCE(reason_raw, '')) <> '' AND source = ANY(%s)
                GROUP BY 1""", (list(mkt.REASON_SOURCES),))
        reasons = ordered([{"value": value, "title": value,
                            "calls": reason_calls.get(value, 0), "_rank": -int(freq)}
                           for value, freq in reason_rows])
        strip(reasons)
        reasons.append({"value": mkt.NONE_BUCKET, "title": "Причина не указана",
                        "calls": reason_calls.get('', 0)})

        # ── Ответственные в CRM — все владельцы сделок воронки ─────────────
        # Сопоставленный со штатом — сотрудник портала (одна строка, даже если
        # у него учётки в двух CRM). Несопоставленный — учётка CRM со своим
        # ключом: её тоже можно выбрать, фильтр пойдёт по ключу. Прежде такие
        # строки были серыми и невыбираемыми, а это половина учёток amoCRM.
        handler_calls = {}
        for user_id, key, count in counted([mkt.RESPONSIBLE_ID, mkt.RESPONSIBLE_KEY]):
            slot = ('u', int(user_id)) if user_id is not None else ('k', key)
            handler_calls[slot] = handler_calls.get(slot, 0) + int(count)
        # Сопоставление учёток CRM со штатом правят руками — правка обязана появиться в
        # списке сразу, а не через 10 минут: её отпечаток сбрасывает кэш перечня.
        cur.execute("SELECT COUNT(*), MAX(updated_at) FROM op_funnel_operator_map")
        map_version = tuple(cur.fetchone() or ())
        owner_rows = _marketing_list_rows(
            cur, "handlers",
            f"""SELECT l.source, l.owner_raw, omap.user_id,
                       {mkt.RESPONSIBLE_NAME}, COUNT(*)
                  FROM op_funnel_leads l
                  LEFT JOIN op_funnel_operator_map omap
                         ON omap.source = l.source AND omap.external_key = l.owner_raw
                  LEFT JOIN users hu ON hu.id = omap.user_id
                  LEFT JOIN op_funnel_operator_map wmap
                         ON wmap.source = 'wazzup' AND wmap.external_key = l.owner_raw
                 WHERE btrim(COALESCE(l.owner_raw, '')) <> ''
                   AND NOT COALESCE(omap.is_ignored, FALSE)
                 GROUP BY 1, 2, 3, 4""", version=map_version)
        people = {}
        for source, owner, user_id, name, freq in owner_rows:
            if user_id is not None:
                slot = ('u', int(user_id))
                entry = people.setdefault(slot, {"id": int(user_id), "key": None,
                                                 "name": name, "matched": True, "_rank": 0})
            else:
                key = f"{source}:{owner}"
                slot = ('k', key)
                entry = people.setdefault(slot, {"id": None, "key": key, "name": name,
                                                 "matched": False, "_rank": 0})
            entry["_rank"] -= int(freq)
        handlers = ordered([{**entry, "calls": handler_calls.get(slot, 0)}
                            for slot, entry in people.items()])
        strip(handlers)

        # С какого момента вообще есть история этапов. Нужно показать словами:
        # до этой даты «этап на момент разговора» физически пуст, и пустой
        # список в панели человек иначе прочтёт как поломку.
        # Журнал пишется в UTC, а панель показывает дату по Алматы.
        cur.execute("""SELECT MIN(seen_at) AT TIME ZONE 'UTC' AT TIME ZONE 'Asia/Almaty'
                         FROM op_funnel_lead_stages""")
        row = cur.fetchone()
        history_since = row[0].isoformat(sep=' ', timespec='minutes') if row and row[0] else None

        cur.close(); conn.close()
        return {"available": True,
                "parks": parks, "channels": channels, "stages": stages,
                "reasons": reasons, "handlers": handlers,
                "stage_history_since": history_since}
    except Exception:
        logging.exception("ai-qa marketing options failed")
        return empty
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def deal_for_subject(subject_kind: str, call_id: int) -> dict | None:
    """Сделка этого разговора для карточки ревью. None — связи нет.

    Отдельным запросом, а не ещё одним куском в и без того огромной выборке
    карточки: карточка открывается по одной, и семь JOIN'ов ради девяти полей
    дешевле прицепить здесь, чем тащить через весь путь оценки.
    """
    conn = None
    try:
        conn = config.connect_ro()
        cur = conn.cursor(); cur.execute("SET client_encoding TO 'UTF8'")
        if not _marketing_ready(cur):
            cur.close(); conn.close()
            return None
        cur.execute(
            f"""SELECT {mkt.DEAL_ID}, {mkt.PARK_CODE}, {mkt.PARK_TITLE},
                       {mkt.CHANNEL_CODE}, {mkt.CHANNEL_TITLE}, {mkt.CAMPAIGN},
                       {mkt.STAGE_CURRENT}, {mkt.STAGE_AT_CALL}, {mkt.REASON_CURRENT},
                       {mkt.RESPONSIBLE_RAW}, {mkt.RESPONSIBLE_ID},
                       sd.matched_phone, sd.dup_total, sd.dup_index, l.city,
                       {mkt.LEAD_TYPE}
                  FROM ai_review_cache rc"""
            + mkt.JOIN_SQL
            + """ WHERE rc.subject_kind = %s AND rc.call_id = %s AND sd.call_id IS NOT NULL
                  LIMIT 1""",
            (subject_kind, int(call_id)))
        row = cur.fetchone()
        cur.close(); conn.close()
        if not row:
            return None
        return {
            "id": row[0], "park": row[1], "park_title": row[2],
            "channel": row[3], "channel_title": row[4], "campaign": row[5],
            "stage": row[6],
            # Пустой «этап на момент разговора» — это не ошибка, а честный ответ
            # «журнала на тот момент ещё не было». Фронт так и подписывает.
            "stage_at_call": row[7] or "",
            "reason": row[8], "responsible": row[9],
            "responsible_id": int(row[10]) if row[10] is not None else None,
            "matched_phone": row[11], "shared_phone": int(row[12] or 1),
            "shared_index": int(row[13] or 1), "city": row[14] or "",
            "lead_type": row[15] or "",
        }
    except Exception:
        logging.exception("ai-qa deal for subject failed")
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
