"""Модульный уровень базы данных: пул соединений, константы, помощники.

Байт в байт то, что стояло в database.py до класса Database (вынесено из database.py скриптом scripts/split_database_mixins.py, 02.11.2026).
Отсюда импортируют миксины db/*.py; database.py реэкспортирует эти имена наружу."""
import os
import logging
import psycopg2
from contextlib import contextmanager
from passlib.hash import pbkdf2_sha256
from datetime import datetime, timedelta, date, time as dt_time, timezone as dt_timezone
from zoneinfo import ZoneInfo
import time
import uuid
import requests
import openpyxl
import re
import json
import csv
import io
import math
from io import BytesIO
import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
import gc
from psycopg2.pool import ThreadedConnectionPool  # Added for connection pooling
from psycopg2.extras import execute_values, execute_batch, Json
import calendar
from openpyxl import Workbook
from openpyxl.styles import PatternFill, Font, Border, Side, Alignment
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.worksheet.table import Table, TableStyleInfo
from openpyxl.utils import get_column_letter
from openpyxl.styles.fills import Fill
from collections import defaultdict
import pandas as pd
from typing import List, Dict, Any, Tuple, Optional

import supervisor_hours
from supervisor_hours import SUPERVISOR_CLOCKSTER_HOURS_DEPARTMENT_CODES
import task_checklist
import task_production
import task_projects
from task_production import queries as task_production_queries
from task_production import schema as task_production_schema

logging.basicConfig(level=logging.INFO)

os.environ['TZ'] = 'Asia/Almaty'
time.tzset()

# Отличает «поле не пришло» от «поле пришло пустым»: снять значение — это записать
# NULL, а None здесь уже занят смыслом «не трогать».
# Часовой ровно один и живёт в модуле. Одноимённый атрибут внутри класса — ловушка:
# значения по умолчанию в сигнатурах методов свяжутся с классовым объектом, а сравнения
# `x is not _UNSET` в телах методов уйдут к модульному (область класса в разрешении имён
# внутри функций не участвует), и «поле не пришло» перестанет отличаться от «пришло».
_UNSET = object()
# Своё имя у маркера «группа отбивки не передана»: общий _UNSET выше уже однажды оказался
# затенён одноимённым атрибутом класса, и путать «не прислали» с «весь отдел» тут нельзя.
_UNSET_GROUP = object()

def _env_int(name, default, minimum=None):
    try:
        value = int(str(os.getenv(name, default)).strip())
    except Exception:
        value = int(default)
    if minimum is not None:
        value = max(int(minimum), value)
    return value


def _env_float(name, default, minimum=None):
    try:
        value = float(str(os.getenv(name, default)).strip())
    except Exception:
        value = float(default)
    if minimum is not None:
        value = max(float(minimum), value)
    return value


def _is_schema_lock_conflict(error):
    return getattr(error, 'pgcode', None) in ('55P03', '40P01')


def get_gcs_client():
    """Клиент Google Cloud Storage (им же пользуется get_gcs_client() в bot_schedule2.py):
    ключ сервисного аккаунта из GOOGLE_APPLICATION_CREDENTIALS_CONTENT, иначе окружение.

    Клиент — свой у каждого потока, ключ и токен доступа — один на процесс, и запросы не
    уходят по соединению, которое простояло без дела: на проде такое соединение по дороге
    умирает, и 02–03.12.2026 из-за этого не сохранялось каждое четвёртое фото «Дресс-кода».
    Как устроено и почему — common/gcs_client.py.

    Раньше имени в этом модуле не было: add_call_evaluation при замене аудио падала с
    NameError внутри своего try/except, и старый файл в бакете не удалялся (ruff F821,
    02.11.2026)."""
    from common.gcs_client import thread_client
    return thread_client()


# Global connection pool. Keep a warm floor so the first browser burst does not
# pay for creating PostgreSQL connections one by one on the request path.
# Пол 16 — для одного процесса на всё (OTP_ROLE=all, как на Render). В Yandex Cloud процессов
# несколько (api ×2, realtime ×2, worker), а лимит пользователя базы (80) у них общий: 5 × 16 = 80
# впритык, и при выкладке 25.11.2026 в 12:43 новые поды не получили ни одного соединения — воркер
# упал в CrashLoopBackOff («server closed the connection unexpectedly»). Раздельным ролям пол — 4,
# дальше пул растёт до MAX_CONN по нагрузке, как раньше.
_DEFAULT_MIN_CONN = 16 if (os.getenv('OTP_ROLE') or 'all').strip().lower() == 'all' else 4
MIN_CONN = _env_int('POSTGRES_POOL_MIN_CONN', _DEFAULT_MIN_CONN, minimum=1)
MAX_CONN = max(MIN_CONN, _env_int('POSTGRES_POOL_MAX_CONN', 40, minimum=MIN_CONN))
POOL_ACQUIRE_TIMEOUT_SECONDS = _env_float('POSTGRES_POOL_ACQUIRE_TIMEOUT_SECONDS', 30, minimum=1)
POOL_WAIT_WARN_SECONDS = _env_float('POSTGRES_POOL_WAIT_WARN_SECONDS', 2, minimum=0)
POOL = None
POOL_LOCK = threading.Lock()
POOL_SEMAPHORE = None
STATUS_IMPORT_INSERT_PAGE_SIZE = max(200, int(os.getenv('STATUS_IMPORT_INSERT_PAGE_SIZE', '2000')))
# Retention horizon for raw operator_status_events. They are only a rebuild source for
# operator_status_segments (the durable report data, which is never purged). The daily purge
# (purge_old_operator_status_events) drops events older than this, and segment rebuilds are
# clamped to this floor so they never depend on already-purged events. Minimum 30d guard rail.
STATUS_EVENTS_RETENTION_DAYS = _env_int('STATUS_EVENTS_RETENTION_DAYS', 120, minimum=30)
# Два источника статусов у одного человека (оператор СЗоВ: Oktell выгрузкой + iCORE Phone на
# обзвоне). Пока телефон подключён, учёт идёт по нему; если он замолчал без «выключен» дольше
# этого порога, а в выгрузке после этого есть события, сессия телефона считается оборванной
# (OperatorStatusMixin._overlay_live_status_sessions). Час — длиннее обычного перерыва.
LIVE_STATUS_SILENCE_LIMIT_MINUTES = _env_int('LIVE_STATUS_SILENCE_LIMIT_MINUTES', 60, minimum=5)
# Прогоны парсера резюме: каждый хранит полный снимок выдачи, а раздел читает только
# последний успешный. Две недели — запас на разбор «что нашлось вчера»; без чистки 98%
# recruiting_resumes были повторами (89 тыс. строк на 1,8 тыс. разных резюме, 19.10.2026).
RECRUITING_RUNS_KEEP_DAYS = _env_int('RECRUITING_RUNS_KEEP_DAYS', 14, minimum=1)
SHIFT_AUCTION_TEST_EVENT_NOTIFY_CHANNEL = 'shift_auction_test_events'
# Канал «тычков» колокола уведомлений: pg_notify шлют триггеры на таблицах
# источников (см. _init_bell_notify_schema_tx), слушает notifications/realtime.py.
BELL_EVENTS_NOTIFY_CHANNEL = 'bell_events'
SHIFT_AUCTION_SNAPSHOT_CACHE_TTL_SECONDS = _env_float('SHIFT_AUCTION_SNAPSHOT_CACHE_TTL_SECONDS', 1.5, minimum=0)
SHIFT_AUCTION_PARTICIPANT_CACHE_TTL_SECONDS = _env_float('SHIFT_AUCTION_PARTICIPANT_CACHE_TTL_SECONDS', 2, minimum=0)
# Кеши держим ПО НАПРАВЛЕНИЯМ: один слот на оба аукциона отдавал бы снимок линии
# на запрос чата и наоборот. Слоты создаются лениво, поэтому словари не зависят от
# порядка объявления констант ниже.
SHIFT_AUCTION_SNAPSHOT_COMMON_CACHE = {}
SHIFT_AUCTION_SNAPSHOT_COMMON_CACHE_LOCK = threading.Lock()
SHIFT_AUCTION_PARTICIPANT_CACHE = {}
SHIFT_AUCTION_PARTICIPANT_CACHE_LOCK = threading.Lock()


def _shift_auction_snapshot_cache_slot(direction_mode):
    return SHIFT_AUCTION_SNAPSHOT_COMMON_CACHE.setdefault(
        normalize_shift_auction_mode(direction_mode),
        {"key": None, "expires_at": 0.0, "value": None},
    )


def _shift_auction_participant_cache_slot(direction_mode):
    return SHIFT_AUCTION_PARTICIPANT_CACHE.setdefault(
        normalize_shift_auction_mode(direction_mode),
        {"expires_at": 0.0, "ids": frozenset()},
    )
SHIFT_AUCTION_DIRECTION_NAME = 'Основа'
SHIFT_AUCTION_DEPARTMENT_CODE = 'szov'
SHIFT_AUCTION_ACTIVE_OPERATOR_STATUS = 'working'

# Аукцион смен идёт на нескольких направлениях. В СЗоВ их два — линия («Основа») и
# чат («Чат менеджер»); с задачи #124 к ним добавились две линии отдела Тез КЦ.
# Каждое направление — независимый прогон на общих таблицах: они разделены колонкой
# direction_mode ровно так же, как планы графиков (resource_saved_schedule_plans.
# direction_mode). У линии режим 'line' стоит по умолчанию, поэтому существующий
# аукцион миграцией не тронут.
SHIFT_AUCTION_MODE_LINE = 'line'
SHIFT_AUCTION_MODE_CHAT = 'chat'
# Тез КЦ (задача #124): «ТП линия» (техподдержка) и «ОП линия» (продажи). Нагрузка у
# отдела распределена не так, как в СЗоВ, и смены им не генерирует «Расчёт ресурсов»:
# руководитель загружает готовый график файлом, а каждая линия разыгрывает свои смены
# отдельным прогоном — у техподдержки и продаж разные люди и разная работа.
SHIFT_AUCTION_MODE_TEZ_TP = 'tez_tp'
SHIFT_AUCTION_MODE_TEZ_OP = 'tez_op'
# Отдел продаж (IC-1, #470): входящая линия «Основа ОП». Смены строит «Расчет ресурсов ·
# Основа ОП» тем же генератором, что у линии СЗоВ: одна смена в день, две ночи подряд
# нельзя. Запускают аукцион руководители отдела сами, как у СЗоВ (решение владельца
# 27.11.2026). С 30.11.2026 смену можно взять частью, кроме ночей «20*08» и «21*09»:
# их берут только целиком и, если так выбрано в настройках, только выбранные люди
# (SHIFT_AUCTION_PARTIAL_CLAIM_MODES, SHIFT_AUCTION_NIGHT_ACCESS_MODES).
SHIFT_AUCTION_MODE_OP_OSNOVA = 'op_osnova'
SHIFT_AUCTION_MODES = (
    SHIFT_AUCTION_MODE_LINE,
    SHIFT_AUCTION_MODE_CHAT,
    SHIFT_AUCTION_MODE_TEZ_TP,
    SHIFT_AUCTION_MODE_TEZ_OP,
    SHIFT_AUCTION_MODE_OP_OSNOVA,
)
# Тот же отбор направлений, что в resource_fte/chat.py, НО с границей отдела: в
# компании есть ещё «ТП чат» отдела Тез, и без dep.code его люди уехали бы в
# аукцион СЗоВ (см. direction-rename-detaches-operators — имена направлений дублируются).
SHIFT_AUCTION_CHAT_DIRECTION_PATTERN = '%чат%'
SHIFT_AUCTION_TEZ_DEPARTMENT_CODE = 'tez'
SHIFT_AUCTION_OP_DEPARTMENT_CODE = 'op'
# Отдел каждого прогона: граница, без которой одноимённые направления разных отделов
# смешались бы в одном аукционе.
SHIFT_AUCTION_MODE_DEPARTMENT_CODE = {
    SHIFT_AUCTION_MODE_LINE: SHIFT_AUCTION_DEPARTMENT_CODE,
    SHIFT_AUCTION_MODE_CHAT: SHIFT_AUCTION_DEPARTMENT_CODE,
    SHIFT_AUCTION_MODE_TEZ_TP: SHIFT_AUCTION_TEZ_DEPARTMENT_CODE,
    SHIFT_AUCTION_MODE_TEZ_OP: SHIFT_AUCTION_TEZ_DEPARTMENT_CODE,
    SHIFT_AUCTION_MODE_OP_OSNOVA: SHIFT_AUCTION_OP_DEPARTMENT_CODE,
}
# Точное имя направления у прогонов с одним направлением. У чата его нет: там
# шаблон SHIFT_AUCTION_CHAT_DIRECTION_PATTERN. «Основа ОП» — то же имя, по которому
# людей считает resource_fte/op_osnova.py (OP_DIRECTION_NAME): участники аукциона и штат
# расчёта обязаны совпадать.
SHIFT_AUCTION_MODE_DIRECTION_NAME = {
    SHIFT_AUCTION_MODE_LINE: SHIFT_AUCTION_DIRECTION_NAME,
    SHIFT_AUCTION_MODE_TEZ_TP: 'ТП линия',
    SHIFT_AUCTION_MODE_TEZ_OP: 'ОП линия',
    SHIFT_AUCTION_MODE_OP_OSNOVA: 'Основа ОП',
}
SHIFT_AUCTION_MODE_LABELS = {
    SHIFT_AUCTION_MODE_LINE: 'Линия',
    SHIFT_AUCTION_MODE_CHAT: 'Чат',
    SHIFT_AUCTION_MODE_TEZ_TP: 'ТП линия',
    SHIFT_AUCTION_MODE_TEZ_OP: 'ОП линия',
    SHIFT_AUCTION_MODE_OP_OSNOVA: 'Основа',
}
# Где смены прогона берутся из файла руководителя, а не из «Расчёта ресурсов».
SHIFT_AUCTION_UPLOAD_MODES = (SHIFT_AUCTION_MODE_TEZ_TP, SHIFT_AUCTION_MODE_TEZ_OP)
SHIFT_AUCTION_DEPARTMENT_LABELS = {
    SHIFT_AUCTION_DEPARTMENT_CODE: 'СЗоВ',
    SHIFT_AUCTION_TEZ_DEPARTMENT_CODE: 'Тез КЦ',
    SHIFT_AUCTION_OP_DEPARTMENT_CODE: 'Отдел продаж',
}
# Где день не запирается первой сменой: можно взять ещё смену в тот же день, если
# она не перекрывает уже взятое (недельная норма при этом действует). Чат — решение
# владельца 29.08.2026; Тез — 12.11.2026: клетку файла «11*15 18*20» выставляем
# двумя отдельными сменами, и взять обе должен мочь один человек.
SHIFT_AUCTION_SEVERAL_SHIFTS_PER_DAY_MODES = (
    SHIFT_AUCTION_MODE_CHAT,
    SHIFT_AUCTION_MODE_TEZ_TP,
    SHIFT_AUCTION_MODE_TEZ_OP,
)
# Ночные смены прогона: две такие подряд брать нельзя. В СЗоВ ночь — ровно «20*08»
# (решение владельца 29.08.2026). У Тез КЦ своя ночь — «21*09»: по графикам
# октября–ноября 2026 это самая частая смена техподдержки после утренней.
SHIFT_AUCTION_NIGHT_SHIFTS = {
    SHIFT_AUCTION_MODE_LINE: (('20:00', '08:00'),),
    SHIFT_AUCTION_MODE_CHAT: (('20:00', '08:00'),),
    SHIFT_AUCTION_MODE_TEZ_TP: (('20:00', '08:00'), ('21:00', '09:00')),
    SHIFT_AUCTION_MODE_TEZ_OP: (('20:00', '08:00'), ('21:00', '09:00')),
    # Ночи «Основы ОП» — «20*08» и «21*09»: обе есть в её шаблонах смен, и обе владелец
    # назвал ночными (30.11.2026).
    SHIFT_AUCTION_MODE_OP_OSNOVA: (('20:00', '08:00'), ('21:00', '09:00')),
}
# Где смену можно взять ЧАСТЬЮ прямо в ходе аукциона. Чат — правило 28.08.2026;
# «Основа ОП» — владелец 30.11.2026: «остальные смены можно брать частями во время
# аукциона». У линии СЗоВ и у Тез КЦ смена в ходе аукциона берётся только целиком.
SHIFT_AUCTION_PARTIAL_CLAIM_MODES = (
    SHIFT_AUCTION_MODE_CHAT,
    SHIFT_AUCTION_MODE_OP_OSNOVA,
)
# Где ночные смены прогона (SHIFT_AUCTION_NIGHT_SHIFTS) берут только целиком, а кто их
# берёт — решают настройки прогона: «Все участники» или «Только выбранные» со списком
# людей. «Основа ОП», владелец 30.11.2026: «ночные смены 20*08 и 21*09 нужно сделать
# чтобы их нельзя было взять по частям, только полная смена определенным людям, в
# настройках аукциона сделать такую возможность».
SHIFT_AUCTION_NIGHT_ACCESS_MODES = (SHIFT_AUCTION_MODE_OP_OSNOVA,)
# Настройки каждого направления — своя строка бывшей singleton-таблицы
# shift_auction_test_access. Строка линии остаётся первой, чат получает вторую.
SHIFT_AUCTION_SETTINGS_ROW_ID = {
    SHIFT_AUCTION_MODE_LINE: 1,
    SHIFT_AUCTION_MODE_CHAT: 2,
    SHIFT_AUCTION_MODE_TEZ_TP: 3,
    SHIFT_AUCTION_MODE_TEZ_OP: 4,
    SHIFT_AUCTION_MODE_OP_OSNOVA: 5,
}


