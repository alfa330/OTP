# -*- coding: utf-8 -*-
"""Сторож и вебхук «Чатов Тез»: переписка ChatApp → архив чатов iCORE (account='tez').

Вебхук ChatApp приносит событие за секунды, но доставляет его не больше двух раз по 4 секунды и не
хранит (help.chatapp.online: «the event is not retained for replay») — перезапуск пода, медленный
ответ или неподключённый вебхук теряют сообщения насовсем. Поэтому рядом сторож: раз в
TEZ_CHATS_POLL_SECONDS (20 с) он спрашивает у ChatApp чаты, обновлённые после прошлого прогона
(список чатов отсортирован по lastTime, фильтра по датам у API нет — листаем, пока страница не
станет старше отметки), и дочитывает переписку только тех, где lastTime новее отметки чата
(tez_chats_read: до какого lastTime чат уже прочитан). Чат без отметки читается за всё окно истории,
даже если вебхук уже принёс его свежие сообщения, — иначе у чата остался бы один хвост. Первый
прогон — загрузка истории за TEZ_CHATS_BACKFILL_DAYS (45 дней — столько же архив и хранит,
wazzup/cleanup).

История, прочитанная впервые, «ждут ответа» не раздувает: из неотвеченных входящих такого чата в
счётчике остаются только сообщения последних STALE_WAITING_HOURS (сутки — окно ответа WhatsApp);
старше — до раздела их видели и решали в ChatApp (store.drop_stale_waiting). Дальше счётчик живёт,
как в «Архивных чатах»: новое входящее ждёт ответа, пока его не закроет ответ или «Ответ не нужен».

Статус доставки меняет сообщение, а не время чата: чаты с нашим исходящим, не дошедшим за последние
30 минут до «прочитано», сторож перечитывает отдельно — галочки идут и без вебхука.

Тем же прогоном, не чаще раза в 5 минут, сторож обновляет копию быстрых ответов ChatApp для окна
шаблонов (quick_responses.py).

Сторож — свой поток на процесс; прогон берёт аренду строки в базе (store.take_lease), поэтому из трёх
фоновых процессов облака ChatApp спрашивает один. Запросы к ChatApp идут при закрытом соединении с
базой: ожидание чужого сервера не держит пул. Выключатель — TEZ_CHATS_SYNC_ENABLED=false; без
доступов ChatApp (CHATAPP_EMAIL/PASSWORD/APP_ID) сторож не запускается.

В журнал — коды, id и счётчики: ни номеров, ни текстов (это переписка с водителями).
"""

import logging
import os
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

from . import ACCOUNT, bridge, quick_responses, store

logger = logging.getLogger(__name__)

ENV_ENABLED = 'TEZ_CHATS_SYNC_ENABLED'
ENV_POLL_SECONDS = 'TEZ_CHATS_POLL_SECONDS'
ENV_BACKFILL_DAYS = 'TEZ_CHATS_BACKFILL_DAYS'

POLL_SECONDS = 20
MIN_POLL_SECONDS = 5
FIRST_RUN_DELAY_SECONDS = 45
BACKFILL_DAYS = 45
OVERLAP_SECONDS = 120
STALE_WAITING_HOURS = 24
OPEN_OUTBOUND_MINUTES = 30
# Отправка из iCORE «в пути» (outbox 'sending') — чат не читается, пока ChatApp не ответил на неё; дольше
# этого срока не ждём (ответ ChatApp не дольше 20 с — потом попытка становится 'unknown').
SENDING_GRACE_SECONDS = 120
LEASE_SECONDS = 300
LEASE_RENEW_SECONDS = 60
# Сколько чатов дочитывать за прогон. Живой поток — единицы чатов; загрузка истории (~7 тыс. чатов за
# 45 дней) идёт порциями от свежих к старым: уже прочитанные чаты следующий прогон пропускает сам, а
# новое сообщение не ждёт конца всей загрузки.
MAX_FETCH_PER_RUN = 150
NAMES_TTL_SECONDS = 300
SUMMARY_EVERY_SECONDS = 3600
# Пауза между чатами при загрузке истории: у ChatApp 50 запросов в секунду на IP — и с ними же
# работают автообзвон и ночной сбор, поэтому сторож идёт заметно ниже потолка.
FETCH_PAUSE_SECONDS = 0.05


