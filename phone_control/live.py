# -*- coding: utf-8 -*-
"""Живой канал iCORE Phone: LISTEN icore_phone → «тычки» потокам телефонов.

Владелец 03.12.2026 про пульс раз в 10 секунд: «Можно ли более мало ресурсно затратный и архитектурно
правильный вариант использовать?» — и выбор: «Пуш но максимально безопасный вариант, самый безопасный».

Телефон держит одно соединение — GET /api/notifications/stream?client=icore-phone — и молчит. Сервер тоже
молчит, пока нечего сказать: раз в HEARTBEAT_SECONDS уходит 20 байт комментария, без базы. Когда руководитель
отдал команду или вход на другом компьютере вытеснил этот, транзакция шлёт NOTIFY icore_phone, слушатель
процесса будит поток этого компьютера, и телефон тут же спрашивает POST /api/operator/phone/sync — обычным
запросом с ответом.

Путь — колокола намеренно: на проде на поды realtime ведут ровно пять путей SSE, и только точным совпадением
(HTTPRoute девопса). Новый путь ушёл бы в api с обрывом на 150 с и занимал бы там нити. Развилку по
?client=icore-phone делает notifications/routes.py — до всего, что делает колокол.

Тычок без данных тоже намеренно: команду телефон получает только своим запросом, то есть точно жив и точно
получил. Команда, записанная прямо в поток, считалась бы отданной и тогда, когда соединение уже мертво
(полуоткрытое TCP принимает байты в буфер без ошибки), и пропала бы.

Всё отдельно от колокола — канал NOTIFY, кольцо, места: всплеск телефонов (утро, выкладка) не занимает мест
колокола, сбой одного не задевает другой.

Тычок: {"u": id оператора, "d": [id компьютера, …]}; без "d" — всем компьютерам оператора. После каждого
(пере)подключения слушателя — тычок всем потокам процесса: NOTIFY, пришедшие, пока LISTEN лежал, потеряны,
и телефоны сверяются одним запросом каждый (как у колокола, notifications/realtime.py::_subscribe).

Поток живёт не дольше STREAM_MAX_SECONDS (как канал команд коннектора АТС, pbx/routes.py): потом сервер
прощается (event: bye), и телефон переподключается сам — нить waitress не висит часами на соединении,
которое могло умереть без единого байта. Новый поток того же компьютера в том же процессе закрывает старый.
"""

import collections
import json
import logging
import select
import threading
import time

log = logging.getLogger(__name__)

CHANNEL = 'icore_phone'
# Комментарий раз в столько секунд: прокси и сам телефон не считают молчащее соединение мёртвым. Телефон
# рвёт поток, если тишина дольше двух таких пауз.
HEARTBEAT_SECONDS = 25
# Предел жизни потока: потом bye и переподключение (освобождает нити, занятые мёртвыми соединениями).
STREAM_MAX_SECONDS = 600
LISTENER_RETRY_SECONDS = 2
# Кольцо последних тычков. Поток сканирует его от хвоста до своего курсора при каждом пробуждении.
BUFFER_MAXLEN = 1000
# Тот же компьютер открывает поток чаще — это сбой клиента (цикл переподключения), а не человек: 429.
REOPEN_MIN_SECONDS = 1.0
# Сколько компьютеров адресует один тычок (вытеснение — обычно один-два).
MAX_DEVICES_IN_PAYLOAD = 20

_condition = threading.Condition()
_pokes = collections.deque(maxlen=BUFFER_MAXLEN)  # (seq, user_id | None, frozenset | None); None — всем
_seq = 0
_generation_seq = 0
_generations = {}  # (user_id, device_id) → поколение последнего потока этого компьютера в процессе
_opened_at = {}    # (user_id, device_id) → time.monotonic() последнего открытия
_active = 0

_listener_started = False
_listener_lock = threading.Lock()


def payload(user_id, device_ids=None):
    data = {'u': int(user_id)}
    devices = sorted({str(d) for d in (device_ids or []) if d})[:MAX_DEVICES_IN_PAYLOAD]
    if devices:
        data['d'] = devices
    return json.dumps(data, separators=(',', ':'))


def notify(cursor, user_id, device_ids=None):
    """Тычок телефонам оператора. Уходит при коммите транзакции курсора — только вместе с тем, о чём он
    сообщает (команда записана, вытеснение записано)."""
    cursor.execute('SELECT pg_notify(%s, %s)', (CHANNEL, payload(user_id, device_ids)))


def parse_payload(raw):
    """(id оператора, frozenset компьютеров или None — всем его компьютерам) либо None — мусор."""
    try:
        data = json.loads(raw) if raw else None
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(data, dict):
        return None
    try:
        user_id = int(data.get('u'))
    except (TypeError, ValueError):
        return None
    if user_id <= 0:
        return None
    devices = data.get('d')
    devices = (frozenset(str(d) for d in devices if d) or None) if isinstance(devices, list) else None
    return user_id, devices