def normalize_shift_auction_mode(value):
    """Направление аукциона из чего угодно: неизвестное значение — линия.

    Аукцион линии боевой, поэтому «не понял параметр» обязано означать именно его,
    а не отказ: иначе опечатка в запросе увела бы оператора в пустой чат-аукцион.
    """
    mode = _normalize_shift_auction_scope_value(value)
    return mode if mode in SHIFT_AUCTION_MODES else SHIFT_AUCTION_MODE_LINE


def shift_auction_settings_row_id(direction_mode):
    return SHIFT_AUCTION_SETTINGS_ROW_ID[normalize_shift_auction_mode(direction_mode)]


def shift_auction_direction_scope_sql(direction_mode, direction_alias='d', department_alias='dep'):
    """Условие «человек принадлежит направлению этого аукциона» + его параметры.

    Отдел берётся у прогона (СЗоВ или Тез КЦ), направление — точным именем, а у
    чата шаблоном. Возвращаем пару (SQL, params), чтобы ни один вызов не собирал
    условие строкой у себя.
    """
    mode = normalize_shift_auction_mode(direction_mode)
    department_code = SHIFT_AUCTION_MODE_DEPARTMENT_CODE[mode]
    department_clause = f"LOWER(BTRIM(COALESCE({department_alias}.code, ''))) = %s"
    if mode == SHIFT_AUCTION_MODE_CHAT:
        return (
            f"BTRIM(COALESCE({direction_alias}.name, '')) ILIKE %s AND {department_clause}",
            (SHIFT_AUCTION_CHAT_DIRECTION_PATTERN, department_code),
        )
    return (
        f"BTRIM(COALESCE({direction_alias}.name, '')) = %s AND {department_clause}",
        (SHIFT_AUCTION_MODE_DIRECTION_NAME[mode], department_code),
    )


def shift_auction_mode_matches_direction(direction_name, department_code):
    """Направление человека → режим аукциона, или None, если он вне аукциона вовсе."""
    name = _normalize_shift_auction_scope_value(direction_name)
    department = _normalize_shift_auction_scope_value(department_code)
    if not name:
        return None
    for mode in SHIFT_AUCTION_MODES:
        if department != _normalize_shift_auction_scope_value(SHIFT_AUCTION_MODE_DEPARTMENT_CODE[mode]):
            continue
        if mode == SHIFT_AUCTION_MODE_CHAT:
            if 'чат' in name:
                return mode
            continue
        if name == _normalize_shift_auction_scope_value(SHIFT_AUCTION_MODE_DIRECTION_NAME[mode]):
            return mode
    return None


def shift_auction_modes_for_departments(department_codes):
    """Прогоны аукциона, которые принадлежат этим отделам, в порядке SHIFT_AUCTION_MODES."""
    codes = {
        _normalize_shift_auction_scope_value(code)
        for code in (department_codes or ())
        if _normalize_shift_auction_scope_value(code)
    }
    return tuple(
        mode for mode in SHIFT_AUCTION_MODES
        if SHIFT_AUCTION_MODE_DEPARTMENT_CODE[mode] in codes
    )


def shift_auction_night_shifts(direction_mode):
    """Пары (начало, конец) ночных смен прогона — по ним действует «две ночи подряд нельзя»."""
    return SHIFT_AUCTION_NIGHT_SHIFTS[normalize_shift_auction_mode(direction_mode)]


def shift_auction_direction_rules(direction_mode):
    """Что экрану аукциона нужно знать о направлении: подпись, отдел и правила.

    Фронт не сравнивает режим со словом 'chat' у себя: правила приходят отсюда,
    поэтому новое направление не требует правок в каждом месте экрана.
    """
    mode = normalize_shift_auction_mode(direction_mode)
    return {
        "key": mode,
        "label": SHIFT_AUCTION_MODE_LABELS[mode],
        "department_code": SHIFT_AUCTION_MODE_DEPARTMENT_CODE[mode],
        "department_label": SHIFT_AUCTION_DEPARTMENT_LABELS.get(SHIFT_AUCTION_MODE_DEPARTMENT_CODE[mode], ''),
        "shift_source": "upload" if mode in SHIFT_AUCTION_UPLOAD_MODES else "plan",
        "partial_claims": mode in SHIFT_AUCTION_PARTIAL_CLAIM_MODES,
        "several_shifts_per_day": mode in SHIFT_AUCTION_SEVERAL_SHIFTS_PER_DAY_MODES,
        "night_shifts": [
            {"start": start, "end": end}
            for start, end in SHIFT_AUCTION_NIGHT_SHIFTS[mode]
        ],
        # Ночь только целиком, а брать её — всем участникам или выбранным (настройки).
        "night_shift_access": mode in SHIFT_AUCTION_NIGHT_ACCESS_MODES,
    }

# Отдел, чьи менеджеры считаются в обзвоне регионов (задача #159).
FRONT_OFFICE_DEPARTMENT_CODE = 'front_office'

# План прослушки журнала оценок — нижняя граница по отделу сотрудника. IC-363 (Ешан
# Алмас, 08.12.2026): в отделе продаж тому, кто в месяце работал (часы засчитаны),
# ставится не меньше 10 звонков, а формула больше — остаётся формула. Граница
# действует с декабря 2026: план прошлых месяцев уже был мерой работы СВ, и добор
# звонков на оценку в первые дни месяца не тянет закрытый месяц до новой нормы.
CALL_EVALUATION_MIN_CALLS_BY_DEPARTMENT = {'op': 10}
CALL_EVALUATION_MIN_CALLS_FROM_MONTH = '2026-12'

# Отделы, где статусы приезжают ПУШЕМ с телефона (iCORE Phone шлёт событие сразу,
# см. append_operator_status_event), а не выгрузкой по расписанию. Только у них
# таймлайн и соответствие имеет смысл показывать «живыми»: у Oktell забор идёт
# несколько раз в сутки, и дорисованный до «сейчас» хвост был бы выдумкой.
# Задача #330: владелец ограничил живой режим отделом Тез КЦ.
LIVE_STATUS_TRACK_DEPARTMENT_CODES = ('tez',)

# Открыт ли QR сессии СЕЙЧАС: флаг и срок. Срок (sensitive_data_unlocked_until) бывает только у сессии
# iCORE Phone оператора Тез КЦ — 72 часа на компьютере (phone_qr/keep.py); NULL — до конца сессии, как
# у всех остальных. Формула одна на замок (SENSITIVE_ACCESS_SQL в database.py), get_user_session и
# «Сессии»: разъехавшись, они показали бы «открыто» сессии, которую замок уже закрыл, и «Открыть доступ»
# в «Сессиях» отвечал бы «уже открыт». {t} — псевдоним таблицы с точкой («us.») или пусто.
SESSION_QR_OPEN_SQL = (
    "({t}sensitive_data_unlocked AND ({t}sensitive_data_unlocked_until IS NULL"
    " OR {t}sensitive_data_unlocked_until > (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')))"
)

PROXY_STATUS_VALUES = ('lost', 'returned_to_hr', 'not_received', 'on_hand')


def _normalize_shift_auction_scope_value(value):
    return re.sub(r'\s+', ' ', str(value or '').strip()).casefold()


def _is_shift_auction_operational_participant_row(row, direction_mode=SHIFT_AUCTION_MODE_LINE):
    """Строка участника «в строю» для ЭТОГО направления аукциона.

    Границу отдела проверяет запрос, который эти строки собрал (там есть dep.code),
    здесь остаётся направление из row[6] и рабочий статус.
    """
    if not row or len(row) <= 6:
        return False
    if _normalize_shift_auction_scope_value(row[3]) != SHIFT_AUCTION_ACTIVE_OPERATOR_STATUS:
        return False
    direction_name = _normalize_shift_auction_scope_value(row[6])
    mode = normalize_shift_auction_mode(direction_mode)
    if mode == SHIFT_AUCTION_MODE_CHAT:
        return 'чат' in direction_name
    return direction_name == _normalize_shift_auction_scope_value(SHIFT_AUCTION_MODE_DIRECTION_NAME[mode])


def _coerce_four_you_annotations(value):
    """JSONB may come back as a dict (psycopg2 auto-parse) or a str — normalise to dict."""
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}
PROXY_STATUS_LABELS = {
    'lost': 'Утерян',
    'returned_to_hr': 'Сдан в HR',
    'not_received': 'Не получал',
    'on_hand': 'На руках',
}


def normalize_proxy_status_value(value):
    if value is None:
        return None
    normalized = str(value).strip().lower()
    if not normalized:
        return None
    aliases = {
        'утерян': 'lost',
        'lost': 'lost',
        'сдан в hr': 'returned_to_hr',
        'сдан hr': 'returned_to_hr',
        'returned_to_hr': 'returned_to_hr',
        'returned': 'returned_to_hr',
        'не получал': 'not_received',
        'не получил': 'not_received',
        'not_received': 'not_received',
        'not received': 'not_received',
        'на руках': 'on_hand',
        'on_hand': 'on_hand',
        'on hand': 'on_hand',
    }
    normalized = aliases.get(normalized, normalized)
    if normalized not in PROXY_STATUS_VALUES:
        raise ValueError("Invalid proxy_status")
    return normalized


# SIP-номера и коды: цифры, буквы и служебные символы набора (*, #, +).
# Пробелы/скобки/дефисы из копипаста вычищаем — АТС их не принимает.
SIP_IDENTIFIER_RE = re.compile(r'^[A-Za-z0-9*#+._-]{1,64}$')


# База пароля может быть шаблоном: «Secret{номер}!» → «Secret1024!».
# Без плейсхолдера работает по-старому: база + номер.
SIP_PASSWORD_PLACEHOLDER_RE = re.compile(r'\{[^{}]*\}')


def build_sip_password(template, number) -> str:
    """Пароль SIP-аккаунта из базы/шаблона и номера."""
    template = str(template or '')
    number = str(number or '').strip()
    if not template or not number:
        return ''
    if SIP_PASSWORD_PLACEHOLDER_RE.search(template):
        return SIP_PASSWORD_PLACEHOLDER_RE.sub(number, template)
    return f'{template}{number}'


