# -*- coding: utf-8 -*-
"""Что портал уже знает о водителе: статусы АВР, аккаунты, карточки из общего кеша."""

import json
from datetime import date, datetime

from psycopg2.extras import Json

# Сколько живёт строка водителя, о котором больше не спрашивают.
STATE_DAYS = 120
# Месяцев статусов в строке: три показываем, остальное — запас на смену месяца.
MONTHS_KEPT = 6


def _document(value, default):
    if isinstance(value, str):
        value = json.loads(value)
    return default if value is None else value


def load(cursor, iin):
    """{'months': {месяц: {'status', 'signed_at', 'checked_at'}}, 'accounts': [(id, парк)] | None,
    'accounts_checked_at'}. О водителе ещё не спрашивали — пустое состояние."""
    cursor.execute('SELECT months, accounts, accounts_checked_at FROM driver_edo_states WHERE iin = %s', (iin,))
    row = cursor.fetchone()
    if not row:
        return {'months': {}, 'accounts': None, 'accounts_checked_at': None}
    months = {}
    for key, entry in _document(row[0], {}).items():
        months[date.fromisoformat(key + '-01')] = dict(entry, checked_at=datetime.fromisoformat(entry['checked_at']))
    accounts = _document(row[1], None)
    return {'months': months, 'accounts': None if accounts is None else [tuple(pair) for pair in accounts],
            'accounts_checked_at': row[2]}


def save_months(cursor, iin, entries):
    """Записать ответы Sapar по месяцам; остальные месяцы строки остаются."""
    fresh = {month.strftime('%Y-%m'): dict(entry, checked_at=entry['checked_at'].isoformat())
             for month, entry in entries.items()}
    cursor.execute(
        """
        INSERT INTO driver_edo_states AS state (iin, months) VALUES (%(iin)s, %(months)s)
        ON CONFLICT (iin) DO UPDATE
           SET months = (SELECT COALESCE(jsonb_object_agg(key, value), '{}'::jsonb)
                           FROM (SELECT key, value FROM jsonb_each(state.months || EXCLUDED.months)
                                  ORDER BY key DESC LIMIT %(kept)s) latest),
               updated_at = now()
        """, {'iin': iin, 'months': Json(fresh), 'kept': MONTHS_KEPT})


def save_accounts(cursor, iin, accounts):
    cursor.execute(
        """
        INSERT INTO driver_edo_states (iin, accounts, accounts_checked_at) VALUES (%(iin)s, %(accounts)s, now())
        ON CONFLICT (iin) DO UPDATE
           SET accounts = EXCLUDED.accounts, accounts_checked_at = now(), updated_at = now()
        """, {'iin': iin, 'accounts': Json([list(pair) for pair in accounts])})


def touch(cursor, iin):
    """О водителе спросили, хотя нового не узнали: строка ещё нужна."""
    cursor.execute('UPDATE driver_edo_states SET updated_at = now() WHERE iin = %s', (iin,))


def load_cards(cursor, accounts):
    """Карточки аккаунтов водителя из общего кеша «Провайдера ЭДО» (fleet_edm_card_providers)."""
    ids = [account for account, _park in accounts or ()]
    if not ids:
        return []
    cursor.execute(
        """
        SELECT provider_name, provider_changed_at, changed_at_read, checked_at, previous_provider_name
          FROM fleet_edm_card_providers
         WHERE contractor_id = ANY(%s)
        """, (ids,))
    return [{'provider': str(row[0] or '').strip(), 'since': row[1], 'since_read': bool(row[2]),
             'checked_at': row[3], 'previous': str(row[4] or '').strip() or None} for row in cursor.fetchall()]


def cleanup(cursor, days=STATE_DAYS):
    cursor.execute('DELETE FROM driver_edo_states WHERE updated_at < now() - make_interval(days => %s)', (int(days),))
    return cursor.rowcount
