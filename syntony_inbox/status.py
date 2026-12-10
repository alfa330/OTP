"""Статус чат-менеджера: ставится в iCORE, в «Чатах Syntony», и уходит в Syntony.

Владелец 08.12.2026: «для чат менеджеров их обработка будет идти через айкор, именно из раздела
чаты syntony, и статусы будут отправляться им вебхуком» — и в вопросах того же дня: статусы —
как сейчас в Syntony; «Не в сети» iCORE шлёт сам только при выходе из iCORE и по «Завершить
смену» (без графика); кнопка статуса — слева вверху на сайте, а не в окне Syntony.

Метод Syntony (письмо Syntony, прислано владельцем 08.12.2026):

    POST https://app.syntony.kz/v1/operator-statuses
    Authorization: Bearer <ключ окна sk_live_…>
    {"statuses": [{"partnerUserId": "9126", "status": "technical", "at": "…Z"}]}

partnerUserId — id учётки iCORE (тот же, что в POST /v1/iframe окна); at — момент смены статуса:
по нему Syntony сама отбрасывает запоздавшее (stale), и повтор отправки безопасен. Статус держится
до следующей отправки — повторять по таймеру не нужно. Ответ 200 — итог по каждой записи:
applied, unchanged, stale, operator_not_linked, unknown_status. Ошибки: 400 invalid_request —
не повторять; 403 insufficient_scope — нет права; 429 — после Retry-After; 503 — через минуту.

КАК ЗДЕСЬ. Каждое изменение — строка syntony_status_events (журнал и очередь сразу): запись,
потом попытка отправить её сразу — человек видит итог; не вышло (сеть, 429, 503) — строку
доставит поток раз в 30 секунд. Запрос к Syntony идёт при закрытом соединении с базой. Ключ —
ключ окна (syntony_window/client.py), в журнал не пишутся ни ключ, ни тело — только коды и число
записей.

С 09.12.2026 статус чат-менеджера СЗоВ меняют и с табло СЗоВ «Чат» (владелец: «сделай так чтобы
можно было управлять статусами чат менеджера, то есть нужно использовать вебхуки которые мы кидаем
синтони»): та же запись и та же отправка, source='wallboard', actor_id — кто поменял.

С 10.12.2026 та же кнопка — у верификаторов ОП (владелец: «верификаторам добавить кнопку статуса
синтони вебхуком как у чат менеджеров»), а их статус меняют и с «Табло ОП → Чат». Верификатор —
участник группы модели op_verificator на сегодня (is_verifier: тот же состав, что у табло). Подписи —
те же, кроме «Занят»: «Закрытие чатов» — слово только чатников СЗоВ (27.11.2026), а у верификаторов
статус так и называется, как его подписывают Syntony и их табло (VERIFIER_LABELS).
"""

import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import requests

from syntony_window import client as window_client

logger = logging.getLogger(__name__)

LOCAL_TZ = ZoneInfo('Asia/Almaty')

# Набор и подписи — как у Syntony сейчас (решение владельца 08.12.2026): табло СЗоВ, биллинг и
# «Учёт часов» уже считают ровно эти статусы (syntony_chats/statuses.py). Тон — цвет точки на
# кнопке (src/components/wazzup/workspaceStatus.js).
STATUSES = (
    {'key': 'available', 'label': 'Активный', 'tone': 'work'},
    {'key': 'busy', 'label': 'Закрытие чатов', 'tone': 'closing'},
    {'key': 'break', 'label': 'Перерыв', 'tone': 'break'},
    {'key': 'training', 'label': 'Тренинг', 'tone': 'training'},
    {'key': 'technical', 'label': 'Тех. причина', 'tone': 'tech'},
    {'key': 'offline_work', 'label': 'Офлайн работа', 'tone': 'other'},
)
START = 'available'
OFFLINE = 'offline'
OFFLINE_LABEL = 'Не в сети'
_BY_KEY = {item['key']: item for item in STATUSES}
KEYS = frozenset(_BY_KEY) | {OFFLINE}

SOURCE_USER = 'user'
SOURCE_LOGOUT = 'logout'
# Поставил СВ или руководитель с табло СЗоВ «Чат» (кто — в actor_id).
SOURCE_WALLBOARD = 'wallboard'