# Провайдер телефонии отдела. «asterisk» — локальная АТС: сервер и база пароля
# общие для отдела, логин = внутренний номер, пароль = база + номер, есть FOP2.
# «binotel» — облако Binotel: у каждого сотрудника свой сервер, свой непрозрачный
# логин и свой пароль, FOP2 нет вообще.
SIP_PROVIDERS = ('asterisk', 'binotel')
BINOTEL_CABINET_URL_DEFAULT = 'https://my.binotel.kz'
SIP_PROVIDER_DEFAULT = 'asterisk'


def normalize_sip_provider(value, default=SIP_PROVIDER_DEFAULT) -> str:
    """Провайдер из payload'а. Неизвестное значение — ошибка, а не тихий дефолт:
    молча съеденный «binotel» отдал бы тезовцам пароль «база + номер»."""
    if value is None or str(value).strip() == '':
        return default
    provider = str(value).strip().lower()
    if provider not in SIP_PROVIDERS:
        raise ValueError(f"Неизвестный провайдер телефонии: {value}")
    return provider


# Вход в FOP2 по умолчанию — у кого в user_sip_settings нет своего значения. Вход в FOP2 станции
# ставит номер во ВСЕ 46 очередей, а входящие из них берёт только «Основа»: «Поток» в «Исходе»,
# ЯР и верификаторы входящие отбивают, очередь звонит им впустую, и на табло потеря ложится на
# них. 07.12.2026: новая учётка «Потока» (6781) с первого входа стояла во всех входящих очередях до
# ручного выключения FOP2 — 11 «пропущенных» на ней. Решение владельца 07.12.2026: «FOP2 только у
# «Основы»». Своё значение сотрудника («Вход в FOP2» в «Настройках SIP») сильнее этого правила.
# Линия СЗоВ (модель 'operator') на той же станции с 12.2026: без входа в FOP2 номер не встанет в свои
# очереди 3101–3127. В чужие очереди его не пускает группа FOP2, вторым рубежом — сторож (pbx/routes.py).
SIP_FOP2_DEFAULT_GROUP_MODELS = ('op_osnova', 'operator')


def sip_fop2_default(group_model) -> bool:
    """Вход в FOP2 по умолчанию для модели расчёта группы сотрудника (groups.calculation_model_code)."""
    return str(group_model or '').strip().lower() in SIP_FOP2_DEFAULT_GROUP_MODELS


def sip_fop2_default_sql(column) -> str:
    """То же правило выражением SQL — для COALESCE(s.fop2_enabled, …): одно правило на базу и Python."""
    models = ', '.join("'%s'" % model for model in SIP_FOP2_DEFAULT_GROUP_MODELS)
    return "LOWER(COALESCE(%s, '')) IN (%s)" % (column, models)


SIP_FLAG_FALSE = ('', '0', 'false', 'no', 'off')


def parse_sip_flag(value, default=True) -> bool:
    """Булев флаг из payload'а: None = «не меняем», строку разбираем руками.

    Отдельно от текстовых полей, потому что str(False).strip() дал бы непустую
    строку 'False' — то есть «истину», и выключатель никогда бы не выключался.
    JSON присылает bool, multipart-форма — '0'/'1'.
    """
    if value is None:
        return bool(default)
    if isinstance(value, str):
        return value.strip().lower() not in SIP_FLAG_FALSE
    return bool(value)


# Автопринятие звонка: сколько секунд телефон показывает окно входящего до того,
# как ответить сам. Два — то, что просил заказчик: увидеть, кто звонит, оператор
# успевает, а отказаться уже не может. Потолок — чтобы опечатка не превратила
# настройку в «минуту окна без кнопок» у оператора на линии.
SIP_AUTO_ANSWER_DELAY_DEFAULT = 2
SIP_AUTO_ANSWER_DELAY_MAX = 30


def parse_sip_delay(value, default=SIP_AUTO_ANSWER_DELAY_DEFAULT) -> int:
    """Задержка автопринятия из payload'а, в секундах.

    Своя функция, а не parse_sip_flag: у числа другая семантика пустоты. Для
    флага '' — это «выключено», а здесь '' значит «оставить как было» (поле в
    форме просто не заполнили), тогда как '0' — осмысленное «отвечать сразу».
    Мусор тоже возвращает прежнее значение: сорванная валидация на фронте не
    повод молча выставить оператору ноль.
    """
    # Разбор один на двоих с parse_sip_delay_tri — две копии клампа и проверки
    # bool разъехались бы при первой же правке. Здесь только «сплющиваем»
    # третье состояние: в двухпозиционном разборе «как у отдела» смысла не имеет.
    parsed = parse_sip_delay_tri(value, default)
    return int(default if parsed is None else parsed)


# Третье состояние автопринятия — «как у отдела». Своим токеном, а не пустотой:
# None в payload'е уже занят под «поле не прислали, не меняем», а пустая строка
# у флага означает «выключено» (SIP_FLAG_FALSE). Без отдельного слова снять
# персональную настройку было бы нечем — она стала бы неснимаемой.
SIP_INHERIT_TOKEN = 'inherit'


def is_sip_inherit(value) -> bool:
    """Просят ли вернуть поле к настройке отдела."""
    return isinstance(value, str) and value.strip().lower() == SIP_INHERIT_TOKEN


def parse_sip_flag_tri(value, default=None):
    """Трёхпозиционный флаг: True / False / None («как у отдела»).

    None на входе — «поле не прислали», возвращаем прежнее значение; токен
    SIP_INHERIT_TOKEN — «наследовать», то есть NULL в базе.
    """
    if value is None:
        return default
    if is_sip_inherit(value):
        return None
    return parse_sip_flag(value, default if default is not None else False)


def parse_sip_delay_tri(value, default=None):
    """То же для задержки: число / None («как у отдела»).

    Пустая строка здесь по-прежнему «оставить как было», а не «наследовать»:
    поле в форме просто не заполнили, и молча снимать настройку из-за этого
    нельзя. Разбор свой, а не через parse_sip_delay: тот на мусоре возвращает
    ЧИСЛО по умолчанию, и унаследованное значение молча превратилось бы в
    персональные две секунды — то есть человек отцепился бы от настройки
    отдела из-за сорванной валидации на фронте.
    """
    if value is None:
        return default
    if is_sip_inherit(value):
        return None
    # bool — это тоже int в Python, поэтому проверка до попытки разбора:
    # auto_answer_delay: true не должно стать «1 секунда».
    if isinstance(value, bool):
        return default
    if isinstance(value, str) and value.strip() == '':
        return default
    try:
        seconds = int(float(value))
    except (TypeError, ValueError):
        return default
    return max(0, min(SIP_AUTO_ANSWER_DELAY_MAX, seconds))


def resolve_sip_auto_answer(personal, department) -> bool:
    """Эффективное автопринятие: персональное → отдела → выключено.

    Ярус отдела появился позже персонального, поэтому порядок именно такой:
    у кого стоит своё — тот общее не читает (решение владельца по задаче #309).
    """
    if personal is not None:
        return bool(personal)
    if department is not None:
        return bool(department)
    return False


def resolve_sip_auto_answer_delay(personal, department) -> int:
    """Эффективная задержка окна; наследуется отдельно от самого флага."""
    if personal is not None:
        return int(personal)
    if department is not None:
        return int(department)
    return int(SIP_AUTO_ANSWER_DELAY_DEFAULT)


# Автосброс исходящего без ответа (запрос владельца 11.10.2026): если абонент не
# взял трубку за столько гудков, телефон кладёт её сам, и звонок пишется как
# «Не поднял трубку». Ярус один — отдел, личного значения нет. NULL в строке
# отдела — «не задавали», и действует умолчание: сброс включён у всех сразу, так
# решил владелец. 0 — не сбрасывать. Гудок в СНГ — секунда тона и четыре тишины,
# отсюда пять секунд на гудок.
SIP_RING_TIMEOUT_RINGS_DEFAULT = 5
SIP_RING_SECONDS_PER_RING = 5
SIP_RING_TIMEOUT_RINGS_MAX = 20
# Обычный исходящий телефон считает от первого 180/183, и класть трубку надо в
# тишине после N-го гудка: он отзвучал к N·5−4 с, следующий начнётся на N·5 с.
# Берём N·5−3 — пять гудков дают 22 с, и это раньше шестого даже у гудка самого
# телефона (он повторяется раз в 4,5 с, шестой прозвучал бы на 22,5 с). Обзвону
# из телефона это вычитание не нужно: там отсчёт от момента, когда Binotel начал
# набирать водителя, и время — ровно N·5.
SIP_RING_TIMEOUT_LEAD_SEC = 3


def parse_sip_ring_timeout_rings(value, default=None):
    """Число гудков до автосброса из payload'а: число / None («по умолчанию»).

    В отличие от задержки автоприёма, пустая строка здесь — «по умолчанию»
    (NULL), а не «оставить как было»: так поле в карточке отдела и подписано
    («Пусто — 5»), и иначе вернуть отдел к умолчанию было бы нечем. «Поле не
    прислали» — это отсутствие ключа, его разбирает вызывающий. bool и мусор
    оставляют прежнее значение: сорванная валидация на фронте не повод молча
    выключить сброс целому отделу.
    """
    if value is None or is_sip_inherit(value):
        return None
    # bool — тоже int: ring_timeout_rings: true не должно стать «1 гудок».
    if isinstance(value, bool):
        return default
    if isinstance(value, str) and value.strip() == '':
        return None
    try:
        rings = int(float(value))
    except (TypeError, ValueError, OverflowError):
        # OverflowError — от Infinity: json.loads его пропускает, а 500 из-за
        # одного числа в форме был бы хуже, чем прежнее значение.
        return default
    return max(0, min(SIP_RING_TIMEOUT_RINGS_MAX, rings))


def resolve_sip_ring_timeout_rings(department) -> int:
    """Эффективное число гудков: значение отдела, не задано — умолчание.

    Потолок держим и здесь: значение, вписанное в базу руками, не должно уехать
    в телефон за пределами диапазона, который допускает форма.
    """
    if department is None:
        return int(SIP_RING_TIMEOUT_RINGS_DEFAULT)
    return max(0, min(SIP_RING_TIMEOUT_RINGS_MAX, int(department)))


def sip_ring_timeout_seconds(rings) -> int:
    """Секунды от первого 180/183 до автосброса обычного исходящего; 0 — не сбрасывать."""
    rings = int(rings or 0)
    if rings <= 0:
        return 0
    return rings * SIP_RING_SECONDS_PER_RING - SIP_RING_TIMEOUT_LEAD_SEC


# «Офлайн» за простой в «Исходе» у отдела продаж Тез КЦ (владелец 17.11.2026: «добавь возможность эту
# настройку менять» — и «выключить сейчас»). Ярус один — отдел Тез КЦ, личного значения нет; правило
# получает только его отдел продаж (bot_schedule2._icore_phone_idle_offline), телефон 3.22.57+.
# idle_offline_enabled: NULL — не задавали, и правило ВЫКЛЮЧЕНО; TRUE / FALSE — явно.
# idle_offline_sec: NULL — срок по умолчанию (3 минуты), иначе от минуты до часа.
SIP_IDLE_OFFLINE_SEC_DEFAULT = 180
SIP_IDLE_OFFLINE_SEC_MIN = 60
SIP_IDLE_OFFLINE_SEC_MAX = 3600


def parse_sip_idle_offline_enabled(value, default=None):
    """Выключатель «Офлайн» за простой из payload'а: True / False / None («не задано»).

    None на входе — «поле не прислали», возвращаем прежнее; токен SIP_INHERIT_TOKEN — «не задано»
    (NULL, то есть выключено). Мусор — ошибка, а не молчаливое значение: выключатель решает, уйдут
    ли люди в неоплачиваемый «Офлайн», и сорванная форма не должна его переключать.
    """
    if value is None:
        return default
    if is_sip_inherit(value):
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ('1', 'true', 'yes', 'on'):
        return True
    if text in ('0', 'false', 'no', 'off'):
        return False
    raise ValueError("«Офлайн» за простой: ожидается «включено» или «выключено»")


def parse_sip_idle_offline_sec(value, default=None):
    """Срок простоя в «Исходе» до «Офлайн» из payload'а, секунд: число / None («по умолчанию»).

    None — «поле не прислали», прежнее значение; пустая строка и токен SIP_INHERIT_TOKEN — «по
    умолчанию» (NULL). Целое вне SIP_IDLE_OFFLINE_SEC_MIN..MAX, дробь и мусор — ошибка: подрезать
    молча нельзя, срок решает, кого и когда выбросит из работы.
    """
    if value is None:
        return default
    if is_sip_inherit(value) or (isinstance(value, str) and value.strip() == ''):
        return None
    message = "Срок простоя в «Исходе» — от 1 до 60 минут"
    # bool — тоже int: idle_offline_sec: true не должно стать «1 секунда».
    if isinstance(value, bool):
        raise ValueError(message)
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        raise ValueError(message)
    if number != number or number in (float('inf'), float('-inf')) or number != int(number):
        raise ValueError(message)
    seconds = int(number)
    if seconds < SIP_IDLE_OFFLINE_SEC_MIN or seconds > SIP_IDLE_OFFLINE_SEC_MAX:
        raise ValueError(message)
    return seconds


def resolve_sip_idle_offline(enabled, seconds) -> dict:
    """Действующее правило отдела: {'enabled': bool, 'seconds': int}.

    Не задано — выключено и 3 минуты. Срок держим в пределах формы и здесь: значение, вписанное в
    базу руками, не должно уехать в телефон за её границами."""
    sec = SIP_IDLE_OFFLINE_SEC_DEFAULT if seconds is None else int(seconds)
    sec = max(SIP_IDLE_OFFLINE_SEC_MIN, min(SIP_IDLE_OFFLINE_SEC_MAX, sec))
    return {'enabled': enabled is True, 'seconds': sec}


