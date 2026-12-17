# -*- coding: utf-8 -*-
"""HTTP «Табло ОП»: один снимок для всех зрителей.

    GET /api/op_wallboard/snapshot       снимок дня: итоги, часы, люди, разрезы по группам
    GET /api/op_wallboard/journal        журнал статусов одного сотрудника за сутки (?operator_id=,
                                         верификатор со стены «Чата» — &direction=chat)
    GET /api/op_wallboard/chat_snapshot  направление «Чат»: чаты верификаторов (#367) — с 26.11.2026
                                         в Syntony (syntony_chats/verifiers.py), раньше — Wazzup
    GET /api/op_wallboard/chat_export    то же за период файлом .xlsx (?date_from=&date_to=)
    POST /api/op_wallboard/chat_status   «Чат»: статус верификатора — уходит в Syntony (10.12.2026)
    GET /api/op_wallboard/live           SSE «сейчас» в реальном времени (коннектор АТС, 22.10.2026)

Доступ — как у табло Тез КЦ и СЗоВ: глобальные админы, глава отдела продаж и его
супервайзеры. Граница отдела строгая. Зависимости приходят аргументами фабрики:
проверки прав, кэш снимков и каталог статусов живут в bot_schedule2, и обратный
импорт был бы циклом.

Момент ответа (SL, ожидание, разговор) берётся не из CDR, а из событий iCORE Phone за
сутки — см. `snapshot.attach_answer_moments` и докстринг `snapshot`. «Принятие лида в
работу» — из снимка сделок «Воронки ОП» и звонков по их телефонам, см. `lead_speed`.

Реальное время (поток /live)
----------------------------
Снимок дня тяжёлый (касания, события телефонов, группы) и считается раз в TTL на всех. Всё,
что меняется ежесекундно, едет поверх него потоком, без опроса:
  * звонок станции изменился (коннектор АТС → pbx/realtime.py) — кадр `live`: живые статусы
    людей, «сейчас» отдела и групп, очередь — `snapshot.live_patch` от того же снимка;
  * человек сменил статус в телефоне — его строка обновляется в снимке одним запросом
    (`snapshot.set_status`) и уходит кадром `live`;
  * мост прислал новые касания — кэш снимка сбрасывается и поток говорит `refresh`: экран
    перечитывает снимок сразу, а не через свой опрос.
Поток недоступен (лимит мест, нет слушателя) — экран живёт на опросе снимка, как раньше.
"""

import json
import logging
import threading
import time
from collections import deque
from io import BytesIO
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from flask import Blueprint, Response, jsonify, request, send_file

from cdr import directory as directory_mod, leads as cdr_leads_mod, queries, touches as touches_mod, zones
from syntony_chats import statuses as syntony_statuses_mod
from syntony_chats import verifiers as verifiers_mod
from syntony_inbox import status as status_push_mod
from syntony_window import client as syntony_window_client
from test_numbers import keys as test_keys
from . import (chat as chat_mod, chat_export as chat_export_mod, lead_speed as lead_speed_mod,
               snapshot as snapshot_mod)

log = logging.getLogger(__name__)

DEPARTMENT_CODE = 'op'
_DEPARTMENT_CACHE_TTL = 600  # отделы меняются раз в никогда
_ALMATY = ZoneInfo('Asia/Almaty')

# Поток «сейчас»: пульс SSE-комментарием, предел жизни соединения (переподключение заодно
# освежает снимок у зрителя) и не чаще чем раз в столько секунд «перечитай снимок»: мост
# присылает касания раз в 20 с, а пересчёт дня — самое тяжёлое, что делает табло.
LIVE_HEARTBEAT_SECONDS = 20
LIVE_STREAM_MAX_SECONDS = 600
LIVE_REFRESH_MIN_SECONDS = 5
# Сколько помнить смену статуса, чтобы доприменить её к пересчитанному снимку: дольше любого
# пересчёта (секунды) и опроса снимка (10 с).
RECENT_STATUS_SECONDS = 120


def _local_now():
    return datetime.now(_ALMATY).replace(tzinfo=None).strftime('%Y-%m-%dT%H:%M:%S')


def load_phone_events(cursor, operator_ids, day, lookback_hours=0):
    """События телефонов операторов за сутки табло: {operator_id, event_at, status_key}.

    Только живые события iCORE Phone (`client_event_id IS NOT NULL`) — в той же таблице
    лежат сегменты ночных импортов, а они не про секунду ответа. Окно с запасом на
    рассинхрон часов до полуночи и на звонок, начатый в 23:59 и закончившийся после.
    Индекс (operator_id, event_at) есть; за сутки ОП это единицы тысяч строк.

    `lookback_hours` раздвигает окно назад: снимку нужен вечер прошлых суток, чтобы вход
    ночной смены лёг на её начало, а не на полночь (`snapshot.entry_moment`). Сопоставлению
    ответов лишние вечерние события не мешают — касания у него только из этих суток."""
    ids = sorted({int(v) for v in (operator_ids or []) if v is not None})
    if not ids:
        return []
    day_start = datetime.combine(day, datetime.min.time())
    cursor.execute("""
        SELECT operator_id, event_at, status_key
          FROM operator_status_events
         WHERE operator_id = ANY(%s)
           AND client_event_id IS NOT NULL
           AND event_at >= %s AND event_at < %s
         ORDER BY event_at, id
    """, (ids, day_start - timedelta(minutes=1, hours=lookback_hours),
          day_start + timedelta(hours=25)))
    return [{'operator_id': row[0], 'event_at': row[1], 'status_key': row[2]}
            for row in cursor.fetchall()]


def load_journal_events(cursor, operator_id, day, lookback_hours=snapshot_mod.ENTRY_LOOKBACK_HOURS):
    """События телефона одного сотрудника для журнала: [(время, ключ)] с вечера прошлых суток.

    То же окно и тот же фильтр, что у снимка, — иначе вход в журнале и в столбце разошёлся бы."""
    day_start = datetime.combine(day, datetime.min.time())
    cursor.execute("""
        SELECT event_at, status_key
          FROM operator_status_events
         WHERE operator_id = %s
           AND client_event_id IS NOT NULL
           AND event_at >= %s AND event_at < %s
         ORDER BY event_at, id
    """, (int(operator_id), day_start - timedelta(minutes=1, hours=lookback_hours),
          day_start + timedelta(hours=25)))
    return [(row[0], row[1]) for row in cursor.fetchall()]


def load_group_memberships(cursor, operator_ids, day):
    """{operator_id: {group_id, group_name, model}} — группа сотрудника на сутки табло.

    Та же выборка членства, что у состава Тез КЦ (`get_tez_wallboard_operators`): действующее на
    дату, при пересечении — с самым поздним началом. Индекс (operator_id, start_date) есть."""
    ids = sorted({int(v) for v in (operator_ids or []) if v is not None})
    if not ids:
        return {}
    cursor.execute("""
        SELECT DISTINCT ON (m.operator_id)
               m.operator_id, g.id, g.name, LOWER(COALESCE(g.calculation_model_code, ''))
          FROM group_operator_memberships m
          JOIN groups g ON g.id = m.group_id
         WHERE m.operator_id = ANY(%s)
           AND m.start_date <= %s
           AND (m.end_date IS NULL OR m.end_date >= %s)
         ORDER BY m.operator_id, m.start_date DESC, m.id DESC
    """, (ids, day, day))
    return {int(row[0]): {'group_id': int(row[1]), 'group_name': row[2] or '', 'model': row[3] or ''}
            for row in cursor.fetchall()}


def load_queue_answers(cursor, day, days=snapshot_mod.QUEUE_OWNER_LOOKBACK_DAYS, table='cdr_touches'):
    """Тройки (очередь, внутренний номер, принятых) за неделю — сырьё для
    `snapshot.queue_owner_groups`. Тот же проход по call_day, что у длин автоинформаторов."""
    cursor.execute("""
        SELECT queue, ext, count(*)
          FROM """ + table + """
         WHERE call_day BETWEEN %s AND %s
           AND call_type = %s
           AND talk_seconds > 0
           AND queue <> ''
           AND ext <> ''
           AND """ + test_keys.sql_not_test(table + '.phone', digits=True) + """
         GROUP BY 1, 2
    """, (day - timedelta(days=days), day, snapshot_mod.touches_mod.TYPE_IN))
    return [(row[0], row[1], int(row[2])) for row in cursor.fetchall()]


ANNOUNCEMENT_LOOKBACK_DAYS = 7


def load_announcement_deltas(cursor, day, days=ANNOUNCEMENT_LOOKBACK_DAYS):
    """Тройки (очередь, started_at − приход, число строк) по входящим за последние сутки —
    сырьё для `snapshot.announcement_seconds_from_deltas`.

    `started_at` — наивное время Алматы, а EXTRACT(EPOCH) считает наивное время UTC, поэтому
    перед вычитанием epoch прихода из linkedid снимаем те же пять часов, что и везде в разделе
    (у Казахстана одна зона без перевода, см. cdr/queries.now_almaty)."""
    cursor.execute("""
        SELECT split_part(queue, ',', 1) AS q,
               (EXTRACT(EPOCH FROM started_at - interval '5 hours')::bigint
                    - split_part(linkedid, '.', 1)::bigint) AS delta,
               count(*)
          FROM cdr_touches
         WHERE call_day BETWEEN %s AND %s
           AND call_type LIKE 'Входящий%%'
           AND queue <> ''
           AND linkedid ~ '^[0-9]+\\.[0-9]+$'
           AND """ + test_keys.sql_not_test('cdr_touches.phone', digits=True) + """
         GROUP BY 1, 2
    """, (day - timedelta(days=days), day))
    return [(row[0], int(row[1]), int(row[2])) for row in cursor.fetchall()]


