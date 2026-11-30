# -*- coding: utf-8 -*-
"""Аккаунт водителя автообзвона Тез в TEZ APP — для перехода «Профиль» в админку (задача #469, п. 4).

Просьба руководителя Тез КЦ (25.11.2026): «Исправить/добавить переход из карточки контакта в iCorePhone
в соответствующий аккаунт водителя или клиента в админ-панели. Сейчас переход не работает». Кнопка
«Профиль» в окне итога у телефона есть с 15.10.2026, но ссылку сервер собирал из ID водителя из файла
базы и шаблона TEZ_DRIVER_ADMIN_URL_TEMPLATE, а в файлах Тез ID нет (на 30.11.2026 — 0 из 5 354 водителей
ноябрьской базы) и шаблона на проде нет. Поэтому кнопки не было ни у кого.

Теперь ID берётся у TEZ APP по номеру: метод accounts/lookup (тот же, что у карточки клиента ТП, договор —
docs/API_REQ_TEZ_ACCOUNTS_2026-11-12.md). Пишется в dial_list_leads.driver_id так:
  «123»         — аккаунт водителя  → https://admin.tezapp.org/admin/drivers/123
  «client:456»  — на номере только аккаунт клиента → …/admin/clients/456
Колонка та же, что «ID водителя» у «Активации» (там — ID Яндекса, 32 hex): отделы разные, а ссылку
(profile_url) из чужого вида не собрать — пройдут только цифры.

Какой аккаунт берём (TEZ APP отдаёт по порядку: номер сейчас в профиле, удалённые, сменившие номер):
водитель с этим номером → удалённый водитель с ним → клиент с этим номером → удалённый клиент → водитель,
сменивший этот номер на другой (у него в профиле уже новый номер, но человек тот же).

Устроено по образцу trips_check.py: свой поток на одно место, прогоны склеиваются; прогон — кто без ID и
не спрашивался (или спрашивался давно / с ошибкой), сначала водители в открытых строках операторов и те,
кого вот-вот выдадут (prioritize — перед выдачей пачки), потом остальная база. По одному номеру за запрос
(метод другого не умеет), пауза между запросами. Запускают: планировщик вместе с проверкой поездок
(раз в 30 минут), загрузка базы, выдача пачки. Номер водителя уходит только в этот запрос.

Клиент TEZ APP здесь не импортируется: lookup(phone) → {'ok', 'error', 'accounts': [{'kind', 'tez_id',
'matched_by', 'deleted_at'}…]} (client_cards.tez.TezAccounts.by_phone) и configured() передаёт bot_schedule2.
"""
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from test_numbers import keys as test_keys
from . import signing

log = logging.getLogger(__name__)

PROFILE_TEZ = "tez"
# Адрес админки — тот же, что у карточки клиента (client_cards/tez.py: TEZ_ADMIN_URL).
ADMIN_URL_ENV = "TEZ_ADMIN_URL"
DEFAULT_ADMIN_URL = "https://admin.tezapp.org"
CLIENT_PREFIX = "client:"
KIND_DRIVER, KIND_CLIENT = "driver", "client"
# Аккаунта на номере нет — переспросить через столько дней (водитель мог зарегистрироваться);
# сбой — через столько минут.
NOT_FOUND_RECHECK_DAYS = 7
ERROR_RECHECK_MINUTES = 60
RUN_BUDGET_SEC = 20 * 60
RUN_MAX_LEADS = 20000
PAUSE_SEC = 0.25
MAX_ERRORS_IN_ROW = 5
# Перед выдачей пачки — не больше стольких «срочных» водителей в очереди.
PRIORITY_MAX = 200
_DIGITS = re.compile(r"^[0-9]{1,18}$")


def _utcnow():
    return datetime.now(timezone.utc)


def encode(kind, tez_id):
    """Аккаунт → значение dial_list_leads.driver_id: «123» — водитель, «client:456» — клиент."""
    try:
        number = int(tez_id)
    except (TypeError, ValueError):
        return ""
    if number <= 0:
        return ""
    return f"{CLIENT_PREFIX}{number}" if kind == KIND_CLIENT else str(number)


def decode(driver_id):
    """driver_id → (вид, ID) аккаунта TEZ APP или None (пусто, ID Яндекса у «Активации», мусор)."""
    text = str(driver_id or "").strip()
    kind = KIND_DRIVER
    if text.startswith(CLIENT_PREFIX):
        kind, text = KIND_CLIENT, text[len(CLIENT_PREFIX):]
    if not _DIGITS.match(text) or int(text) <= 0:
        return None
    return kind, int(text)


def admin_url():
    return (os.getenv(ADMIN_URL_ENV) or DEFAULT_ADMIN_URL).strip().rstrip("/") or DEFAULT_ADMIN_URL