def normalize_sip_identifier(value, field="SIP-номер"):
    """Нормализует SIP-номер/код: '' если пусто, иначе валидирует набор символов."""
    if value is None:
        return ""
    cleaned = re.sub(r'[\s()–—]', '', str(value))
    if not cleaned:
        return ""
    if not SIP_IDENTIFIER_RE.match(cleaned):
        raise ValueError(f"{field}: допустимы только цифры, латиница и символы * # + . _ -")
    return cleaned


def _invalidate_shift_auction_runtime_caches(include_participants=False, direction_mode=None):
    """Сбросить кеши аукциона. Без direction_mode — оба направления сразу.

    Точечный сброс нужен там, где направление известно: чат не должен ронять кеш
    линии на каждый свой клик. Общий сброс остаётся для мест, которые меняют данные
    сразу обоих прогонов (например, правки в карточках людей).
    """
    modes = (
        SHIFT_AUCTION_MODES
        if direction_mode is None
        else (normalize_shift_auction_mode(direction_mode),)
    )
    with SHIFT_AUCTION_SNAPSHOT_COMMON_CACHE_LOCK:
        for mode in modes:
            slot = _shift_auction_snapshot_cache_slot(mode)
            slot["key"] = None
            slot["expires_at"] = 0.0
            slot["value"] = None
    if include_participants:
        with SHIFT_AUCTION_PARTICIPANT_CACHE_LOCK:
            for mode in modes:
                slot = _shift_auction_participant_cache_slot(mode)
                slot["expires_at"] = 0.0
                slot["ids"] = frozenset()

ROLE_ALIASES = {
    'supervisor': 'sv',
    'superadmin': 'super_admin',
    'super-admin': 'super_admin',
    'super admin': 'super_admin'
}

# hr_manager / accounting_manager / marketing_manager — рядовые сотрудники
# отделов без линии (Бухгалтерия, HR, Маркетинг). Уровень тот же, что у
# оператора: они не на линии, но и не начальство.
# Уровень читает не только _has_min_role: wiki/access.py::expand_otp_roles
# раздаёт человеку все роли не выше его уровня, поэтому на десятке новые роли
# подпадают под уже написанные правила вики на 'operator'.
ROLE_HIERARCHY = {
    'operator': 10,
    'trainee': 10,
    'hr_manager': 10,
    'accounting_manager': 10,
    'marketing_manager': 10,
    'trainer': 20,
    'sv': 30,
    'admin': 40,
    'super_admin': 50
}

# Рядовые сотрудники отделов без линии (Бухгалтерия, HR, Маркетинг). Зеркалит
# BACK_OFFICE_EMPLOYEE_ROLE_BY_DEPARTMENT в src/utils/departmentViews.js и
# одноимённый набор в bot_schedule2.py.
#
# «Бэк-офис» в имени набора читается как «отдел без линии»: у Маркетинга, как у
# Бухгалтерии и HR, нет ни направлений, ни групп, ни телефонии, и рядовой его
# сотрудник заводится своей ролью, а не 'operator'. Имя оставлено прежним
# намеренно — набор сторожится дословными assertIn в тестах, и переименование
# стоило бы правки десятка мест ради одного слова.
BACK_OFFICE_EMPLOYEE_ROLES = frozenset({'hr_manager', 'accounting_manager', 'marketing_manager'})

# Отделы без собственной должности, где «Задачи» выданы рядовому — 'operator' или
# 'trainee' (TASK_EMPLOYEE_ROLES). IT — решение владельца 16.11.2026: «для IT
# открыть доступ к разделу задачи». Охват у такого рядового личный, как у
# бэк-офиса, и ему можно поручить задачу (_TASK_EMPLOYEE_SQL ниже).
# Роль у него та же строка, что у оператора линии, поэтому в раздел пускает
# гард по ОТДЕЛУ (_back_office_task_employee_role в bot_schedule2.py), а здесь
# отдел сверяет _TASK_EMPLOYEE_SQL: получатели, кандидаты на доску и состав
# исполнителей для проверки доступа. Зеркалит одноимённый набор в
# bot_schedule2.py и TASK_EMPLOYEE_DEPARTMENTS в src/utils/departmentViews.js.
TASK_EMPLOYEE_DEPARTMENT_CODES = frozenset({'it'})
TASK_EMPLOYEE_ROLES = frozenset({'operator', 'trainee'})

# Тот же допуск рядовому, но поимённо — человеку, а не всему отделу. Ключ — код
# отдела, внутри users.id; ФИО в публичный репозиторий не кладём. Действует, пока
# человек числится в этом отделе: переведут — исполнителем его здесь больше не
# предложат, как и раздел за ним не поедет. Охват и получатели — как у рядового
# IT (_TASK_EMPLOYEE_SQL ниже).
#   development 667 — решение владельца 24.11.2026 (сотрудник отдела разработки).
# Зеркалит одноимённый набор в bot_schedule2.py; совпадение держит
# tests/test_task_employee_user_grants.py.
TASK_EMPLOYEE_USER_GRANTS = {
    'development': frozenset({667}),
}

# Роли с ЛИЧНЫМ охватом задач: человек видит только то, где он сам постановщик,
# поручитель или исполнитель, и не принимает работу за других. Набор один на три
# места (_task_scope_filters, get_task_recipients, get_task_board_people) — до
# этого список ролей был переписан в каждом из них отдельно.
#
# Зеркалит _can_access_tasks в bot_schedule2.py: тот решает, пускать ли в раздел
# вообще, этот — что человек в разделе увидит. Разъедься они, раздел откроется и
# молча покажет ноль задач вместо отказа. Совпадение держит тест.
# 'operator' и 'trainee' здесь — ради рядового IT: оператора линии гард в раздел
# не пускает, и с этой ролью сюда доходит только рядовой из
# TASK_EMPLOYEE_DEPARTMENT_CODES.
TASK_PERSONAL_SCOPE_ROLES = frozenset({'sv', 'trainer'}) | BACK_OFFICE_EMPLOYEE_ROLES | TASK_EMPLOYEE_ROLES

# Кого вообще можно поставить исполнителем задачи. Рядовой бэк-офиса здесь не
# ради своей доски, а чтобы задачу можно было поручить ЕМУ: без этой строки
# кадровик не появлялся бы в выпадашке ни у главы отдела, ни у админа, и раздел
# держал бы у него только то, что он завёл сам.
TASK_RECIPIENT_ROLES = ('super_admin', 'admin', 'sv', *sorted(BACK_OFFICE_EMPLOYEE_ROLES))
# Значения — константы модуля, а не пользовательский ввод: подставляются в SQL
# как литералы, отдельными плейсхолдерами их не сделать (список ролей меняет
# длину, а параметры этого запроса считаются по позициям).
_TASK_RECIPIENT_ROLES_SQL = ", ".join(f"'{role}'" for role in TASK_RECIPIENT_ROLES)
# «u — рядовой отдела из TASK_EMPLOYEE_DEPARTMENT_CODES или выданный поимённо
# (TASK_EMPLOYEE_USER_GRANTS)» — по РОЛИ И ОТДЕЛУ сразу: роль у него та же, что у
# оператора линии, которому задачи не поручают. Стоит в получателях задач, в
# кандидатах на доску и в составе исполнителей (_task_assignee_scope_tx). Тоже
# литерал из констант модуля (id — числами через int); в выборке, куда он
# подставляется, departments присоединена как d. Код отдела — как его читает
# гард: без регистра и пробелов по краям.
_TASK_EMPLOYEE_SQL = (
    "(u.role IN (" + ", ".join(f"'{role}'" for role in sorted(TASK_EMPLOYEE_ROLES)) + ")"
    " AND (LOWER(BTRIM(d.code)) IN ("
    + ", ".join(f"'{code}'" for code in sorted(TASK_EMPLOYEE_DEPARTMENT_CODES)) + ")"
    + "".join(
        f" OR (LOWER(BTRIM(d.code)) = '{code}' AND u.id IN ("
        + ", ".join(str(int(user_id)) for user_id in sorted(user_ids)) + "))"
        for code, user_ids in sorted(TASK_EMPLOYEE_USER_GRANTS.items()) if user_ids
    )
    + "))"
)

# Отделы, которым задачу ставит ЛЮБОЙ отдел, а не только свой: граница «админы +
# свой отдел» в списке исполнителей (get_task_recipients) их людей не отсекает.
# IT — решение владельца 23.11.2026: HR не мог поставить задачу специалисту
# Helpdesk; открыто всем отделам — IT служба поддержки для всех. Кого из отдела
# можно выбрать, решают прежние правила ролей (TASK_RECIPIENT_ROLES и
# _TASK_EMPLOYEE_SQL) — набор снимает только границу отдела. Что исполнитель
# увидит и кто примет работу, не меняется: задачу принимает поставивший.
# Литерал из констант модуля; departments в выборке присоединена как d.
TASK_OPEN_ASSIGNEE_DEPARTMENT_CODES = frozenset({'it'})
_TASK_OPEN_ASSIGNEE_SQL = (
    "LOWER(BTRIM(d.code)) IN ("
    + ", ".join(f"'{code}'" for code in sorted(TASK_OPEN_ASSIGNEE_DEPARTMENT_CODES)) + ")"
)

# «u — человек, которому открыт раздел «Задачи»» в SQL: роли получателей задач и
# тренер, рядовой IT и выданные поимённо (_TASK_EMPLOYEE_SQL), главы активных
# отделов — те же ветки, что у _can_access_tasks в bot_schedule2.py (отдел
# рядового бэк-офиса здесь не сверяется: его роль и так заводится только в своём
# отделе). Только из этих людей — состав досок и наблюдатели задач (владелец
# 01.12.2026: доска раздел не открывает, наблюдатель — любой, у кого раздел есть);
# тот же список видит окно «Доски» и форма. Литерал из констант модуля;
# departments в выборке присоединена как d, пользователь — как u.
_TASK_SECTION_PEOPLE_SQL = (
    "(COALESCE(u.status, 'working') <> 'fired'"
    f" AND (u.role IN ({_TASK_RECIPIENT_ROLES_SQL}, 'trainer')"
    f" OR {_TASK_EMPLOYEE_SQL}"
    " OR EXISTS (SELECT 1 FROM departments task_head_d"
    " WHERE task_head_d.head_user_id = u.id AND task_head_d.is_active)))"
)

# Отделы, где участник доски не видит задачи своего руководителя, к которым сам не
# причастен. Решение владельца 19.11.2026 для маркетинга: «подчинённые не должны
# видеть задачи своего руководителя, если не имеют к ним отношения». Все сотрудники
# маркетинга — «Участники» доски MKT, участник видит всю доску
# (_TASK_PROJECT_MEMBER_SQL в database.py), а глава отдела ведёт на ней и свои
# задачи — условия сотрудников, KPI на следующий год.
#   Руководитель — глава отдела смотрящего (departments.head_user_id) и
#     «Руководитель» из его карточки (users.supervisor_id).
#   Задача руководителя — где он постановщик, поручитель или любой из исполнителей:
#     владелец выбрал прятать и задачи, которые руководитель дал коллегам, а не
#     только те, что делает сам.
#   Отношение к задаче — смотрящий её постановщик, поручитель, исполнитель или
#     наблюдатель. Эти пути стоят в охвате рядом, через OR, и правило их не трогает:
#     оно режет только «участник доски видит всё».
# Новый отдел — код в этом наборе; смысл SQL — tests/test_task_manager_private_postgres.py.
TASK_MANAGER_PRIVATE_DEPARTMENT_CODES = frozenset({'marketing'})
# «t — задача руководителя смотрящего, и смотрящий — из отдела набора». Смотрящий —
# task_pm_me.user_id внешнего _TASK_PROJECT_MEMBER_SQL: подзапрос коррелированный,
# своих плейсхолдеров у него нет, и вызывающие (охват списка и чтение карточки по
# ссылке) не меняются. Глава отдела сам себе не руководитель (task_boss.id <>
# смотрящий): свои задачи он и так видит участником, но фрагмент не должен на это
# опираться — он значит «чужой руководитель» сам по себе. Исполнитель — и по колонке
# assigned_to, и по составу task_assignees: колонка закрывает окно деплоя, как в
# _TASK_ASSIGNEE_EXISTS_SQL. Код отдела — без регистра и пробелов по краям, как
# в _TASK_EMPLOYEE_SQL.
_TASK_MANAGER_PRIVATE_SQL = (
    "EXISTS (SELECT 1 FROM users task_boss_viewer"
    " JOIN departments task_boss_dept ON task_boss_dept.id = task_boss_viewer.department_id"
    " JOIN users task_boss"
    " ON task_boss.id IN (task_boss_dept.head_user_id, task_boss_viewer.supervisor_id)"
    " AND task_boss.id <> task_boss_viewer.id"
    " WHERE task_boss_viewer.id = task_pm_me.user_id"
    " AND LOWER(BTRIM(task_boss_dept.code)) IN ("
    + ", ".join(f"'{code}'" for code in sorted(TASK_MANAGER_PRIVATE_DEPARTMENT_CODES)) + ")"
    " AND (t.created_by = task_boss.id OR t.requested_by_id = task_boss.id"
    " OR t.assigned_to = task_boss.id"
    " OR EXISTS (SELECT 1 FROM task_assignees task_boss_ta"
    " WHERE task_boss_ta.task_id = t.id AND task_boss_ta.user_id = task_boss.id)))"
)

# «t — задача доски, которую смотрящий ведёт как руководитель»: глава отдела, к
# которому привязана доска (task_projects.PROJECT_LEAD_SQL), видит все её задачи,
# даже если сам не в составе (владелец 01.12.2026: «руководитель отдела должна видеть
# все задачи по своему проекту… а уже сотрудники ниже видят не все»). Как и путь
# исполнителя доски (_TASK_PROJECT_MEMBER_SQL в database.py), это чтение: действовать
# с чужой задачей по-прежнему решают участие в ней и роль (_task_actor_tx).
# Правило маркетинга (_TASK_MANAGER_PRIVATE_SQL) сюда не идёт: оно прячет задачи
# руководителя от подчинённых, а руководитель здесь сам смотрящий. Один плейсхолдер —
# id смотрящего; задача в выборке — t, доска внутри — p (её ждёт PROJECT_LEAD_SQL).
_TASK_PROJECT_LEAD_SQL = (
    "EXISTS (SELECT 1 FROM task_projects p"
    " WHERE p.id = t.project_id AND " + task_projects.PROJECT_LEAD_SQL + " = %s)"
)