def load_lead_deals(cursor, day, direction=lead_speed_mod.LEAD_DIRECTION,
                    source=lead_speed_mod.LEAD_SOURCE):
    """Сделки «Основы» из снимка «Воронки ОП», созданные в эти сутки: ключ, создание, телефоны.

    Сутки сделки amoCRM в снимке — дата её создания (`op_funnel.sources.amo_rows`), поэтому
    `work_day` отбирает ровно созданные сегодня, по индексу (direction_code, work_day). Около
    тысячи строк в сутки.

    Сделка, все номера которой — из реестра тестовых (test_numbers), в плитку не идёт:
    её завёл робот пропущенных по тестовому звонку или сам тестировщик."""
    cursor.execute("""
        SELECT lead_key, created_at, phones, phone
          FROM op_funnel_leads
         WHERE direction_code = %s AND source = %s AND work_day = %s
           AND created_at IS NOT NULL
    """, (direction, source, day))
    deals = [{'lead_key': row[0], 'created_at': row[1], 'phones': row[2] or '', 'phone': row[3] or ''}
             for row in cursor.fetchall()]
    test_numbers = test_keys.load_keys(cursor)
    return [deal for deal in deals
            if not test_keys.all_test(cdr_leads_mod.lead_phones(deal), test_numbers)]


def load_lead_touches(cursor, day, grace=cdr_leads_mod.GRACE):
    """Исходящие и принятые входящие суток — сырьё `lead_speed.take_speed`.

    С хвостом прошлых суток длиной в допуск окна сделки: сделка, заведённая в 00:01, владеет
    звонком 23:59 — так же читает и режим «Сделки» (`cdr.lead_queries.TOUCH_LOOKBACK_DAYS`).
    Без фильтра по телефонам: тысяча номеров массивом стоит базе дороже, чем две тысячи строк
    суток по индексу call_day, а отбор по телефонам сделок — дело памяти."""
    day_start = datetime.combine(day, datetime.min.time())
    cursor.execute("""
        SELECT started_at, phone, ext, call_type, talk_seconds, dial_seconds, queue, recording_url
          FROM cdr_touches
         WHERE call_day BETWEEN %s AND %s
           AND started_at >= %s
           AND (call_type = %s OR (call_type = %s AND talk_seconds > 0))
           AND """ + test_keys.sql_not_test('cdr_touches.phone', digits=True) + """
    """, (day - timedelta(days=1), day, day_start - grace, touches_mod.TYPE_OUT, touches_mod.TYPE_IN))
    return [{'started_at': row[0], 'phone': row[1] or '', 'ext': row[2] or '', 'call_type': row[3],
             'talk_seconds': int(row[4] or 0), 'dial_seconds': int(row[5] or 0),
             'queue': row[6] or '', 'recording_url': row[7] or ''}
            for row in cursor.fetchall()]


def load_lead_sync_age(cursor, day, direction=lead_speed_mod.LEAD_DIRECTION,
                       source=lead_speed_mod.LEAD_SOURCE):
    """Сколько секунд назад сделки этих суток последний раз перечитались удачно; None — ни разу.

    Только прогоны, чей период накрывает сутки: инкремент пишет период «сегодня», а ночная
    выгрузка (вчера и позавчера) и догрузка прошлых дней из «Касаний» сегодняшних сделок не
    трогают — с ними замерший список выглядел бы свежим. Возраст считает база: метки журнала —
    её NOW(), то есть UTC без пояса, а у процесса часы Алматы, и разность «своё минус чужое»
    промахнулась бы на пять часов."""
    cursor.execute("""
        SELECT EXTRACT(EPOCH FROM (NOW() - MAX(finished_at)))
          FROM op_funnel_sync_runs
         WHERE direction_code = %s AND source = %s AND status = 'ok'
           AND period_from <= %s AND period_to >= %s
    """, (direction, source, day, day))
    row = cursor.fetchone()
    return int(row[0]) if row and row[0] is not None else None


# Аккаунт Wazzup верификаторов. «Поток» (второй аккаунт) на табло не идёт — решение владельца
# 25.09.2026, да и приходит он забором раз в десять минут, а не вебхуком.
CHAT_ACCOUNT = 'op'


def load_chat_messages(cursor, since, until, account=CHAT_ACCOUNT):
    """Сообщения аккаунта за [since, until) — сырьё `chat.classify`.

    Границы — наивное время Алматы; `dt` в базе — timestamptz, поэтому границы переводим тем же
    `AT TIME ZONE`, что и аналитика «Чатов ОП» (иначе сутки съезжают на пять часов). Автор
    исходящего — через карту Wazzup, бот там помечен. Индекс (account, dt) есть; за сутки
    аккаунта это около шести тысяч строк.

    Без ORDER BY намеренно: порядок наводит `chat.split_episodes`, а сортировка недели в базе
    на 256 МБ уходила на диск (замер 25.09.2026: external merge 5 МБ)."""
    cursor.execute("""
        SELECT w.channel_id, w.chat_id, (w.dt AT TIME ZONE 'Asia/Almaty'), w.is_echo,
               map.user_id, COALESCE(map.is_bot, FALSE), w.message_id, w.author_id, w.type
          FROM wazzup_messages w
          LEFT JOIN wazzup_operator_map map ON map.author_id = w.author_id
         WHERE w.account = %s
           AND NOT w.is_deleted
           AND w.dt >= (%s::timestamp AT TIME ZONE 'Asia/Almaty')
           AND w.dt < (%s::timestamp AT TIME ZONE 'Asia/Almaty')
           AND """ + test_keys.sql_not_test(test_keys.wazzup_phone_sql('w'), digits=True) + """
    """, (account, since, until))
    return [{'channel_id': row[0], 'chat_id': row[1], 'at': row[2], 'is_echo': bool(row[3]),
             'user_id': row[4], 'is_bot': bool(row[5]), 'message_id': row[6],
             'author_id': row[7], 'type': row[8]}
            for row in cursor.fetchall()]


def load_chat_waiting(cursor, keys, account=CHAT_ACCOUNT):
    """{(канал, чат): с какого момента ждёт или None} — счётчик «Ожидают ответа» «Чатов ОП».

    Счётчик (wazzup/unread.py) закрывает ожидание ответом сотрудника и кнопкой «Ответ не нужен»,
    а сообщения табло знают только про ответ. Спрашиваем лишь чаты-кандидаты (клиент писал за час,
    `chat.waiting_candidates`) — точечно по ключу. Чата, которого счётчик не ведёт (Global, не
    WhatsApp), в ответе нет: для него остаётся правило сообщений. Время — наивное Алматы, как у
    табло; ожидание счётчик ведёт по времени отправки клиентом (wazzup_dt), если оно известно."""
    keys = sorted(keys or ())
    if not keys:
        return {}
    cursor.execute("""
        SELECT s.channel_id, s.chat_id,
               (SELECT MIN(u.sent_at) FROM wazzup_unanswered_messages u
                 WHERE u.account = s.account AND u.channel_id = s.channel_id
                   AND u.chat_id = s.chat_id) AT TIME ZONE 'Asia/Almaty'
          FROM unnest(%s::text[], %s::text[]) AS k(channel_id, chat_id)
          JOIN wazzup_chat_read_state s
            ON s.account = %s AND s.channel_id = k.channel_id AND s.chat_id = k.chat_id
    """, ([key[0] for key in keys], [key[1] for key in keys], account))
    return {(row[0], row[1]): row[2] for row in cursor.fetchall()}


def load_chat_last_message_at(cursor, account=CHAT_ACCOUNT):
    """Время последнего сообщения аккаунта (наивное, Алматы) — жив ли поток вебхука.

    Любого сообщения, включая рассылки: вопрос здесь о доставке, а не о работе людей. MAX(dt)
    идёт обратным проходом по индексу (account, dt)."""
    cursor.execute("""
        SELECT MAX(dt) AT TIME ZONE 'Asia/Almaty' FROM wazzup_messages WHERE account = %s
    """, (account,))
    row = cursor.fetchone()
    return row[0] if row else None


def load_syntony_window(cursor, since, until, channels, is_test_sql=None):
    """Переписка номеров верификаторов в Syntony за [since, until) — см. verifiers.load_window."""
    return verifiers_mod.load_window(cursor, since=since, until=until, channels=channels,
                                     is_test_sql=is_test_sql)


def load_syntony_replies(cursor, since, until):
    """Ответы сотрудников по всей сети Syntony — онлайн по ответам (verifiers.load_replies)."""
    return verifiers_mod.load_replies(cursor, since=since, until=until)


def load_syntony_state(cursor):
    """Отметки сторожа Syntony и самое раннее сообщение — свежесть данных (verifiers.load_state)."""
    return verifiers_mod.load_state(cursor)