def profile_url(driver_id, template=""):
    """Ссылка на аккаунт в админке TEZ APP или ''. template — прежний шаблон из окружения
    ({driver_id}): если задан, водителю — по нему (как было), клиенту — всегда адрес админки."""
    found = decode(driver_id)
    if not found:
        return ""
    kind, number = found
    template = str(template or "").strip()
    if kind == KIND_DRIVER and template and "{driver_id}" in template:
        return template.replace("{driver_id}", str(number))
    return f"{admin_url()}/admin/{'clients' if kind == KIND_CLIENT else 'drivers'}/{number}"


def pick_account(accounts):
    """Какой аккаунт TEZ APP открывать по номеру водителя базы: (вид, ID) или None. Порядок — в описании
    модуля; среди равных — как отдал TEZ APP."""
    ranked = []
    for index, item in enumerate(accounts or []):
        if not isinstance(item, dict):
            continue
        kind, matched = item.get("kind"), item.get("matched_by")
        try:
            number = int(item.get("tez_id"))
        except (TypeError, ValueError):
            continue
        if number <= 0 or kind not in (KIND_DRIVER, KIND_CLIENT):
            continue
        deleted = bool(item.get("deleted_at"))
        if matched == "phone":
            rank = (0 if not deleted else 1) if kind == KIND_DRIVER else (2 if not deleted else 3)
        elif matched == "previous_phone" and kind == KIND_DRIVER:
            rank = 4
        else:
            continue
        ranked.append((rank, index, kind, number))
    if not ranked:
        return None
    _rank, _index, kind, number = min(ranked)
    return kind, number