BATCH = 200
INTERVAL_SECONDS = 30
FIRST_RUN_DELAY_SECONDS = 20
RETRY_SECONDS = 60
SCOPE_RETRY_SECONDS = 15 * 60
# Старше суток Syntony отвечает stale и не применяет — дальше не пробуем.
GIVE_UP_AFTER = timedelta(hours=24)
CONNECT_TIMEOUT_SECONDS = 3
READ_TIMEOUT_SECONDS = 10
MAX_REPLY_BYTES = 256 * 1024

RESULT_APPLIED = 'applied'
RESULT_UNCHANGED = 'unchanged'
FINAL_RESULTS = frozenset({RESULT_APPLIED, RESULT_UNCHANGED, 'stale', 'operator_not_linked', 'unknown_status'})

ENV_ENABLED = 'SYNTONY_STATUS_PUSH_ENABLED'

# Кому кнопка статуса (владелец 08.12.2026: «на данный момент в аккаунте [СВ] и на моём аккаунте
# статусы не нужны, только у тех операторов, кого я отметил»): чат-менеджеры СЗоВ пилота — двое, затем
# ещё восемь («поставь новое обновление для чат менеджеров», 08.12.2026); у остальных экран без кнопки,
# их статус в Syntony iCORE не трогает. SYNTONY_STATUS_USERS в окружении сервера — свой список id через
# запятую или «all», чтобы расширить без выкладки.
STATUS_USER_IDS = frozenset({37, 227, 388, 225, 159, 13, 170, 134, 184, 188})
ENV_USERS = 'SYNTONY_STATUS_USERS'

# Верификаторы ОП (10.12.2026): кнопка — каждому из группы этой модели, без списка id. Модель — та
# же, что у состава «Табло ОП → Чат» (op_wallboard/chat.VERIFIER_GROUP_MODEL).
VERIFIER_GROUP_MODEL = 'op_verificator'
# Подписи верификатору поверх STATUSES: «Занят» у них — просто «Занят».
VERIFIER_LABELS = {'busy': 'Занят'}

# Группа человека на дату — членство с самым поздним началом среди действующих, как у состава
# табло (op_wallboard/routes.load_chat_verifier_days: DISTINCT ON … ORDER BY start_date DESC, id DESC).
_GROUP_MODEL_SQL = """
    SELECT LOWER(COALESCE(g.calculation_model_code, ''))
      FROM group_operator_memberships m
      JOIN groups g ON g.id = m.group_id
     WHERE m.operator_id = %s
       AND m.start_date <= %s AND (m.end_date IS NULL OR m.end_date >= %s)
     ORDER BY m.start_date DESC, m.id DESC
     LIMIT 1
"""


def is_verifier(cursor, user_id, day=None):
    """Верификатор ОП на дату (по умолчанию — сегодня по Алматы): его статус ведёт кнопка iCORE."""
    try:
        user = int(user_id)
    except (TypeError, ValueError):
        return False
    day = day or datetime.now(LOCAL_TZ).date()
    cursor.execute(_GROUP_MODEL_SQL, (user, day, day))
    row = cursor.fetchone()
    return bool(row) and str(row[0] or '') == VERIFIER_GROUP_MODEL


def enabled_for(user_id, environ=None):
    """Ставит ли эта учётка статус в iCORE (кнопка слева вверху «Чатов Syntony»)."""
    environ = os.environ if environ is None else environ
    raw = str(environ.get(ENV_USERS) or '').strip().lower()
    if raw in ('all', '*'):
        return True
    try:
        user = int(user_id)
    except (TypeError, ValueError):
        return False
    if raw:
        ids = {int(part) for part in raw.replace(';', ',').replace(' ', ',').split(',') if part.strip().isdigit()}
        return user in ids
    return user in STATUS_USER_IDS


def is_enabled(environ=None):
    environ = os.environ if environ is None else environ
    return str(environ.get(ENV_ENABLED, 'true')).strip().lower() not in ('0', 'false', 'off', 'no')


def label_of(key, labels=None):
    """Подпись статуса; labels — свои подписи поверх STATUSES (VERIFIER_LABELS у верификатора)."""
    if key == OFFLINE:
        return OFFLINE_LABEL
    return (labels or {}).get(key) or (_BY_KEY.get(key) or {}).get('label') or str(key or '')