def load_syntony_statuses(cursor, since, until):
    """Интервалы статусов Syntony всей сети за [since, until) — статусы людей на стене (с 07.12.2026)."""
    return verifiers_mod.load_statuses(cursor, since=since, until=until)


def load_syntony_status_state(cursor):
    """Отметки сторожа статусов Syntony — свежи ли статусы (verifiers.statuses_live)."""
    return verifiers_mod.load_status_state(cursor)


def load_pushed_statuses(cursor, user_ids, since):
    """{id: (ключ, момент)} — статусы, которые iCORE отправил в Syntony и она их применила, не старше
    since (кнопка верификатора и меню на стене, 10.12.2026): стена видит их до перечитки сторожем."""
    return syntony_statuses_mod.load_pushed(cursor, user_ids, since)


def load_user_working(cursor, user_id):
    """Работает ли сотрудник: уволенному стена статус в Syntony не ставит."""
    cursor.execute("SELECT COALESCE(status, 'working') FROM users WHERE id = %s", (int(user_id),))
    row = cursor.fetchone()
    return bool(row) and str(row[0] or 'working').strip().lower() not in ('fired', 'dismissal')


def load_chat_verifiers(cursor, day_from, day_to=None):
    """{user_id: ФИО} — верификаторы: состоят в группе модели op_verificator.

    На одни сутки — действующее членство на дату (при пересечении — с самым поздним началом),
    та же выборка, что у групп телефонного табло. На период — все, кто был верификатором хоть
    день; по каким именно дням — `load_chat_verifier_days`."""
    return load_chat_verifier_days(cursor, day_from, day_to)[0]


def load_chat_verifier_days(cursor, day_from, day_to=None):
    """({user_id: ФИО}, {дата: множество id}) — верификаторы периода и состав на каждую дату.

    По дням, а не «хоть день периода»: сотрудник, перешедший в верификаторы 10-го, в выгрузке за
    месяц до 10-го остаётся сотрудником своей прежней группы — иначе один и тот же день давал бы
    разные цифры на стене и в файле за разные периоды."""
    day_to = day_to or day_from
    cursor.execute("""
        SELECT DISTINCT ON (m.operator_id, d.day) m.operator_id, u.name, d.day,
               LOWER(COALESCE(g.calculation_model_code, ''))
          FROM generate_series(%s::date, %s::date, interval '1 day') AS d(day)
          JOIN group_operator_memberships m
            ON m.start_date <= d.day::date AND (m.end_date IS NULL OR m.end_date >= d.day::date)
          JOIN groups g ON g.id = m.group_id
          JOIN users u ON u.id = m.operator_id
         ORDER BY m.operator_id, d.day, m.start_date DESC, m.id DESC
    """, (day_from, day_to))
    names, by_day = {}, {}
    for operator_id, name, day, model in cursor.fetchall():
        if model != chat_mod.VERIFIER_GROUP_MODEL:
            continue
        names[int(operator_id)] = name or ''
        by_day.setdefault(day.date() if hasattr(day, 'date') else day, set()).add(int(operator_id))
    return names, by_day


def make_department_resolver(db, code=DEPARTMENT_CODE):
    """id отдела по коду, с кэшем. Хардкодить id нельзя — он засеян, а не задан."""
    cache = {'ts': 0.0, 'id': None}

    def resolve():
        now = time.time()
        if cache['id'] is not None and now - cache['ts'] < _DEPARTMENT_CACHE_TTL:
            return cache['id']
        found = None
        for dept in (db.get_departments() or []):
            if str(dept.get('code') or '').strip().lower() == code:
                found = int(dept['id'])
                break
        cache.update(ts=now, id=found)
        return found
    return resolve


def make_guard(*, db, department_id, get_authenticated_requester, normalize_user_role,
               is_global_admin_requester, headed_department_id, is_supervisor_role):
    """(requester_id, отказ|None) — тот же порядок проверок, что у _tez_wallboard_guard.

    Глава отдела с базовой ролью admin — не глобальный админ (у _is_global_admin_requester
    для него False именно потому, что он возглавляет отдел), поэтому ветка «глава» стоит
    отдельно; без неё руководитель получил бы 403 на собственном табло."""
    def guard():
        requester_id, requester, auth_error = get_authenticated_requester()
        if auth_error:
            message, status_code = auth_error
            return None, (jsonify({"error": message}), status_code)
        role = normalize_user_role(requester[3])
        if is_global_admin_requester(role, requester_id):
            return requester_id, None
        dept = department_id()
        if dept is not None:
            if headed_department_id(requester_id) == dept:
                return requester_id, None
            if is_supervisor_role(role) and db.get_user_department_id(requester_id) == dept:
                return requester_id, None
        return requester_id, (jsonify({"error": "forbidden"}), 403)
    return guard