# «t — задача с личной доски подчинённого смотрящего» (IC-8, ТЗ §05–§06: руководитель
# видит личные доски подчинённых). Руководитель в здешнем формате — тот же, что в
# правиле маркетинга (_TASK_MANAGER_PRIVATE_SQL): глава отдела владельца доски (отдел
# активен) и «Руководитель» из его карточки (users.supervisor_id). Свою доску смотрящий
# видит и так — участником. Только чтение, как у руководителя доски: действовать решают
# участие в задаче и роль (_task_actor_tx). Один плейсхолдер — id смотрящего.
_TASK_PERSONAL_LEAD_SQL = (
    "EXISTS (SELECT 1 FROM task_projects task_pb"
    " JOIN users task_pb_owner ON task_pb_owner.id = task_pb.owner_user_id"
    " JOIN users task_pb_viewer ON task_pb_viewer.id = %s"
    " LEFT JOIN departments task_pb_dept ON task_pb_dept.id = task_pb_owner.department_id"
    " WHERE task_pb.id = t.project_id AND task_pb.board_type = 'personal'"
    " AND task_pb_owner.id <> task_pb_viewer.id"
    " AND ((task_pb_dept.is_active AND task_pb_dept.head_user_id = task_pb_viewer.id)"
    " OR task_pb_owner.supervisor_id = task_pb_viewer.id))"
)

# «t — задача сотрудника смотрящего на любой доске» (IC-8, ТЗ §06 и сценарий 04:
# «подчинённый ставит внешнюю задачу — руководитель автоматически видит её, не весь
# внешний проект»; владелец 14.12.2026: «да» — открыть руководителю задачи его людей на
# чужих досках только для просмотра). Руководитель — тот же, что у личных досок
# (_TASK_PERSONAL_LEAD_SQL): глава активного отдела сотрудника и «Руководитель» из его
# карточки (users.supervisor_id), один уровень. Задача сотрудника — где он постановщик,
# поручитель или любой из исполнителей; наблюдение задачу руководителю не открывает
# (ТЗ §06: «наблюдение само по себе не должно транзитивно раскрывать задачу всем
# руководителям наблюдателя»). Только чтение: действовать решают участие и роль, и путь
# в праве на действия не участвует (_task_actor_tx). Сотрудник находится по задаче —
# три поиска по ключу users и короткий список её исполнителей, без перебора людей.
# Плейсхолдеры: id смотрящего дважды; задача — t.
_TASK_SUBORDINATE_SQL = (
    "(EXISTS (SELECT 1 FROM users task_sub"
    " JOIN users task_sub_boss ON task_sub_boss.id = %s"
    " LEFT JOIN departments task_sub_dept ON task_sub_dept.id = task_sub.department_id"
    " WHERE task_sub.id IN (t.created_by, t.requested_by_id, t.assigned_to)"
    " AND task_sub.id <> task_sub_boss.id"
    " AND ((task_sub_dept.is_active AND task_sub_dept.head_user_id = task_sub_boss.id)"
    " OR task_sub.supervisor_id = task_sub_boss.id))"
    " OR EXISTS (SELECT 1 FROM task_assignees task_sub_ta"
    " JOIN users task_sub ON task_sub.id = task_sub_ta.user_id"
    " JOIN users task_sub_boss ON task_sub_boss.id = %s"
    " LEFT JOIN departments task_sub_dept ON task_sub_dept.id = task_sub.department_id"
    " WHERE task_sub_ta.task_id = t.id AND task_sub.id <> task_sub_boss.id"
    " AND ((task_sub_dept.is_active AND task_sub_dept.head_user_id = task_sub_boss.id)"
    " OR task_sub.supervisor_id = task_sub_boss.id)))"
)

# «t — задача с личной доски человека выбранного проекта»: фильтр «Личные доски» под
# доской проекта (владелец 07.12.2026: «суперадмин выбирает проект и хочет по данному
# проекту увидеть фильтр личные доски»). Люди проекта — его состав (исполнители и
# участники, кроме уволенных) и руководитель доски. Кому из них чья доска видна, решает
# охват (руководители по иерархии и суперадмин) — фрагмент только сужает до проекта.
# Плейсхолдеры: id проекта дважды; задача — t.
_TASK_PROJECT_PEOPLE_PERSONAL_SQL = (
    "EXISTS (SELECT 1 FROM task_projects task_ppb"
    " WHERE task_ppb.id = t.project_id AND task_ppb.board_type = 'personal'"
    " AND (EXISTS (SELECT 1 FROM task_project_members task_ppm"
    " JOIN users task_ppu ON task_ppu.id = task_ppm.user_id"
    " WHERE task_ppm.project_id = %s AND task_ppm.user_id = task_ppb.owner_user_id"
    " AND COALESCE(task_ppu.status, 'working') <> 'fired')"
    " OR task_ppb.owner_user_id = (SELECT " + task_projects.PROJECT_LEAD_SQL
    + " FROM task_projects p WHERE p.id = %s)))"
)

# Типы задачи («Тип» в форме). Один список на CHECK, создание, правку и фильтр
# списка: до «Продакшна» он был переписан литералом в четырёх местах, и новый
# тип пришлось бы не забыть ни в одном. Продакшн — задача #354, бриф к нему
# проверяет task_production.
TASK_TAG_CODES = ('task', 'problem', 'suggestion', task_production.PRODUCTION_TAG)

CALCULATION_MODEL_OPERATOR = 'operator'
CALCULATION_MODEL_CHAT_MANAGER = 'chat_manager'
# Модели отдела TEZ (направления «Оператор Линия TEZ» и «Оператор ОП TEZ»).
# Часы обеих моделей считаются из посегментной выгрузки статусов TEZ
# (active/work in crm = работа, break in work = перерыв, inactive = игнор),
# поэтому они делят один статус-профиль (_status_profile_for_calculation_model).
CALCULATION_MODEL_TEZ_LINE = 'tez_line'
CALCULATION_MODEL_TEZ_OP = 'tez_op'
CALCULATION_MODEL_TEZ_CODES = {CALCULATION_MODEL_TEZ_LINE, CALCULATION_MODEL_TEZ_OP}
# Модели отдела продаж (ОП): по одной модели на направление отдела
# («Верификатор», «Яндекс Регистрация», «Основа ОП», «Поток»). Показатели на
# экране учёта часов — в CALCULATION_MODEL_METRICS. Часы считаются по
# операторскому статус-профилю (default-ветка _status_profile_for_calculation_model).
CALCULATION_MODEL_OP_VERIFICATOR = 'op_verificator'
CALCULATION_MODEL_OP_YANDEX_REG = 'op_yandex_reg'
CALCULATION_MODEL_OP_OSNOVA = 'op_osnova'
CALCULATION_MODEL_OP_POTOK = 'op_potok'
CALCULATION_MODEL_OP_SALES_CODES = {
    CALCULATION_MODEL_OP_VERIFICATOR,
    CALCULATION_MODEL_OP_YANDEX_REG,
    CALCULATION_MODEL_OP_OSNOVA,
    CALCULATION_MODEL_OP_POTOK,
}
# Звонковые направления ОП: их звонки — в «Касаниях» (своя АТС отдела), оттуда же
# «Звонки» учёта часов (cdr/hours_calls.py держит тот же набор). Верификатор — чаты Syntony.
CALCULATION_MODEL_OP_CALL_CODES = {
    CALCULATION_MODEL_OP_YANDEX_REG,
    CALCULATION_MODEL_OP_OSNOVA,
    CALCULATION_MODEL_OP_POTOK,
}
CALCULATION_MODEL_ALLOWED = {
    CALCULATION_MODEL_OPERATOR,
    CALCULATION_MODEL_CHAT_MANAGER,
    CALCULATION_MODEL_TEZ_LINE,
    CALCULATION_MODEL_TEZ_OP
} | CALCULATION_MODEL_OP_SALES_CODES
CALCULATION_MODEL_DESCRIPTIONS = {
    CALCULATION_MODEL_OPERATOR: {
        'code': CALCULATION_MODEL_OPERATOR,
        'name': 'Операторская модель',
        'description': 'Звонковая модель: рабочие часы по операторским статусам, звонки в час, качество, стандартная формула зарплаты.'
    },
    CALCULATION_MODEL_CHAT_MANAGER: {
        'code': CALCULATION_MODEL_CHAT_MANAGER,
        'name': 'Модель чат-менеджера',
        'description': 'Чат-модель: рабочие часы по Chat2Desk-статусам, чаты в час, средняя оценка, время ответа, формула зарплаты чат-менеджера.'
    },
    CALCULATION_MODEL_TEZ_LINE: {
        'code': CALCULATION_MODEL_TEZ_LINE,
        'name': 'TEZ — Линия (тех поддержка)',
        'description': 'TEZ-модель «Линия/ТП»: рабочие часы по выгрузке статусов TEZ (active/work in crm), качество, надбавка за стаж.'
    },
    CALCULATION_MODEL_TEZ_OP: {
        'code': CALCULATION_MODEL_TEZ_OP,
        'name': 'TEZ — ОП',
        'description': 'TEZ-модель «ОП»: рабочие часы по выгрузке статусов TEZ, качество и месячный план (% выполнения по сделкам).'
    },
    CALCULATION_MODEL_OP_VERIFICATOR: {
        'code': CALCULATION_MODEL_OP_VERIFICATOR,
        'name': 'ОП — Верификатор',
        'description': 'Модель направления «Верификатор» отдела продаж: рабочие часы и перерывы по статусам, чаты Syntony, тренинги и активности, бонусы и штрафы (опоздания).'
    },
    CALCULATION_MODEL_OP_YANDEX_REG: {
        'code': CALCULATION_MODEL_OP_YANDEX_REG,
        'name': 'ОП — Яндекс Регистрация',
        'description': 'Модель направления «Яндекс Регистрация» отдела продаж: рабочие часы и перерывы по статусам, звонки из «Касаний», эффективность, тренинги и активности, бонусы и штрафы (опоздания).'
    },
    CALCULATION_MODEL_OP_OSNOVA: {
        'code': CALCULATION_MODEL_OP_OSNOVA,
        'name': 'ОП — Основа',
        'description': 'Модель направления «Основа ОП» отдела продаж: рабочие часы и перерывы по статусам, звонки из «Касаний», эффективность, тренинги и активности, бонусы и штрафы (опоздания).'
    },
    CALCULATION_MODEL_OP_POTOK: {
        'code': CALCULATION_MODEL_OP_POTOK,
        'name': 'ОП — Поток',
        'description': 'Модель направления «Поток» отдела продаж: рабочие часы и перерывы по статусам, звонки из «Касаний», эффективность, тренинги и активности, бонусы и штрафы (опоздания).'
    }
}


def normalize_role_value(role_value: Optional[str]) -> str:
    role_norm = str(role_value or '').strip().lower()
    return ROLE_ALIASES.get(role_norm, role_norm)


def role_has_min(role_value: Optional[str], required_role: str) -> bool:
    role_level = int(ROLE_HIERARCHY.get(normalize_role_value(role_value), 0))
    required_level = int(ROLE_HIERARCHY.get(normalize_role_value(required_role), 0))
    if required_level <= 0:
        return False
    return role_level >= required_level


def role_is_any(role_value: Optional[str], allowed_roles: List[str]) -> bool:
    role_norm = normalize_role_value(role_value)
    if not role_norm:
        return False
    allowed = {normalize_role_value(item) for item in (allowed_roles or [])}
    return role_norm in allowed


def _normalize_direction_name_key(direction_name: Optional[str]) -> str:
    return ' '.join(str(direction_name or '').strip().lower().split())


def normalize_calculation_model_code(model_code: Optional[str], direction_name: Optional[str] = None) -> str:
    code = str(model_code or '').strip().lower()
    if code in CALCULATION_MODEL_ALLOWED:
        return code
    return CALCULATION_MODEL_OPERATOR


def get_calculation_model_catalog() -> List[Dict[str, str]]:
    return [
        dict(CALCULATION_MODEL_DESCRIPTIONS[CALCULATION_MODEL_OPERATOR]),
        dict(CALCULATION_MODEL_DESCRIPTIONS[CALCULATION_MODEL_CHAT_MANAGER]),
        dict(CALCULATION_MODEL_DESCRIPTIONS[CALCULATION_MODEL_TEZ_LINE]),
        dict(CALCULATION_MODEL_DESCRIPTIONS[CALCULATION_MODEL_TEZ_OP]),
        dict(CALCULATION_MODEL_DESCRIPTIONS[CALCULATION_MODEL_OP_VERIFICATOR]),
        dict(CALCULATION_MODEL_DESCRIPTIONS[CALCULATION_MODEL_OP_YANDEX_REG]),
        dict(CALCULATION_MODEL_DESCRIPTIONS[CALCULATION_MODEL_OP_OSNOVA]),
        dict(CALCULATION_MODEL_DESCRIPTIONS[CALCULATION_MODEL_OP_POTOK]),
    ]


# ──────────────────────────────────────────────────────────────────────────
# РЕЕСТР МЕТРИК НА МОДЕЛЬ РАСЧЁТА.
# Декларативное описание метрик каждой модели: что показывать в учёте часов и
# отчётах и как метрика заполняется. Добавление новой модели/метрики = запись
# здесь, без правок веток рендера в коде.
#   fill='manual'   — заполняется руками в учёте часов (редактируемая ячейка);
#   fill='import'   — подтягивается импортом/из источника (только чтение);
#   fill='computed' — считается формулой (только чтение).
#   store           — куда сохраняется значение: колонка таблицы
#                     ('daily_hours.work_time'), отдельная таблица
#                     ('daily_bonuses') или ключ в daily_hours.extra_metrics
#                     ('daily_hours.extra_metrics.<key>') для новых метрик без
#                     выделенной колонки.
#   tab             — ключ группировки/вкладки на экране учёта часов.
# ──────────────────────────────────────────────────────────────────────────
def _calc_metric(key, label, unit='', fill='manual', store=None, tab=None):
    return {
        'key': key,
        'label': label,
        'unit': unit,
        'fill': fill,
        'store': store,
        'tab': tab or key,
    }