def is_enabled(environ=None):
    environ = os.environ if environ is None else environ
    return str(environ.get(ENV_ENABLED, 'true')).strip().lower() not in ('0', 'false', 'off', 'no')


def _env_int(environ, name, default, minimum, maximum):
    try:
        value = int(str(environ.get(name) or default).strip())
    except ValueError:
        return default
    return max(minimum, min(maximum, value))


def poll_seconds(environ=None):
    environ = os.environ if environ is None else environ
    return _env_int(environ, ENV_POLL_SECONDS, POLL_SECONDS, MIN_POLL_SECONDS, 3600)


def backfill_days(environ=None):
    environ = os.environ if environ is None else environ
    return _env_int(environ, ENV_BACKFILL_DAYS, BACKFILL_DAYS, 1, 45)


# ── доступ к ChatApp ─────────────────────────────────────────────────────────

class DbTokenStore:
    """Пара токенов ChatApp — в базе (chatapp_tokens), общая с ночным сбором и автообзвоном:
    у ChatApp 100 выдач токена в сутки на кабинет, память процесса её сожгла бы."""

    def __init__(self, db):
        self.db = db

    def load(self):
        return self.db.chatapp_token_load()

    def save(self, data):
        self.db.chatapp_token_save(data)


def config(environ=None):
    from tez import chatapp_client
    return chatapp_client.get_config(environ)


def is_configured(environ=None):
    from tez import chatapp_client
    return chatapp_client.api_ready(config(environ))


def shared_token_client(cfg, token_store):
    """Клиент ChatApp, который не держит пару токенов в памяти: перед каждым запросом читает её из базы.

    Пару делят ночной сбор, автообзвон и «Чаты Тез» в трёх процессах облака; те создают клиента на каждую
    операцию, а клиент «Чатов Тез» живёт весь процесс. Держи он пару в памяти, после обновления пары соседом
    он обновлял бы свою устаревшую и выпрашивал новую (tokens.make — 100 раз в сутки на кабинет), отбирая
    токен у соседей. Протухший токен — сначала свежая пара из базы, и только если там тот же — обновление."""
    from tez import chatapp_client

    class SharedTokenClient(chatapp_client.ChatAppClient):
        def _load_tokens(self):
            if self.token_store is not None:
                try:
                    self._tokens = self.token_store.load() or {}
                except Exception:  # noqa: BLE001 — база мигнула: работаем на паре, прочитанной прошлым запросом
                    logger.warning('Чаты Тез: пара токенов ChatApp не прочитана из базы', exc_info=True)
            return self._tokens or {}

        def access_token(self, force_new=False):
            if force_new:
                failed = (self._tokens or {}).get('accessToken')
                tokens = self._load_tokens()
                fresh = tokens.get('accessToken')
                try:
                    expires = int(tokens.get('accessTokenEndTime') or 0)
                except (TypeError, ValueError):
                    expires = 0
                if fresh and fresh != failed and expires - chatapp_client.TOKEN_SKEW_SECONDS > time.time():
                    return fresh
            return super().access_token(force_new=force_new)

    return SharedTokenClient.from_config(cfg, token_store=token_store)