def build_op_wallboard_blueprint(*, db, require_api_key, build_cors_preflight_response, guard,
                                 department_id, snapshot_with_cache, restore_cache, persist_cache,
                                 status_entry, load_people, live_statuses,
                                 ttl_seconds=10, stale_max_seconds=600, retry_after_seconds=30,
                                 lock_wait_seconds=3, persist_interval_seconds=60,
                                 sl_seconds=snapshot_mod.DEFAULT_SL_SECONDS,
                                 ar_min_percent=snapshot_mod.DEFAULT_AR_MIN_PERCENT,
                                 ar_max_percent=snapshot_mod.DEFAULT_AR_MAX_PERCENT,
                                 chat_ttl_seconds=10, chat_messages_ttl_seconds=30, chat_stale_max_seconds=600,
                                 chat_settings=None, chat_export_max_days=chat_export_mod.MAX_DAYS,
                                 chat_syntony=None,
                                 lead_ttl_seconds=60, listen_connect=None, live_stream_limit=10,
                                 live_hub=None, live_loader=None,
                                 status_push=status_push_mod,
                                 status_push_configured=syntony_window_client.is_configured,
                                 zone=zones.OP, name='op_wallboard', url_prefix='/api/op_wallboard',
                                 board_label='Табло ОП', cache_direction='op', with_leads=True,
                                 with_chat=True, skip_short_drops=True, extend_totals=None,
                                 live_boards=None):
    """`live_loader()` → (идущие звонки станции, на связи ли коннектор) для сборки снимка;
    по умолчанию — из таблиц раздела «АТС» (pbx/). Подменяется в тестах.

    `chat_syntony` — чаты верификаторов по Syntony (26.11.2026): {'matcher': ФИО {id: имя} →
    resolve(имя автора Syntony) → id | None, 'is_test_sql': условие «номер тестовый»,
    'covers': сутки → считать ли по Syntony (по умолчанию verifiers.covers), 'channels': () →
    каналы верификаторов}. Без matcher — Wazzup, как до переезда.

    `status_push` — статусы в Syntony (syntony_inbox/status.py), `status_push_configured()` — есть ли
    у сервера ключ окна Syntony: меню статуса верификатора на стене «Чата» (10.12.2026).

    `zone` и всё после него — второе табло того же движка: «Линия» СЗоВ с переносом на FreePBX
    (12.2026). Отдел берёт свои звонки из своей таблицы (cdr/zones.py), сделок и чатов
    верификаторов у него нет. `extend_totals(day, parts)` — дополнить итоги суток звонками другого
    источника: в день переноса утро линии ещё в Oktell.

    `live_boards` — {код: живой канал другого табло}: он открывается по адресу этого с `?board=код`.
    На проде долгие соединения ходят особым маршрутом, и каждый адрес в нём прописан поимённо —
    новый адрес рвался бы каждые две с половиной минуты."""
    bp = Blueprint(name, __name__, url_prefix=url_prefix)
    cache = {'ts': 0.0, 'payload': None}
    lock = threading.Lock()
    label = board_label
    touches_table = zones.TABLES[zone]
    # Таблица касаний ОП — умолчание слоя запросов; называем её, только когда она другая.
    touches_from = {} if zone == zones.OP else {'table': touches_table}
    # Места под живые каналы у каждого табло свои: стены СЗоВ не должны занять места отдела продаж.
    stream_kind = 'wallboard' if zone == zones.OP else 'wallboard:' + name

    def chat_route(*args, **kwargs):
        """Ручки «Чата» верификаторов — только у табло ОП."""
        return bp.route(*args, **kwargs) if with_chat else (lambda fn: fn)

    def own_calls(calls):
        return [call for call in calls or [] if zones.zone_of_live(call) == zone]
    from pbx import realtime as pbx_realtime
    hub = live_hub or pbx_realtime.hub
    live_schema = {'ok': False}
    # Смены статуса, уже подставленные в снимок: каждый поток видит то же событие, а запрос в
    # базу за ним нужен один.
    applied_status = deque(maxlen=500)
    # Последняя смена статуса каждого человека за пару минут: доприменяется к снимку, который
    # пересчитывался, пока она приходила (см. _current_payload).
    recent_status = {}
    status_lock = threading.Lock()

    def _resolve_name():
        """ФИО по внутреннему номеру — из справочника раздела «Касания». Справочник
        собирает и обновляет раздел; здесь только чтение того, что есть."""
        with db._get_cursor() as cursor:
            stored = queries.load_directory(cursor)
        if not stored:
            return lambda ext: ''
        resolve = directory_mod.resolver(stored)
        return lambda ext: resolve(ext, datetime.now(_ALMATY).strftime('%Y-%m-%d'))[0]

    def _is_talking(status_key):
        return status_entry(status_key)[1] == 'talking'

    # Длины автоинформаторов по очередям — константы станции, вычисленные из недели касаний.
    # Считать их на каждый снимок (раз в десять секунд) незачем: раз в час, и в тот же день.
    announce_cache = {'ts': 0.0, 'day': None, 'value': {}}

    def _announcement_seconds(cursor, day, now_ts):
        if zone != zones.OP:
            # Длина приветствия нужна суткам без журнала очередей станции, а у СЗоВ он с первого звонка.
            return {}
        if announce_cache['day'] == day and now_ts - announce_cache['ts'] < 3600:
            return announce_cache['value']
        try:
            value = snapshot_mod.announcement_seconds_from_deltas(
                load_announcement_deltas(cursor, day))
        except Exception:  # noqa: BLE001
            # Без длин ожидание считается от начала строки — так было до этой правки;
            # снимок при этом целый.
            log.exception('%s: длины автоинформаторов не посчитались', label)
            value = announce_cache['value'] or {}
        announce_cache.update(ts=now_ts, day=day, value=value)
        return value

    def _phone_events(cursor, people, day, lookback_hours=0):
        operator_ids = [p['id'] for p in people if p.get('id') is not None]
        try:
            return load_phone_events(cursor, operator_ids, day, lookback_hours=lookback_hours)
        except Exception:  # noqa: BLE001
            # Без событий телефонов теряются только SL, ожидание, точный разговор и время
            # входа — снимок отдаёт их прочерком, а не уносит с собой всё табло.
            log.exception('%s: события iCORE Phone не прочитались', label)
            return []

    def _measured_touches(cursor, day, people, announce_seconds, phone_events=None):
        """Касания суток с входом в очередь и моментом ответа — общее для снимка и для
        итогов прошлых суток, чтобы отбивка в полночь считала ровно так же, как экран.
        События телефонов снимок читает сам (ему нужно окно шире) и передаёт сюда."""
        ext_by_operator = {p['id']: str(p['sip_number']) for p in people
                           if p.get('id') is not None and p.get('sip_number')}
        touches = queries.day_touches_compact(cursor, day, **touches_from)
        if phone_events is None:
            phone_events = _phone_events(cursor, people, day)
        touches = snapshot_mod.attach_queue_entry(touches, announce_seconds)
        return snapshot_mod.attach_answer_moments(touches, phone_events, ext_by_operator,
                                                  _is_talking)

    def _day_parts(day, group_id=None, with_leads=False):
        """Итоги и разрез по часам за ЛЮБЫЕ сутки, мимо кэша снимка.

        Нужны отбивке в полночь: в 00:00 последний полный час (23:00–24:00) и итог дня
        относятся к закончившимся суткам, а снимок табло уже живёт новыми. Длины
        автоинформаторов считаются на те сутки заново и в часовой кэш снимка не пишутся.

        group_id — итоги одной группы (отбивка «по группе»): касания отбираются тем же
        правилом, что фильтр группы на табло (`snapshot.touches_of_group`).

        with_leads — ещё и «Принятие лида в работу» тех суток (`lead_speed`): только по
        запросу, отбивке в полночь. Разрезу группы днём блок берётся из снимка, и читать
        сделки второй раз незачем. У группы не «Основы» блока нет, как на стене."""
        dept = department_id()
        people = load_people(dept, day) if dept is not None else []
        memberships = {}
        with db._get_cursor() as cursor:
            try:
                announce_seconds = snapshot_mod.announcement_seconds_from_deltas(
                    load_announcement_deltas(cursor, day)) if zone == zones.OP else {}
            except Exception:  # noqa: BLE001
                log.exception('%s: длины автоинформаторов за %s не посчитались', label, day)
                announce_seconds = {}
            touches = _measured_touches(cursor, day, people, announce_seconds)
            if group_id is not None or with_leads:
                memberships = _memberships(cursor, people, day)
            if group_id is not None:
                touches = snapshot_mod.touches_of_group(
                    touches, people, memberships, load_queue_answers(cursor, day, **touches_from),
                    int(group_id))
        parts = snapshot_mod.aggregate(touches, sl_seconds, skip_short_drops)
        out = {'day': day.isoformat(), 'totals': parts['totals'], 'hourly': parts['hourly']}
        if with_leads:
            block = _lead_past_day(day, snapshot_mod.on_board(people, memberships), memberships)
            if block is not None and group_id is not None and int(group_id) not in block['group_ids']:
                block = None
            out['lead_speed'] = block
        return out

    # Кто какую очередь принимает — тоже свойство недели, а не десяти секунд: сырьё раз в час.
    # Хозяин очереди считается на каждый снимок заново — он зависит от состава групп.
    queue_answers_cache = {'ts': 0.0, 'day': None, 'value': []}

    def _queue_answers(cursor, day, now_ts):
        if queue_answers_cache['day'] == day and now_ts - queue_answers_cache['ts'] < 3600:
            return queue_answers_cache['value']
        try:
            value = load_queue_answers(cursor, day, **touches_from)
        except Exception:  # noqa: BLE001
            # Без хозяев очередей брошенные до звонка человеку видны только в «Все» —
            # остальное в разрезах по группам верно.
            log.exception('%s: очереди групп не посчитались', label)
            value = queue_answers_cache['value'] or []
        queue_answers_cache.update(ts=now_ts, day=day, value=value)
        return value

    def _memberships(cursor, people, day):
        try:
            return load_group_memberships(cursor, [p.get('id') for p in people], day)
        except Exception:  # noqa: BLE001
            # Без групп табло остаётся табло отдела: фильтр просто не появляется.
            log.exception('%s: группы сотрудников не прочитались', label)
            return {}

    # Сделки «Основы» и звонки по их телефонам — сырьё «Принятия лида в работу». Снимок сделок
    # обновляется раз в 3 минуты, касания — раз в 20 с: перечитывать их на каждый снимок (раз в
    # десять секунд) незачем, раз в минуту. Своя транзакция: сбой здесь не должен оборвать
    # запросы снимка — в общей транзакции следующий запрос упал бы «transaction is aborted».
    lead_cache = {'ts': 0.0, 'day': None, 'value': None}

    def _lead_raw(day, now_ts):
        if lead_cache['day'] == day and now_ts - lead_cache['ts'] < lead_ttl_seconds:
            return lead_cache['value']
        try:
            with db._get_cursor() as cursor:
                deals = load_lead_deals(cursor, day)
                phones = {phone for deal in deals for phone in cdr_leads_mod.lead_phones(deal)}
                touches = [touch for touch in load_lead_touches(cursor, day)
                           if touch['phone'] in phones]
                sync_age = load_lead_sync_age(cursor, day)
            value = {'deals': deals, 'touches': touches, 'sync_age': sync_age, 'read_ts': now_ts}
        except Exception:  # noqa: BLE001
            # Без сделок плитка показывает прочерк, остальное табло целое. Прошлое чтение тех же
            # суток лучше прочерка: звонки в нём отстают, но не больше чем на минуту-другую.
            log.exception('%s: сделки amoCRM для принятия лида не прочитались', label)
            value = lead_cache['value'] if lead_cache['day'] == day else None
        lead_cache.update(ts=now_ts, day=day, value=value)
        return value

    def _lead_speed(day, now, people, memberships, now_ts):
        """Блок снимка «Принятие лида в работу» или None, если сделки не прочитались."""
        raw = _lead_raw(day, now_ts)
        if raw is None:
            return None
        exts, group_ids = lead_speed_mod.osnova_scope(people, memberships)
        block = lead_speed_mod.take_speed(raw['deals'], raw['touches'], exts, now)
        age = raw['sync_age']
        block.update(group_ids=group_ids,
                     synced_age_seconds=None if age is None
                     else age + max(0, int(now_ts - raw['read_ts'])))
        return block

    def _lead_past_day(day, people, memberships):
        """«Принятие лида» за любые сутки мимо кэша; None, если сделки не прочитались.

        Наборы — до конца тех суток, но не позже «сейчас»: в полночь это итог закончившегося
        дня. Возраст списка сделок здесь не нужен — предупреждение живёт только на стене."""
        try:
            with db._get_cursor() as cursor:
                deals = load_lead_deals(cursor, day)
                phones = {phone for deal in deals for phone in cdr_leads_mod.lead_phones(deal)}
                touches = [touch for touch in load_lead_touches(cursor, day)
                           if touch['phone'] in phones]
        except Exception:  # noqa: BLE001
            log.exception('%s: сделки amoCRM за %s для принятия лида не прочитались', label, day)
            return None
        end = datetime.combine(day + timedelta(days=1), datetime.min.time()) - timedelta(microseconds=1)
        now = min(datetime.now(_ALMATY).replace(tzinfo=None), end)
        exts, group_ids = lead_speed_mod.osnova_scope(people, memberships)
        block = lead_speed_mod.take_speed(deals, touches, exts, now)
        block.update(group_ids=group_ids, synced_age_seconds=None)
        return block

    def _live_calls():
        """(идущие звонки станции, на связи ли коннектор) — своей транзакцией: сбой чтения
        таблиц АТС не должен обрывать транзакцию снимка. Нет схемы или ошибка — ([], False),
        и «сейчас» считается по одним статусам телефонов, как до коннектора."""
        try:
            from pbx import queries as pbx_queries, routes as pbx_routes, schema as pbx_schema
            with db._get_cursor() as cursor:
                if not live_schema['ok']:
                    live_schema['ok'] = pbx_schema.schema_is_ready(cursor)
                    if not live_schema['ok']:
                        return [], False
                state = pbx_queries.connector_state(cursor)
                online = pbx_routes._connector_alive(state) and bool(state.get('ami_connected'))
                return (own_calls(pbx_queries.active_calls(cursor)) if online else []), online
        except Exception:  # noqa: BLE001
            log.exception('%s: живые звонки станции не прочитались', label)
            return [], False

    # «Нет в очередях» (07.12.2026): кому положено стоять в очередях станции — у кого действует вход в
    # FOP2 (своё значение или правило группы: только «Основа»). Состав людей меняется редко, правило —
    # тем более: держим 5 минут, а не читаем на каждый снимок.
    station_expected = {'at': 0.0, 'key': None, 'value': set()}
    STATION_EXPECTED_TTL = 300.0
    queues_schema = {'ok': False}

    def _station_queues(people, now_ts):
        """{'present': номера в очередях станции, 'expected': кому положено} или None — своей
        транзакцией и без права уронить снимок: табло без пометок лучше табло без людей."""
        ids = tuple(sorted(int(p['id']) for p in people if p.get('id') is not None))
        if not ids:
            return None
        try:
            from pbx import queries as pbx_queries, schema as pbx_schema
            with db._get_cursor() as cursor:
                if not queues_schema['ok']:
                    queues_schema['ok'] = pbx_schema.queues_ready(cursor)
                    if not queues_schema['ok']:
                        return None
                present = pbx_queries.queue_presence(cursor)
        except Exception:  # noqa: BLE001
            log.exception('%s: состав очередей станции не прочитался', label)
            return None
        if present is None:
            return None
        if station_expected['key'] != ids or now_ts - station_expected['at'] >= STATION_EXPECTED_TTL:
            try:
                rows = db.get_sip_operators_by_ids(list(ids))
            except Exception:  # noqa: BLE001
                log.exception('%s: вход в FOP2 у людей табло не прочитался', label)
                return None
            expected = {str(row.get('sip_number') or '').strip() for row in rows
                        if row.get('fop2_enabled') and (row.get('department_provider') or 'asterisk') == 'asterisk'}
            station_expected.update(at=now_ts, key=ids, value={ext for ext in expected if ext})
        return {'present': present, 'expected': set(station_expected['value'])}

    def _fetch():
        now = datetime.now(_ALMATY).replace(tzinfo=None)
        day = now.date()
        dept = department_id()
        people = load_people(dept, day) if dept is not None else []
        with db._get_cursor() as cursor:
            memberships = _memberships(cursor, people, day)
            people = snapshot_mod.on_board(people, memberships)
            bridge_state = queries.agent_state(cursor)
            announce_seconds = _announcement_seconds(cursor, day, time.time())
            catalog = snapshot_mod.group_catalog(memberships)
            queue_owners = snapshot_mod.queue_owner_groups(
                _queue_answers(cursor, day, time.time()) if catalog else [],
                snapshot_mod.group_ext_map(people, memberships, catalog))
            phone_events = _phone_events(cursor, people, day,
                                         lookback_hours=snapshot_mod.ENTRY_LOOKBACK_HOURS)
            touches = _measured_touches(cursor, day, people, announce_seconds, phone_events)
        operator_ids = [p['id'] for p in people if p.get('id') is not None]
        try:
            statuses = live_statuses(operator_ids)
        except Exception:  # noqa: BLE001
            # Без статусов плитки дня остаются верными: список людей теряет разметку,
            # а не уносит с собой всё табло.
            log.exception('%s: статусы iCORE Phone не прочитались', label)
            statuses = {}
        try:
            lead_speed = _lead_speed(day, now, people, memberships, time.time()) if with_leads else None
        except Exception:  # noqa: BLE001
            log.exception('%s: принятие лида в работу не посчиталось', label)
            lead_speed = None
        live_calls, live_online = (live_loader or _live_calls)()
        station_queues = _station_queues(people, time.time())
        payload = snapshot_mod.assemble(
            day=day, touches=touches, people=people, live_statuses=statuses,
            status_entry=status_entry, resolve_name=_resolve_name(),
            bridge_state=bridge_state, now=now, sl_seconds=sl_seconds,
            ar_min_percent=ar_min_percent, ar_max_percent=ar_max_percent,
            announce_seconds=announce_seconds, memberships=memberships,
            queue_owners=queue_owners, phone_events=phone_events, lead_speed=lead_speed,
            live_calls=live_calls, live_online=live_online, station_queues=station_queues,
            skip_short_drops=skip_short_drops)
        if extend_totals is not None:
            payload = extend_totals(day, payload)
        return payload

    def _snapshot():
        """Снимок из общего кэша — один на всех зрителей и на отбивку. Бросает, если
        данных нет вовсе: ни свежих, ни сохранённых."""
        return snapshot_with_cache(
            cache=cache, lock=lock, fetch=_fetch, source='мост «Касаний»',
            ttl=ttl_seconds, stale_max=stale_max_seconds, retry_after=retry_after_seconds,
            lock_wait=lock_wait_seconds, label=label,
            before=lambda: restore_cache(cache, cache_direction, stale_max_seconds, label),
            after=lambda data, at: persist_cache(cache, cache_direction, persist_interval_seconds,
                                                 data, at, label))

    # Отбивка в Telegram берёт снимок отсюда же, чтобы картинка не расходилась с экраном,
    # а в полночь — итоги закончившихся суток тем же расчётом.
    bp.snapshot = _snapshot
    bp.day_parts = _day_parts

    @bp.route('/snapshot', methods=['GET', 'OPTIONS'])
    @require_api_key
    def api_snapshot():
        if request.method == 'OPTIONS':
            return build_cors_preflight_response()
        _, refusal = guard()
        if refusal is not None:
            return refusal
        try:
            payload = _snapshot()
        except Exception as exc:  # noqa: BLE001
            # Данных нет вовсе (ни свежих, ни сохранённых): экран говорит это словами,
            # а не пятисоткой — на стене разница между «портал упал» и «касаний ещё нет».
            log.warning('%s: снимок недоступен: %s', label, exc)
            return jsonify({"error": str(exc)[:200]}), 503
        # Время сервера в момент ответа: по нему экран ведёт часы статусов и очереди, не
        # завися ни от часов браузера, ни от его пояса (снимок мог лечь в кэш секунды назад).
        payload = dict(payload, served_at=_local_now())
        return jsonify(payload)

    # ── реальное время ───────────────────────────────────────────────────────

    def _current_payload():
        """Снимок из кэша — с доприменёнными сменами статуса, которые новее его чтения.

        Пересчёт снимка читает статусы в начале и кладёт результат через секунды; смена статуса
        в это окно попала бы в старый снимок и пропала бы с новым. Поэтому последние смены
        помнятся (recent_status) и доприменяются к снимку, если в его строке статус старше."""
        payload = cache.get('payload')
        if payload is None:
            return None
        with status_lock:
            edge = time.monotonic() - RECENT_STATUS_SECONDS
            for operator_id, item in list(recent_status.items()):
                if item['at'] < edge:
                    del recent_status[operator_id]
                    continue
                row = next((r for r in payload.get('operators') or [] if r.get('id') == operator_id), None)
                if row is not None and str(item['live'].get('event_at') or '') > str(row.get('status_at') or ''):
                    snapshot_mod.set_status(payload, operator_id, item['entry'], item['live'])
        return payload

    def _make_patch(payload):
        online = hub.connector_view()['online']
        calls = own_calls(hub.active_calls()) if online else []
        return snapshot_mod.live_patch(payload, calls, online,
                                       datetime.now(_ALMATY).replace(tzinfo=None))

    def _patch_key(patch):
        """Сравнение кадров без того, что тикает само (момент и секунды ожидания)."""
        def strip(block):
            return {k: v for k, v in (block or {}).items() if k != 'queue_max_wait_seconds'}
        return json.dumps({'operators': patch['operators'], 'now': strip(patch['now']),
                           'groups_now': {k: strip(v) for k, v in patch['groups_now'].items()},
                           'online': patch['online']}, sort_keys=True, ensure_ascii=False)

    def _apply_status(event):
        """Смена статуса телефона человека со стены — в снимок, одним запросом на событие."""
        payload = _current_payload()
        operator_id = event.get('operator_id')
        if payload is None or operator_id is None:
            return False
        if not any(row.get('id') == operator_id for row in payload.get('operators') or []):
            return False
        marker = (operator_id, event.get('ts'))
        with status_lock:
            if marker in applied_status:
                return True
            applied_status.append(marker)
            try:
                live = (live_statuses([operator_id]) or {}).get(operator_id) or {}
            except Exception:  # noqa: BLE001
                log.exception('%s: статус сотрудника %s не прочитался', label, operator_id)
                return False
            entry = status_entry(live.get('status_key'))
            snapshot_mod.set_status(payload, operator_id, entry, live)
            recent_status[operator_id] = {'at': time.monotonic(), 'entry': entry, 'live': live}
        return True

    def _invalidate():
        """Перечитать снимок при следующем запросе. Только просрочить, а не обнулить отметку:
        с нулём пропала бы отдача прежнего снимка, пока новый считается или если он упал, —
        стены и отбивка получили бы 503 вместо «данные на минуту старше»."""
        if cache.get('ts'):
            cache['ts'] = min(cache['ts'], time.time() - ttl_seconds)

    @bp.route('/live', methods=['GET', 'OPTIONS'])
    @require_api_key
    def api_live():
        """SSE: кадр `live` сразу и при каждом изменении, `refresh` — пора перечитать снимок."""
        if request.method == 'OPTIONS':
            return build_cors_preflight_response()
        other = (live_boards or {}).get(str(request.args.get('board') or ''))
        return other() if other is not None else live_view()

    def live_view():
        _, refusal = guard()
        if refusal is not None:
            return refusal
        if listen_connect is None:
            return jsonify({"error": "Живой канал выключен на сервере", "code": "OP_LIVE_OFF"}), 503
        if not hub.acquire(stream_kind, live_stream_limit):
            response = jsonify({"status": "busy"})
            response.headers['Retry-After'] = '120'
            return response, 503
        try:
            pbx_realtime.ensure_listener(listen_connect, hub)
            pbx_realtime.wait_ready(hub, timeout=5.0)
            _snapshot()
        except Exception as exc:  # noqa: BLE001
            hub.release(stream_kind)
            log.warning('%s: живой канал не открылся: %s', label, exc)
            return jsonify({"error": str(exc)[:200]}), 503

        def generate():
            cursor_seq = hub.current_seq()
            last_key = None
            # Пока слушатель не прочитал базу (или потерял её), в памяти процесса нет ни звонков,
            # ни отметки коннектора: кадр из пустоты стёр бы живые статусы и написал бы «коннектор не
            # на связи». Такой кадр не шлём — экран живёт снимком, а кадр придёт по событию reset.
            if hub.ready:
                patch = _make_patch(_current_payload())
                last_key = _patch_key(patch)
                yield pbx_realtime.sse('live', patch)
            else:
                yield ': connected %d\n\n' % int(time.time())
            last_write = time.monotonic()
            deadline = time.monotonic() + LIVE_STREAM_MAX_SECONDS
            last_refresh = 0.0
            refresh_pending = False
            while time.monotonic() < deadline:
                # Пульс — по времени с последней записи, а не «если событий не было»: тычки о
                # статусах телефонов приходят со всей компании каждые несколько секунд, и поток,
                # у которого кадр не меняется, иначе молчал бы минутами — браузер рвёт такое
                # соединение через минуту, а брошенный поток держал бы место до конца своей жизни.
                if time.monotonic() - last_write >= LIVE_HEARTBEAT_SECONDS:
                    yield ': ping %d\n\n' % int(time.time())
                    last_write = time.monotonic()
                timeout = max(0.05, LIVE_HEARTBEAT_SECONDS - (time.monotonic() - last_write))
                if refresh_pending:
                    # Отложенная перечитка: касания пришли раньше конца паузы — дождаться её.
                    timeout = min(timeout, max(0.05, last_refresh + LIVE_REFRESH_MIN_SECONDS - time.monotonic()))
                events, cursor_seq = hub.wait(cursor_seq, timeout)
                for event in events:
                    if event.get('kind') != 'board':
                        continue
                    if event.get('why') == 'touches':
                        refresh_pending = True
                    elif event.get('why') == 'status':
                        _apply_status(event)
                if refresh_pending and time.monotonic() - last_refresh >= LIVE_REFRESH_MIN_SECONDS:
                    refresh_pending = False
                    last_refresh = time.monotonic()
                    _invalidate()
                    yield pbx_realtime.sse('refresh', {'at': _local_now()})
                    last_write = time.monotonic()
                payload = _current_payload()
                if payload is None or not hub.ready:
                    continue
                patch = _make_patch(payload)
                key = _patch_key(patch)
                if key != last_key:
                    last_key = key
                    yield pbx_realtime.sse('live', patch)
                    last_write = time.monotonic()
            yield pbx_realtime.sse('bye', {'reason': 'lifetime'})

        response = Response(generate(), mimetype='text/event-stream')
        response.headers['Cache-Control'] = 'no-cache'
        response.headers['X-Accel-Buffering'] = 'no'
        response.call_on_close(lambda: hub.release(stream_kind))
        return response

    bp.live_view = live_view

    @bp.route('/journal', methods=['GET', 'OPTIONS'])
    @require_api_key
    def api_journal():
        """Журнал статусов сотрудника за сутки: отрезки «статус, начало, конец, длительность».

        Без кэша: запрос точечный (один человек, индекс по operator_id и времени), а панель
        перечитывает журнал только когда в снимке у человека сменился статус. Открыть можно лишь
        того, кто стоит на табло, — граница отдела та же, что у снимка, и чужие события телефона
        через эту ручку не читаются. `direction=chat` — верификатор со стены «Чата»: на линии его
        нет, и стоять на табло он обязан там."""
        if request.method == 'OPTIONS':
            return build_cors_preflight_response()
        _, refusal = guard()
        if refusal is not None:
            return refusal
        try:
            operator_id = int(str(request.args.get('operator_id') or '').strip())
        except ValueError:
            return jsonify({"error": "Не указан сотрудник"}), 400
        chat_board = with_chat and request.args.get('direction') == 'chat'
        try:
            payload = _chat_snapshot() if chat_board else _snapshot()
        except Exception as exc:  # noqa: BLE001
            return jsonify({"error": str(exc)[:200]}), 503
        board_rows = (payload.get('now') or {}).get('operators') if chat_board else payload.get('operators')
        row = next((item for item in board_rows or [] if item.get('id') == operator_id), None)
        if row is None:
            return jsonify({"error": "Сотрудника нет на табло"}), 404
        now = datetime.now(_ALMATY).replace(tzinfo=None)
        day = now.date()
        try:
            with db._get_cursor() as cursor:
                events = load_journal_events(cursor, operator_id, day)
        except Exception:  # noqa: BLE001
            log.exception('%s: журнал статусов %s не прочитался', label, operator_id)
            return jsonify({"error": "Журнал статусов сейчас недоступен"}), 503
        entry, segments = snapshot_mod.status_journal(events, day, now, status_entry)
        return jsonify({
            'operator_id': operator_id,
            'name': row.get('name') or '',
            'day': day.isoformat(),
            'captured_at': now.strftime('%Y-%m-%dT%H:%M:%S'),
            'entry_at': entry.strftime('%Y-%m-%dT%H:%M:%S') if entry else None,
            'segments': segments,
        })

    # ── Направление «Чат»: чаты верификаторов (задача #367) ──────────────────────────────────
    # Свой кэш и свой замок: снимок линии и снимок чатов считаются из разных таблиц и с разной
    # частотой, и один не должен ждать другой. В БД снимок чатов не сохраняется — источник и так
    # наша база, после рестарта первый же запрос посчитает его заново за секунды.
    # С 26.11.2026 переписка верификаторов — в Syntony (номера аккаунта «op» Wazzup переехали
    # туда): сутки с дня перехода считаются по ней, теми же правилами (см. _chat_fetch_syntony).
    chat_cache = {'ts': 0.0, 'payload': None}
    chat_lock = threading.Lock()
    chat_label = 'Табло ОП · чат'
    # Снимок считается запросом к НАШЕЙ базе: замер снимка — это её сбой, а не Wazzup (о молчании
    # Wazzup говорит отдельный признак stream.silent). Имя источника уходит в «… не отвечает».
    # Снимок Syntony называет источник сам (source_label) — его замер и есть «Syntony не отвечает».
    chat_source = 'база iCORE'
    settings = dict(chat_settings or {})
    syntony = dict(chat_syntony or {})

    # Переписка суток (тысячи строк) — раз в chat_messages_ttl_seconds, как было до статусов; снимок
    # же обновляется раз в chat_ttl_seconds ради статусов смены (точечные запросы по составу). Так
    # статусы на стене живые, как у линии, а база не читает переписку втрое чаще прежнего.
    # Под замком снимка (chat_lock): два расчёта разом сюда не заходят.
    chat_messages_cache = {'ts': 0.0, 'day': None, 'value': None}

    def _chat_messages(cursor, now, day, since):
        if (chat_messages_cache['value'] is not None and chat_messages_cache['day'] == day
                and time.time() - chat_messages_cache['ts'] < chat_messages_ttl_seconds):
            return chat_messages_cache['value']
        value = (load_chat_verifiers(cursor, day),
                 load_chat_messages(cursor, since, now + timedelta(minutes=1)),
                 load_chat_last_message_at(cursor))
        chat_messages_cache.update(ts=time.time(), day=day, value=value)
        return value

    # ── Syntony (26.11.2026) ──
    # Та же переписка суток раз в chat_messages_ttl_seconds, что у Wazzup. Статусы людей с
    # 07.12.2026 — статусы Syntony (владелец: «переведи на статусы в синтони табло»): их интервалы
    # читаются на каждом снимке, как статусы смены у Wazzup, — это десятки строк по индексу.
    syntony_cache = {'ts': 0.0, 'day': None, 'value': None}

    def _syntony_covers(day):
        """Сутки — по Syntony? Без сопоставления авторов (matcher) — никогда."""
        if not syntony.get('matcher'):
            return False
        try:
            return bool((syntony.get('covers') or verifiers_mod.covers)(day))
        except Exception:  # noqa: BLE001
            log.exception('%s: не понять, считать ли по Syntony — считаю по Wazzup', chat_label)
            return False

    def _syntony_channels():
        return (syntony.get('channels') or verifiers_mod.channel_ids)()

    def _syntony_data(cursor, now, day, since):
        if (syntony_cache['value'] is not None and syntony_cache['day'] == day
                and time.time() - syntony_cache['ts'] < chat_messages_ttl_seconds):
            return syntony_cache['value']
        until = now + timedelta(minutes=1)
        # Ответы — с вечера прошлых суток, как события смены у «Линии»: вход ночной смены ложится
        # на её начало, а «Нет ответов» — это 16 часов без ответа.
        replies_since = (datetime.combine(day, datetime.min.time())
                         - timedelta(hours=snapshot_mod.ENTRY_LOOKBACK_HOURS, minutes=1))
        value = (load_chat_verifiers(cursor, day),
                 load_syntony_window(cursor, since, until, _syntony_channels(),
                                     syntony.get('is_test_sql')),
                 load_syntony_replies(cursor, min(replies_since, since), until),
                 load_syntony_state(cursor))
        syntony_cache.update(ts=time.time(), day=day, value=value)
        return value

    def _syntony_statuses(cursor, now, day):
        """(отметки сторожа статусов, интервалы) — с вечера прошлых суток, как события смены: вход
        ночной смены и «Не в системе с …» за 16 часов. Статусов ещё нет — интервалы не читаются."""
        status_state = load_syntony_status_state(cursor)
        if not status_state.get('since'):
            return status_state, []
        start = (datetime.combine(day, datetime.min.time())
                 - timedelta(hours=snapshot_mod.ENTRY_LOOKBACK_HOURS, minutes=1))
        return status_state, load_syntony_statuses(cursor, start, now + timedelta(minutes=1))

    def _chat_fetch_syntony(now, day):
        """Снимок «Чата» по Syntony: правила табло верификаторов (chat.py), ИИ и передача человеку
        — по решению владельца 26.11.2026. Статусы людей — статусы Syntony (07.12.2026); пока они
        замерли — онлайн по ответу клиенту за 15 минут на любом номере, как до 07.12."""
        gap = settings.get('gap_seconds', chat_mod.EPISODE_GAP_SECONDS)
        since = datetime.combine(day, datetime.min.time()) - timedelta(seconds=gap)
        with db._get_cursor() as cursor:
            names, window, replies, state = _syntony_data(cursor, now, day, since)
        try:
            with db._get_cursor() as cursor:
                status_state, intervals = _syntony_statuses(cursor, now, day)
        except Exception:  # noqa: BLE001
            # Без статусов цифры чатов верны: люди считаются по ответам, как до 07.12.
            log.exception('%s: статусы Syntony не прочитались', chat_label)
            status_state, intervals = {}, []
        newest_reply = max((moment for _author, moment in replies), default=None)
        newest = max((moment for moment in (window.newest, newest_reply) if moment is not None),
                     default=None)
        # Сторож встал, вебхук молчит или сутки неполные — табло падает словами (как у СЗоВ), и
        # стена показывает прошлый снимок с «Syntony не отвечает», а не замершие цифры как живые.
        verifiers_mod.check_fresh(state, newest, now)
        resolve = syntony['matcher'](names)
        rows = verifiers_mod.build_rows(window, resolve, since=since, until=now + timedelta(minutes=1))
        waiting_max = settings.get('waiting_max_seconds', chat_mod.WAITING_MAX_SECONDS)
        waiting_since = verifiers_mod.waiting_since(
            window, rows, chat_mod.waiting_candidates(rows, now, waiting_max))
        replies_live, events = verifiers_mod.presence(replies, resolve, names, now)
        by_statuses = verifiers_mod.statuses_live(status_state, now)
        if by_statuses:
            # Статусы Syntony: строка — статус, который человек поставил, вход — начало смены по
            # статусам; событий для входа chat.assemble не нужно — вход ставится ниже.
            match = verifiers_mod.status_matcher(names, resolve)
            live = verifiers_mod.status_presence(intervals, match, names, now)
            entry_of, status_events = verifiers_mod.status_entry_syntony, []
        else:
            live, entry_of, status_events = replies_live, verifiers_mod.status_entry, events
        payload = chat_mod.assemble(rows, now, verifier_ids=names, names=names,
                                    last_message_at=window.newest, live_statuses=live,
                                    status_entry=entry_of, status_events=status_events,
                                    waiting_since=waiting_since,
                                    entry_gap_hours=verifiers_mod.ENTRY_GAP_HOURS, **settings)
        payload.update(
            source=verifiers_mod.SOURCE,
            source_label=verifiers_mod.SOURCE_LABEL,
            # Откуда статусы — экран подписывает их по этому полю; журнала смен у них нет.
            statuses_source='syntony' if by_statuses else 'replies',
            journal=False,
        )
        if by_statuses:
            verifiers_mod.apply_entries(payload['now']['operators'], verifiers_mod.status_entries(
                intervals, match, names, day, now, gap_hours=snapshot_mod.SESSION_GAP_HOURS))
            # Ключ статуса Syntony — меню статуса на стене (10.12.2026): галочка и «Завершить смену».
            verifiers_mod.mark_syntony_status(payload['now']['operators'], live)
            counts = verifiers_mod.status_breakdown(live, names)
            payload['now'].update(
                verifiers_online=counts['online'],
                verifiers_on_break=counts['on_break'],
                verifiers_offline=counts['offline'],
                verifiers_other=counts['other'],
            )
        else:
            payload['presence_minutes'] = round(verifiers_mod.PRESENCE_WINDOW_SECONDS / 60)
        payload['diagnostics'].update(
            channels=len(_syntony_channels()),
            # Писали клиентам на этих номерах, но не верификаторы (или имя не сопоставилось с
            # карточкой) — по списку видно расхождение имён в Syntony и в iCORE.
            other_authors=verifiers_mod.other_authors(window, resolve, day),
            # Когда сторож дочитал статусы и кто отвечает без статуса — видно, если Syntony
            # перестала отдавать чьи-то статусы (тогда он на стене «Не в системе»).
            statuses_mark_at=verifiers_mod.status_mark_at(status_state),
            replied_without_status=(verifiers_mod.replied_without_status(replies_live, live, names)
                                    if by_statuses else []),
        )
        return payload

    def _chat_fetch():
        now = datetime.now(_ALMATY).replace(tzinfo=None)
        day = now.date()
        if _syntony_covers(day):
            return _chat_fetch_syntony(now, day)
        gap = settings.get('gap_seconds', chat_mod.EPISODE_GAP_SECONDS)
        since = datetime.combine(day, datetime.min.time()) - timedelta(seconds=gap)
        with db._get_cursor() as cursor:
            names, rows, last_message_at = _chat_messages(cursor, now, day, since)
            # Статусы смены «Чатов ОП» лежат там же, где статусы телефонов, — и читаются тем же
            # путём, что у линии: последнее событие и события с вечера для времени входа.
            status_events = _phone_events(cursor, [{'id': user_id} for user_id in names], day,
                                          lookback_hours=snapshot_mod.ENTRY_LOOKBACK_HOURS)
            # «Ответ не нужен» — на каждом снимке, как статусы: нажали — чат уходит со стены за 10 с.
            try:
                waiting_since = load_chat_waiting(cursor, chat_mod.waiting_candidates(
                    rows, now, settings.get('waiting_max_seconds', chat_mod.WAITING_MAX_SECONDS)))
            except Exception:  # noqa: BLE001
                # Без счётчика ожидание считается по сообщениям, как до него.
                log.exception('%s: счётчик «Ожидают ответа» не прочитался', chat_label)
                waiting_since = None
        try:
            statuses = live_statuses(list(names))
        except Exception:  # noqa: BLE001
            # Без статусов цифры чатов верны: список людей теряет разметку, а не всё табло.
            log.exception('%s: статусы смены не прочитались', chat_label)
            statuses = {}
        return chat_mod.assemble(rows, now, verifier_ids=names, names=names,
                                 last_message_at=last_message_at, live_statuses=statuses,
                                 status_entry=status_entry, status_events=status_events,
                                 waiting_since=waiting_since, **settings)

    def _chat_snapshot():
        """Снимок чатов из общего кэша — один на всех зрителей, виджет и отбивку."""
        return snapshot_with_cache(
            cache=chat_cache, lock=chat_lock, fetch=_chat_fetch, source=chat_source,
            ttl=chat_ttl_seconds, stale_max=chat_stale_max_seconds,
            retry_after=retry_after_seconds, lock_wait=lock_wait_seconds, label=chat_label)

    def _period_bounds(days, now):
        """Сообщения читаются с запасом паузы в обе стороны: диалог, начатый накануне вечером, знает
        своё начало, а ответ в 00:03 на диалог из 23:50 последних суток попадает в эти сутки."""
        gap = settings.get('gap_seconds', chat_mod.EPISODE_GAP_SECONDS)
        since = datetime.combine(days[0], datetime.min.time()) - timedelta(seconds=gap)
        until = min(datetime.combine(days[-1] + timedelta(days=1), datetime.min.time())
                    + timedelta(seconds=gap), now + timedelta(minutes=1))
        return gap, since, until

    def _wazzup_blocks(days, now):
        gap, since, until = _period_bounds(days, now)
        with db._get_cursor() as cursor:
            names, by_day = load_chat_verifier_days(cursor, days[0], days[-1])
            rows = load_chat_messages(cursor, since, until)
        return chat_mod.period_days(rows, days, verifier_ids=names, names=names,
                                    gap_seconds=gap, verifiers_by_day=by_day)

    def _syntony_blocks(days, now):
        """Сутки по Syntony. Нет данных за какие-то из них (сторож начал позже, старше 30 дней
        почищено) — ошибка словами, а не нули: нули читались бы как пустая смена."""
        gap, since, until = _period_bounds(days, now)
        with db._get_cursor() as cursor:
            names, by_day = load_chat_verifier_days(cursor, days[0], days[-1])
            window = load_syntony_window(cursor, since, until, _syntony_channels(),
                                         syntony.get('is_test_sql'))
            state = load_syntony_state(cursor)
        for day in days:
            error = verifiers_mod.coverage_error(state, day)
            if error:
                raise RuntimeError(error)
        rows = verifiers_mod.build_rows(window, syntony['matcher'](names), since=since, until=until)
        return chat_mod.period_days(rows, days, verifier_ids=names, names=names,
                                    gap_seconds=gap, verifiers_by_day=by_day)

    def _chat_blocks(days, now):
        """Показатели нескольких суток из базы — выгрузке и полуночной отбивке. Сутки с дня
        перехода — по Syntony, раньше — по Wazzup: там переписка верификаторов тех дней."""
        syntony_days = [day for day in days if _syntony_covers(day)]
        taken = set(syntony_days)
        wazzup_days = [day for day in days if day not in taken]
        blocks = {}
        if wazzup_days:
            blocks.update(zip(wazzup_days, _wazzup_blocks(wazzup_days, now)))
        if syntony_days:
            blocks.update(zip(syntony_days, _syntony_blocks(syntony_days, now)))
        return [blocks[day] for day in days]

    def _chat_day(day):
        """Итог одних (закончившихся) суток — отбивке в полночь, про вчера целиком."""
        return _chat_blocks([day], datetime.now(_ALMATY).replace(tzinfo=None))[0]

    bp.chat_snapshot = _chat_snapshot
    bp.chat_day = _chat_day
    bp.chat_settings = settings

    # ── Статус верификатора со стены (10.12.2026) ──
    # Владелец: «обновить табло оп чат, добавить контрол смен как и у чат менеджеров». Как у табло СЗоВ
    # «Чат» (szov_wallboard/routes.py): статус у человека — меню, выбор уходит в Syntony тем же путём,
    # что кнопка верификатора в «Чатах Syntony» (syntony_inbox/status.py: журнал-очередь и
    # POST /v1/operator-statuses), с пометкой, кто поменял. Менять может тот, кому открыта стена
    # (guard: админы, глава и СВ ОП), и только верификаторам из её состава.

    def _chat_status_control():
        """Справочник меню статуса на стене или None — менять нельзя: отправка статусов в Syntony
        выключена или у сервера нет ключа окна Syntony."""
        if not status_push.is_enabled() or not status_push_configured():
            return None
        return {
            'statuses': status_push.menu(status_push.VERIFIER_LABELS),
            'offline': status_push.OFFLINE,
            'offline_label': status_push.OFFLINE_LABEL,
        }

    def _chat_with_pushed_statuses(payload):
        """Снимок со статусами, которые iCORE отправил в Syntony и она приняла, а сторож их ещё не
        перечитал (раз в 3 минуты): поставленное видно сразу и у всех зрителей. Снимок из кэша не
        трогается — накладывается на каждый ответ (verifiers.apply_pushed)."""
        ids = {row.get('id') for row in (payload.get('now') or {}).get('operators') or []}
        ids.discard(None)
        if not ids:
            return payload
        moment = datetime.now(_ALMATY)
        try:
            with db._get_cursor() as cursor:
                pushed = load_pushed_statuses(cursor, ids, moment - syntony_statuses_mod.PUSHED_FRESH)
            return verifiers_mod.apply_pushed(payload, pushed, now=moment.replace(tzinfo=None))
        except Exception:  # noqa: BLE001
            # Стена важнее: без наложения она покажет статус Syntony на момент забора.
            log.exception('%s: статусы, поставленные в iCORE, не наложились на снимок', chat_label)
            return payload

    @chat_route('/chat_snapshot', methods=['GET', 'OPTIONS'])
    @require_api_key
    def api_chat_snapshot():
        if request.method == 'OPTIONS':
            return build_cors_preflight_response()
        _, refusal = guard()
        if refusal is not None:
            return refusal
        try:
            payload = _chat_snapshot()
        except Exception as exc:  # noqa: BLE001
            log.warning('%s: снимок недоступен: %s', chat_label, exc)
            return jsonify({"error": str(exc)[:200]}), 503
        # Статусы Syntony забираются — у верификатора меню статуса (status_control), и то, что в нём
        # выбрали, видно сразу. Без статусов (онлайн по ответам) менять нечего.
        if payload.get('source') == verifiers_mod.SOURCE and payload.get('statuses_source') == 'syntony':
            payload = _chat_with_pushed_statuses(payload)
            control = _chat_status_control()
            if control is not None:
                payload = dict(payload, status_control=control)
        return jsonify(payload)

    @chat_route('/chat_status', methods=['POST', 'OPTIONS'])
    @require_api_key
    def api_chat_status():
        """Стена «Чат»: поставить верификатору статус — он уходит в Syntony.

        {operator_id, status} → {status: 'success', current, problem}. problem — словами, если Syntony
        статус не применила (учётка не связана, нет связи — тогда его доставит поток)."""
        if request.method == 'OPTIONS':
            return build_cors_preflight_response()
        requester_id, refusal = guard()
        if refusal is not None:
            return refusal
        day = datetime.now(_ALMATY).date()
        if not _syntony_covers(day):
            return jsonify({"error": "Статус меняется только у чатов Syntony"}), 409
        if _chat_status_control() is None:
            return jsonify({"error": "Отправка статусов в Syntony выключена"}), 503
        body = request.get_json(silent=True)
        body = body if isinstance(body, dict) else {}
        key = status_push.clean_status(body.get('status'))
        if not key:
            return jsonify({"error": "Такого статуса нет"}), 400
        try:
            operator_id = int(body.get('operator_id'))
        except (TypeError, ValueError):
            return jsonify({"error": "Не указан верификатор"}), 400
        try:
            with db._get_cursor() as cursor:
                verifier = (operator_id in load_chat_verifiers(cursor, day)
                            and load_user_working(cursor, operator_id))
            if not verifier:
                return jsonify({"error": "Это не верификатор"}), 404
            row, outcome = status_push.set_status(db, operator_id, key, source=status_push.SOURCE_WALLBOARD,
                                                  actor_id=requester_id)
        except Exception:  # noqa: BLE001
            log.exception('%s: статус учётки %s не поставлен', chat_label, operator_id)
            return jsonify({"error": "Не удалось сменить статус. Попробуйте ещё раз"}), 500
        log.info('%s: статус %s учётке %s поставил %s → %s', chat_label, key, operator_id, requester_id,
                 (row or {}).get('result') or 'в очереди')
        return jsonify({
            'status': 'success',
            'current': status_push.view(row, labels=status_push.VERIFIER_LABELS),
            'problem': status_push.problem(row, outcome, whose='учётку этого верификатора'),
        })

    @chat_route('/chat_export', methods=['GET', 'OPTIONS'])
    @require_api_key
    def api_chat_export():
        """Показатели чатов за период файлом .xlsx. Считает тот же расчёт, что экран, прямо из
        базы — включая сегодня: снимок экрана — это те же сообщения, только моложе на полминуты."""
        if request.method == 'OPTIONS':
            return build_cors_preflight_response()
        _, refusal = guard()
        if refusal is not None:
            return refusal
        now = datetime.now(_ALMATY).replace(tzinfo=None)
        try:
            days = chat_export_mod.parse_period(request.args.get('date_from'),
                                                request.args.get('date_to'), now.date(),
                                                max_days=chat_export_max_days)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        try:
            blocks = _chat_blocks(days, now)
            content = chat_export_mod.workbook(
                blocks,
                first_target_seconds=settings.get('first_target_seconds', chat_mod.FIRST_TARGET_SECONDS),
                inner_target_seconds=settings.get('inner_target_seconds', chat_mod.INNER_TARGET_SECONDS),
                generated_at=now.strftime('%d.%m.%Y %H:%M'))
        except Exception as exc:  # noqa: BLE001
            log.exception('%s: выгрузка не собралась', chat_label)
            return jsonify({"error": "Не удалось собрать выгрузку", "detail": str(exc)[:300]}), 500
        return send_file(
            BytesIO(content), as_attachment=True, download_name=chat_export_mod.file_name(days),
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

    return bp