class AccountResolver:
    """Поиск аккаунтов TEZ APP для водителей автообзвона Тез. lookup и configured — из bot_schedule2."""

    def __init__(self, db, lookup=None, configured=None, sleep=time.sleep):
        self.db = db
        self._lookup = lookup
        self._configured = configured
        self._sleep = sleep
        self._executor = None
        self._lock = threading.Lock()
        self._running = False
        self._again = False
        self._priority = []
        self._want_full = False
        self.last_run = None

    def configured(self):
        if self._lookup is None:
            return False
        if self._configured is None:
            return True
        try:
            return bool(self._configured())
        except Exception:
            log.exception("dial_list: не удалось узнать, включён ли поиск аккаунтов TEZ APP")
            return False

    @property
    def running(self):
        return self._running

    # ------------------------------------------------------------ очередь
    def prioritize(self, lead_ids, reason="выдача пачки"):
        """Этих водителей вот-вот выдадут оператору — спросить только их, сразу (свой поток, не ждём). Вся база —
        дело планового прогона (request): процессов API несколько, и каждый обходил бы её заново."""
        ids = [str(x) for x in (lead_ids or []) if x]
        if not ids or not self.configured():
            return False
        with self._lock:
            known = set(self._priority)
            for lead_id in ids:
                if lead_id not in known:
                    known.add(lead_id)
                    self._priority.append(lead_id)
            del self._priority[:-PRIORITY_MAX]
        return self.request(reason, full=False)

    def request(self, reason="", full=True):
        """Поставить прогон в свой поток, не дожидаясь его; идёт прогон — после него пройти ещё раз.
        full=False — только срочные (prioritize), без обхода базы."""
        with self._lock:
            self._want_full = self._want_full or full
            if self._running:
                self._again = True
                return False
            self._running = True
            if self._executor is None:
                self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dial-tez-accounts")
        self._executor.submit(self._loop, reason)
        return True

    def _loop(self, reason):
        while True:
            with self._lock:
                full, self._want_full = self._want_full, False
            try:
                self.run(reason=reason, full=full)
            except Exception:
                log.exception("dial_list: поиск аккаунтов TEZ APP упал (%s)", reason)
            with self._lock:
                if not self._again:
                    self._running = False
                    return
                self._again = False
            reason = "повтор после прогона"

    # ------------------------------------------------------------ прогон
    # Кому пора: водители отделов tez без аккаунта, база обзваниваемого месяца (1–7 числа — и прошлого), не
    # исключённые и не тестовые номера; не спрашивали, или ответ «нет аккаунта» старше NOT_FOUND_RECHECK_DAYS,
    # или прошлый запрос с ошибкой старше ERROR_RECHECK_MINUTES. Сначала — в открытых строках операторов.
    _DUE_SQL = """
        SELECT l.id, l.phone_norm
        FROM dial_list_leads l
        JOIN dial_list_department_settings s ON s.department_id = l.department_id
        WHERE s.profile = %(profile)s AND l.driver_id = '' AND l.status <> 'excluded'
          AND (l.period = COALESCE(s.active_period, %(current)s)
               OR (%(with_previous)s AND l.period = %(previous)s))
          AND (l.tez_account_checked_at IS NULL
               OR (l.tez_account_error <> '' AND l.tez_account_checked_at < %(error_before)s)
               OR (l.tez_account_error = '' AND l.tez_account_checked_at < %(missing_before)s))
          AND """ + test_keys.DIAL_LIST_LEAD_NOT_TEST_SQL + """
        ORDER BY EXISTS (SELECT 1 FROM dial_list_assignments a
                         WHERE a.lead_id = l.id AND a.state = 'issued') DESC,
                 l.tez_account_checked_at ASC NULLS FIRST, l.created_at DESC
        LIMIT %(limit)s
    """
    _PRIORITY_SQL = """
        SELECT l.id, l.phone_norm
        FROM dial_list_leads l
        JOIN dial_list_department_settings s ON s.department_id = l.department_id
        WHERE l.id = ANY(%(ids)s::uuid[]) AND s.profile = %(profile)s AND l.driver_id = ''
          AND (l.tez_account_checked_at IS NULL
               OR (l.tez_account_error <> '' AND l.tez_account_checked_at < %(error_before)s))
          AND """ + test_keys.DIAL_LIST_LEAD_NOT_TEST_SQL + """
    """

    def _due(self, now, priority, full=True):
        today = now.astimezone(signing.PERIOD_TZ).date()
        current = signing.month_start(today)
        params = {"profile": PROFILE_TEZ, "current": current, "previous": signing.shift_month(current, -1),
                  "with_previous": today.day <= 7, "limit": RUN_MAX_LEADS, "ids": priority,
                  "error_before": now - timedelta(minutes=ERROR_RECHECK_MINUTES),
                  "missing_before": now - timedelta(days=NOT_FOUND_RECHECK_DAYS)}
        rows = []
        with self.db._get_cursor() as cur:
            if priority:
                cur.execute(self._PRIORITY_SQL, params)
                rows.extend(cur.fetchall())
            if full:
                cur.execute(self._DUE_SQL, params)
                seen = {str(r[0]) for r in rows}
                rows.extend(r for r in cur.fetchall() if str(r[0]) not in seen)
        return [(str(lead_id), str(phone or "")) for lead_id, phone in rows if phone]

    def run(self, reason="", now=None, budget_sec=RUN_BUDGET_SEC, full=True):
        """Спросить TEZ APP обо всех, кому пора (full=False — только о срочных). Возвращает сводку (она же —
        last_run)."""
        summary = {"reason": reason, "checked": 0, "found": 0, "clients": 0, "missing": 0, "errors": 0,
                   "stopped": "", "at": None}
        if not self.configured():
            summary["stopped"] = "not_configured"
            self.last_run = summary
            return summary
        now = now or _utcnow()
        summary["at"] = now.isoformat()
        with self._lock:
            priority, self._priority = list(self._priority), []
        due = self._due(now, priority, full=full)
        started = time.monotonic()
        errors_in_row = 0
        for position, (lead_id, phone) in enumerate(due):
            if time.monotonic() - started > budget_sec:
                summary["stopped"] = "budget"
                break
            if position and PAUSE_SEC:
                self._sleep(PAUSE_SEC)
            try:
                answer = self._lookup(phone) or {}
            except Exception as exc:  # noqa: BLE001 — чужой клиент: сбой — как «TEZ APP не ответил»
                answer = {"ok": False, "error": type(exc).__name__}
            if not answer.get("ok"):
                summary["errors"] += 1
                errors_in_row += 1
                self._write(lead_id, "", str(answer.get("error") or "TEZ APP не ответил")[:300], now)
                if errors_in_row >= MAX_ERRORS_IN_ROW:
                    summary["stopped"] = "tez_app_unavailable"
                    break
                continue
            errors_in_row = 0
            summary["checked"] += 1
            picked = pick_account(answer.get("accounts"))
            if picked:
                summary["found"] += 1
                summary["clients"] += picked[0] == KIND_CLIENT
            else:
                summary["missing"] += 1
            self._write(lead_id, encode(*picked) if picked else "", "", now)
        summary["elapsed_sec"] = round(time.monotonic() - started, 1)
        if due or summary["stopped"]:
            log.info("dial_list: аккаунты TEZ APP (%s): к поиску %d, спрошено %d, найдено %d (из них клиентов %d), "
                     "без аккаунта %d, ошибок %d%s", reason, len(due), summary["checked"], summary["found"],
                     summary["clients"], summary["missing"], summary["errors"],
                     f", остановлен: {summary['stopped']}" if summary["stopped"] else "")
        self.last_run = summary
        return summary

    def _write(self, lead_id, driver_id, error, now):
        """Итог по водителю. ID пишется только в пустой driver_id: найденное не перетирается."""
        with self.db._get_cursor() as cur:
            cur.execute("""
                UPDATE dial_list_leads
                SET driver_id = CASE WHEN driver_id = '' THEN %s ELSE driver_id END,
                    tez_account_checked_at = %s, tez_account_error = %s
                WHERE id = %s
            """, (driver_id, now, error, lead_id))