def menu(labels=None):
    """Статусы для меню — копии STATUSES, подписи поверх — labels."""
    return [dict(item, label=label_of(item['key'], labels)) for item in STATUSES]


def tone_of(key):
    if key == OFFLINE:
        return 'off'
    return (_BY_KEY.get(key) or {}).get('tone') or 'other'


def clean_status(value):
    """Ключ статуса из запроса или None."""
    key = str(value or '').strip().lower()
    return key if key in KEYS else None


def status_url(config):
    """Адрес метода статусов — на том же хосте Syntony, что окно (POST /v1/iframe)."""
    parts = urlsplit(config.url)
    return urlunsplit((parts.scheme, parts.netloc, '/v1/operator-statuses', '', ''))


def _utc(moment):
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def iso_utc(moment):
    return _utc(moment).strftime('%Y-%m-%dT%H:%M:%SZ')


def local_iso(moment):
    """Момент статуса для экрана — стенные часы Алматы без пояса, как время чатов."""
    return _utc(moment).astimezone(LOCAL_TZ).replace(tzinfo=None).isoformat(timespec='seconds')


# ── Разговор с Syntony ──────────────────────────────────────────────────────

class Outcome:
    """Итог одной отправки: results — итоги записей по порядку (при ответе 200), retry_after —
    через сколько секунд повторить всю пачку, final — код ошибки, после которой не повторяем."""

    def __init__(self, results=None, retry_after=None, final=None, code=''):
        self.results = results
        self.retry_after = retry_after
        self.final = final
        self.code = code


def push(config, statuses, *, post=None):
    """POST /v1/operator-statuses пачкой. Не бросает исключений сети."""
    post = post or requests.post
    try:
        response = post(status_url(config), json={'statuses': statuses},
                        headers={'Authorization': 'Bearer ' + config.key, 'Content-Type': 'application/json'},
                        timeout=(CONNECT_TIMEOUT_SECONDS, READ_TIMEOUT_SECONDS), allow_redirects=False)
    except requests.RequestException as exc:
        logger.warning('Статусы Syntony: нет ответа (%s), записей %d', type(exc).__name__, len(statuses))
        return Outcome(retry_after=RETRY_SECONDS, code='network')
    status = int(getattr(response, 'status_code', 0) or 0)
    content = getattr(response, 'content', b'') or b''
    try:
        payload = response.json() if len(content) <= MAX_REPLY_BYTES else None
    except ValueError:
        payload = None
    code = ''
    if isinstance(payload, dict):
        error = payload.get('error')
        code = str(error.get('code') if isinstance(error, dict) else error or '')[:64]
    if status == 200 and isinstance(payload, dict) and isinstance(payload.get('results'), list):
        results = payload['results']
        if len(results) == len(statuses):
            return Outcome(results=[str((item or {}).get('result') or '') for item in results])
        logger.warning('Статусы Syntony: итогов %d на %d записей', len(results), len(statuses))
        return Outcome(retry_after=RETRY_SECONDS, code='bad_reply')
    logger.warning('Статусы Syntony: HTTP %s %s, записей %d', status, code or '-', len(statuses))
    if status == 429:
        try:
            delay = int(float(response.headers.get('Retry-After') or RETRY_SECONDS))
        except (TypeError, ValueError):
            delay = RETRY_SECONDS
        return Outcome(retry_after=max(1, min(delay, 3600)), code='rate_limited')
    if status == 403:
        return Outcome(retry_after=SCOPE_RETRY_SECONDS, code=code or 'forbidden')
    if status == 400:
        return Outcome(final=code or 'invalid_request', code=code or 'invalid_request')
    return Outcome(retry_after=RETRY_SECONDS, code=code or ('http_%s' % status))


# ── Журнал и очередь ────────────────────────────────────────────────────────

_COLUMNS = 'id, user_id, status, at, source, sent_at, result, attempts'


def _row(row):
    return dict(zip(('id', 'user_id', 'status', 'at', 'source', 'sent_at', 'result', 'attempts'), row)) if row else None


