# -*- coding: utf-8 -*-
"""Ответы из «Чатов Тез» в ночном сборе ChatApp (chatapp_messages) — работа оператора, а не робот.

Отправку из iCORE ChatApp записывает от нашего приложения (fromApp.id = CHATAPP_APP_ID) и от владельца
кабинета (created.id), а все правила «ручной ответ оператора» — дневная метрика «чаты» ОП Тез
(db/tez.py: refresh_tez_op_chat_metrics, Database._CHATAPP_HUMAN_OUT), атрибуция эпизодов и ИИ-оценка
(call_qa/subjects.py) — признают ручным только окно ChatApp (fromApp.id 'webchat'). Без этой правки
оператор, отвечающий из iCORE, выпал бы из «чатов» за день и из оценки.

Кто отправил — знает журнал отправок wazzup_pilot_outbox (account='tez', тот же id сообщения, что
вернул ChatApp). Такая строка сбора получает app_id 'webchat' (ответ человека из окна, как в ChatApp) и
employee_id — сотрудника ChatApp этого человека из chatapp_operator_map; если человек в ChatApp не
заведён — его двойника с отрицательным id (-id пользователя), привязанного к нему же. Шаблоны
автообзвона (тоже наше приложение) не трогаются: их как работу оператора не считали и не считают.
"""

from . import ACCOUNT

ICORE_ROLE_NAME = 'iCORE'


def _senders(cursor, message_ids):
    cursor.execute("""
        SELECT o.message_id, o.user_id, u.name
          FROM wazzup_pilot_outbox o
          LEFT JOIN users u ON u.id = o.user_id
         WHERE o.account = %s AND o.message_id = ANY(%s) AND o.state = 'sent'
    """, (ACCOUNT, sorted(message_ids)))
    return {row[0]: (int(row[1]), row[2]) for row in cursor.fetchall()}


def _employee_for(cursor, user_id, user_name, cache):
    """Сотрудник ChatApp человека: его привязка из chatapp_operator_map (самая свежая не-бот) или
    двойник -user_id (заводится один раз)."""
    if user_id in cache:
        return cache[user_id]
    cursor.execute("""
        SELECT employee_id FROM chatapp_operator_map
         WHERE user_id = %s AND NOT is_bot AND employee_id > 0
         ORDER BY updated_at DESC, employee_id DESC LIMIT 1
    """, (user_id,))
    row = cursor.fetchone()
    if row:
        cache[user_id] = int(row[0])
        return cache[user_id]
    twin = -int(user_id)
    cursor.execute("""
        INSERT INTO chatapp_operator_map (employee_id, employee_name, role_name, user_id, is_bot, updated_at)
        VALUES (%s, %s, %s, %s, FALSE, now())
        ON CONFLICT (employee_id) DO UPDATE SET user_id = EXCLUDED.user_id,
            employee_name = COALESCE(EXCLUDED.employee_name, chatapp_operator_map.employee_name)
    """, (twin, user_name, ICORE_ROLE_NAME, user_id))
    cache[user_id] = twin
    return twin


def attribute_icore_sends(cursor, rows, own_app_id):
    """Строки сбора (tez.chatapp_client.message_row) с отправками iCORE → строки ответа оператора.
    Меняет rows на месте; возвращает число переписанных строк."""
    if not own_app_id:
        return 0
    ids = {row['message_id'] for row in rows
           if row.get('side') == 'out' and row.get('app_id') == own_app_id and row.get('message_id')}
    if not ids:
        return 0
    senders = _senders(cursor, ids)
    if not senders:
        return 0
    cache, changed = {}, 0
    for row in rows:
        sender = senders.get(row.get('message_id')) if row.get('app_id') == own_app_id else None
        if not sender:
            continue
        row['employee_id'] = _employee_for(cursor, sender[0], sender[1], cache)
        row['app_id'] = 'webchat'
        row['app_sender'] = 'employee'
        changed += 1
    return changed