# Общие метрики, одинаковые для всех моделей (часы/тренинги/штрафы/бонусы).
_CALC_METRICS_HEAD = [
    _calc_metric('work_time', 'Отработанные часы', 'ч', 'manual', 'daily_hours.work_time'),
    _calc_metric('break_time', 'Перерыв', 'ч', 'manual', 'daily_hours.break_time'),
]
_CALC_METRICS_TAIL = [
    _calc_metric('trainings', 'Тренинги', '', 'manual', 'daily_hours.training_time'),
    _calc_metric('technical_issues', 'Тех причины', 'ч', 'manual', 'daily_hours.technical_reason_minutes'),
    _calc_metric('offline_activity', 'Офлайн активность', 'ч', 'manual', 'operator_offline_activities'),
    _calc_metric('no_phone', 'Без телефона', 'ч', 'manual', 'daily_hours.no_phone_minutes'),
    _calc_metric('bonuses', 'Бонусы', '₸', 'manual', 'daily_bonuses'),
    _calc_metric('fines', 'Штрафы', '₸', 'manual', 'daily_fines'),
]
# Модели направлений ОП. Владелец 15.12.2026 (до этого у ОП были только часы и штрафы):
# «в учете часов ОП именно по их группам сделать такие же статы по типу на скриншоте» —
# на скриншоте «Работа / Показатели / Активности / Деньги» операторской модели. Звонковым
# направлениям — тот же набор, что у оператора: звонки — из «Касаний» (cdr/hours_calls.py),
# эффективность — разговор по статусам телефона. Верификатору вместо звонков — чаты Syntony
# (syntony_chats/verifier_chats.py): эффективность по разговору у чата пуста, как у чатника.
_CALC_METRICS_OP_CALLS = _CALC_METRICS_HEAD + [
    _calc_metric('calls', 'Звонки', '', 'import', 'daily_hours.calls'),
    _calc_metric('efficiency', 'Эффективность', 'ч', 'computed', 'daily_hours.efficiency'),
] + _CALC_METRICS_TAIL
_CALC_METRICS_OP_CHATS = _CALC_METRICS_HEAD + [
    _calc_metric('chats', 'Чаты', '', 'import', 'daily_hours.extra_metrics.chats'),
] + _CALC_METRICS_TAIL

CALCULATION_MODEL_METRICS = {
    CALCULATION_MODEL_OPERATOR: _CALC_METRICS_HEAD + [
        _calc_metric('calls', 'Звонки', '', 'import', 'daily_hours.calls'),
        _calc_metric('efficiency', 'Эффективность', 'ч', 'computed', 'daily_hours.efficiency'),
        _calc_metric('talk_time', 'Время в разговоре', 'ч', 'import', 'daily_hours.talk_time'),
    ] + _CALC_METRICS_TAIL,
    CALCULATION_MODEL_CHAT_MANAGER: _CALC_METRICS_HEAD + [
        _calc_metric('chats', 'Чаты', '', 'import', 'chat_manager_daily_metrics.chats_count'),
        _calc_metric('avg_score', 'Средняя оценка', 'балл', 'import', 'chat_manager_daily_metrics.avg_score'),
        _calc_metric('response_time', 'Время ответа', 'сек', 'import', 'chat_manager_daily_metrics.avg_response_time_seconds'),
        _calc_metric('transfers', 'Переводы чатов', '', 'import', 'chat_manager_daily_metrics.transfer_chat_count'),
    ] + _CALC_METRICS_TAIL,
    # TEZ-модели: часы/перерыв считаются авто из выгрузки статусов TEZ
    # (active+work in crm = работа, break in work = перерыв), остальное — общий хвост.
    CALCULATION_MODEL_TEZ_LINE: _CALC_METRICS_HEAD + _CALC_METRICS_TAIL,
    CALCULATION_MODEL_TEZ_OP: _CALC_METRICS_HEAD + [
        _calc_metric('calls', 'Звонки', '', 'import', 'daily_hours.calls'),
        _calc_metric('dial_time', 'Время набора', 'ч', 'import', 'daily_hours.extra_metrics.dial_time'),
        _calc_metric('talk_time', 'В разговоре', 'ч', 'import', 'daily_hours.extra_metrics.talk_time'),
        _calc_metric('chats', 'Чаты', '', 'import', 'daily_hours.extra_metrics.chats'),
        _calc_metric('tez_successes', 'Успешки', 'шт', 'computed', 'tez_lead_successes'),
    ] + _CALC_METRICS_TAIL,
    # Модели направлений ОП. Состав вкладок учёта часов фронт берёт из этого
    # реестра, поэтому новая метрика = новая строка здесь.
    CALCULATION_MODEL_OP_VERIFICATOR: list(_CALC_METRICS_OP_CHATS),
    CALCULATION_MODEL_OP_YANDEX_REG: list(_CALC_METRICS_OP_CALLS),
    CALCULATION_MODEL_OP_OSNOVA: list(_CALC_METRICS_OP_CALLS),
    CALCULATION_MODEL_OP_POTOK: list(_CALC_METRICS_OP_CALLS),
}


def get_calculation_model_metrics(model_code: Optional[str] = None) -> List[Dict[str, Any]]:
    """Список метрик для модели расчёта (копии, безопасно мутировать у вызывающего)."""
    code = normalize_calculation_model_code(model_code)
    metrics = CALCULATION_MODEL_METRICS.get(code, CALCULATION_MODEL_METRICS[CALCULATION_MODEL_OPERATOR])
    return [dict(m) for m in metrics]

# Вставьте/адаптируйте этот helper в ваш модуль
def _normalize_phone(phone: Optional[str]) -> Optional[str]:
    if not phone:
        return None
    digits = re.sub(r'\D', '', str(phone))
    if not digits:
        return None
    # Оставим, например, последние 10-11 цифр (зависит от вашей логики)
    return digits


_CALL_END_PARTIES = frozenset({'operator', 'client', 'system', 'transfer', 'unknown'})


def _normalize_call_end_party(value: Optional[str]) -> Optional[str]:
    """Return the canonical call-ending party stored by the evaluation journal."""
    if value is None:
        return None
    normalized = str(value).strip().lower()
    if not normalized:
        return None
    return normalized if normalized in _CALL_END_PARTIES else 'unknown'


def _parse_datetime_raw(dt_str: Optional[str]) -> Optional[datetime]:
    if not dt_str:
        return None
    # ожидаемый формат 'dd.mm.yyyy hh:mm:ss'
    formats = ['%d.%m.%Y %H:%M:%S', '%d.%m.%Y %H:%M']  # запасные форматы
    for fmt in formats:
        try:
            # возвращаем timezone-naive datetime; при вставке используем AT TIME ZONE 'Asia/Almaty' или локаль
            return datetime.strptime(dt_str, fmt)
        except Exception:
            continue
    return None

def _time_to_minutes(time_str: str) -> int:
    """Преобразует время в формате 'HH:MM' в минуты от начала дня."""
    try:
        parts = time_str.split(':')
        hours = int(parts[0])
        minutes = int(parts[1]) if len(parts) > 1 else 0
        return hours * 60 + minutes
    except (ValueError, AttributeError):
        return 0

def _minutes_to_time(minutes: int) -> str:
    """Преобразует минуты от начала дня в формат 'HH:MM'."""
    minutes = minutes % (24 * 60)  # нормализация для смен через полночь
    hours = minutes // 60
    mins = minutes % 60
    return f"{hours:02d}:{mins:02d}"

WORK_SHIFT_TYPE_REGULAR = 'regular'
WORK_SHIFT_TYPE_OFFICE_PRACTICE = 'office_practice'
WORK_SHIFT_TYPE_PHONE_SHIFT = 'phone_shift'
WORK_SHIFT_OFFICE_PRACTICE_OFFLINE_COMMENT = 'Практика в офисе'
WORK_SHIFT_PHONE_SHIFT_OFFLINE_COMMENT = 'смена на телефонах'
WORK_SHIFT_TYPE_ALLOWED = {
    WORK_SHIFT_TYPE_REGULAR,
    WORK_SHIFT_TYPE_OFFICE_PRACTICE,
    WORK_SHIFT_TYPE_PHONE_SHIFT
}
WORK_SHIFT_TYPE_PRIORITY = {
    WORK_SHIFT_TYPE_REGULAR: 0,
    WORK_SHIFT_TYPE_OFFICE_PRACTICE: 1,
    WORK_SHIFT_TYPE_PHONE_SHIFT: 2
}

# Прошедшие перерывы не пересчитываются: автоматика планирует только остаток
# смены, начиная не раньше чем через SHIFT_BREAK_PLANNING_BUFFER_MINUTES минут,
# чтобы перерыв не появлялся у оператора «через пару минут».
SHIFT_BREAK_PLANNING_BUFFER_MINUTES = 15
# Минимальные отступы, при которых перерыв ещё имеет смысл ставить в остаток смены.
# Не влезло — перерыв не ставится вовсе: это лучше, чем перерыв впритык к концу смены.
SHIFT_BREAK_MIN_EDGE_MARGIN_MINUTES = 30
SHIFT_BREAK_MIN_GAP_MINUTES = 15

# История изменений графика. Действие описывает, что стало со сменой, источник —
# откуда пришла правка. Пара «действие + источник» и даёт подпись в интерфейсе
# («Взята с аукциона», «Добавлена супервайзером ...»), поэтому источник хранится
# отдельным полем, а не зашит в текст: тексты меняются, данные — нет.
WORK_SHIFT_CHANGE_ACTIONS = (
    'added',
    'removed',
    'changed',
    'day_off_set',
    'day_off_cleared',
)
WORK_SHIFT_CHANGE_SOURCES = (
    'supervisor',          # ручная правка в разделе «Графики работы»
    'auction',             # публикация аукциона смен
    'auction_topup',       # оператор сам добрал смену после аукциона
    'auction_topup_cancel',  # оператор отменил свой добор
    'auction_admin',       # смену с аукциона выдал/снял администратор
    'swap',                # обмен сменами между операторами
    'shift_request',       # заявка оператора по своей смене: сократить, доп. часть, перенос, выходной
    'import',              # загрузка графика из файла
    'status_period',       # отпуск/больничный/увольнение стирает смены периода
    'system',              # источник не определён
)

# Пересечение перерывов РАЗНЫХ операторов направления (задача #175).
# Перерывы больше не разбегаются от любого пересечения — иначе на плотном
# направлении свободными остаются только края смены, и вся норма сбивается
# в начало или конец. Вместо этого:
#   * пересечение пары перерывов допустимо в пределах SHIFT_BREAK_PAIR_OVERLAP_*
#     (15 мин → 10, 30 мин → 15);
#   * одновременно на перерыве не больше SHIFT_BREAK_MAX_CONCURRENT операторов;
#   * третий выходит только на пересдаче — не дольше
#     SHIFT_BREAK_HANDOVER_OVERLAP_MINUTES минут подряд.
SHIFT_BREAK_MAX_CONCURRENT = 2
SHIFT_BREAK_HANDOVER_OVERLAP_MINUTES = 5
SHIFT_BREAK_PAIR_OVERLAP_BASE_MINUTES = 5
SHIFT_BREAK_PAIR_OVERLAP_SHARE = 3
# Веса раскладки: сначала правила пересечений, затем пожелание держать дистанцию
# (настройка направления), затем просто пересечение, и всё это против
# неравномерности рабочих отрезков между перерывами.
SHIFT_BREAK_WEIGHT_CONCURRENCY = 300
SHIFT_BREAK_WEIGHT_PAIR_EXCESS = 200
SHIFT_BREAK_WEIGHT_CROSS_GAP = 200
SHIFT_BREAK_WEIGHT_OVERLAP = 1
SHIFT_BREAK_WEIGHT_EVENNESS = 10
# Слабое притяжение к уже стоящей позиции: решает только при равном счёте.
SHIFT_BREAK_WEIGHT_KEEP_PLACE = 1

# Равномерность (доработка задачи #175, 2026-08-18).
# Перерывы смены подбираются НЕ по одному, а совместно: цель — одинаковые
# рабочие отрезки между ними, а не близость каждого перерыва к своей точке.
# Иначе сдвиг одного обеда на два часа оставлял соседние на месте и получалось
# «275 минут работы подряд, потом три перерыва через 45 минут».
#   * SHIFT_BREAK_EVEN_WINDOW_SHARE — насколько перерыв вообще может отойти от
#     своей равномерной точки (доля рабочего отрезка). Это и гарантия
#     равномерности, и сужение перебора;
#   * SHIFT_BREAK_LAYOUT_PASSES — сколько раз пройтись по операторам направления.
#     За один проход последним места не остаётся: 11 нарушений «трое дольше пяти
#     минут» против нуля за три прохода (замер на боевых графиках).
SHIFT_BREAK_EVEN_WINDOW_SHARE = 0.30
SHIFT_BREAK_LAYOUT_PASSES = 3


def _normalize_work_shift_type_value(value: Optional[str]) -> str:
    raw = str(value or '').strip().lower()
    if raw in ('', 'regular', 'обычная', 'обычная смена'):
        return WORK_SHIFT_TYPE_REGULAR
    if raw in ('office_practice', 'practice', 'практика', 'практика в офисе', 'практика в офисе таксопарка'):
        return WORK_SHIFT_TYPE_OFFICE_PRACTICE
    if raw in ('phone_shift', 'phones', 'phone', 'телефоны', 'на телефонах', 'смена на телефонах'):
        return WORK_SHIFT_TYPE_PHONE_SHIFT
    if raw not in WORK_SHIFT_TYPE_ALLOWED:
        raise ValueError("Invalid shift_type")
    return raw