def record(cursor, user_id, status, at, source, actor_id=None):
    """actor_id — кто поставил статус за человека (табло СЗоВ «Чат»); свой статус — без него."""
    if actor_id is None:
        cursor.execute(
            'INSERT INTO syntony_status_events (user_id, status, at, source) VALUES (%s, %s, %s, %s) '
            'RETURNING ' + _COLUMNS, (int(user_id), status, _utc(at), source))
    else:
        cursor.execute(
            'INSERT INTO syntony_status_events (user_id, status, at, source, actor_id) '
            'VALUES (%s, %s, %s, %s, %s) RETURNING ' + _COLUMNS,
            (int(user_id), status, _utc(at), source, int(actor_id)))
    return _row(cursor.fetchone())


def current(cursor, user_id):
    """Последний поставленный в iCORE статус человека (или None)."""
    cursor.execute('SELECT ' + _COLUMNS + ' FROM syntony_status_events WHERE user_id = %s '
                   'ORDER BY at DESC, id DESC LIMIT 1', (int(user_id),))
    return _row(cursor.fetchone())


def due(cursor, now, limit=BATCH):
    cursor.execute('SELECT ' + _COLUMNS + ' FROM syntony_status_events WHERE sent_at IS NULL '
                   'AND (next_attempt_at IS NULL OR next_attempt_at <= %s) AND at >= %s '
                   'ORDER BY id LIMIT %s', (now, now - GIVE_UP_AFTER, int(limit)))
    return [_row(row) for row in cursor.fetchall()]


def expire(cursor, now):
    """Не доставленное за сутки — больше не пробуем: Syntony ответила бы stale."""
    cursor.execute("UPDATE syntony_status_events SET sent_at = %s, result = 'expired' "
                   'WHERE sent_at IS NULL AND at < %s', (now, now - GIVE_UP_AFTER))


def _settle(cursor, rows, outcome, now):
    if outcome.results is not None:
        for row, result in zip(rows, outcome.results):
            final = result in FINAL_RESULTS
            cursor.execute('UPDATE syntony_status_events SET attempts = attempts + 1, result = %s, '
                           'sent_at = %s, next_attempt_at = %s WHERE id = %s',
                           (result or 'unknown', now if final else None,
                            None if final else now + timedelta(seconds=RETRY_SECONDS), row['id']))
        return
    if outcome.final:
        cursor.execute('UPDATE syntony_status_events SET attempts = attempts + 1, result = %s, sent_at = %s '
                       'WHERE id = ANY(%s)', (outcome.final, now, [row['id'] for row in rows]))
        return
    cursor.execute('UPDATE syntony_status_events SET attempts = attempts + 1, result = %s, next_attempt_at = %s '
                   'WHERE id = ANY(%s)', (outcome.code or 'retry', now + timedelta(seconds=outcome.retry_after or RETRY_SECONDS),
                                          [row['id'] for row in rows]))


def _payload(rows):
    return [{'partnerUserId': str(int(row['user_id'])), 'status': row['status'], 'at': iso_utc(row['at'])}
            for row in rows]


def send_rows(db, config, rows, *, now, post=None):
    """Отправить строки одной пачкой и записать итог. Возвращает Outcome."""
    outcome = push(config, _payload(rows), post=post)
    with db._get_cursor() as cursor:
        _settle(cursor, rows, outcome, now)
    return outcome


def deliver(db, *, config=None, now=None, post=None):
    """Шаг потока: всё, что пора отправить, — пачками до BATCH. Возвращает число отправленных."""
    config = config or window_client.load_config()
    if config is None:
        return 0
    moment = now or datetime.now(timezone.utc)
    sent = 0
    for _round in range(10):
        with db._get_cursor() as cursor:
            expire(cursor, moment)
            rows = due(cursor, moment)
        if not rows:
            break
        outcome = send_rows(db, config, rows, now=moment, post=post)
        if outcome.results is None:
            break
        sent += len(rows)
        if len(rows) < BATCH:
            break
    return sent