class Source:
    """ChatApp для «Чатов Тез»: клиент на поток (пара токенов — из базы, см. shared_token_client), компания и
    линии — лениво, один раз на процесс (линии — раз в час)."""

    LICENSES_TTL = 3600

    def __init__(self, db, environ=None, client=None):
        self.cfg = config(environ)
        self._db = db
        self._fixed_client = client
        self._local = threading.local()
        self._company_id = None
        self._licenses = None
        self._rows = None
        self._licenses_at = 0.0

    @property
    def client(self):
        """Свой клиент у каждого потока: сторож и запросы операторов не делят одно соединение."""
        if self._fixed_client is not None:
            return self._fixed_client
        client = getattr(self._local, 'client', None)
        if client is None:
            client = self._local.client = shared_token_client(self.cfg, DbTokenStore(self._db))
        return client

    @property
    def own_app_id(self):
        return self.cfg.get('app_id') or None

    def company_id(self):
        if self._company_id is None:
            self._company_id = self.client.resolve_company_id(self.cfg.get('company_id'))
        return self._company_id

    def license_rows(self):
        """[(licenseId, messengerType, имя линии, номер)] активных линий (CHATAPP_LICENSE_IDS сужает список)."""
        now = time.monotonic()
        if self._rows is None or now - self._licenses_at > self.LICENSES_TTL:
            rows = self.client.active_messenger_licenses(self.cfg.get('license_ids'))
            self._rows = [(int(row[0]), str(row[1]), row[2], row[3]) for row in rows]
            self._licenses = [(row[0], row[1]) for row in self._rows]
            self._licenses_at = now
        return self._rows

    def licenses(self):
        """[(licenseId, messengerType)] активных линий."""
        self.license_rows()
        return self._licenses

    def cached_licenses(self):
        """Линии без запроса к ChatApp (для вебхука: у него 4 секунды); None — ещё не спрашивали."""
        if self._licenses is not None:
            return self._licenses
        wanted = self.cfg.get('license_ids') or []
        return None if not wanted else [(int(v), messenger) for v in wanted
                                         for messenger in sorted(bridge.WHATSAPP_MESSENGERS)]


_source = None
_source_lock = threading.Lock()


def source(db, environ=None):
    global _source
    with _source_lock:
        if _source is None:
            _source = Source(db, environ)
        return _source


def channel_list(db, environ=None):
    """Каналы аккаунта 'tez' в форме ответа Wazzup /v3/channels: линии ChatApp. Линия WhatsApp Cloud API
    (caWhatsApp) — это WABA: transport 'wapi', и экран сам подсказывает про 24-часовое окно и шаблоны.
    Нет доступа к ChatApp — пустой список: экран покажет каналы по переписке, без имён."""
    if not is_configured(environ):
        return []
    try:
        rows = source(db, environ).license_rows()
    except Exception:  # noqa: BLE001
        logger.warning('Чаты Тез: линии ChatApp не получены', exc_info=True)
        return []
    items = []
    for license_id, messenger_type, name, phone in rows:
        if messenger_type not in bridge.WHATSAPP_MESSENGERS:
            continue
        digits = ''.join(ch for ch in str(phone or '') if ch.isdigit())
        items.append({
            'channelId': bridge.channel_id(license_id, messenger_type),
            'name': str(name or f'Линия {license_id}'),
            'plainId': digits or None,
            'transport': 'wapi' if messenger_type == 'caWhatsApp' else 'whatsapp',
            'state': 'active',
        })
    return items


# ── имена сотрудников ChatApp ────────────────────────────────────────────────

class _Names:
    def __init__(self, ttl=NAMES_TTL_SECONDS, clock=time.monotonic):
        self.ttl, self.clock = ttl, clock
        self._items, self._at = {}, None
        self._lock = threading.Lock()

    def get(self, db):
        with self._lock:
            if self._at is not None and self.clock() - self._at < self.ttl:
                return self._items
        try:
            with db._get_cursor() as cursor:
                items = store.employee_names(cursor)
                store.seed_author_map(cursor)
        except Exception:  # noqa: BLE001 — без имён лента живёт, подпись появится позже
            logger.warning('Чаты Тез: справочник сотрудников ChatApp не прочитан', exc_info=True)
            items = {}
        with self._lock:
            self._items, self._at = items, self.clock()
        return items


names = _Names()


# ── разбор и запись ──────────────────────────────────────────────────────────

