"""Клиент кабинета Fleet для рассылок водителям (задача #166).

ПОЧЕМУ ПОДКЛАСС, А НЕ СВОЙ HTTP. Кабинет тот же, что у «Провайдера ЭДО», и
вход в него тот же — куки живого логина (у рассылок свой аккаунт, но способ
один). Значит и обращаться к кабинету надо тем же способом — с тем же набором
заголовков, тем же распознаванием «разлогинило» (200 с HTML страницы входа) и
той же реакцией на 429. Дублировать это здесь означало бы завести вторую правду
о кабинете, которая начнёт расходиться с первой при первом же изменении на
стороне Яндекса. Поэтому весь транспорт — из `fleet_edm.client.FleetClient`, а
здесь только пути и разбор ответов рассылочных ручек.

ЧТО ПРО ЭТИ РУЧКИ ИЗВЕСТНО (всё проверено живьём 07.09.2026, документации нет):
* Парк выбирается ТОЛЬКО заголовком `x-park-id`, как и везде в кабинете.
* Рассылка разрешена не везде: из 90 диспетчерских аккаунта — в пяти. Остальные
  85 отвечают 403 `no_permissions` на `limits` и на подсчёт получателей. Это
  нормальный ответ, а не сбой связи (см. `mailing_limits`).
* Отправка отвечает 204 БЕЗ ТЕЛА и, следовательно, без идентификатора рассылки.
  Чтобы потом показать прочтения и уметь отозвать, id приходится доставать
  отдельно, сопоставлением по журналу — см. `resolve_mailing_id`.
* Отзыв возможен только 300 секунд после отправки (`delete_limit.seconds` в
  лимитах). Позже кабинет откажет, и это не наша ошибка.
"""

import logging
import re
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from fleet_edm.client import FleetClient, FleetError, FleetSessionExpired  # noqa: F401

from . import catalog

# ── пути кабинета ───────────────────────────────────────────────────────────
#
# Версии в путях разные и вперемешку (v1 и v2 у соседних ручек одной и той же
# рассылки) — это не опечатка, так их отдаёт сам кабинет. Все проверены живьём
# 07.09.2026 на fleet.yandex.kz.

PATH_LIMITS = '/api/fleet/communications/v2/mailings/limits'
PATH_AVAILABLE_FILTERS = '/api/fleet/communications/v1/available-filters'
PATH_AVAILABLE_GROUPS = '/api/fleet/contractor-profiles-manager/v1/available-groups'
PATH_PROFESSIONS = '/api/fleet/contractor-profiles-manager/v1/existing-professions'
PATH_WORKING_CITIES = '/api/fleet/contractor-profiles-manager/v1/working-cities'
PATH_REFERENCES = '/api/fleet/router/v1/references/list'
PATH_WORK_RULES = '/api/fleet/driver-work-rules/v1/work-rules'
PATH_RECIPIENTS_COUNT = '/api/fleet/fleet-communications/v1/mailing-recipients/count'

# Одна и та же ручка `communications/v2/mailings`: POST — отправить,
# GET с ?id=<uuid> — прочитать одну рассылку.
PATH_MAILINGS = '/api/fleet/communications/v2/mailings'

# А журнал и отзыв живут в v1, причём отзыв — DELETE по тому же адресу.
PATH_MAILINGS_LIST = '/api/fleet/communications/v1/mailings/list'
PATH_MAILING_REVOKE = '/api/fleet/communications/v1/mailings'

# Справочники, которые кабинет отдаёт одним запросом. Больше нам ничего из этой
# ручки не нужно, а лишние имена она встречает 400.
REFERENCE_NAMES = ('car_services', 'driver_order_statuses', 'order_categories')

# Тип рассылки всегда `pro` (приложение Yandex/Yango Pro): WhatsApp у нас
# выключен на стороне Яндекса (`status: mailing_not_enable`), выбора в
# интерфейсе нет и заводить его незачем.
MAILING_TYPE = 'pro'

# Сколько последних рассылок парка смотрим, разыскивая только что отправленную.
# Своя рассылка в этот момент — самая свежая в парке, так что первой страницы
# заведомо хватает; листать журнал ради этого не нужно.
RESOLVE_PAGE_LIMIT = 50