def _work_shift_type_priority(value: Optional[str]) -> int:
    return int(WORK_SHIFT_TYPE_PRIORITY.get(_normalize_work_shift_type_value(value), 0))

def _merge_shifts_for_date(shifts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Объединяет перекрывающиеся смены на одну дату.
    shifts: список словарей с ключами 'start', 'end', 'breaks', 'id'
    Возвращает список объединенных смен.
    """
    if not shifts or len(shifts) == 0:
        return []
    
    # Преобразуем смены в интервалы в минутах
    intervals = []
    for shift in shifts:
        start_min = _time_to_minutes(shift.get('start', '00:00'))
        end_min = _time_to_minutes(shift.get('end', '00:00'))
        
        # Обработка смен через полночь
        if end_min <= start_min:
            end_min += 24 * 60
        
        intervals.append({
            'start': start_min,
            'end': end_min,
            'original': shift,
            'breaks': shift.get('breaks', []),
            'shift_type': _normalize_work_shift_type_value(
                shift.get('shift_type') if isinstance(shift, dict) and ('shift_type' in shift) else shift.get('shiftType')
            )
        })
    
    # Сортируем по времени начала
    intervals.sort(key=lambda x: x['start'])
    
    # Объединяем перекрывающиеся интервалы
    merged = []
    for interval in intervals:
        if not merged:
            merged.append(interval.copy())
        else:
            last = merged[-1]
            # Проверяем перекрытие: если начало новой смены <= конца последней
            if interval['start'] <= last['end']:
                # Объединяем: расширяем конец до максимума
                last['end'] = max(last['end'], interval['end'])
                # Объединяем перерывы
                last['breaks'].extend(interval['breaks'])
                # Сохраняем ID оригинальных смен для удаления старых
                if 'original_ids' not in last:
                    last['original_ids'] = [last['original'].get('id')]
                if interval['original'].get('id'):
                    last['original_ids'].append(interval['original'].get('id'))
                # Для объединенного интервала оставляем самый специфичный тип смены.
                if _work_shift_type_priority(interval.get('shift_type')) > _work_shift_type_priority(last.get('shift_type')):
                    last['shift_type'] = interval.get('shift_type')
            else:
                merged.append(interval.copy())
    
    # Преобразуем обратно в формат смен
    result = []
    for m in merged:
        start_time = _minutes_to_time(m['start'])
        end_time = _minutes_to_time(m['end'] % (24 * 60))
        
        # Объединяем и нормализуем перерывы (убираем дубликаты, сортируем)
        breaks = m.get('breaks', [])
        # Если перерывы в формате {'start': minutes, 'end': minutes}, оставляем как есть
        # Если в формате {'start': 'HH:MM', 'end': 'HH:MM'}, преобразуем
        normalized_breaks = []
        seen_breaks = set()
        for b in breaks:
            if isinstance(b, dict):
                start_br = b.get('start')
                end_br = b.get('end')
                # Если это строки времени, преобразуем в минуты
                if isinstance(start_br, str):
                    start_br_min = _time_to_minutes(start_br)
                else:
                    start_br_min = int(start_br) if start_br is not None else 0
                
                if isinstance(end_br, str):
                    end_br_min = _time_to_minutes(end_br)
                else:
                    end_br_min = int(end_br) if end_br is not None else 0
                
                break_key = (start_br_min, end_br_min)
                if break_key not in seen_breaks:
                    seen_breaks.add(break_key)
                    normalized_breaks.append({
                        'start': start_br_min,
                        'end': end_br_min
                    })
        
        # Сортируем перерывы по началу
        normalized_breaks.sort(key=lambda x: x['start'])
        
        result.append({
            'start': start_time,
            'end': end_time,
            'breaks': normalized_breaks,
            'shift_type': _normalize_work_shift_type_value(m.get('shift_type'))
        })
    
    return result

SCHEDULE_SPECIAL_STATUS_META: Dict[str, Dict[str, str]] = {
    'bs': {
        'label': 'Б/С',
        'kind': 'absence'
    },
    'sick_leave': {
        'label': 'Больничный',
        'kind': 'absence'
    },
    'annual_leave': {
        'label': 'Ежегодный отпуск',
        'kind': 'absence'
    },
    'dismissal': {
        'label': 'Увольнение',
        'kind': 'dismissal'
    }
}

SCHEDULE_DISMISSAL_REASONS: List[str] = [
    'Б/С на летний период',
    'Мошенничество',
    'Нарушение дисциплины',
    'Не может совмещать с учебой',
    'Не может совмещать с работой',
    'Не нравится работа',
    'Выгорание',
    'Не устраивает доход',
    'Перевод в другой отдел',
    'Переезд',
    'По состоянию здоровья',
    'Пропал',
    'Слабый/не выполняет kpi',
    'Забрали в армию',
    'Нашел работу по профессии',
    'По семейным обстоятельствам'
]

USER_STATUS_ALLOWED_VALUES: List[str] = [
    'working',
    'fired',
    'unpaid_leave',
    'bs',
    'sick_leave',
    'annual_leave',
    'dismissal'
]

SCHEDULE_STATUS_TO_USER_STATUS: Dict[str, str] = {
    'bs': 'bs',
    'sick_leave': 'sick_leave',
    'annual_leave': 'annual_leave',
    # Для совместимости с остальными экранами "увольнение" продолжаем отражать как fired
    'dismissal': 'fired'
}

SCHEDULE_AUTO_AGGREGATION_START_DATE = date(2026, 3, 1)
SCHEDULE_AUTO_FLAG_PENDING = 'pending'
SCHEDULE_AUTO_FLAG_CONFIRMED = 'confirmed'
SCHEDULE_AUTO_FLAG_REJECTED = 'rejected'
SCHEDULE_AUTO_FLAG_ALLOWED = {
    SCHEDULE_AUTO_FLAG_PENDING,
    SCHEDULE_AUTO_FLAG_CONFIRMED,
    SCHEDULE_AUTO_FLAG_REJECTED
}
# 'исход', 'соединение' и 'автодозвон' — статусы iCORE Phone у групп ОП (Основа/ЯР/Поток,
# oktell_guard/phone.py): «Исход» у них отдельный ключ от прежнего 'перезвон', «Соединение» —
# набор до ответа, «Автодозвон» — работа через систему автодозвона. Это рабочее время, и
# кладём его в ОБЩИЙ набор, а не в отдельный профиль op_*: таймлайн берёт модель по текущему
# направлению, а часы — по группе на дату, и свой профиль развёл бы флаги и часы. Oktell и
# Binotel этих слов не шлют. 'офлайн' (простой без звонков, «выброс») — намеренно НИ в одном
# наборе: по ТЗ это не отработанное время.
# 'онлайн' — «Онлайн» Syntony у верификаторов ОП (с 08.12.2026, syntony_chats/verifier_hours.py):
# по решению владельца в часы из статусов Syntony идёт только он. Тем же общим набором, по той же
# причине; его «Занят» — свой ключ 'занят в syntony' (здешний 'занят' — разговор, работа) — ни в
# одном наборе, как и 'офлайн работа' и промежуток 'не в сети'.
SCHEDULE_AUTO_WORK_STATUS_KEYS = {'готов', 'занят', 'занята', 'перезвон', 'зарезервировано',
                                  'исход', 'соединение', 'автодозвон', 'онлайн'}
SCHEDULE_AUTO_TALK_STATUS_KEYS = {'занят', 'занята'}
SCHEDULE_AUTO_BREAK_STATUS_KEYS = {'перерыв', 'авто'}
SCHEDULE_AUTO_NO_PHONE_STATUS_KEY = 'без телефона'
SCHEDULE_AUTO_TRAINING_STATUS_KEY = 'тренинг'
CHAT_MANAGER_WORK_STATUS_KEYS = {'online', 'holiday', 'онлайн', 'закрытие чатов'}
CHAT_MANAGER_BREAK_STATUS_KEYS = {'break', 'перерыв'}
CHAT_MANAGER_NON_WORK_STATUS_KEYS = {'busy', 'занят', 'занята'}
CHAT_MANAGER_TRAINING_STATUS_KEYS = {'study', 'training', 'тренинг'}
CHAT_MANAGER_LOGIN_STATUS_KEYS = {'login', 'вход', 'подключение'}
CHAT_MANAGER_LOGOUT_STATUS_KEYS = {'logout', 'выход', 'отключение'}
CHAT_MANAGER_ACTION_STATUS_KEYS = {'transfer chat', 'take chat', 'передача чата', 'взятие чата'}
# Статусы посегментной выгрузки TEZ (общие для моделей tez_line/tez_op):
# active + work in crm = рабочее время, break in work = перерыв, inactive = офлайн (игнор).
TEZ_WORK_STATUS_KEYS = {'active', 'work in crm', 'работа в crm'}
TEZ_BREAK_STATUS_KEYS = {'break in work'}
TEZ_IGNORED_STATUS_KEYS = {'inactive'}
SCHEDULE_STATUS_KEY_LABELS = {
    'готов': 'Готов',
    'занят': 'Занят',
    'занята': 'Занята',
    'перезвон': 'Перезвон',
    'перерыв': 'Перерыв',
    'авто': 'Авто',
    'вышел': 'Вышел',
    'тренинг': 'Тренинг',
    'training': 'Training',
    'без телефона': 'Без телефона',
    'нет статуса': 'Нет статуса',
    'отключен': 'Отключен',
    'отключена': 'Отключена',
    'отключено': 'Отключено',
    'online': 'Online',
    # Статусы Syntony у чатников СЗоВ (SZOV-11, syntony_chats/employees.py) — подписи как в
    # Syntony; «Перерыв», «Тренинг» и «Тех причина» уже есть выше и ниже. «Занят» Syntony у
    # чатников — «Закрытие чатов» (решение владельца 27.11.2026), ключ тот же, что у Chat2Desk.
    'онлайн': 'Онлайн',
    'закрытие чатов': 'Закрытие чатов',
    'офлайн работа': 'Офлайн работа',
    'не в сети': 'Не в сети',
    # «Занят» Syntony у верификаторов ОП (syntony_chats/verifier_hours.py): в часы не идёт.
    'занят в syntony': 'Занят',
    'holiday': 'Закрытие чатов',
    'break': 'Обеденный перерыв',
    'busy': 'Busy',
    'study': 'Тренинг',
    'login': 'Вход в систему',
    'logout': 'Выход из системы',
    'transfer chat': 'Передача чата',
    'take chat': 'Взятие чата',
    'active': 'Активен',
    'work in crm': 'Работа в CRM',
    'работа в crm': 'Работа в CRM',
    'break in work': 'Перерыв',
    'inactive': 'Неактивен',
    # Статусы iCORE Phone групп ОП — подписи как в пилюле телефона. «Офлайн» здесь —
    # неоплачиваемый простой, не «Офлайн активность» (оплачиваемая работа вне телефона).
    'исход': 'Исход',
    'соединение': 'Соединение',
    'автодозвон': 'Автодозвон',
    'офлайн': 'Офлайн'
}
SCHEDULE_AUTO_FINE_RATE_PER_MINUTE = float(os.getenv('SCHEDULE_AUTO_FINE_RATE_PER_MINUTE', '50'))

TECHNICAL_ISSUE_REASONS: List[str] = [
    'Не работает интернет',
    'Замена мыши',
    'Не работает микрофон',
    'Не работает Oktell',
    'Проблема с маршрутизацией Oktell (не идут исходящие звонки), переключение в ручной режим',
    'Замена клавиатуры',
    'Не заходит в корпоративный чат',
    'Не включается компьютер',
    'Переполнена память',
    'Кнопка "Войти в колл-центр" в Oktell не реагирует на действия',
    'Виснет компьютер',
    'Не работают программы на ПК (ошибка "Меню \"Пуск\" не работает")',
    'Проблема с подключением к сайту Oktell',
    'Не работал рабочий сайт',
    'Не может войти в учетную запись ПК',
    'Не поступают звонки',
    'Не может войти в учетную запись Oktell',
    'Отключение света',
    'Массовая проблема с Октелл',
    'Массовая проблема с интернетом',
    'Массовая проблема с телефонией'
]
TECHNICAL_ISSUE_REASONS_SET = set(TECHNICAL_ISSUE_REASONS)

# Причины, для которых одного пункта из списка мало: без подробностей инцидент
# потом не разобрать. У таких причин комментарий обязателен, а подсказка о том,
# что именно писать, живёт здесь — форма получает её из API и не дублирует текст.
TECHNICAL_ISSUE_REASON_COMMENT_RULES: Dict[str, Dict[str, str]] = {
    'Не работал рабочий сайт': {
        'hint': 'Укажите название сайта, что именно не работало и какая ошибка отображалась.',
        'example': 'Не открывался сайт CRM, при входе отображалась ошибка 502',
    },
}


def technical_issue_comment_rule(reason) -> Optional[Dict[str, str]]:
    """Правило обязательного комментария для причины (или None, если его нет)."""
    return TECHNICAL_ISSUE_REASON_COMMENT_RULES.get(str(reason or '').strip())


def technical_issue_comment_rules_payload() -> List[Dict[str, str]]:
    """Справочник правил для фронта: причина + подсказка + пример."""
    return [
        {
            'reason': reason,
            'hint': str(rule.get('hint') or ''),
            'example': str(rule.get('example') or ''),
        }
        for reason, rule in TECHNICAL_ISSUE_REASON_COMMENT_RULES.items()
    ]


def technical_issue_comment_required_error(reason) -> str:
    rule = technical_issue_comment_rule(reason) or {}
    hint = str(rule.get('hint') or '').strip()
    reason_text = str(reason or '').strip()
    message = f'Комментарий обязателен для причины «{reason_text}»'
    return f'{message}. {hint}' if hint else f'{message}.'

# Верхняя граница номера РМ. Раньше было 30 (раскладка тех-поддержки 1–30);
# расширено до 200, т.к. у отдела продаж РМ нумеруются до 97 (3 кабинета, 28–97).
TECHNICAL_ISSUE_WORKPLACE_MAX = 200

# ─── IT-ticket catalog ─────────────────────────────────────────────────────────
# Каталог тематик заявок в IT-отдел. Источник — согласованные документы
# «Типы заявок в IT отдел от ОП» и «Типы заявок в IT отдел СЗоВ».
# Профиль выбирается автоматически по отделу супервайзера (см. resolve_it_ticket_profile).

IT_TICKET_CATALOG: Dict[str, Dict[str, Any]] = {
    "op": {
        "label": "Отдел продаж (ОП)",
        "categories": [
            {
                "name": "Рабочие места сотрудников",
                "items": [
                    "Медленная работа компьютера",
                    "Замена или подключение оборудования (монитор, гарнитура, клавиатура, мышь)",
                    "Настройка нового рабочего места",
                    "Недостаточно свободной памяти на ПК",
                    "Проблемы со входом в Windows",
                    "Блокировка учётной записи Windows",
                ],
            },
            {
                "name": "Телефония",
                "items": [
                    "Массовый сбой телефонии",
                    "Ошибка авторизации",
                    "Проблемы со звуком (не слышно клиента / оператора)",
                    "Плохое качество связи (эхо, шумы, прерывания)",
                    "Не меняются статусы оператора",
                    "Не работает перевод звонков",
                    "Не записываются разговоры",
                    "Не отображается карточка клиента",
                    "Неактивен внутренний номер",
                ],
            },
            {
                "name": "Сетевые и интернет-проблемы",
                "items": [
                    "Отсутствует доступ в интернет",
                    "Нестабильное интернет-соединение",
                    "Проблемы доступа с сетевыми папками и ресурсами",
                    "Не работает принтер",
                ],
            },
            {
                "name": "Корпоративные системы и доступы",
                "items": [
                    "Ускорить процесс создания учётных записей новым сотрудникам",
                    "Удаление учётных записей уволенных сотрудников",
                    "Предоставление доступа к корпоративному чату",
                    "Предоставление доступа к Wiki",
                    "Настройка сайтов у операторов и СВ",
                ],
            },
            {
                "name": "Платрум",
                "items": [
                    "Создание учётной записи сотрудника",
                    "Удаление учётной записи сотрудника",
                ],
            },
            {
                "name": "Почта и коммуникации",
                "items": [
                    "Создание корпоративной почты",
                    "Сброс пароля электронной почты",
                    "Настройка почты на устройстве",
                ],
            },
            {
                "name": "Программное обеспечение",
                "items": [
                    "Установка программного обеспечения",
                    "Обновление программного обеспечения",
                    "Удаление программного обеспечения",
                    "Ошибки в работе программ",
                ],
            },
        ],
    },
    "szov": {
        "label": "СЗоВ",
        "categories": [
            {
                "name": "Рабочие места сотрудников",
                "items": [
                    "Проблемы со входом в Windows",
                    "Блокировка учётной записи Windows",
                    "Недостаточно свободной памяти на ПК",
                    "Настройка нового рабочего места",
                    "Замена или подключение оборудования (мышь, клавиатура, монитор, гарнитура)",
                ],
            },
            {
                "name": "Телефония и Oktell",
                "items": [
                    "Не поступают звонки в Oktell",
                    "Ошибка авторизации в Oktell",
                    "Не работает веб-телефон Oktell",
                    "Не работают наушники/гарнитура",
                    "Проблемы со статусами операторов",
                    "Ошибки маршрутизации звонков",
                ],
            },
            {
                "name": "Сетевые и интернет-проблемы",
                "items": [
                    "Отсутствует доступ в интернет",
                    "Нестабильное интернет-соединение",
                    "Проблемы с сетевыми папками и ресурсами",
                ],
            },
            {
                "name": "Корпоративные системы и доступы",
                "items": [
                    "Создание учётных записей новым сотрудникам",
                    "Удаление учётных записей уволенных сотрудников",
                    "Предоставление доступа к корпоративному чату",
                    "Предоставление доступа к Wiki",
                ],
            },
            {
                "name": "Платрум",
                "items": [
                    "Создание учётной записи сотрудника",
                    "Удаление учётной записи сотрудника",
                ],
            },
            {
                "name": "Принтеры и периферия",
                "items": [
                    "Проблемы с принтером",
                    "Настройка принтера",
                ],
            },
            {
                "name": "Face ID и СКУД",
                "items": [
                    "Подключение доступа к Face ID",
                    "Удаление доступа",
                    "Обновление данных сотрудника в СКУД",
                    "Проблемы с проходом через систему контроля доступа",
                ],
            },
            {
                "name": "Почта и коммуникации",
                "items": [
                    "Создание корпоративной почты",
                    "Сброс пароля электронной почты",
                    "Настройка почты на устройстве",
                ],
            },
            {
                "name": "Программное обеспечение",
                "items": [
                    "Установка программного обеспечения",
                    "Обновление программного обеспечения",
                    "Удаление программного обеспечения",
                    "Ошибки в работе программ",
                ],
            },
        ],
    },
}

IT_TICKET_DEFAULT_PROFILE = "op"


def resolve_it_ticket_profile(department_code: object = None, department_name: object = None) -> str:
    """Определяет профиль каталога (op|szov) по отделу супервайзера.

    Эвристика по коду/названию отдела. Если ничего не совпало — профиль по умолчанию.
    Фронтенд может переопределить профиль вручную (актуально для админов без отдела).
    """
    code = str(department_code or "").strip().lower()
    name = str(department_name or "").strip().lower()
    haystack = f"{code} {name}"
    szov_markers = ("szov", "сзов", "сзв", "забот", "care", "tez")
    if any(marker in haystack for marker in szov_markers):
        return "szov"
    op_markers = ("op", "sales", "прод", "оп ", "колл", "call")
    if code == "op" or any(marker in haystack for marker in op_markers):
        return "op"
    return IT_TICKET_DEFAULT_PROFILE


def resolve_it_ticket_profile_strict(department_code: object = None, department_name: object = None) -> "Optional[str]":
    """Строгое сопоставление отдел→профиль ДЛЯ ПРОВЕРКИ ПРАВ (без fallback на 'op').

    Возвращает 'op'/'szov' только при однозначном совпадении, иначе None — чтобы
    глава непрофильного отдела (или отдела, который не удалось сопоставить) НЕ получал
    прав на редактирование/закрепление чужого профиля. Не использовать для UI-дефолта —
    для него есть нестрогий resolve_it_ticket_profile.
    """
    code = str(department_code or "").strip().lower()
    name = str(department_name or "").strip().lower()
    if code == "op":
        return "op"
    if code == "szov":
        return "szov"
    haystack = f"{code} {name}"
    if any(marker in haystack for marker in ("сзов", "szov", "сзв", "забот")):
        return "szov"
    if "продаж" in name:
        return "op"
    return None


def get_pool():
    global POOL, POOL_SEMAPHORE
    if POOL is None:
        with POOL_LOCK:
            if POOL is None:
                # Сессия каждого соединения пула — в UTC, как на Render: код считает время
                # базы в UTC, а у Managed PostgreSQL в Yandex Cloud по умолчанию Europe/Moscow.
                from common.pg_session import UtcConnection
                conn_params = {
                    'dbname': os.getenv('POSTGRES_DB'),
                    'user': os.getenv('POSTGRES_USER'),
                    'password': os.getenv('POSTGRES_PASSWORD'),
                    'host': os.getenv('POSTGRES_HOST'),
                    'port': os.getenv('POSTGRES_PORT', 5432),
                    'connection_factory': UtcConnection,
                }
                POOL = ThreadedConnectionPool(MIN_CONN, MAX_CONN, **conn_params)
                POOL_SEMAPHORE = threading.BoundedSemaphore(MAX_CONN)
                logging.info(
                    "PostgreSQL pool initialized with min=%s max=%s acquire_timeout=%ss",
                    MIN_CONN,
                    MAX_CONN,
                    POOL_ACQUIRE_TIMEOUT_SECONDS
                )
    return POOL


# ── Привязка дня к группе оператора ───────────────────────────────────────────
# «Учёт часов» фильтрует дни по daily_hours.group_id, а «Мои часы» показывают все
# дни оператора (агрегат work_hours не привязан к группе). Пока членство в группе
# заводят задним числом — а его почти всегда заводят позже, чем человек реально
# вышел в группу, — дни ДО start_date не покрыты ни одним членством, получают
# group_id = NULL и выпадают из группового отчёта. Итог: у оператора в «Моих
# часах» больше часов, чем СВ видит в «Учёте часов».
#
# Поэтому день, не покрытый ни одним членством, достаётся БЛИЖАЙШЕМУ по времени
# членству — но только из тех, что пересекают ТОТ ЖЕ МЕСЯЦ. Месяц здесь единица
# отчётности: так день не уедет в группу, к которой оператор в этом месяце вообще
# не имел отношения, и закрытые месяцы (снимки) не переписываются задним числом.
# Оператор совсем без членства в этом месяце остаётся с NULL — это уже другой
# случай (человека не завели в группу), и лечится он заведением членства.
#
# {m} — алиас group_operator_memberships, {day} — выражение даты дня.
MEMBERSHIP_MONTH_OVERLAP_SQL = (
    "{m}.start_date <= (date_trunc('month', {day}) + INTERVAL '1 month - 1 day')::date"
    " AND ({m}.end_date IS NULL OR {m}.end_date >= date_trunc('month', {day})::date)"
)
# 0 — членство покрывает день; иначе расстояние в днях до ближайшей его границы.
MEMBERSHIP_DAY_DISTANCE_SQL = (
    "CASE"
    " WHEN {m}.start_date > {day} THEN {m}.start_date - {day}"
    " WHEN {m}.end_date IS NOT NULL AND {m}.end_date < {day} THEN {day} - {m}.end_date"
    " ELSE 0 END"
)


# Исключение методов низких оценок; в database.py стояло после класса, методам имя нужно
# только в момент вызова.
class LowRatingAttributionConflict(ValueError):
    """Кому засчитана низкая оценка, поменял другой проверяющий уже после того,
    как сохраняющий открыл карточку (задача #286). Решение об атрибуции одно на
    разбор, поэтому сохранение по устаревшим отметкам молча стёрло бы чужое."""


class CallEvaluationConflict(ValueError):
    """Такая же оценка (тот же проверяющий, балл, комментарий, версия) уже лежит в
    журнале, но она уже не последняя версия звонка — сохранить её «ещё раз» значило бы
    молча ничего не сделать. Текст — для человека, ручка отдаёт его с кодом 409."""
    http_status = 409


# Режим «Посмотреть как» (view_as/): запросы сеанса просмотра идут в базу транзакцией только для чтения —
# журналы просмотров и отметки прочтения от имени сотрудника не появятся, даже если GET-ручка что-то пишет.
# Решает приложение: модуль базы о Flask не знает, bot_schedule2.py ставит сюда проверку запроса.
_READ_ONLY_CHECK = None


def set_read_only_check(check):
    """check() → True, если текущий запрос должен идти в базу только чтением."""
    global _READ_ONLY_CHECK
    _READ_ONLY_CHECK = check


def _read_only_requested():
    check = _READ_ONLY_CHECK
    if check is None:
        return False
    try:
        return bool(check())
    except Exception:  # noqa: BLE001 — сбой проверки не должен ронять запросы всего портала
        logging.exception("read-only check failed")
        return False


class CoreMixin:
    """Соединения и пул. Эти методы читают и перепривязывают глобалы POOL и
    POOL_SEMAPHORE этого модуля, поэтому живут рядом с ними, а не в разделе."""
    @contextmanager
    def _get_connection(self):
        pool = get_pool()
        semaphore = POOL_SEMAPHORE
        acquire_started_at = time.perf_counter()
        acquired = True
        if semaphore is not None:
            acquired = semaphore.acquire(timeout=POOL_ACQUIRE_TIMEOUT_SECONDS)
        if not acquired:
            raise TimeoutError("POSTGRES_POOL_ACQUIRE_TIMEOUT")

        waited_seconds = time.perf_counter() - acquire_started_at
        if POOL_WAIT_WARN_SECONDS and waited_seconds >= POOL_WAIT_WARN_SECONDS:
            logging.warning(
                "Waited %.2fs for PostgreSQL pool slot (max=%s)",
                waited_seconds,
                MAX_CONN
            )

        conn = None
        try:
            conn = pool.getconn()
            if _read_only_requested():
                # Сеанс «Посмотреть как» (view_as/scope.py): транзакция только для чтения. SET TRANSACTION
                # действует до конца этой транзакции, и в пул соединение вернётся обычным: незакрытую
                # транзакцию пул откатывает, а следующая начнётся уже без этой настройки.
                with conn.cursor() as read_only_cursor:
                    read_only_cursor.execute("SET TRANSACTION READ ONLY")
            yield conn
        except Exception:
            raise
        finally:
            if conn is not None:
                pool.putconn(conn)
            if semaphore is not None:
                semaphore.release()

    @contextmanager
    def _get_cursor(self, cursor_factory=None):
        with self._get_connection() as conn:
            # cursor_factory — только у миграции схемы (db/schema_guard.py); остальным прежний курсор.
            cursor = conn.cursor(cursor_factory=cursor_factory) if cursor_factory else conn.cursor()
            try:
                yield cursor
                conn.commit()
            except Exception as e:
                conn.rollback()
                raise e
            finally:
                cursor.close()

    @staticmethod
    def _reset_pool_after_transient_error():
        """Сбросить глобальный пул соединений после транзиентного обрыва БД,
        чтобы повторная инициализация построила свежие соединения."""
        global POOL, POOL_SEMAPHORE
        with POOL_LOCK:
            if POOL is not None:
                try:
                    POOL.closeall()
                except Exception:
                    pass
            POOL = None
            POOL_SEMAPHORE = None