def convert(db, raw_messages, *, license_id, messenger_type, chat=None, chat_id=None, own_app_id=None):
    """Сообщения ChatApp одного чата → элементы вебхука Wazzup (служебные отброшены)."""
    raw = [m for m in (raw_messages or []) if isinstance(m, dict)]
    if not raw:
        return []
    employee = names.get(db)
    own = [str(m.get('id') or '') for m in raw
           if own_app_id and isinstance(m.get('fromApp'), dict) and m['fromApp'].get('id') == own_app_id]
    dial = {}
    if own:
        try:
            with db._get_cursor() as cursor:
                dial = store.dial_authors(cursor, own)
        except Exception:  # noqa: BLE001
            logger.warning('Чаты Тез: авторы шаблонов автообзвона не прочитаны', exc_info=True)
    items = []
    for message in raw:
        item = bridge.message_to_wazzup(
            message, license_id=license_id, messenger_type=messenger_type, chat=chat, chat_id=chat_id,
            own_app_id=own_app_id, employee_name=employee.get, own_author=dial.get)
        if item:
            items.append(item)
    return items


def write(db, items):
    """Запись в архив; число записанных сообщений."""
    if not items:
        return 0
    return db.store_wazzup_messages(items, account=ACCOUNT)


def _settle_tracked(db, raw_messages, own_app_id):
    """Эхо отправки из iCORE с меткой tracking (вебхук её передаёт, история — нет): запись outbox
    узнаёт id сообщения, даже если ответ ChatApp на отправку потерялся."""
    pairs = []
    for message in raw_messages or []:
        app = message.get('fromApp') if isinstance(message, dict) else None
        if not isinstance(app, dict) or (own_app_id and app.get('id') != own_app_id):
            continue
        request_id = bridge.request_id_of_tracking(app.get('tracking'))
        if request_id and message.get('id'):
            pairs.append((request_id, str(message['id'])))
    if not pairs:
        return 0
    settled = 0
    with db._get_cursor() as cursor:
        for request_id, message_id in pairs:
            settled += store.settle_outbox(cursor, request_id, message_id)
    return settled


def handle_event(db, payload, src):
    """Событие вебхука ChatApp → архив. Возвращает сводку для ответа и журнала."""
    if not isinstance(payload, dict):
        return {'ignored': 'not_object'}
    meta = payload.get('meta') if isinstance(payload.get('meta'), dict) else {}
    kind = str(meta.get('type') or '')
    data = payload.get('data') if isinstance(payload.get('data'), list) else []
    try:
        license_id = int(meta.get('licenseId'))
    except (TypeError, ValueError):
        return {'ignored': 'no_license'}
    messenger_type = str(meta.get('messengerType') or '')
    known = src.cached_licenses()
    if known is not None and (license_id, messenger_type) not in set(known):
        # Чужая линия (или канал, которого в разделе нет) — не наш архив. Вебхук ChatApp шлёт события
        # только линий, где он подключён нами, так что это вторая линия обороны, а не первая.
        return {'ignored': 'foreign_license'}
    if messenger_type not in bridge.WHATSAPP_MESSENGERS:
        return {'ignored': 'messenger'}
    if kind == 'message':
        # Сначала запись outbox узнаёт id своего сообщения, потом эхо ложится в архив: тогда триггеры
        # уже при вставке находят отправку iCORE — ставят автора и закрывают «ждут ответа». В обратном
        # порядке эхо, пришедшее раньше ответа ChatApp на отправку, легло бы ничьим и чат так и ждал бы.
        settled = _settle_tracked(db, data, src.own_app_id)
        items = convert(db, data, license_id=license_id, messenger_type=messenger_type,
                        own_app_id=src.own_app_id)
        written = write(db, items)
        return {'messages': written, 'settled': settled}
    if kind == 'messageStatus':
        statuses = [s for s in (bridge.status_to_wazzup(item) for item in data) if s]
        return {'statuses': db.update_wazzup_statuses(statuses, account=ACCOUNT) if statuses else 0}
    if kind == 'messageDestroy':
        ids = [str(item.get('id')) for item in data if isinstance(item, dict) and item.get('id')]
        with db._get_cursor() as cursor:
            touched = store.mark_deleted(cursor, ids)
            for channel_id, chat_id in touched:
                db._refresh_wazzup_chat_tx(cursor, channel_id, chat_id, account=ACCOUNT)
        return {'deleted': len(touched)}
    return {'ignored': kind or 'unknown'}