# Допуск на расхождение часов между нами и кабинетом при сопоставлении. Строгое
# «sent_at не раньше начала отправки» ломается от секундного расхождения часов, а
# цена промаха несимметрична: лишняя минута окна почти ничем не грозит (свои
# уже связанные рассылки отсекаются по skip_ids), а не найденный id означает
# запись в журнале без связи с кабинетом и без возможности отозвать.
SINCE_TOLERANCE = timedelta(seconds=60)

# Сколько запросов к кабинету «Рассылки» держат в полёте ОДНОВРЕМЕННО — на весь
# процесс, а не на один запрос портала. Восемь — замер 23.09.2026: подсчёт охвата
# по 89 паркам в восемь потоков прошёл за 13,6 с без единого 429.
#
# Раньше восемь было числом потоков ОДНОГО подсчёта, а общего предела не было
# вовсе: каждый запрос портала заводил свой клиент со своей паузой на 429. Пять
# щелчков по фильтрам — пять подсчётов по восемь потоков, сорок запросов разом,
# и ни один клиент не знал, что кабинет уже отбивает соседей (28.09.2026:
# больше двадцати тысяч 429 за 45 минут).
CONCURRENCY = 8

# Через сколько секунд без единого 429 пропускная ширина возвращается целиком.
# Клиент теперь живёт весь процесс, а базовый возвращает по потоку за сорок
# удачных ответов подряд: после одного всплеска отказов раздел иначе остался бы
# узким до следующего деплоя. Две минуты — с запасом больше любой паузы на 429
# (потолок десять секунд), и это время, за которое кабинет забывает всплеск.
QUIET_RESET_SECONDS = 120

# СКОЛЬКО ЖДЁМ СОЕДИНЕНИЯ И СКОЛЬКО — ОТВЕТА. Ответа каждого запроса здесь ждёт
# человек в форме, поэтому ожидания разные.
#
# Соединение с кабинетом устанавливается меньше чем за секунду. 02.12.2026 с
# прод-кластера соединения с fleet.yandex.kz то устанавливались, то висели:
# каждая неудачная попытка ждала все 60 секунд общего таймаута (в журнале —
# «сеть недоступна» с последней попыткой по IPv6, «Network is unreachable»). У
# справочников было семь попыток, у остальных три, так что запрос раздела
# держал место в общем пределе от трёх до восьми минут, а шлюз рвал его через
# 150 секунд. Пять секунд хватает на три SYN подряд и рукопожатие TLS; повисшее
# соединение бросаем и пробуем новое, а не стоим на одном.
#
# Ответа ждём по-прежнему минуту: подсчёт охвата кабинет считает у себя секунду
# и дольше, а оборвать уже отправленную рассылку на полуслове хуже, чем
# подождать.
CONNECT_TIMEOUT = 5
READ_TIMEOUT = 60

# Попыток на запрос, если вызывающий не назвал своё число. У базового клиента
# по умолчанию семь — это для обхода «Провайдера ЭДО», которого никто не ждёт.
# Здесь ответа ждёт человек: три попытки — то, что у ручек раздела и было
# названо явно (подсчёт, отправка, журнал), теперь и у справочников и списка
# диспетчерских.
ATTEMPTS = 3

# Код отказа в теле ответа. Базовый _request прячет тело неуспешного ответа
# внутрь текста FleetError, а код нам нужен значением — вынимаем его обратно.
_CODE_RE = re.compile(r"['\"]code['\"]\s*:\s*['\"]([A-Za-z0-9_]+)['\"]")


class MailingRefused(FleetError):
    """Кабинет отказался создавать рассылку и назвал причину.

    Отдельный класс, потому что это не сбой связи и не протухшая сессия:
    повторять запрос бессмысленно, а человеку нужно показать конкретную причину
    («слишком много получателей», «превышен лимит за период») — с ней он сам
    решит, что делать. Код кабинета сохраняем как есть: он уходит в
    `driver_mailing_targets.error_code` и по нему потом разбирают инциденты.
    """

    def __init__(self, code, message=''):
        self.code = str(code or '').strip()
        self.message = message or catalog.error_message(self.code)
        super().__init__(self.message)