def publish(user_id, devices=None):
    """Разбудить потоки процесса. user_id None — все потоки (сверка после переподключения слушателя)."""
    global _seq
    with _condition:
        _seq += 1
        _pokes.append((_seq, user_id, devices))
        _condition.notify_all()


def _drain(conn):
    got = False
    while conn.notifies:
        note = conn.notifies.pop(0)
        got = True
        parsed = parse_payload(note.payload)
        if parsed is not None:
            publish(*parsed)
    return got


def _subscribe(conn):
    conn.set_session(autocommit=True)
    cursor = conn.cursor()
    cursor.execute('LISTEN %s' % CHANNEL)
    publish(None)
    log.info('Канал телефонов: слушатель %s подключён, всем потокам — сверка', CHANNEL)
    return cursor


def _run_listener(connect):
    """Вечный цикл слушателя на СОБСТВЕННОМ соединении — пул приложения не трогаем."""
    while True:
        conn = None
        try:
            conn = connect()
            cursor = _subscribe(conn)
            while True:
                readable, _, _ = select.select([conn], [], [], HEARTBEAT_SECONDS)
                conn.poll()
                got = _drain(conn)
                if not readable and not got:
                    # Тишина — держим соединение живым; запрос может втянуть ждущие NOTIFY.
                    cursor.execute('SELECT 1')
                    conn.poll()
                    _drain(conn)
        except Exception:  # noqa: BLE001
            log.exception('Канал телефонов: слушатель %s упал, переподключение', CHANNEL)
        finally:
            try:
                if conn is not None:
                    conn.close()
            except Exception:  # noqa: BLE001
                pass
        time.sleep(LISTENER_RETRY_SECONDS)


def ensure_listener(connect):
    """Поднять слушатель один раз на процесс (лениво, при первом потоке телефона)."""
    global _listener_started
    if _listener_started:
        return
    with _listener_lock:
        if _listener_started:
            return
        threading.Thread(target=_run_listener, args=(connect,), daemon=True,
                         name='icore-phone-listener').start()
        _listener_started = True


def current_seq():
    with _condition:
        return _seq


def open_stream(user_id, device_id, limit, now=None):
    """Место для потока компьютера → (поколение, None) или (None, 'busy' | 'too_often').

    busy — места процесса кончились (каждый поток держит нить waitress); too_often — тот же компьютер
    открывает поток чаще REOPEN_MIN_SECONDS. Прежний поток того же компьютера в этом процессе просыпается
    и уходит (wait_for_poke → alive=False): двух потоков у одного компьютера не бывает."""
    global _active, _generation_seq
    key = (int(user_id), str(device_id))
    now = time.monotonic() if now is None else now
    with _condition:
        last = _opened_at.get(key)
        if last is not None and now - last < REOPEN_MIN_SECONDS:
            return None, 'too_often'
        if _active >= int(limit):
            return None, 'busy'
        _active += 1
        _generation_seq += 1
        _generations[key] = _generation_seq
        _opened_at[key] = now
        if len(_opened_at) > 4096:
            for stale in [k for k, at in _opened_at.items() if now - at > 60 and k not in _generations]:
                _opened_at.pop(stale, None)
        _condition.notify_all()
        return _generation_seq, None


def close_stream(user_id, device_id, generation):
    """Вернуть место. Ровно один раз на каждый успешный open_stream (call_on_close ответа)."""
    global _active
    key = (int(user_id), str(device_id))
    with _condition:
        _active = max(0, _active - 1)
        if _generations.get(key) == generation:
            _generations.pop(key, None)


def wait_for_poke(after_seq, user_id, device_id, generation, timeout_seconds):
    """→ (тычок для этого компьютера после after_seq, жив ли поток, новый курсор).

    Жив — пока это последний поток компьютера в процессе. Курсор старше кольца — тычок: часть тычков
    вытеснена, и сверка дешевле догадок."""
    key = (int(user_id), str(device_id))
    deadline = time.monotonic() + max(0.05, float(timeout_seconds or 0.05))
    with _condition:
        while True:
            if _generations.get(key) != generation:
                return False, False, _seq
            oldest = _pokes[0][0] if _pokes else _seq + 1
            if after_seq < oldest - 1:
                return True, True, _seq
            for seq, uid, devices in reversed(_pokes):
                if seq <= after_seq:
                    break
                if uid is None or (uid == key[0] and (devices is None or key[1] in devices)):
                    return True, True, _seq
            after_seq = _seq
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False, True, _seq
            _condition.wait(timeout=remaining)


def active_count():
    with _condition:
        return _active


def _reset_for_tests():
    global _seq, _generation_seq, _active
    with _condition:
        _pokes.clear()
        _generations.clear()
        _opened_at.clear()
        _seq = 0
        _generation_seq = 0
        _active = 0