def view(row, now=None, labels=None):
    """Статус для экрана: ключ, подпись, тон, с какого момента и сколько секунд в нём."""
    if not row:
        return None
    moment = now or datetime.now(timezone.utc)
    return {
        'key': row['status'],
        'label': label_of(row['status'], labels),
        'tone': tone_of(row['status']),
        'since': local_iso(row['at']),
        'elapsedSeconds': max(0, int((_utc(moment) - _utc(row['at'])).total_seconds())),
        'result': row.get('result') or '',
        'delivered': bool(row.get('sent_at')),
    }


def problem(row, outcome, *, whose='вашу учётку'):
    """Итог отправки словами для человека; '' — Syntony статус приняла (или он у неё уже был).
    whose — чья учётка: «вашу учётку» у своей кнопки, «учётку этого чат-менеджера» на табло."""
    result = (row or {}).get('result') or ''
    if row and not row.get('sent_at'):
        if outcome is None:
            return 'Статус сохранён в iCORE, но не отправлен: на сервере нет ключа Syntony'
        if outcome.final:
            return 'Syntony не приняла статус. Попробуйте ещё раз'
        return 'Syntony сейчас не отвечает — статус отправим, как появится связь'
    if result == 'operator_not_linked':
        return 'Syntony не связала %s с сотрудником Syntony — статус там не сменился' % whose
    if result == 'unknown_status':
        return 'Syntony не знает этот статус'
    if result == 'stale':
        return 'Syntony уже получила более свежий статус'
    return ''


def set_status(db, user_id, status, *, source=SOURCE_USER, actor_id=None, config=None, now=None, post=None):
    """Записать статус и сразу попробовать отправить. → (строка журнала после отправки, Outcome|None).
    Ключа окна нет — строка ждёт в очереди: отправит поток, когда ключ появится.
    actor_id — кто поставил статус за человека (табло СЗоВ «Чат»)."""
    moment = now or datetime.now(timezone.utc)
    with db._get_cursor() as cursor:
        row = record(cursor, user_id, status, moment, source, actor_id=actor_id)
    config = config or window_client.load_config()
    outcome = None
    if config is not None and is_enabled():
        outcome = send_rows(db, config, [row], now=moment, post=post)
        with db._get_cursor() as cursor:
            cursor.execute('SELECT ' + _COLUMNS + ' FROM syntony_status_events WHERE id = %s', (row['id'],))
            row = _row(cursor.fetchone()) or row
    return row, outcome


def on_logout(db, user_id, *, now=None, verifier=False):
    """Выход из iCORE: стоит статус из iCORE, и он не «Не в сети» — ставим «Не в сети». Отправку
    делает поток (выход ждать Syntony не должен). → строка журнала или None.

    Только тем, чей статус ведёт iCORE (кнопка «Чатов Syntony»: enabled_for, с 10.12.2026 — и
    верификаторы, verifier=True — так решил вызывающий по is_verifier): статус остальным
    чат-менеджерам СВ ставит с табло СЗоВ (09.12.2026), а смену они держат в самой Syntony —
    их выход из iCORE её не заканчивает."""
    if user_id is None or not (enabled_for(user_id) or verifier):
        return None
    moment = now or datetime.now(timezone.utc)
    with db._get_cursor() as cursor:
        last = current(cursor, user_id)
        if not last or last['status'] == OFFLINE:
            return None
        return record(cursor, user_id, OFFLINE, moment, SOURCE_LOGOUT)


# ── Поток доставки ──────────────────────────────────────────────────────────

_worker = None
_worker_pid = None
_worker_lock = threading.Lock()


def _loop(db, interval, first_delay):
    time.sleep(first_delay)
    while True:
        try:
            deliver(db)
        except Exception:  # noqa: BLE001
            logger.exception('Статусы Syntony: прогон доставки упал')
        time.sleep(interval)


def start_worker(db, *, interval=INTERVAL_SECONDS, first_delay=FIRST_RUN_DELAY_SECONDS):
    """Один поток на процесс; без ключа окна или с выключателем — не запускается."""
    global _worker, _worker_pid
    if not is_enabled() or not window_client.is_configured():
        return None
    pid = os.getpid()
    with _worker_lock:
        if _worker is not None and _worker_pid == pid and _worker.is_alive():
            return _worker
        _worker = threading.Thread(target=_loop, args=(db, interval, first_delay),
                                   name='syntony-status-push', daemon=True)
        _worker_pid = pid
        _worker.start()
        return _worker
