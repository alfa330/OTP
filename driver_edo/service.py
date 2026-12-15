# -*- coding: utf-8 -*-
"""Один вопрос ручки «ЭДО водителя» целиком.

Договор с партнёром — ответ не дольше 15 секунд, и молчание источника — не ошибка запроса, а последние известные
данные. Поэтому источники спрашиваем параллельно (три месяца Sapar и карточка водителя) и ждём до общего срока
BUDGET_SEC. Не успел Sapar — refresh: failed и статусы из прошлого ответа; не успел кабинет — провайдер из кеша или
«не знаем». Опоздавший ответ кабинета всё равно ляжет в кеш, и следующий вопрос его застанет.

Нити у Sapar и у кабинета разные: кабинет под нагрузкой отвечает секунды, и его хвосты не должны занимать место
статусам. Курсор на время походов в сеть не держим.
"""

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from dial_list.activation_sources import SourceError
from fleet_edm import queries as edm_queries

from . import rules, sources, store

log = logging.getLogger(__name__)

# Срок на источники. Договор — 15 секунд на весь ответ, остальное — база, сеть и запас.
BUDGET_SEC = 11.0
SAPAR_WORKERS = 12
DRIVER_WORKERS = 4
# Аккаунты водителя меняются редко; «водителя нет» перепроверяем скоро: его могли только что завести.
ACCOUNTS_FRESH = timedelta(days=3)
NO_ACCOUNTS_FRESH = timedelta(minutes=10)
# Карточек за один вопрос: первая может оказаться закрытой для учётки или без провайдера.
CARDS_PER_QUESTION = 2

DONE, SKIPPED, FAILED = 'done', 'skipped', 'failed'


def empty(status, refresh=SKIPPED, refreshed_at=None, **extra):
    """Ответ без данных о водителе — той же формы, что и с данными."""
    return dict({'status': status, 'refresh': refresh, 'refreshed_at': refreshed_at, 'driver': None, 'acts': []}, **extra)


class DriverEdo:
    """db — база портала; documents(iin, month), crm, cabinet — источники (sources.py), в тестах — двойники."""

    def __init__(self, db, *, documents=None, crm=None, cabinet=None, now=None, budget=BUDGET_SEC):
        self._db = db
        self._documents = documents or sources.documents
        self._crm = crm or sources.Crm()
        self._cabinet = cabinet or sources.Cabinet(db)
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._budget = budget
        self._lock = threading.Lock()
        self._pools = None

    def _pool(self, index):
        with self._lock:
            if self._pools is None:
                self._pools = (ThreadPoolExecutor(SAPAR_WORKERS, thread_name_prefix='driver-edo-sapar'),
                               ThreadPoolExecutor(DRIVER_WORKERS, thread_name_prefix='driver-edo-card'))
            return self._pools[index]

    def look(self, iin, *, refresh):
        """Ответ ручки по настоящему ИИН (проверенному): словарь без служебных полей запроса."""
        deadline = time.monotonic() + self._budget
        now = self._now()
        months = rules.closed_months(now)
        with self._db._get_cursor() as cursor:
            state = store.load(cursor, iin)
            store.touch(cursor, iin)
        # Обновление не просили, но показать нечего (первый вопрос, новый месяц) — спрашиваем сразу все три.
        ask = refresh or any(month not in state['months'] for month in months)
        asked = {month: self._pool(0).submit(self._entry, iin, month) for month in months} if ask else {}
        driver = self._pool(1).submit(self._driver, iin, state, refresh, now)

        fresh = {month: entry for month, future in asked.items()
                 if (entry := self._wait(future, deadline, 'Sapar')) is not None}
        if fresh:
            with self._db._get_cursor() as cursor:
                store.save_months(cursor, iin, fresh)
        entries = {**state['months'], **fresh}
        done = DONE if len(fresh) == len(asked) else FAILED
        outcome = done if ask else SKIPPED

        accounts, info = self._wait(driver, deadline, 'карточка водителя') or (state['accounts'], self._cached(state))
        known = [entries[month] for month in months if entries.get(month)]
        if not known:
            return empty('error', outcome)
        checked_at = rules.refreshed_at(months, entries)
        if accounts == [] and len(known) == len(months) and all(entry['status'] == rules.NO_RECORD for entry in known):
            return empty('not_found', outcome, checked_at)
        return {'status': 'ok', 'refresh': outcome, 'refreshed_at': checked_at, 'driver': rules.driver(info),
                'acts': rules.acts(months, entries, info)}

    def _wait(self, future, deadline, what):
        """Ответ источника до срока или None. Что случилось — в лог, без ИИН."""
        try:
            return future.result(timeout=max(0.0, deadline - time.monotonic()))
        except TimeoutError:
            log.warning('driver_edo: %s не уложилась в срок', what)
        except SourceError as error:
            log.warning('driver_edo: %s: %s', what, error)
        except Exception:                                # noqa: BLE001 — один источник не роняет ответ
            log.exception('driver_edo: %s — сбой', what)
        return None

    def _entry(self, iin, month):
        return rules.act_entry(self._documents(iin, month), self._now())

    # ── Аккаунты и провайдер ────────────────────────────────────────────────
    def _driver(self, iin, state, refresh, now):
        """(аккаунты или None, провайдер или None). Молчание одного источника не отменяет знания из другого."""
        accounts = self._accounts(iin, state, now)
        info = self._cached({'accounts': accounts})
        if not accounts or rules.provider_is_fresh(info, now, refresh=refresh):
            return accounts, info
        try:
            for driver_id, park_id in accounts[:CARDS_PER_QUESTION]:
                card = self._cabinet.card(park_id, driver_id)
                if card is None:
                    continue
                with self._db._get_cursor() as cursor:
                    edm_queries.save_card_providers(cursor, [(driver_id, park_id) + card])
                if card[0]:
                    break
        except SourceError as error:
            log.warning('driver_edo: провайдер — из кеша: %s', error)
        return accounts, self._cached({'accounts': accounts})

    def _accounts(self, iin, state, now):
        accounts, checked_at = state['accounts'], state['accounts_checked_at']
        if accounts is not None and now - checked_at < (ACCOUNTS_FRESH if accounts else NO_ACCOUNTS_FRESH):
            return accounts
        try:
            accounts = self._crm.accounts(iin)
        except SourceError as error:
            log.warning('driver_edo: аккаунты водителя — прежние: %s', error)
            return accounts or None                      # прежнее «нет» без свежего ответа — уже не ответ
        with self._db._get_cursor() as cursor:
            store.save_accounts(cursor, iin, accounts)
        return accounts

    def _cached(self, state):
        with self._db._get_cursor() as cursor:
            return rules.provider_of(store.load_cards(cursor, state['accounts']))
