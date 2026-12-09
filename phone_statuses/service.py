# -*- coding: utf-8 -*-
"""Статусы ОП для партнёров: событие смены статуса в очередь вебхуков и список текущих.

Событие ставит в очередь хвост записи статуса — ручки телефона (/api/operator/status_event) и
обхода пульса (phone_liveness): уже записанное событие, после его транзакции. Доставка — общая
для партнёров (partner_keys/webhooks.py): подпись, повторы, журнал доставок.

Пока на область никто не подписан, хвост в базу не ходит: «есть ли подписка» помнится минуту.
Подписался партнёр — события пойдут не позже чем через минуту.
"""

import logging
import threading
import time
from datetime import datetime, timedelta

from partner_keys import scopes as partner_scopes
from partner_keys import webhooks as partner_webhooks

from . import queries, rules

log = logging.getLogger(__name__)

SCOPE = partner_scopes.OP_PHONE_STATUSES
SUBSCRIBERS_TTL_SECONDS = 60
# Список текущих: кто выходил на линию за неделю. Дольше молчащий телефон — не сотрудник линии.
CURRENT_LOOKBACK = timedelta(days=7)


def _almaty_now():
    return datetime.now(rules.ALMATY).replace(tzinfo=None)


class PhoneStatusesService:
    """db — база (_get_cursor); groups(ids, день) → {id: {'status_group': …}} — группа ОП на
    дату (Database.get_operator_status_groups); без неё событие уходит без группы."""

    def __init__(self, db, *, groups=None, now=None, clock=None, subscribers_ttl=SUBSCRIBERS_TTL_SECONDS):
        self.db = db
        self._groups = groups
        self._now = now or _almaty_now
        self._clock = clock or time.monotonic
        self._ttl = max(0, int(subscribers_ttl))
        self._lock = threading.Lock()
        self._subscribed = None
        self._subscribed_until = 0.0

    # ── подписка ───────────────────────────────────────────────────────────
    def has_subscribers(self):
        """Есть ли кому слать. Помнится SUBSCRIBERS_TTL_SECONDS; сбой базы — «некому»."""
        now = self._clock()
        with self._lock:
            if self._subscribed is not None and now < self._subscribed_until:
                return self._subscribed
        try:
            with self.db._get_cursor() as cursor:
                value = queries.has_subscribers(cursor, SCOPE)
        except Exception:                                # noqa: BLE001
            log.warning('Статусы ОП для партнёров: подписки не прочитаны', exc_info=True)
            return False
        with self._lock:
            self._subscribed = value
            self._subscribed_until = now + self._ttl
        return value

    def forget_subscribers(self):
        """Подписку только что поменяли — следующее событие спросит базу заново."""
        with self._lock:
            self._subscribed = None
            self._subscribed_until = 0.0

    # ── группы ОП ──────────────────────────────────────────────────────────
    def _groups_for(self, ids, day):
        if not ids or self._groups is None:
            return {}
        try:
            found = self._groups(list(ids), day) or {}
        except Exception:                                # noqa: BLE001
            log.warning('Статусы ОП для партнёров: группы не прочитаны', exc_info=True)
            return {}
        return {int(key): (value or {}).get('status_group') for key, value in found.items()}

    # ── событие ────────────────────────────────────────────────────────────
    def on_status_event(self, operator_id, status_key, state_note, event_at, result):
        """Хвост записи события статуса телефона. → число поставленных доставок.

        0 — событие не для партнёра: повтор доставки или того же состояния, фаза звонка,
        незнакомое слово, не ОП, тот же статус партнёра, что и до него, или подписки нет."""
        if not isinstance(result, dict) or result.get('duplicate') or result.get('noop'):
            return 0
        event_id = result.get('event_id')
        if not event_id:
            return 0
        code = rules.code_of(status_key)
        if code is None or not self.has_subscribers():
            return 0
        at = rules.local_naive(event_at)
        with self.db._get_cursor() as cursor:
            person = queries.subject(cursor, operator_id, at, event_id)
            if person is None:
                return 0
            previous = person.get('previous')
            previous_code = rules.code_of(previous['status_key']) if previous else None
            if not rules.changed(code, previous_code):
                return 0
            previous_at = queries.status_since(cursor, person['id'], previous) if previous_code else None
        group = self._groups_for([person['id']], at.date()).get(person['id'])
        payload = rules.event_document(
            person, code, at, reason=rules.reason_of(status_key, state_note), group=group,
            previous_code=previous_code, previous_at=previous_at)
        with self.db._get_cursor() as cursor:
            count = partner_webhooks.publish_with_cursor(cursor, SCOPE, rules.EVENT_CHANGED, payload)
        if count:
            partner_webhooks.wake()
        return count

    # ── список текущих ─────────────────────────────────────────────────────
    def current(self):
        """{'generated_at', 'operators': [...]} — тот же вид, что data события, без previous;
        at — с какого момента человек в этом статусе."""
        now = self._now()
        with self.db._get_cursor() as cursor:
            rows = queries.current(cursor, now - CURRENT_LOOKBACK)
        groups = self._groups_for([row['id'] for row in rows], now.date())
        items = []
        for row in rows:
            code = rules.code_of(row['status_key'])
            if code is None:
                continue
            # Время и причина — того события, которым человек вошёл в статус, а не последнего
            # повтора: после каждого звонка телефон снова присылает «Исход».
            items.append(rules.status_document(
                row, code, row['since'], reason=rules.reason_of(row['start_key'], row['start_note']),
                group=groups.get(row['id'])))
        return {'generated_at': rules.moment_iso(now), 'operators': items}

    def ping(self, key_id):
        """Проверка приёмника — одной подписке, по просьбе самого партнёра."""
        payload = {'note': 'Проверка адреса приёмника вебхука iCORE', 'events': list(rules.EVENTS)}
        return partner_webhooks.publish(self.db, SCOPE, rules.EVENT_PING, payload, key_id=key_id)