class MailingMissing(FleetError):
    """Кабинет не знает рассылку с таким id (404 not_found).

    Отдельный класс, потому что это не сбой: так кабинет отвечает про рассылку,
    которую принял и потом удалил, не разослав (с 09.10 по 26.10.2026 так ушли
    все рассылки аккаунта). Отказ в правах (403) и сбой связи — другие случаи:
    про них ничего не известно, и записывать рассылку потерянной по ним нельзя.
    """


def _parse_ts(value):
    """Метка времени кабинета в datetime с зоной. Без зоны считаем UTC: кабинет
    отдаёт время со смещением, а голая строка приходит только из наших же
    тестов и из старых записей."""
    text = str(value or '').strip()
    if not text:
        return None
    if text.endswith('Z'):
        text = text[:-1] + '+00:00'
    try:
        stamp = datetime.fromisoformat(text)
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp


def _refusal_code(text):
    """Код отказа из текста ошибки базового клиента, если он там есть."""
    match = _CODE_RE.search(str(text or ''))
    return match.group(1) if match else ''


class MailingsClient(FleetClient):
    """Рассылочные ручки кабинета поверх общего транспорта FleetClient.

    ОДИН ЭКЗЕМПЛЯР НА ПРОЦЕСС (его держит routes.make_client), а не на запрос:
    пауза после 429 и число запросов в полёте должны быть общими для всех, кто
    сейчас ходит в кабинет, — подсчётов охвата, справочников, журнала, отправки.
    Кабинет просит помедленнее не отдельный запрос, а аккаунт целиком.

    Базовый клиент ширину (`concurrency`) только советует — пул потоков по ней
    размеряет вызывающий. Здесь она соблюдается: каждый запрос берёт место
    (`slot`), и сверх `concurrency` в полёте не бывает ничего, сколько бы
    потоков ни ждало.
    """

    LOG_LABEL = 'Рассылки'

    # Отказ 429 — попытка, как было до 28.10.2026. Тогда базовый клиент
    # перестал считать 429 попыткой и ждёт кабинет до пятнадцати минут: это
    # нужно обходу «Провайдера ЭДО», а здесь ответа ждёт человек, и шлюз рвёт
    # запрос через 150 секунд. Общая пауза на 429 (_note_throttled) остаётся.
    THROTTLE_SPENDS_ATTEMPT = True

    # Пауза перед повтором после сетевой ошибки — секунда на номер попытки, а
    # не три: повисшее соединение уже прождало CONNECT_TIMEOUT, и пока клиент
    # спит, запрос держит место в общем пределе. С тремя секундами сорвавшийся
    # вызов держал место 33 с, и подсчёт по всем паркам при сбое связи выходил
    # за 150 секунд шлюза.
    NETWORK_RETRY_PAUSE = 1.0

    def __init__(self, cookies, user_agent=None, *, concurrency=CONCURRENCY, **kwargs):
        # Подкласс со своим таймаутом (карточка водителя в чатах — три секунды
        # на всё) передаёт его явно, и он не перебивается.
        kwargs.setdefault('timeout', (CONNECT_TIMEOUT, READ_TIMEOUT))
        super().__init__(cookies, user_agent, concurrency=concurrency, **kwargs)
        self._gate = threading.Condition()
        self._in_flight = 0
        # Сколько мест держит текущий поток: место берут и маршрут (чтобы
        # проверить «не отменён ли подсчёт» уже ПОСЛЕ ожидания), и сам _request.
        # Второе взятие тем же потоком — не новое место.
        self._held = threading.local()
        self._throttled_at = None

    # ── общий предел запросов в полёте ───────────────────────────────────────

    @contextmanager
    def slot(self):
        """Место в общем пределе запросов к кабинету. Повторно в том же потоке
        — то же самое место: маршрут берёт его вокруг вызова метода клиента,
        а _request внутри не должен ждать сам себя."""
        depth = getattr(self._held, 'depth', 0)
        if depth:
            self._held.depth = depth + 1
            try:
                yield
            finally:
                self._held.depth = depth
            return
        with self._gate:
            self._widen_after_quiet()
            while self._in_flight >= max(1, self.concurrency):
                # Будит освобождение места: раз ждём, в полёте кто-то есть, и
                # он обязательно вернёт место — потерянного пробуждения нет.
                self._gate.wait()
            self._in_flight += 1
        self._held.depth = 1
        try:
            yield
        finally:
            self._held.depth = 0
            with self._gate:
                self._in_flight -= 1
                self._gate.notify_all()

    def _widen_after_quiet(self):
        """Вернуть полную ширину, если кабинет давно не отказывал. Зовётся под
        self._gate; порядок замков всегда _gate → _lock, обратного нет."""
        if self._throttled_at is None or self.concurrency >= self._concurrency_ceiling:
            return
        if time.time() - self._throttled_at < QUIET_RESET_SECONDS:
            return
        with self._lock:
            self.concurrency = self._concurrency_ceiling
            self._since_throttle = 0
            self._throttled_at = None

    def _note_throttled(self):
        backoff = super()._note_throttled()
        with self._lock:
            self._throttled_at = time.time()
        return backoff

    def _request(self, method, path, **kwargs):
        kwargs.setdefault('attempts', ATTEMPTS)
        with self.slot():
            return super()._request(method, path, **kwargs)

    # ── доступность и справочники ────────────────────────────────────────────

    def mailing_limits(self, park_id):
        """Лимиты рассылки в парке, либо None, если рассылка здесь не разрешена.

        None — ЭТО НОРМАЛЬНЫЙ ОТВЕТ, а не сбой: из 90 диспетчерских аккаунта
        рассылка разрешена в пяти, остальные 85 отвечают 403 `no_permissions`.
        Поэтому 403 здесь не поднимается наверх ошибкой — иначе обход парков при
        входе в раздел выглядел бы как восемьдесят пять поломок подряд, и
        настоящую поломку в этом шуме никто бы не заметил. Всё остальное
        (401, 500, обрыв связи) по-прежнему кидается: это уже про связь, а не
        про права.

        Возвращает ответ кабинета целиком: `{'pro': {...}, 'whatsapp': {...}}`.
        """
        try:
            return self._request('GET', PATH_LIMITS, park_id=park_id, attempts=3)
        except FleetSessionExpired:
            raise
        except FleetError as error:
            if '403' in str(error):
                return None
            raise

    @staticmethod
    def pro_limits(payload):
        """Ограничения рассылки типа `pro` из ответа `mailing_limits` — плоско,
        под колонки `driver_mailing_parks`.

        Разбор здесь, а не у вызывающего, потому что вложенность ответа
        (`pro.restriction.delete_limit.seconds`) — свойство кабинета, и знать о
        ней должен один модуль. Пустой ответ (парк без прав) даёт выключенные
        лимиты, а не исключение: для кэша парков это законное состояние.
        """
        pro = ((payload or {}).get(MAILING_TYPE)) or {}
        restriction = pro.get('restriction') or {}
        delete_limit = restriction.get('delete_limit') or {}
        time_limit = restriction.get('time_limit') or {}
        return {
            'status': str(pro.get('status') or '').strip(),
            'is_enabled': bool(restriction.get('is_enabled')),
            'max_title': restriction.get('max_title_length'),
            'max_message': restriction.get('max_message_length'),
            'per_day': time_limit.get('day'),
            'revoke_seconds': delete_limit.get('seconds'),
        }

    def available_filters(self, park_id):
        """Сегменты и подсегменты парка — ветка `pro` ответа.

        Подписи подсегментов приходят отсюда живыми, своих не заводим: их набор
        меняет Яндекс, и второй список у нас неминуемо отстал бы.
        """
        payload = self._request('GET', PATH_AVAILABLE_FILTERS, park_id=park_id)
        return dict((payload or {}).get(MAILING_TYPE) or {})

    def available_groups(self, park_id):
        """Машинные ключи групп (бейджей), доступных в этом парке. Русские
        подписи — в catalog.GROUP_LABELS: кабинет переводов не отдаёт."""
        payload = self._request('GET', PATH_AVAILABLE_GROUPS, park_id=park_id)
        return [str(x).strip() for x in ((payload or {}).get('available_groups') or []) if x]

    def professions(self, park_id):
        """Профессии парка: `[{'id': 'taxi/driver', 'name': 'Водитель такси'}]`.

        Ответ приходит голым массивом, но обёрнутый вид тоже принимаем: соседние
        ручки кабинета отдают именно его, и цена страховки — одна строка.
        """
        payload = self._request('GET', PATH_PROFESSIONS, park_id=park_id)
        items = payload if isinstance(payload, list) else ((payload or {}).get('professions') or [])
        return [
            {'id': str(item.get('id') or '').strip(),
             'name': str(item.get('name') or '').strip()}
            for item in items
            if isinstance(item, dict) and str(item.get('id') or '').strip()
        ]

    def working_cities(self, park_id, segment):
        """Города работы для сегмента (`active`, `churn`, `candidates`).

        Сегмент обязателен и едет параметром строки запроса. В фильтр рассылки
        потом уходит НАЗВАНИЕ города, а не идентификатор — см. ловушку в catalog.
        """
        payload = self._request('GET', PATH_WORKING_CITIES, park_id=park_id,
                                params={'segment': str(segment or '').strip()})
        return [
            {'id': str(item.get('id') or '').strip(),
             'name': str(item.get('name') or '').strip()}
            for item in ((payload or {}).get('cities') or [])
            if isinstance(item, dict)
        ]

    def references(self, park_id):
        """Три справочника одним запросом: опции авто, статусы водителя, тарифы.

        Возвращает `{'car_services': [...], 'driver_order_statuses': [...],
        'order_categories': [...]}` — по массиву `{id, name}` на имя. Кабинет
        отдаёт их отдельными полями ответа; обёртку `{'references': [...]}`
        разбираем тоже, чтобы смена формы ответа не уронила весь раздел.

        Чистить справочники здесь нельзя: правила чистки (что выбросить, что
        переименовать) — часть договорённости о фильтре, и живут они в catalog
        рядом с самим фильтром.
        """
        payload = self._request('POST', PATH_REFERENCES, park_id=park_id,
                                body={'references': list(REFERENCE_NAMES)})
        payload = payload or {}
        result = {name: list(payload.get(name) or []) for name in REFERENCE_NAMES}
        for item in (payload.get('references') or []):
            if not isinstance(item, dict):
                continue
            name = str(item.get('name') or item.get('id') or '').strip()
            if name in result and not result[name]:
                result[name] = list(item.get('values') or item.get('items') or [])
        return result

    def work_rules(self, park_id):
        """Условия работы парка (неархивные).

        В первой версии раздела фильтр по ним не собирается (решение владельца),
        но ручка нужна журналу: у живых рассылок кабинета в фильтрах встречаются
        `work_rule_ids`, и показать их человеку иначе нечем — в рассылке лежат
        одни uuid.
        """
        payload = self._request('GET', PATH_WORK_RULES, park_id=park_id,
                                params={'is_archived': 'false'})
        return list((payload or {}).get('work_rules') or [])

    # ── охват и отправка ─────────────────────────────────────────────────────

    def recipients_count(self, park_id, filters):
        """Сколько водителей парка попадёт под фильтр.

        Фильтр прогоняется через `catalog.normalize_filters` ещё раз, хотя это
        уже сделано на входе в ручку портала. Дублирование намеренное: кабинет
        на неизвестный ключ отвечает не ошибкой, а ПОЛНЫМ охватом парка, так что
        единственная забытая нормализация превращается не в 400, а в рассылку
        всем. Дешевле пересобрать словарь второй раз.
        """
        body = {
            'type': 'with_filters',
            'mailing_type': MAILING_TYPE,
            'filters': catalog.normalize_filters(filters),
        }
        payload = self._request('POST', PATH_RECIPIENTS_COUNT, park_id=park_id,
                                body=body, attempts=3)
        try:
            return int((payload or {}).get('count') or 0)
        except (TypeError, ValueError):
            return 0

    def send_mailing(self, park_id, *, title, message, filters, idempotency_token):
        """Отправить рассылку в один парк. Ничего не возвращает.

        Удача — это 204 без тела: идентификатора рассылки кабинет не отдаёт
        (его потом разыскивает `resolve_mailing_id`). Отказ — ответ С телом, где
        лежит поле `code`; он поднимается как MailingRefused, потому что
        повторять его бессмысленно, а человеку нужна причина.

        Повторы оставлены (три попытки) осознанно: их страхует
        `x-idempotency-token` — один токен на одну попытку отправки в один парк.
        Именно ради этого кабинет его и принимает: без токена повтор после
        оборванного соединения был бы второй рассылкой тем же людям, а с ним
        кабинет узнаёт запрос и не создаёт дубль.
        """
        body = {
            'type': MAILING_TYPE,
            'title': str(title or ''),
            'message': str(message or ''),
            'recipients': {'filters': catalog.normalize_filters(filters)},
        }
        try:
            payload = self._request(
                'POST', PATH_MAILINGS, park_id=park_id, body=body, attempts=3,
                extra_headers={'x-idempotency-token': str(idempotency_token or '')},
                allow_empty=True,
            )
        except FleetSessionExpired:
            raise
        except FleetError as error:
            code = _refusal_code(error)
            if code:
                raise MailingRefused(code) from error
            raise
        if payload is None:
            return None
        # Тело на «успешном» коде — тоже отказ: кабинет так отвечает на часть
        # ограничений, не меняя статус. Код достаём только из словаря: список
        # или строка в теле означают, что кабинет ответил чем-то незнакомым, и
        # падать на .get() здесь нельзя — вызывающий ждёт либо тишины, либо
        # MailingRefused, а исключение TypeError он разберёт как «ошибка сети»
        # и запишет отправку неотправленной.
        code = str(payload.get('code') or '').strip() if isinstance(payload, dict) else ''
        raise MailingRefused(code)

    # ── журнал кабинета ──────────────────────────────────────────────────────

    def list_mailings(self, park_id, limit=RESOLVE_PAGE_LIMIT, cursor=None):
        """Страница журнала рассылок парка. Возвращает (записи, курсор)."""
        body = {'limit': int(limit or RESOLVE_PAGE_LIMIT)}
        if cursor:
            body['cursor'] = cursor
        payload = self._request('POST', PATH_MAILINGS_LIST, park_id=park_id,
                                body=body, attempts=3) or {}
        return list(payload.get('mailings') or []), payload.get('cursor')

    def mailing_detail(self, park_id, mailing_id):
        """Одна рассылка целиком: шаблон и сводка (в ней — прочтения).

        Идентификатор едет параметром строки запроса, а не в теле: тела эта
        ручка не ждёт.
        """
        return self._request('GET', PATH_MAILINGS, park_id=park_id,
                             params={'id': str(mailing_id)}, attempts=3)

    def mailing_summary(self, park_id, mailing_id):
        """Сводка рассылки (`status`, `sent_at`, `sent_to_number`, прочтения) —
        та же запись, что в журнале, но по id, без листания страниц.

        Кабинет не знает такой рассылки — MailingMissing. Узнаём это по ответу
        404 с кодом not_found: базовый транспорт кладёт тело неуспешного ответа
        в текст ошибки, и только эта пара значит «рассылки нет».
        """
        try:
            payload = self.mailing_detail(park_id, mailing_id)
        except FleetSessionExpired:
            raise
        except FleetError as error:
            text = str(error)
            if ' 404' in text and _refusal_code(text) == 'not_found':
                raise MailingMissing(text) from error
            raise
        summary = (payload or {}).get('mailing_summary') if isinstance(payload, dict) else None
        return summary if isinstance(summary, dict) else {}

    def revoke_mailing(self, park_id, mailing_id):
        """Отозвать рассылку. Успех — 204 без тела.

        Работает только в течение `delete_limit.seconds` (300 с) после отправки;
        позже кабинет откажет, и это его решение, а не наша ошибка — сообщение
        показываем как есть.
        """
        self._request('DELETE', PATH_MAILING_REVOKE, park_id=park_id,
                      params={'id': str(mailing_id)}, attempts=3, allow_empty=True)
        return None

    def journal_ids(self, park_id):
        """Идентификаторы рассылок на первой странице журнала парка.

        Снимок делается ПЕРЕД отправкой: разность «что было / что стало» — это и
        есть надёжный способ узнать id своей рассылки, потому что кабинет его не
        возвращает (успех — 204 без тела). Ошибку глушим: не сняли снимок —
        сопоставление просто пойдёт запасным путём, а отправку срывать нельзя.
        """
        try:
            items, _ = self.list_mailings(park_id, limit=RESOLVE_PAGE_LIMIT)
        except FleetError as error:
            logging.warning('Рассылки: снимок журнала парка %s не снят (%s)', park_id, error)
            return set()
        return {str(item.get('id') or '').strip()
                for item in items if isinstance(item, dict) and item.get('id')}

    def resolve_mailing_id(self, park_id, title, since_iso=None, skip_ids=None,
                           before_ids=None):
        """Найти в журнале кабинета рассылку, которую мы только что отправили.

        Обходной путь, потому что прямого нет: успешная отправка отвечает 204 без
        тела, а без идентификатора нельзя ни показать прочтения, ни отозвать.

        ГЛАВНЫЙ ПРИЗНАК — НОВИЗНА, А НЕ ВРЕМЯ. `before_ids` — снимок первой
        страницы журнала, снятый перед отправкой; id, которого там не было, и
        есть наш. Это единственный признак, который не зависит от того, что
        кабинет успел проставить в записи.

        ПОЧЕМУ НЕ ПО `sent_at`. Первая версия требовала «sent_at не раньше начала
        отправки» — и не находила НИЧЕГО НИКОГДА. У только что созданной рассылки
        поля `sent_at` в журнале НЕТ вовсе: кабинет проставляет его позже, когда
        реально разошлёт (проверено 07.09.2026 на живой отправке — обе записи
        пришли без `sent_at`, только с `id`, `preview` и `status`). Условие «нет
        времени — пропускаем» отбрасывало ровно те записи, ради которых всё и
        затевалось, и каждая рассылка оседала в журнале без связи с кабинетом.

        `preview == title` остаётся вторым признаком: у типа `pro` превью
        буквально равно заголовку. `skip_ids` — уже занятые другими нашими
        записями. `since_iso` используется только запасным путём, когда снимок
        снять не удалось, и уже НЕ отбрасывает записи без времени.

        Не нашли — возвращаем None. Это законный исход: журнал честно скажет, что
        связать с кабинетом не удалось. Выдумывать связь опаснее, чем её не иметь.
        """
        wanted = str(title or '').strip()
        since = _parse_ts(since_iso)
        skip = {str(x) for x in (skip_ids or []) if x}
        before = {str(x) for x in (before_ids or []) if x}
        try:
            items, _ = self.list_mailings(park_id, limit=RESOLVE_PAGE_LIMIT)
        except FleetError as error:
            # Рассылка уже ушла, и потерять её из-за неудачного поиска id нельзя:
            # отправка обязана считаться удачной. Пишем в лог и возвращаем None.
            logging.warning('Рассылки: не удалось найти id в парке %s (%s)',
                            park_id, error)
            return None

        matched = []
        for item in items:
            if not isinstance(item, dict):
                continue
            ident = str(item.get('id') or item.get('mailing_id') or '').strip()
            if not ident or ident in skip:
                continue
            if str(item.get('preview') or item.get('title') or '').strip() != wanted:
                continue
            matched.append((ident, _parse_ts(item.get('sent_at') or item.get('created_at'))))

        if before:
            # Снимок есть — работает только он. Записи в журнале идут от свежих
            # к старым, поэтому первая, которой в снимке не было, и есть наша.
            # Ничего нового с нашим заголовком нет — значит кабинет ещё не
            # показал рассылку; брать старую запись нельзя, «Отозвать» ударил бы
            # по чужой.
            for ident, _stamp in matched:
                if ident not in before:
                    return ident
            return None

        # Снимок снять не удалось — идём по заголовку и времени. Запись БЕЗ
        # времени здесь не отбрасывается: у только что отправленной рассылки его
        # как раз и не бывает, и прежнее «нет времени — пропускаем» означало, что
        # свою рассылку мы не находили никогда.
        for ident, stamp in matched:
            if since is not None and stamp is not None and stamp < since - SINCE_TOLERANCE:
                continue
            return ident
        return None