# ── сторож ───────────────────────────────────────────────────────────────────

def _utcnow():
    return datetime.now(timezone.utc)


_schema_ready = False


def ensure_schema(db):
    """Свои таблицы раздела — один раз на процесс (их же заводит приложение при старте)."""
    global _schema_ready
    if _schema_ready:
        return
    with db._get_cursor() as cursor:
        store.init_schema(cursor)
    _schema_ready = True


def _holder():
    return f'{os.getpid()}:{threading.get_ident()}:{uuid.uuid4().hex[:8]}'


def fetch_chat(db, src, license_id, messenger_type, chat_id, since_ts, chat=None, sleep=time.sleep):
    """Переписка одного чата с since_ts → архив; число записанных сообщений."""
    raw = src.client.fetch_messages(license_id, messenger_type, chat_id, since_ts=int(since_ts))
    items = convert(db, raw, license_id=license_id, messenger_type=messenger_type, chat=chat,
                    chat_id=chat_id, own_app_id=src.own_app_id)
    if FETCH_PAUSE_SECONDS:
        sleep(FETCH_PAUSE_SECONDS)
    return write(db, items)


def run_once(db, *, environ=None, now=None, src=None, sleep=time.sleep):
    """Один прогон сторожа → сводка; {'skipped': …} — прогон не нужен или идёт в другом процессе."""
    if not is_configured(environ):
        return {'skipped': 'not_configured'}
    src = src or source(db, environ)
    holder = _holder()
    ensure_schema(db)
    with db._get_cursor() as cursor:
        if not store.take_lease(cursor, holder, LEASE_SECONDS):
            return {'skipped': 'leased'}
        marks = store.get_marks(cursor)
    def renew():
        with db._get_cursor() as cursor:
            return store.take_lease(cursor, holder, LEASE_SECONDS)

    now = now or _utcnow()
    try:
        summary = _run(db, src, marks, environ=environ, now=now, sleep=sleep, renew=renew)
        quick = refresh_quick_responses(db, src, marks, now, sleep=sleep)
        return summary if quick is None else dict(summary, quick=quick)
    finally:
        try:
            with db._get_cursor() as cursor:
                store.release_lease(cursor, holder)
        except Exception:  # noqa: BLE001
            logger.warning('Чаты Тез: аренда сторожа не снята (истечёт сама)', exc_info=True)


def refresh_quick_responses(db, src, marks, now, *, sleep=time.sleep):
    """Копия быстрых ответов ChatApp (quick_responses.py) — не чаще раза в REFRESH_SECONDS. None — ещё
    рано. Сбой ChatApp копию не трогает; следующая попытка — через тот же срок."""
    try:
        last = int(marks.get(store.MARK_QUICK_AT) or 0)
    except ValueError:
        last = 0
    current = int(now.timestamp())
    if 0 <= current - last < quick_responses.REFRESH_SECONDS:
        return None
    try:
        result = quick_responses.refresh(db, src.client, sleep=sleep)
    except Exception as error:  # noqa: BLE001 — переписка важнее: прогон сторожа не падает
        logger.warning('Чаты Тез: быстрые ответы ChatApp не обновлены (%s: %s)', type(error).__name__,
                       getattr(error, 'code', None) or getattr(error, 'status', None) or '-')
        result = {'failed': True}
    with db._get_cursor() as cursor:
        store.set_mark(cursor, store.MARK_QUICK_AT, current)
    return result


