# -*- coding: utf-8 -*-
"""Запись и чтение удержания звонка (схема — schema.py). Время — местное Алматы без пояса, как у статусов телефона."""

# Удержание дольше этого — телефон, скорее всего, умер, не сняв его: на табло не показываем. Разговор с клиентом на
# музыке столько не длится, а «на удержании 9 часов» на стене читалось бы как работа.
MAX_HOLD_HOURS = 4


def set_hold(cursor, user_id, held, at):
    """held=True — держит звонок с момента at (повтор не сдвигает начало); False — снял."""
    cursor.execute(
        """
        INSERT INTO icore_phone_call_holds (user_id, held, since, updated_at)
        VALUES (%(user_id)s, %(held)s, CASE WHEN %(held)s THEN %(at)s END, NOW())
        ON CONFLICT (user_id) DO UPDATE SET
            since = CASE
                WHEN NOT EXCLUDED.held THEN NULL
                WHEN icore_phone_call_holds.held AND icore_phone_call_holds.since IS NOT NULL
                    THEN icore_phone_call_holds.since
                ELSE EXCLUDED.since
            END,
            held = EXCLUDED.held,
            updated_at = NOW()
        """,
        {'user_id': int(user_id), 'held': bool(held), 'at': at})


def held_since(cursor, user_ids, now):
    """{user_id: момент постановки} тех, кто держит звонок сейчас (не дольше MAX_HOLD_HOURS)."""
    ids = sorted({int(value) for value in (user_ids or []) if value is not None})
    if not ids:
        return {}
    cursor.execute(
        """
        SELECT user_id, since FROM icore_phone_call_holds
         WHERE user_id = ANY(%s) AND held AND since IS NOT NULL
           AND since >= %s::timestamp - make_interval(hours => %s)
        """,
        (ids, now, MAX_HOLD_HOURS))
    return {int(user_id): since for user_id, since in cursor.fetchall()}