def _run(db, src, marks, *, environ, now, sleep, renew=None, clock=time.monotonic):
    backfill = marks.get(store.MARK_BACKFILL_DONE) != '1'
    history_start = int((now - timedelta(days=backfill_days(environ))).timestamp())
    try:
        since = int(marks.get(store.MARK_CHATS_SINCE) or 0) - OVERLAP_SECONDS
    except ValueError:
        since = 0
    if backfill or since <= 0:
        since = history_start
    licenses = src.licenses()
    if not licenses:
        return {'skipped': 'no_licenses'}
    by_license = {lic for lic, _mt in licenses}
    chats, newest = [], since
    for chat in src.client.iter_chats(src.company_id(), sorted(by_license), since_ts=since):
        try:
            last = int(chat.get('lastTime') or 0)
            license_id = int(chat.get('licenseId'))
        except (TypeError, ValueError):
            continue
        messenger_type = str(chat.get('messengerType') or '')
        if last < since or (license_id, messenger_type) not in licenses:
            continue
        if messenger_type not in bridge.WHATSAPP_MESSENGERS or str(chat.get('type') or 'private') != 'private':
            # Экран обработки — личные чаты WhatsApp (как у «Архивных чатов»); группы не берём.
            continue
        key = bridge.chat_key(chat.get('id'), messenger_type)
        if not key:
            continue
        newest = max(newest, last)
        chats.append((license_id, messenger_type, chat, key, last))
    keys = [(bridge.channel_id(lic, mt), key) for lic, mt, _c, key, _l in chats]
    stale_before = now - timedelta(hours=STALE_WAITING_HOURS)
    with db._get_cursor() as cursor:
        read = store.read_marks(cursor, keys)
        open_outbound = store.chats_with_open_outbound(cursor, OPEN_OUTBOUND_MINUTES)
        sending = store.chats_sending(cursor, SENDING_GRACE_SECONDS)
    written, fetched, failed, left = 0, 0, 0, 0
    done = set()
    renewed_at = clock()
    for license_id, messenger_type, chat, key, last in chats:
        cid = bridge.channel_id(license_id, messenger_type)
        mark = read.get((cid, key))
        if mark is not None and mark >= last:
            continue
        if (cid, key) in sending:
            # Отправка из iCORE ещё ждёт ответа ChatApp: история эхо без метки tracking, и легло бы оно
            # ничьим (без автора, «ждут ответа» не закрыто). Чат дочитает следующий прогон.
            left += 1
            continue
        if fetched + failed >= MAX_FETCH_PER_RUN:
            left += 1
            continue
        if renew is not None and clock() - renewed_at >= LEASE_RENEW_SECONDS:
            if not renew():
                # Аренду забрал другой процесс (прогон шёл дольше её срока) — дальше читает он.
                left += 1
                break
            renewed_at = clock()
        first = mark is None
        start = history_start if first else max(history_start, mark - OVERLAP_SECONDS)
        try:
            written += fetch_chat(db, src, license_id, messenger_type, chat.get('id'), start, chat=chat, sleep=sleep)
            with db._get_cursor() as cursor:
                if first:
                    store.drop_stale_waiting(cursor, cid, key, stale_before)
                store.set_read_mark(cursor, cid, key, last)
            fetched += 1
            done.add((cid, key))
        except Exception as error:  # noqa: BLE001 — один чат не валит прогон
            failed += 1
            logger.warning('Чаты Тез: чат не дочитан (%s: %s)', type(error).__name__,
                           getattr(error, 'code', None) or getattr(error, 'status', None) or '-')
    status_window = int((now - timedelta(minutes=OPEN_OUTBOUND_MINUTES + 5)).timestamp())
    refreshed = 0
    for cid, key in open_outbound:
        if (cid, key) in done or (cid, key) in sending:
            continue
        parsed = bridge.parse_channel(cid)
        if not parsed:
            continue
        try:
            written += fetch_chat(db, src, parsed[0], parsed[1], key, status_window, sleep=sleep)
            refreshed += 1
        except Exception as error:  # noqa: BLE001
            failed += 1
            logger.warning('Чаты Тез: статусы чата не обновлены (%s)', type(error).__name__)
    # Отметку двигаем, только если все чаты прочитаны: упавший или отложенный чат подхватит следующий
    # прогон (он начнёт с той же отметки, а прочитанные чаты пропустит по архиву).
    if not failed and not left:
        with db._get_cursor() as cursor:
            store.set_mark(cursor, store.MARK_CHATS_SINCE, newest)
            if backfill:
                store.set_mark(cursor, store.MARK_BACKFILL_DONE, '1')
    today = now.date().isoformat()
    if not backfill and marks.get(store.MARK_CLEANUP_DAY) != today:
        # Раз в сутки: отметки чатов, молчащих дольше архива, — чтобы таблица не росла без конца.
        with db._get_cursor() as cursor:
            store.cleanup_read_marks(cursor, backfill_days(environ) + 1)
            store.set_mark(cursor, store.MARK_CLEANUP_DAY, today)
    summary = {'chats': len(chats), 'fetched': fetched, 'messages': written, 'statuses': refreshed,
               'failed': failed, 'left': left}
    if backfill:
        summary['backfill'] = True
    return summary


class _Journal:
    """Сводка раз в час; отказы и первая загрузка истории — сразу."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.since = clock()
        self.totals = {'runs': 0, 'fetched': 0, 'messages': 0, 'failed': 0}
        self.last_skip = None

    def note(self, summary):
        quick = summary.get('quick') or {}
        if quick.get('changed'):
            logger.info('Чаты Тез: быстрые ответы ChatApp обновлены — ответов %s, изменено %s%s',
                        quick.get('responses'), quick.get('changed'),
                        '' if quick.get('complete') else ' (не все разделы прочитаны)')
        skipped = summary.get('skipped')
        if skipped:
            if skipped not in ('leased',) and skipped != self.last_skip:
                logger.info('Чаты Тез, сторож ChatApp: прогон пропущен — %s', skipped)
            self.last_skip = skipped
            return
        self.last_skip = None
        if summary.get('backfill'):
            logger.info('Чаты Тез, сторож ChatApp: загрузка истории — чатов %s, прочитано %s, '
                        'сообщений %s, сбоев %s', summary.get('chats'), summary.get('fetched'),
                        summary.get('messages'), summary.get('failed'))
        for key in ('fetched', 'messages', 'failed'):
            self.totals[key] += int(summary.get(key) or 0)
        self.totals['runs'] += 1
        if self.clock() - self.since >= SUMMARY_EVERY_SECONDS:
            logger.info('Чаты Тез, сторож ChatApp за час: прогонов %(runs)s, чатов дочитано %(fetched)s, '
                        'сообщений %(messages)s, сбоев %(failed)s', self.totals)
            self.since = self.clock()
            self.totals = dict.fromkeys(self.totals, 0)


def _loop(db, first_delay):
    time.sleep(first_delay)
    journal = _Journal()
    while True:
        try:
            journal.note(run_once(db))
        except Exception:  # noqa: BLE001
            logger.exception('Чаты Тез, сторож ChatApp: прогон упал')
        time.sleep(poll_seconds())


_worker = None
_worker_pid = None
_worker_lock = threading.Lock()


def start_worker(db, *, first_delay=FIRST_RUN_DELAY_SECONDS):
    """Один поток на процесс. Без доступов ChatApp или с выключателем — не запускается."""
    global _worker, _worker_pid
    if not is_enabled() or not is_configured():
        return None
    pid = os.getpid()
    with _worker_lock:
        if _worker is not None and _worker_pid == pid and _worker.is_alive():
            return _worker
        _worker = threading.Thread(target=_loop, args=(db, first_delay), name='tez-chats-sync', daemon=True)
        _worker_pid = pid
        _worker.start()
        return _worker
