"""HTTP раздела «Рассылки» (задача #166).

Blueprint собирается фабрикой, зависимости приходят аргументами — обратный
импорт из bot_schedule2 был бы циклом (так же устроены вики, «Обращения»,
«Ограничитель Перезвона» и «Провайдер ЭДО»).

ПОЧЕМУ ОТПРАВКА СИНХРОННАЯ, БЕЗ МАШИНЕРИИ ФОНОВЫХ ЗАДАНИЙ.
«Провайдер ЭДО» отвечает 202-м и живёт минутами, потому что обходит 86 парков
по десятку раз. Здесь на парк один POST (0,3–0,5 с) плюс подготовка и поиск id,
которые идут параллельно. Пока рассылка была разрешена в пяти диспетчерских,
это были секунды; с аккаунтом рассылок (23.09.2026) их 89, и отправка «всем»
занимает около минуты — всё ещё без карточки задания, пульса и подхвата после
деплоя. waitress такой ответ не обрывает: channel_timeout закрывает только
соединения БЕЗ запроса в работе (BaseWSGIServer.maintenance, waitress 3.0).

ЧТО ЗДЕСЬ ДЕЙСТВИТЕЛЬНО СЛОЖНО — три вещи, и все три про кабинет:

1. **Кабинет не возвращает id отправленной рассылки.** Успех — 204 без тела.
   Без id нельзя ни показать прочтения, ни отозвать, поэтому перед отправкой
   снимается снимок журнала парка, а после — берётся запись, которой в снимке не
   было (client.journal_ids + client.resolve_mailing_id). Искать по времени
   нельзя: у только что созданной рассылки поля `sent_at` в журнале НЕТ вовсе,
   кабинет проставляет его позже. Не нашли — рассылка всё равно считается
   отправленной: она ушла, и делать вид, что нет, было бы враньём.

2. **Опрос девяноста парков дорог.** Узнать, где рассылка разрешена, можно
   только спросив каждый парк. Это 90 запросов, поэтому ответ кэшируется в
   driver_mailing_parks и обновляется раз в сутки, кнопкой либо при
   подключении нового аккаунта (POST /session).

3. **Прочтения считает кабинет, и по одной рассылке за раз спрашивать их
   нельзя**: страница журнала на 20 рассылок в пяти парках стоила бы сотню
   запросов. Вместо этого на каждый парк берётся его журнал страницами, пока не
   покроем самую старую рассылку страницы, — обычно это один запрос на парк.

ПОЧЕМУ СЕТЬ НИКОГДА НЕ ДЁРГАЕТСЯ ПОД ОТКРЫТЫМ КУРСОРОМ.
Соединений в пуле немного, а поход в кабинет — это сотни миллисекунд. Поэтому
порядок везде один: короткая транзакция на запись, закрыли, сходили в кабинет,
снова короткая транзакция. Ни одного `with db._get_cursor()` вокруг запроса
наружу.

ПОЧЕМУ ПОДСЧЁТ ОХВАТА УСТРОЕН ИМЕННО ТАК (28.09.2026).
Подсчёт по 89 паркам — это 89 запросов по ~1,3 с на стороне кабинета. Форма
запускала его заново на каждый щелчок, а прежний подсчёт на сервере шёл до
конца, хотя браузеру его ответ был уже не нужен. Подсчёты копились десятками, у
каждого был свой клиент кабинета со своей паузой на 429, и кабинет отбивался:
больше двадцати тысяч отказов за 45 минут, подсчёт «навсегда» и «ошибка» по
паркам. Теперь:
* клиент кабинета один на процесс, и в полёте к кабинету не больше
  client.CONCURRENCY запросов на всех вместе (см. MailingsClient);
* охват парка по фильтру помнится COUNT_TTL_SECONDS, и один парк с одним
  фильтром в один момент считается одним запросом (memo.FlightCache);
* форма подписывает подсчёт своим номером (stream + seq), и новый подсчёт той
  же формы гасит прежний: тот больше не начинает новых парков.
"""

import hashlib
import html
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import Blueprint, jsonify, request

from fleet_edm import queries as fleet_session
from fleet_edm.client import FleetError, FleetSessionExpired

from . import access, catalog, memo, queries
from .client import MailingMissing, MailingRefused, MailingsClient

# Сколько живёт список «где разрешена рассылка». Права на рассылку меняет Яндекс,
# и меняет редко: за сутки промахнуться можно разве что в день подключения новой
# диспетчерской, а кнопка «Обновить список» рядом.
PARKS_TTL_SECONDS = 24 * 60 * 60

# Через сколько повторить фоновый опрос диспетчерских, если прошлый сорвался.
# Протухший список раздел показывает сразу, а опрашивает кабинет в фоне (см.
# parks_for_view). Без паузы каждое открытие раздела при лежащей связи запускало
# бы новый опрос девяноста парков поверх недоделанного.
PARKS_RETRY_SECONDS = 15 * 60

# Сколько запрос ждёт опрос, когда списка нет вовсе. Шлюз прода рвёт запрос на
# 150 секундах; сорвавшийся опрос заканчивается меньше чем за минуту (первый же
# сорвавшийся парк его останавливает), удачный — за десятки секунд. Не дождались
# — отдаём пустой список, опрос доделается в фоне.
EMPTY_WAIT_SECONDS = 100

# Опрос парков и сбор справочников — параллельно, но скромно. Четыре потока —
# стартовое значение самого клиента кабинета (замерено: ~440 запросов в минуту
# при неизменной медиане ответа), выше начинается очередь на их стороне.
SCAN_WORKERS = 4

# Подсчёт получателей — отдельный, более широкий пул. Замерено 23.09.2026 под
# аккаунтом рассылок: 89 парков в четыре потока считались 29,6 секунды, то есть
# ~1,3 с на парк — это счёт на стороне кабинета, а не очередь (у быстрых ручек
# медиана 0,35 с). Такой запрос упирается в их вычисление, и больше потоков
# сокращают ожидание, не нагружая одну и ту же очередь. На 429 клиент всё равно
# притормаживает все потоки разом (FleetClient._note_throttled).
#
# Это потоки ОДНОГО запроса портала. Сколько запросов в полёте на всех, решает
# общий предел клиента (client.CONCURRENCY): лишние потоки просто ждут места.
COUNT_WORKERS = 8

# Сколько помним охват парка по фильтру. Охват меняется медленно: «всем» по 89
# паркам за двое суток сдвинулся на 268 человек из 1,69 миллиона. А пересчёт
# того же самого стоил 89 запросов — на каждую снятую и снова поставленную
# галочку, на «все минус одна», на отправку сразу после подсчёта. Десять минут
# — это одна сессия составления рассылки: число на кнопке «Отправить» и число в
# журнале совпадают с тем, что человек видел в окне подтверждения.
COUNT_TTL_SECONDS = 10 * 60

# Потолок числа форм, чьи номера подсчёта помним. Номер — это пара чисел, и
# старые (час без подсчётов) выбрасываются, как только их становится много.
COUNT_STREAMS_MAX = 512
COUNT_STREAM_IDLE_SECONDS = 60 * 60

# Справочники отбора кэшируются в памяти процесса ПО КАЖДОМУ ПАРКУ, а не по
# набору парков. Пока диспетчерских было пять, ключом был весь набор; с
# аккаунтом рассылок их 89, и любое изменение набора («все» минус одна)
# означало бы заново ~400 запросов и 15 секунд ожидания (замерено 23.09.2026).
# По парку — меняется набор, а запрашиваются только новые парки.
#
# Час, а не десять минут: это настройки парка (сегменты, группы, тарифы, опции,
# города работы), они меняются днями, а не минутами. Процесс между деплоями
# живёт меньше суток, так что «протухший навсегда» кэш невозможен и здесь.
REFS_TTL_SECONDS = 60 * 60

# Сколько страниц журнала кабинета готовы пролистать в одном парке, добирая
# прочтения. Страница — 50 рассылок; четыре страницы это две сотни, глубже
# нашей собственной страницы журнала не бывает.
STATS_MAX_PAGES = 4
STATS_PAGE_LIMIT = 50

# Цель, которой нет в журнале кабинета, проверяется по id — но только если журнал
# парка просмотрен глубже нашей отправки с этим запасом. Кабинет ставит рассылку
# в журнал по времени, когда разослал (оно позже нашего), отозванную — по времени
# отзыва; записи «чуть раньше нашей отправки» дают только расхождение часов в
# секунды. Десять минут — с большим запасом.
COVER_MARGIN = timedelta(minutes=10)

# Моложе этого цель по id не проверяем: только что принятая рассылка в журнале
# есть всегда, и гонка «спросили раньше, чем кабинет записал» не должна объявить
# её потерянной.
LOST_MIN_AGE = timedelta(minutes=15)

# Потолок проверок по id за одно открытие журнала. Проверенная цель запоминается
# (fleet_status), так что очередь не копится: первый раз после сбоя кабинета —
# сотни запросов, дальше — единицы. Остаток доберёт следующее открытие.
LOST_PROBE_MAX = 400

# Насколько шире окна поиска смотрим «уже занятые» идентификаторы. Кабинет не
# возвращает id отправленной рассылки, и мы ищем её в журнале по заголовку. Если
# в этот же парк сегодня уже уходила рассылка с тем же заголовком, её id обязан
# попасть в «занятые» — иначе вторая отправка заберёт себе первую, и «Отозвать»
# ударит по чужой. Сутки — с запасом: за сутки в парк разрешено 30 рассылок.
CLAIM_LOOKBACK = timedelta(days=1)

# Потолок страницы журнала — чтобы один запрос не потянул за собой обход всего
# кабинета.
JOURNAL_MAX_LIMIT = 100

# Насколько далеко может разойтись наше время отправки и время записи в кабинете
# при «лечении» строк без связи. Кабинет проставляет `sent_at` не в момент
# создания рассылки, а когда действительно разошлёт, и на большом парке это
# минуты; отозванная запись вместо `sent_at` показывает `deleted_at`, который
# ещё позже. Час — с запасом на оба случая и всё ещё несравнимо меньше, чем
# промежуток между двумя рассылками с одинаковым заголовком.
HEAL_WINDOW_SECONDS = 3600

# Чья сессия кабинета в работе: своя строка аккаунта рассылок или общая строка
# «Провайдера ЭДО». Уходит в интерфейс — человеку важно видеть, от чьего имени
# уйдёт рассылка.
SESSION_OWN = 'own'
SESSION_SHARED = 'shared'

SESSION_EXPIRED_OWN = (
    "Связь с кабинетом для рассылок прервалась — нужен новый вход под аккаунтом "
    "рассылок. Его делает разработчик со своего компьютера."
)
SESSION_EXPIRED_SHARED = (
    "Связь с кабинетом диспетчерской прервалась. "
    "Её восстанавливают в разделе «Провайдер ЭДО»."
)


def choose_session(own, shared):
    """Какой сессией ходить в кабинет: (строка, SESSION_OWN|SESSION_SHARED).

    Своя строка, если она есть, — ВСЕГДА, даже протухшая. Откатываться на общую
    при мёртвой своей нельзя: у общего аккаунта рассылка разрешена в пяти парках
    из девяноста, и молчаливая подмена учётки выглядела бы как «половина
    диспетчерских пропала», а рассылка ушла бы от чужого имени. Протухла —
    честно говорим «нужен новый вход».

    Общая — только пока своей нет вовсе: так раздел работал до выдачи
    отдельного аккаунта и продолжает работать до его подключения.
    """
    if own and own.get('cookies'):
        return own, SESSION_OWN
    if shared and shared.get('cookies'):
        return shared, SESSION_SHARED
    return None, None


def _parse_stamp(value):
    """Время из базы или из ответа кабинета — в единый datetime с зоной.

    Кабинет отдаёт строку ISO («2026-09-04T12:57:13.770911+00:00»), база —
    готовый datetime. Сравнивать их строковыми видами нельзя: у одного зона
    записана, у другого нет, и сравнение молча даёт неверный ответ вместо
    ошибки. Наивное время считаем UTC — иначе сравнение с зоной падает.
    """
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        stamp = value
    else:
        text = str(value).strip().replace('Z', '+00:00')
        try:
            stamp = datetime.fromisoformat(text)
        except ValueError:
            return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def _sent_total(detail):
    """Скольким людям рассылка действительно ушла.

    Считаем по целям в статусе `sent`, а не по общему `recipients_estimate`
    карточки: если в одном парке кабинет отказал по суточному лимиту, его
    водители сообщения не получили, и класть их в «ушло» нельзя — по этому
    числу человек решает, отправлять ли ещё раз.
    """
    return sum(int(target.get('recipients_estimate') or 0)
               for target in ((detail or {}).get('targets') or [])
               if target.get('status') == 'sent')


def _session_fingerprint(session):
    """Отпечаток сессии кабинета: сменились куки — нужен новый клиент.

    Отпечаток, а не сами куки: куки — это пароль, и держать их лишний раз в
    ключе словаря не за чем. Хэш живёт только в памяти процесса.
    """
    raw = json.dumps([session.get('cookies'), session.get('user_agent') or ''],
                     sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def count_key(filters):
    """Ключ кэша охвата для УЖЕ нормализованного фильтра.

    Порядок значений в списке кабинету безразличен (это набор), поэтому в ключе
    списки отсортированы: «Алматы, Астана» и «Астана, Алматы» — один подсчёт.
    В кабинет по-прежнему уходит сам фильтр, а не ключ.
    """
    canonical = {key: sorted(value) if isinstance(value, list) else value
                 for key, value in (filters or {}).items()}
    return json.dumps(canonical, sort_keys=True, ensure_ascii=False)


# ── Уведомления о сбоях (владелец, 27.10.2026) ───────────────────────────────
#
# Сбой Яндекса 09–26.10 две недели никто не видел. Теперь фоновая проверка смотрит
# свежие рассылки и пишет в Telegram тем, кто включил переключатель в журнале.

# Как часто. О часе в очереди узнаём не позже чем через 1 ч 05 мин, а в обычный
# день кабинет не спрашиваем вовсе: смотрим только рассылки, про которые он ещё
# не сказал последнего слова (queries.mailings_to_watch).
ALERT_WATCH_SECONDS = 5 * 60

# Первая проверка — не сразу после старта: во время выкладки старый инстанс ещё
# работает, и обе нити пошли бы в кабинет разом. Двойное сообщение и так
# невозможно (queries.claim_alerts), это про нагрузку.
ALERT_FIRST_DELAY_SECONDS = 90

# «Яндекс держит рассылку в очереди дольше часа» — порог владельца. В сентябре
# 95 тысяч водителей одной диспетчерской расходились за 8–10 минут.
ALERT_STUCK_AFTER = timedelta(hours=1)

# Насколько старые рассылки смотрим: двое суток. Потерянные 16–25.10 пропадали
# из кабинета за дни, а то, что старше, уже разобрал журнал.
ALERT_LOOKBACK = timedelta(days=2)

# Рассылку, которая ещё отправляется, не разбираем: отказы по диспетчерским
# пишутся по ходу, и сообщение «отказал в 30 из 89» посреди отправки соврало бы
# числом. Отправка «всем» идёт около минуты; полчаса — значит, она оборвалась.
ALERT_SENDING_GRACE = timedelta(minutes=30)

# Порядок строк в сообщении.
ALERT_KINDS = ('refused', 'lost', 'stuck')

# Время в сообщении — по Алматы: Казахстан с 01.03.2024 живёт в UTC+5 круглый год.
ALMATY = timezone(timedelta(hours=5))


def alert_problems(item, now):
    """Сбои рассылки, о которых ещё не сообщали: {вид: [цели]}.

    refused — кабинет отказал при отправке или она оборвалась; lost — Яндекс
    принял и потерял (queries.LOST_ERROR_CODE); stuck — принята, но дольше
    ALERT_STUCK_AFTER в очереди Яндекса. item['alerted'] — уже сообщённое.
    """
    stamp = _parse_stamp(item.get('created_at'))
    if item.get('status') == 'sending' and (stamp is None or now - stamp < ALERT_SENDING_GRACE):
        return {}
    targets = item.get('targets') or []
    found = {
        'refused': [t for t in targets if t.get('status') == 'failed'
                    and t.get('error_code') != queries.LOST_ERROR_CODE],
        'lost': [t for t in targets if t.get('error_code') == queries.LOST_ERROR_CODE],
        'stuck': [t for t in targets if t.get('status') == 'sent' and t.get('fleet_status') == 'created'
                  and _parse_stamp(t.get('sent_at')) is not None
                  and now - _parse_stamp(t.get('sent_at')) >= ALERT_STUCK_AFTER],
    }
    alerted = item.get('alerted') or set()
    return {kind: rows for kind, rows in found.items() if rows and kind not in alerted}


def _parks_of(total):
    """«из 89 диспетчерских», «из 1 диспетчерской», «из 21 диспетчерской»."""
    total = int(total or 0)
    word = 'диспетчерской' if total % 10 == 1 and total % 100 != 11 else 'диспетчерских'
    return 'из {} {}'.format(total, word)


def _park_names(targets, limit=3):
    """Крупнейшие диспетчерские списком: по ним видно, сколько людей ждут."""
    biggest = sorted(targets, key=lambda t: -int(t.get('recipients_estimate') or 0))
    names = []
    for target in biggest[:limit]:
        name = str(target.get('park_name') or target.get('park_id') or '').strip()
        city = str(target.get('park_city') or '').strip()
        names.append(html.escape(name + (' ({})'.format(city) if city else '')))
    return ', '.join(names) + ('…' if len(biggest) > limit else '')


def alert_text(item, problems):
    """Сообщение в Telegram (HTML) о сбоях одной рассылки."""
    targets = item.get('targets') or []
    total = len(targets)
    stamp = _parse_stamp(item.get('created_at'))
    when = stamp.astimezone(ALMATY).strftime('%d.%m %H:%M') if stamp else ''
    head = '«{}»'.format(html.escape(str(item.get('title') or '').strip()))
    tail = ', '.join(part for part in (when, html.escape(str(item.get('created_by_name') or '').strip()))
                     if part)
    lines = ['<b>Рассылки: сбой</b>', head + (' — ' + tail if tail else '')]
    for kind in ALERT_KINDS:
        rows = problems.get(kind)
        if not rows:
            continue
        share = '{} {}'.format(len(rows), _parks_of(total))
        if kind == 'stuck':
            lines.append('• Яндекс больше часа держит её в очереди: не разослана в {} — {}'.format(
                share, _park_names(rows)))
        elif kind == 'lost':
            lines.append('• Яндекс принял, но не разослал и удалил: {} — водители её не получили'.format(share))
        else:
            reasons = {}
            for row in rows:
                reason = str(row.get('error') or row.get('error_code') or 'ошибка').strip()
                reasons[reason] = reasons.get(reason, 0) + 1
            reason = max(reasons, key=reasons.get)
            lines.append('• Не ушла в {}: {}'.format(share, html.escape(reason)))
    lines.append('Подробности — в журнале раздела «Рассылки».')
    return '\n'.join(lines)


def _telegram_delivered(response):
    """Дошло ли сообщение: ответ Bot API с ok=true. Любая другая форма — нет."""
    try:
        return bool(response is not None and response.status_code == 200 and response.json().get('ok'))
    except Exception:  # noqa: BLE001 — не-JSON, обрыв: значит, не дошло
        return False


def _start_daemon(target, name):
    """Фоновая нить. Отдельной функцией — чтобы тест подменил её и запустил
    работу сам, когда ему нужно, а не гадал, успела ли нить."""
    thread = threading.Thread(target=target, name=name, daemon=True)
    thread.start()
    return thread


def start_alert_watch(run, *, interval=ALERT_WATCH_SECONDS, first_delay=ALERT_FIRST_DELAY_SECONDS):
    """Своя нить проверки сбоев. Не в общий пул бота: проверка ходит в кабинет
    циклом, а у общего пула четыре места на весь бот. Нить не умирает от ошибки
    одной проверки — следующая через interval."""
    def loop():
        time.sleep(first_delay)
        while True:
            try:
                run()
            except Exception:  # noqa: BLE001
                logging.exception('Рассылки: проверка сбоев не отработала')
            time.sleep(interval)

    thread = threading.Thread(target=loop, name='mailings-alerts', daemon=True)
    thread.start()
    return thread


def build_driver_mailings_blueprint(*, db, require_api_key, build_cors_preflight_response,
                                    resolve_requester, sensitive_access_granted, send_telegram=None):
    """sensitive_access_granted — (user_id) -> bool: подтверждена ли ТЕКУЩАЯ сессия
    QR-кодом (bot_schedule2._sensitive_access_granted_for_user). Параметр
    обязательный намеренно: со значением «по умолчанию» забытая передача молча
    сняла бы гейт с рядового сотрудника.

    send_telegram — (chat_id, text) -> ответ Bot API (bot_schedule2.
    _send_telegram_text_message): им фоновая проверка пишет о сбоях. Без него
    уведомления не уходят, раздел работает как прежде. Проверку запускает
    владелец процесса: start_alert_watch(bp.watch_alerts) — не при импорте,
    чтобы тесты не поднимали нить."""
    bp = Blueprint('driver_mailings', __name__, url_prefix='/api/driver_mailings')

    # Кэш справочников: (парк, '') → общие справочники парка, (парк, сегмент) →
    # его города работы. Живёт в процессе, а не в базе: он производный от
    # кабинета и восстанавливается запросом. Ключей — по парку на сегмент, то
    # есть сотни, а не тысячи; потолок — чтобы не рос без края.
    #
    # Один полёт на ключ и здесь: «Выбрать все», а следом снятая галочка —
    # это два запроса справочников по почти тем же паркам, пока первый ещё
    # идёт. Без этого второй спрашивал бы кабинет о том же самом заново.
    _refs_memo = memo.FlightCache(REFS_TTL_SECONDS, max_items=1024)

    # Охват: (парк, count_key(фильтр)) → число получателей.
    _count_memo = memo.FlightCache(COUNT_TTL_SECONDS, max_items=8192)

    # Последний номер подсчёта каждой формы: (кто, stream) → (seq, когда).
    _count_streams = {}
    _streams_lock = threading.Lock()

    # Клиент кабинета — один на процесс, пока не сменились куки (см.
    # MailingsClient: общая пауза на 429 и общий предел запросов в полёте).
    _client_lock = threading.Lock()
    _shared_client = {'fingerprint': None, 'client': None}

    # Фоновый опрос диспетчерских: идущий сейчас (его итог — 'done' и 'error') и
    # когда можно снова после неудачного (по time.monotonic). Один на процесс.
    _parks_refresh_lock = threading.Lock()
    _parks_refresh = {'run': None, 'retry_at': 0.0}

    # ── доступ ───────────────────────────────────────────────────────────────

    def section_route(rule, methods=('GET',), sending=False):
        all_methods = tuple(methods) + ('OPTIONS',)

        def decorator(handler):
            @bp.route(rule, methods=list(all_methods), endpoint=handler.__name__)
            @require_api_key
            @wraps(handler)
            def wrapper(*args, **kwargs):
                if request.method == 'OPTIONS':
                    return build_cors_preflight_response()
                try:
                    requester_id, _row, error = resolve_requester()
                    if error:
                        message, status = error
                        return jsonify({"error": message}), status
                    with db._get_cursor() as cursor:
                        requester = queries.access_context(cursor, requester_id)
                    if not requester:
                        return jsonify({"error": "Пользователь не найден"}), 404
                    # Гейт здесь, а не в обработчиках: спрятанный пункт меню
                    # доступом не является, раздел открывается и прямым адресом.
                    if not access.can_view_section(requester):
                        return jsonify({"error": "Раздел «Рассылки» вам не открыт",
                                        "code": "MAILINGS_SECTION_CLOSED"}), 403
                    # Второй гейт — QR-подтверждение сессии у рядового. Стоит
                    # ПОСЛЕ первого: предлагать подтвердить доступ к тому, чего
                    # человеку не выдавали, — тупик.
                    if (access.requires_sensitive_qr(requester)
                            and not sensitive_access_granted(requester_id)):
                        return jsonify({"error": "Раздел «Рассылки» откроется после "
                                                 "QR-подтверждения доступа",
                                        "code": "SENSITIVE_ACCESS_REQUIRED"}), 403
                    if sending and not access.can_send(requester):
                        return jsonify({"error": "Отправлять рассылки вам не разрешено",
                                        "code": "MAILINGS_READ_ONLY"}), 403
                    return handler(requester_id, requester, *args, **kwargs)
                except FleetSessionExpired as error:
                    # Единственная ошибка, которую чинит не разработчик, а живой
                    # человек в браузере, — поэтому она говорит прямым текстом.
                    logging.warning('Рассылки: сессия кабинета недействительна (%s)', error)
                    own = note_session_expired(error)
                    return jsonify({
                        "error": SESSION_EXPIRED_OWN if own else SESSION_EXPIRED_SHARED,
                        "code": "SESSION_EXPIRED",
                    }), 503
                except FleetError as error:
                    logging.warning('Рассылки: кабинет отказал в %s (%s)', rule, error)
                    return jsonify({"error": "Кабинет диспетчерской ответил ошибкой",
                                    "code": "FLEET_ERROR"}), 502
                except Exception:
                    logging.exception("Рассылки: ошибка в %s", rule)
                    return jsonify({"error": "Внутренняя ошибка"}), 500
            return wrapper
        return decorator

    # ── кабинет ──────────────────────────────────────────────────────────────

    def load_cabinet_session():
        """(строка сессии, чья она) — см. choose_session.

        Общую строку даже не читаем, если своя есть: куки — это пароль, и
        держать в памяти лишний не за чем.
        """
        with db._get_cursor() as cursor:
            own = queries.load_session(cursor)
            shared = None if own and own.get('cookies') else fleet_session.load_session(cursor)
        return choose_session(own, shared)

    def make_client():
        """Клиент кабинета: на сессии аккаунта рассылок, а пока её нет — на общей.

        Общую («Провайдер ЭДО») отсюда только читаем и никогда не пишем в неё
        last_error: там смысл «куки протухли», а наши 403 — про права на
        рассылку в конкретном парке.

        Клиент ОДИН на процесс, пока не сменились куки. Раньше каждый запрос
        портала заводил свой — и свою паузу на 429: подсчёты, шедшие
        одновременно, не знали, что кабинет уже отбивает соседа, и давили на
        него дальше. Сессию читаем из базы каждый раз (это один SELECT): новые
        куки из POST /session должны подхватываться без перезапуска.
        """
        session, _source = load_cabinet_session()
        if not session:
            raise FleetSessionExpired('Связь с кабинетом диспетчерской не настроена.')
        fingerprint = _session_fingerprint(session)
        with _client_lock:
            if _shared_client['client'] is None or _shared_client['fingerprint'] != fingerprint:
                _shared_client['client'] = MailingsClient(session['cookies'],
                                                          session.get('user_agent'))
                _shared_client['fingerprint'] = fingerprint
            return _shared_client['client']

    def note_session_expired(error):
        """Отметить протухание в СВОЕЙ строке. True — если она есть (значит,
        и в кабинет ходили ею: choose_session берёт свою всегда, когда она есть)."""
        try:
            with db._get_cursor() as cursor:
                if not queries.session_status(cursor).get('configured'):
                    return False
                queries.mark_session_error(cursor, str(error))
            return True
        except Exception:
            logging.exception('Рассылки: не удалось отметить протухшую сессию')
            return False

    def session_for_view(cursor):
        """Метаданные сессии в работе — без кук."""
        own = queries.session_status(cursor)
        if own.get('configured'):
            return dict(own, source=SESSION_OWN)
        shared = fleet_session.session_status(cursor)
        return dict(shared, source=SESSION_SHARED if shared.get('configured') else None)

    def scan_parks(client):
        """Опросить все диспетчерские аккаунта и понять, где разрешена рассылка.

        Девяносто запросов в четыре потока — около десяти секунд. Делается это
        редко: результат кладётся в кэш на сутки.

        Опрос — всё или ничего: сорвался хоть один парк, кэш не пишется
        (save_parks_cache удалил бы из списка всех, кого не спросили). Поэтому
        после первого срыва остальные парки не спрашиваем: их ответы всё равно
        выбросим, а каждый держал бы место в общем пределе запросов к кабинету
        — до двадцати секунд, если связь легла.
        """
        parks = client.parks()
        rows = []
        failed = threading.Event()

        def probe(park):
            park_id = str(park.get('id') or '')
            row = {
                'park_id': park_id,
                'name': str(park.get('name') or '').strip(),
                'city': str(park.get('city') or '').strip(),
                'is_enabled': False,
                'status': 'no_permissions',
            }
            if not park_id or failed.is_set():
                return None
            try:
                payload = client.mailing_limits(park_id)
            except Exception:
                failed.set()
                raise
            if payload is None:
                # 403 — у аккаунта нет прав на рассылку в этом парке. Строку всё
                # равно сохраняем: иначе «проверен и запрещён» не отличить от
                # «не проверяли», и раздел не сможет объяснить, почему из 90
                # диспетчерских в списке пять.
                return row
            row.update(client.pro_limits(payload))
            return row

        with ThreadPoolExecutor(max_workers=SCAN_WORKERS,
                                thread_name_prefix='mailings-scan') as pool:
            for row in pool.map(probe, parks):
                if row:
                    rows.append(row)
        if failed.is_set():
            # map отдаёт исключение сорвавшегося парка раньше пропущенных после
            # него, так что сюда не дойти. Страховка: неполный список в кэш —
            # это диспетчерские, пропавшие из формы.
            raise FleetError('Опрос диспетчерских прерван')
        return rows

    def refresh_parks(client=None):
        client = client or make_client()
        rows = scan_parks(client)
        with db._get_cursor() as cursor:
            queries.save_parks_cache(cursor, rows)
            # Опрос прошёл — своя сессия жива. Без своей строки это пустой
            # UPDATE: общую сессию отсюда не трогаем.
            queries.mark_session_ok(cursor)
        return rows

    def refresh_parks_in_background(respect_pause=True):
        """Опрос диспетчерских в фоне — один на процесс.

        Возвращает итог идущего опроса — нового или уже шедшего — словарём
        {'done': Event, 'error': исключение или None}; None, если после
        сорвавшегося опроса ещё не прошла пауза PARKS_RETRY_SECONDS. Срыв ничего
        не портит: в кэше остаётся прежний список.
        """
        with _parks_refresh_lock:
            current = _parks_refresh['run']
            if current is not None:
                return current
            if respect_pause and time.monotonic() < _parks_refresh['retry_at']:
                return None
            current = {'done': threading.Event(), 'error': None}
            _parks_refresh['run'] = current

        def finish(error):
            with _parks_refresh_lock:
                current['error'] = error
                _parks_refresh['run'] = None
                _parks_refresh['retry_at'] = (
                    0.0 if error is None else time.monotonic() + PARKS_RETRY_SECONDS)
            current['done'].set()

        def run():
            error = None
            try:
                refresh_parks()
            except FleetError as caught:
                error = caught
                logging.warning('Рассылки: список диспетчерских не обновлён (%s)', caught)
            except Exception as caught:
                error = caught
                logging.exception('Рассылки: фоновый опрос диспетчерских сорвался')
            finally:
                finish(error)

        try:
            _start_daemon(run, 'mailings-parks-refresh')
        except Exception as caught:
            # Нить не завелась — опрос закрываем сами, иначе этот процесс больше
            # не опросил бы диспетчерские никогда, а ждущий ждал бы зря.
            logging.exception('Рассылки: фоновый опрос диспетчерских не запустился')
            finish(caught)
        return current

    def parks_for_view():
        """Список диспетчерских для интерфейса — из кэша, без ожидания кабинета.

        Протухший кэш (старше суток) отдаём как есть и обновляем в фоне. До
        02.12.2026 обновляли прямо в запросе: девяносто парков, и при сбое связи
        с кабинетом раздел не открывался вовсе — «Загружаем раздел…» две с
        половиной минуты, потом шлюз рвал запрос. Список меняется редко, и
        вчерашний полезнее, чем никакой.

        Пустой кэш (первый вход; сменили аккаунт, а опрос сорвался) — показать
        нечего, поэтому опрос ждём, но тот же единственный на процесс и не
        дольше EMPTY_WAIT_SECONDS: раньше каждый открывший раздел заводил свой
        опрос девяноста парков. Паузы после срыва здесь нет — без списка
        раздел бесполезен. Срыв доходит до человека как прежде: протухшая
        сессия — своим текстом, остальное — ошибкой кабинета.
        """
        with db._get_cursor() as cursor:
            rows = queries.parks_cache(cursor)
            age = queries.parks_cache_age(cursor)
        stale = age is None or age > PARKS_TTL_SECONDS
        if not stale:
            return rows
        if rows:
            refresh_parks_in_background()
            return rows
        current = refresh_parks_in_background(respect_pause=False)
        if current['done'].wait(EMPTY_WAIT_SECONDS) and current['error'] is not None:
            raise current['error']
        with db._get_cursor() as cursor:
            return queries.parks_cache(cursor)

    def enabled_parks(rows=None):
        rows = rows if rows is not None else parks_for_view()
        return [row for row in rows if row.get('is_enabled')]

    # ── справочники отбора ───────────────────────────────────────────────────

    def fetch_park_refs(client, park_id, segment):
        """Справочники ОДНОГО парка: (что собрали, собрали ли всё).

        Общие справочники не зависят от сегмента и кэшируются под (парк, ''),
        города работы — свои на каждый сегмент, под (парк, сегмент). Неполный
        ответ (парк отказал посередине) не кэшируется: иначе человек час видел
        бы урезанный список значений из-за одной сетевой ошибки.
        """
        out = {}
        complete = True
        try:
            if segment is None:
                out['filters'] = client.available_filters(park_id)
                out['groups'] = client.available_groups(park_id)
                out['professions'] = client.professions(park_id)
                out['references'] = client.references(park_id)
            else:
                out['cities'] = client.working_cities(park_id, segment)
        except FleetSessionExpired:
            raise
        except FleetError as error:
            # Один недоступный парк не должен лишать человека справочников
            # остальных: он увидит меньше значений, но форма будет рабочей.
            logging.warning('Рассылки: справочники парка %s недоступны (%s)', park_id, error)
            complete = False
        return out, complete

    def merge_refs(collected):
        """Справочники отбора, объединённые по выбранным диспетчерским.

        Объединение, а не пересечение: рассылка уходит в каждый парк со своим
        фильтром, и значение, которого нет в одном парке, просто никого там не
        найдёт. Пересечение же молча спрятало бы от человека половину категорий
        только потому, что во втором парке их не заводили.
        """
        segments = {}
        groups = set()
        professions = {}
        cities = {}
        categories = {}
        amenities = {}
        statuses = {}

        for out in collected:
            tree = ((out.get('filters') or {}).get('segments_and_subsegments')) or {}
            for key, value in tree.items():
                node = segments.setdefault(key, {
                    'id': key,
                    'name': catalog.SEGMENT_LABELS.get(key, key),
                    'subsegments': {},
                })
                for sub in (value or {}).get('subsegments') or []:
                    sub_id = str(sub.get('id') or '').strip()
                    if sub_id:
                        node['subsegments'][sub_id] = str(sub.get('name') or sub_id).strip()
            groups.update(out.get('groups') or [])
            for item in out.get('professions') or []:
                professions[item['id']] = item['name']
            refs = out.get('references') or {}
            for item in catalog.clean_categories(refs.get('order_categories')):
                categories[item['id']] = item['name']
            for item in catalog.clean_amenities(refs.get('car_services')):
                amenities[item['id']] = item['name']
            for item in catalog.clean_statuses(refs.get('driver_order_statuses')):
                statuses[item['id']] = item['name']
            for item in out.get('cities') or []:
                cities[item['id']] = item['name']

        def listed(mapping):
            return [{'id': key, 'name': value}
                    for key, value in sorted(mapping.items(), key=lambda pair: pair[1])]

        ordered_segments = [
            {
                'id': key,
                'name': segments[key]['name'],
                'subsegments': [{'id': sub, 'name': name}
                                for sub, name in segments[key]['subsegments'].items()],
            }
            for key in catalog.SEGMENTS if key in segments
        ]

        return {
            'segments': ordered_segments,
            'groups': catalog.groups_for(groups),
            'professions': listed(professions),
            'statuses': catalog.clean_statuses(
                [{'id': key, 'name': value} for key, value in statuses.items()]),
            'categories': listed(categories),
            'amenities': listed(amenities),
            'cities': listed(cities),
        }

    def refs_for(park_ids, segment):
        """Справочники по набору парков: из кэша по парку, недостающее — из
        кабинета параллельно. В кабинет идём только если чего-то нет."""
        city_segment = segment if segment in catalog.SEGMENTS_WITH_CITY else None
        wanted = [(park_id, None) for park_id in park_ids]
        if city_segment:
            wanted += [(park_id, city_segment) for park_id in park_ids]

        found = {}
        missing = []
        for park_id, part in wanted:
            hit, out = _refs_memo.peek((park_id, part or ''))
            if hit:
                found[(park_id, part)] = out
            else:
                missing.append((park_id, part))

        if missing:
            client = make_client()

            def load(pair):
                park_id, part = pair
                # fetch_park_refs уже отдаёт (что собрали, собрали ли всё) —
                # ровно «значение и класть ли в кэш».
                return pair, _refs_memo.get(
                    (park_id, part or ''), lambda: fetch_park_refs(client, park_id, part))

            with ThreadPoolExecutor(max_workers=SCAN_WORKERS,
                                    thread_name_prefix='mailings-refs') as pool:
                for pair, out in pool.map(load, missing):
                    found[pair] = out

        return merge_refs([found[pair] for pair in wanted if pair in found])

    # ── охват ────────────────────────────────────────────────────────────────

    def count_turn(requester_id, stream, seq):
        """Номер подсчёта формы → функция «этот подсчёт уже не нужен?».

        Форма шлёт свой stream (один на открытую вкладку) и растущий seq. Новый
        seq той же формы означает, что человек уже поменял набор, и прежний
        подсчёт ему не покажут никогда. Сравниваем номера, а не порядок
        прихода: запрос, обогнавший предыдущий в сети, не должен быть погашен
        тем, что пришёл позже, но отправлен раньше.

        Ключ — вместе с тем, кто спрашивает: соседняя вкладка — другая форма, и
        гасить её подсчёты нельзя. Нет номера (старая сборка фронта) — подсчёт
        просто не гасится.
        """
        stream = str(stream or '').strip()[:64]
        try:
            seq = int(seq)
        except (TypeError, ValueError):
            return None
        if not stream:
            return None
        key = (requester_id, stream)
        now = time.monotonic()
        with _streams_lock:
            latest = _count_streams.get(key)
            if latest is None or seq > latest[0]:
                _count_streams[key] = (seq, now)
            if len(_count_streams) > COUNT_STREAMS_MAX:
                for idle in [k for k, (_seq, stamp) in _count_streams.items()
                             if now - stamp > COUNT_STREAM_IDLE_SECONDS]:
                    del _count_streams[idle]

        def superseded():
            with _streams_lock:
                latest = _count_streams.get(key)
            return latest is not None and latest[0] > seq

        return superseded

    def count_park(client, park_id, filters, key, superseded=None):
        """Охват одного парка: из кэша, из идущего подсчёта или запросом.

        Проверка «не отменён ли» стоит и ДО, и ПОСЛЕ ожидания места у клиента:
        пока ждали, форма могла запросить новый подсчёт, и тогда место надо
        отдать ему, а не тратить на ответ, который выбросят.
        """
        def compute():
            if superseded and superseded():
                raise memo.Abandoned()
            with client.slot():
                if superseded and superseded():
                    raise memo.Abandoned()
                return client.recipients_count(park_id, filters), True

        return _count_memo.get((park_id, key), compute)

    # ── прочтения из кабинета ────────────────────────────────────────────────

    def attach_read_stats(items):
        """Дописать целям прочтения из журнала кабинета.

        Спрашиваем не по одной рассылке, а страницами журнала на каждый парк:
        двадцать рассылок в пяти парках — это сто обращений по одной и пять-шесть
        страницами. Идём вглубь, пока не покроем самую старую рассылку страницы.

        Ошибка здесь НЕ роняет журнал: прочтения — приятная добавка, а список
        отправленного человек должен видеть всегда, в том числе когда связь с
        кабинетом оборвалась.

        Кроме прочтений отсюда же узнаём, РАЗОСЛАЛ ли кабинет то, что принял
        (27.10.2026): статус записи кабинета и число разосланных запоминаются в
        цели, а рассылка, которой в журнале кабинета больше нет, проверяется по
        id и при 404 становится неотправленной (queries.mark_targets_lost).
        """
        wanted = {}
        oldest = {}
        # Цели, у которых связи с кабинетом нет: их будем лечить по заголовку.
        unlinked = {}
        # Цели со связью — (рассылка, цель, наше время отправки): не найденные
        # в журнале проверяются по id.
        linked = []
        for item in items:
            for target in item.get('targets') or []:
                park_id = target.get('park_id')
                if not park_id:
                    continue
                stamp = _parse_stamp(target.get('sent_at'))
                ident = target.get('fleet_mailing_id')
                if not ident:
                    if target.get('status') == 'sent' and stamp:
                        unlinked.setdefault(park_id, []).append((item, target, stamp))
                        if park_id not in oldest or stamp < oldest[park_id]:
                            oldest[park_id] = stamp
                    continue
                wanted.setdefault(park_id, set()).add(str(ident))
                linked.append((item, target, stamp))
                if stamp and (park_id not in oldest or stamp < oldest[park_id]):
                    oldest[park_id] = stamp
        if not wanted and not unlinked:
            return items
        for park_id in unlinked:
            wanted.setdefault(park_id, set())

        try:
            client = make_client()
        except FleetError as error:
            logging.warning('Рассылки: прочтения не добраны (%s)', error)
            return items

        def collect(park_id):
            """Журнал парка страницами: найденные записи, все просмотренные
            строки (для лечения) и докуда журнал просмотрен — (дочитан до конца,
            самое раннее время среди строк) либо None, если листание сорвалось и
            о глубине судить нельзя."""
            found = {}
            seen = []
            needed = set(wanted[park_id])
            heal = bool(unlinked.get(park_id))
            edge = oldest.get(park_id)
            reached = None
            complete = False
            cursor = None
            for _ in range(STATS_MAX_PAGES):
                try:
                    page, cursor = client.list_mailings(
                        park_id, limit=STATS_PAGE_LIMIT, cursor=cursor)
                except FleetError as error:
                    logging.warning('Рассылки: журнал парка %s недоступен (%s)', park_id, error)
                    return park_id, found, seen, None
                for row in page:
                    ident = str(row.get('id') or '')
                    if heal:
                        seen.append(row)
                    if ident in needed:
                        found[ident] = row
                        needed.discard(ident)
                    row_stamp = _parse_stamp(row.get('sent_at') or row.get('deleted_at'))
                    if row_stamp is not None and (reached is None or row_stamp < reached):
                        reached = row_stamp
                if not cursor or not page:
                    complete = True
                    break
                if not needed and not heal:
                    break
                # Дошли до рассылок старше самой старой нашей — дальше искать
                # нечего. Сравниваем РАЗОБРАННОЕ время: кабинет отдаёт
                # «2026-09-04T12:57:13.770911+00:00», а у нас в базе datetime, и
                # сравнение их строковых видов не срабатывало никогда — цикл
                # каждый раз выбирал все четыре страницы. Запас COVER_MARGIN —
                # чтобы «не нашли» значило «её в журнале нет», а не «не долистали».
                last = _parse_stamp(page[-1].get('sent_at') or page[-1].get('deleted_at'))
                if edge is not None and last is not None and last < edge - COVER_MARGIN:
                    break
            return park_id, found, seen, (complete, reached)

        stats = {}
        pages = {}
        coverage = {}
        with ThreadPoolExecutor(max_workers=SCAN_WORKERS,
                                thread_name_prefix='mailings-stats') as pool:
            for park_id, found, seen, covered in pool.map(collect, list(wanted)):
                stats[park_id] = found
                pages[park_id] = seen
                coverage[park_id] = covered

        # Лечим записи без связи с кабинетом. Такие остались от первой версии,
        # которая искала id по времени и потому не находила его никогда: у только
        # что созданной рассылки кабинет `sent_at` ещё не проставил. Раз журнал
        # парка уже выкачан, найти пропажу по заголовку стоит ноль запросов.
        #
        # Совпадения заголовка мало: тем же заголовком мог отправить человек
        # прямо из кабинета. Поэтому берём только запись, время которой (отправки
        # либо отзыва) рядом с нашим, и только не занятую другой нашей целью.
        for park_id, rows in unlinked.items():
            journal_rows = pages.get(park_id) or []
            taken = set(wanted.get(park_id) or set())
            for item, target, stamp in rows:
                title = str(item.get('title') or '').strip()
                for row in journal_rows:
                    ident = str(row.get('id') or '')
                    if not ident or ident in taken:
                        continue
                    if str(row.get('preview') or '').strip() != title:
                        continue
                    row_stamp = _parse_stamp(row.get('sent_at') or row.get('deleted_at'))
                    if row_stamp is not None and abs((row_stamp - stamp).total_seconds()) > HEAL_WINDOW_SECONDS:
                        continue
                    target['fleet_mailing_id'] = ident
                    stats.setdefault(park_id, {})[ident] = row
                    taken.add(ident)
                    with db._get_cursor() as cursor:
                        queries.mark_target_sent(cursor, item['id'], park_id,
                                                 fleet_mailing_id=ident)
                    logging.info('Рассылки: связали запись %s (парк %s) с рассылкой %s',
                                 item['id'], park_id, ident)
                    break

        # Цели, которых нет в журнале кабинета, спрашиваем по id. Только там, где
        # журнал парка ТОЧНО просмотрен глубже нашей отправки: иначе «не нашли»
        # значило бы «не долистали». 404 — кабинет рассылку потерял: с 09.10 по
        # 26.10.2026 так пропали все рассылки аккаунта, а журнал писал «Ушла».
        # Цель, про которую кабинет уже говорил «разослана», не спрашиваем:
        # разосланное водители получили, что бы с записью ни стало потом.
        now = datetime.now(timezone.utc)
        probe = []
        for item, target, stamp in linked:
            park_id = target.get('park_id')
            if str(target.get('fleet_mailing_id')) in stats.get(park_id, {}):
                continue
            if target.get('status') != 'sent' or target.get('fleet_status') == 'sent':
                continue
            if stamp is None or now - stamp < LOST_MIN_AGE:
                continue
            covered = coverage.get(park_id)
            if not covered:
                continue
            complete, reached = covered
            if complete or (reached is not None and reached < stamp - COVER_MARGIN):
                probe.append((item, target))
        if len(probe) > LOST_PROBE_MAX:
            logging.info('Рассылки: проверка по id — %s из %s, остальные при следующем открытии',
                         LOST_PROBE_MAX, len(probe))
            probe = probe[:LOST_PROBE_MAX]

        def ask_by_id(pair):
            _item, target = pair
            try:
                return pair, client.mailing_summary(target['park_id'], target['fleet_mailing_id']), False
            except MailingMissing:
                return pair, None, True
            except FleetError as error:
                logging.warning('Рассылки: рассылку %s в парке %s не проверили (%s)',
                                target.get('fleet_mailing_id'), target.get('park_id'), error)
                return pair, None, False

        lost = []
        if probe:
            with ThreadPoolExecutor(max_workers=COUNT_WORKERS,
                                    thread_name_prefix='mailings-probe') as pool:
                for (item, target), summary, missing in pool.map(ask_by_id, probe):
                    if missing:
                        lost.append((item, target))
                    elif summary:
                        stats.setdefault(target['park_id'], {})[str(target['fleet_mailing_id'])] = summary

        revoked_outside = []
        fleet_states = []
        for item in items:
            sent_total = 0
            read_total = 0
            for target in item.get('targets') or []:
                row = stats.get(target.get('park_id'), {}).get(str(target.get('fleet_mailing_id') or ''))
                if not row:
                    # Кабинет сейчас о цели промолчал — показываем, что он
                    # говорил раньше: разосланное число уже не меняется.
                    if target.get('fleet_status') == 'sent' and target.get('delivered') is not None:
                        target['sent_to_number'] = target['delivered']
                        sent_total += int(target['delivered'] or 0)
                    continue
                fleet_status = str(row.get('status') or '').strip() or None
                fleet_sent_at = _parse_stamp(row.get('sent_at'))
                delivered = row.get('sent_to_number')
                if (fleet_status != target.get('fleet_status')
                        or (delivered is not None and delivered != target.get('delivered'))
                        or (fleet_sent_at is not None and target.get('fleet_sent_at') is None)):
                    fleet_states.append((item['id'], target.get('park_id'), fleet_status,
                                         delivered, fleet_sent_at))
                target['sent_to_number'] = delivered
                target['read_by_number'] = row.get('read_by_number')
                target['read_percent'] = row.get('read_percent')
                target['fleet_status'] = fleet_status
                target['deleted_at'] = row.get('deleted_at')
                # Отозвать рассылку можно и мимо портала — прямо в кабинете, и
                # так уже делали. Наш журнал обязан это показывать, иначе он
                # утверждает «Ушла» про сообщение, которого у водителей нет.
                #
                # Записываем В БАЗУ, а не только в ответ: иначе при недоступном
                # кабинете журнал снова показал бы «Ушла», и сводный статус
                # карточки навсегда расходился бы со строками внутри неё.
                if str(row.get('status') or '').startswith('deleted_') \
                        and target.get('status') == 'sent':
                    target['status'] = 'revoked'
                    target['revoked_in_cabinet'] = True
                    revoked_outside.append((item, target.get('park_id')))
                sent_total += int(row.get('sent_to_number') or 0)
                read_total += int(row.get('read_by_number') or 0)
            item['sent_total'] = sent_total
            item['read_total'] = read_total

        # Всё узнанное — в базу одной короткой транзакцией, уже после всех
        # походов в кабинет.
        #
        # Отзывы, сделанные мимо портала, и потерянные кабинетом рассылки меняют
        # сводный статус карточки. Без пересчёта в списке стояло бы
        # «Отправлена», а внутри карточки — «Отозвана» или «Не ушла» по каждой
        # диспетчерской: одна запись, два разных ответа на один вопрос.
        #
        # Сбой записи журнал не роняет: человек увидит то, что узнали сейчас, а
        # в базу оно ляжет при следующем открытии.
        if fleet_states or lost or revoked_outside:
            by_id = {item['id']: item for item in items}
            try:
                with db._get_cursor() as cursor:
                    queries.save_fleet_states(cursor, fleet_states)
                    touched = queries.mark_targets_lost(
                        cursor, [(item['id'], target['park_id']) for item, target in lost])
                    for item, park_id in revoked_outside:
                        queries.mark_target_revoked(cursor, item['id'], park_id)
                        touched.add(item['id'])
                    for mailing_id in touched:
                        if mailing_id in by_id:
                            by_id[mailing_id]['status'] = queries.finish_mailing(cursor, mailing_id)
            except Exception:
                logging.exception('Рассылки: статусы кабинета не записаны')
            else:
                for item, target in lost:
                    target['status'] = 'failed'
                    target['error'] = queries.LOST_ERROR
                    target['error_code'] = queries.LOST_ERROR_CODE
                    target['fleet_status'] = queries.LOST_FLEET_STATUS
                if lost:
                    logging.warning('Рассылки: кабинет потерял %s отправок в %s рассылках',
                                    len(lost), len({item['id'] for item, _ in lost}))

        return items

    # ── ручки ────────────────────────────────────────────────────────────────

    @section_route('/overview')
    def driver_mailings_overview(requester_id, requester):
        rows = parks_for_view()
        with db._get_cursor() as cursor:
            session = session_for_view(cursor)
            template_rows = queries.templates(cursor)
            alerts = queries.alerts_state(cursor, requester_id)
        allowed = enabled_parks(rows)
        # Пределы берём из первой разрешённой диспетчерской: они одинаковы во
        # всех (проверено), а разными быть в принципе могут — тогда честнее
        # показывать самый строгий, чтобы текст прошёл везде.
        limits = {
            'max_title': min([row.get('max_title') or 120 for row in allowed] or [120]),
            'max_message': min([row.get('max_message') or 1500 for row in allowed] or [1500]),
            'revoke_seconds': min([row.get('revoke_seconds') or 300 for row in allowed] or [300]),
            'per_day': min([row.get('per_day') or 30 for row in allowed] or [30]),
        }
        return jsonify({
            'status': 'success',
            'session': {
                'configured': bool(session.get('configured')),
                'source': session.get('source'),
                'account': session.get('account'),
                'updated_at': session.get('updated_at'),
                'last_ok_at': session.get('last_ok_at'),
                'last_error': session.get('last_error'),
            },
            'parks': [{'id': row['park_id'], 'name': row.get('name'),
                       'city': row.get('city')} for row in allowed],
            'parks_total': len(rows),
            'limits': limits,
            'templates': template_rows,
            'capabilities': access.capabilities(requester),
            # Переключатель «Уведомлять о сбоях» в журнале — свой у каждого.
            'alerts': alerts,
        })

    @section_route('/alerts', methods=('PUT',))
    def driver_mailings_alerts(requester_id, requester):
        enabled = (request.get_json(silent=True) or {}).get('enabled')
        if not isinstance(enabled, bool):
            return jsonify({"error": "Нужно enabled: true или false", "code": "BAD_INPUT"}), 400
        with db._get_cursor() as cursor:
            queries.set_alerts(cursor, requester_id, enabled)
            state = queries.alerts_state(cursor, requester_id)
        return jsonify({'status': 'success', 'alerts': state})

    @section_route('/parks/refresh', methods=('POST',), sending=True)
    def driver_mailings_refresh_parks(requester_id, requester):
        rows = refresh_parks()
        allowed = [row for row in rows if row.get('is_enabled')]
        return jsonify({
            'status': 'success',
            'checked': len(rows),
            'enabled': len(allowed),
        })

    @section_route('/session', methods=('GET', 'POST'))
    def driver_mailings_session(requester_id, requester):
        """Подключить аккаунт кабинета для рассылок (куки несёт
        scripts/fleet_edm_push_session.py --target mailings).

        Принимаем только то, что реально работает: сразу ходим в кабинет, а
        потом переспрашиваем все диспетчерские — у нового аккаунта свой набор
        парков с правом рассылки, и кэш прежнего здесь только соврёт. Число
        «где разрешено» возвращаем в ответе: ради него аккаунт и меняли.
        """
        if not access.can_manage_session(requester):
            return jsonify({"error": "Подключать аккаунт кабинета может только супер-админ",
                            "code": "MAILINGS_SESSION_FORBIDDEN"}), 403
        if request.method == 'GET':
            with db._get_cursor() as cursor:
                return jsonify({'status': 'success', 'session': session_for_view(cursor)})

        payload = request.get_json(silent=True) or {}
        cookies = payload.get('cookies')
        if not cookies:
            return jsonify({"error": "Не переданы куки сессии"}), 400
        user_agent = str(payload.get('user_agent') or '').strip()

        # Исключения кабинета ловим здесь, а не в общей обёртке: та отметила бы
        # протухшей ПРЕЖНЮЮ сессию, хотя не годятся как раз новые куки.
        client = MailingsClient(cookies, user_agent)
        try:
            checked = client.check()
        except FleetSessionExpired as error:
            return jsonify({"error": str(error), "code": "SESSION_INVALID"}), 400
        except FleetError as error:
            return jsonify({"error": "Кабинет не ответил: {}".format(error)}), 502

        with db._get_cursor() as cursor:
            queries.save_session(
                cursor, cookies=cookies, user_agent=user_agent,
                account=checked.get('account'), parks_count=checked.get('parks_count'),
                updated_by=requester_id,
            )
        # Новый аккаунт — новые парки и права; ответы прежнего не годятся.
        _refs_memo.clear()
        _count_memo.clear()

        scan_error = None
        rows = []
        try:
            rows = refresh_parks(client)
        except FleetError as error:
            # Сессия принята (кабинет её узнал), а опрос сорвался. Кэш прежнего
            # аккаунта оставлять нельзя: форма предложила бы чужие парки.
            scan_error = str(error)
            logging.warning('Рассылки: опрос парков под новым аккаунтом сорвался (%s)', error)
            with db._get_cursor() as cursor:
                queries.clear_parks_cache(cursor)

        with db._get_cursor() as cursor:
            session = session_for_view(cursor)
        enabled = [row for row in rows if row.get('is_enabled')]
        logging.info('Рассылки: подключён аккаунт кабинета (%s парков, рассылка разрешена в %s)',
                     len(rows), len(enabled))
        return jsonify({
            'status': 'success',
            'session': session,
            'parks_checked': len(rows),
            'parks_enabled': len(enabled),
            'scan_error': scan_error,
        })

    @section_route('/filters')
    def driver_mailings_filters(requester_id, requester):
        park_ids = [value for value in (request.args.get('park_ids') or '').split(',') if value]
        segment = (request.args.get('segment') or '').strip() or None
        if not park_ids:
            return jsonify({'segments': [], 'groups': [], 'professions': [],
                            'statuses': [], 'categories': [], 'amenities': [], 'cities': []})
        allowed = {row['park_id'] for row in enabled_parks()}
        park_ids = [park_id for park_id in park_ids if park_id in allowed]
        if not park_ids:
            return jsonify({"error": "В этих диспетчерских рассылка не разрешена",
                            "code": "PARK_NOT_ALLOWED"}), 400
        return jsonify(refs_for(park_ids, segment))

    @section_route('/recipients/count', methods=('POST',))
    def driver_mailings_count(requester_id, requester):
        payload = request.get_json(silent=True) or {}
        park_ids = [str(value) for value in (payload.get('park_ids') or []) if value]
        filters = catalog.normalize_filters(payload.get('filters'))
        allowed = {row['park_id']: row for row in enabled_parks()}
        park_ids = [park_id for park_id in park_ids if park_id in allowed]
        if not park_ids:
            return jsonify({'total': 0, 'by_park': []})

        client = make_client()
        key = count_key(filters)
        superseded = count_turn(requester_id, payload.get('stream'), payload.get('seq'))

        def one(park_id):
            row = {'park_id': park_id, 'park_name': allowed[park_id].get('name'), 'count': 0}
            try:
                row['count'] = count_park(client, park_id, filters, key, superseded)
            except memo.Abandoned:
                # Форма уже ждёт другой подсчёт — этот парк не считаем вовсе.
                row['skipped'] = True
            except FleetSessionExpired:
                raise
            except FleetError as error:
                logging.warning('Рассылки: не посчитали получателей в %s (%s)', park_id, error)
                row['error'] = 'не удалось посчитать'
            return row

        with ThreadPoolExecutor(max_workers=COUNT_WORKERS,
                                thread_name_prefix='mailings-count') as pool:
            by_park = list(pool.map(one, park_ids))
        body = {
            'total': sum(int(row.get('count') or 0) for row in by_park),
            'by_park': by_park,
        }
        if any(row.get('skipped') for row in by_park):
            # Итог неполный, и форма его не покажет (у неё уже новый номер);
            # флаг — чтобы неполное число нельзя было принять за охват.
            body['superseded'] = True
        return jsonify(body)

    @section_route('/send', methods=('POST',), sending=True)
    def driver_mailings_send(requester_id, requester):
        payload = request.get_json(silent=True) or {}
        idempotency_key = str(payload.get('idempotency_key') or '').strip()
        if not idempotency_key:
            return jsonify({"error": "Пустой ключ отправки", "code": "NO_TOKEN"}), 400

        # Повторное нажатие: карточка с этим токеном уже есть — отдаём её как
        # есть и в кабинет не идём. Токен рождается один раз на попытку.
        with db._get_cursor() as cursor:
            existing = queries.find_mailing_by_key(cursor, idempotency_key)
        if existing:
            with db._get_cursor() as cursor:
                detail = queries.mailing_detail(cursor, existing['id'])
            # sent_total считаем и здесь: без него повтор рапортовал бы «ушло 0
            # водителей», и человек отправил бы заново — то есть защита от
            # двойной отправки сама бы к ней и подтолкнула.
            return jsonify({
                'status': detail.get('status'),
                'mailing_id': detail.get('id'),
                'repeated': True,
                'sent_total': _sent_total(detail),
                'targets': detail.get('targets') or [],
            })

        title = str(payload.get('title') or '').strip()
        message_kk = str(payload.get('message_kk') or '').strip()
        message_ru = str(payload.get('message_ru') or '').strip()
        if message_kk or message_ru:
            # Склейка двух языков живёт на сервере, чтобы кабинет и журнал видели
            # ровно один и тот же текст: собери его клиент — и «Повторить» из
            # журнала однажды разошлось бы с тем, что получил водитель.
            parts = [part for part in (message_kk, message_ru) if part]
            message = catalog.BILINGUAL_SEPARATOR.join(parts)
        else:
            message = str(payload.get('message') or '').strip()

        filters = catalog.normalize_filters(payload.get('filters'))
        park_rows = {row['park_id']: row for row in enabled_parks()}
        # dict.fromkeys, а не set: порядок диспетчерских виден человеку в окне
        # подтверждения, а дубль в списке означал бы два POST в один парк, то
        # есть две настоящие рассылки одним и тем же людям.
        park_ids = list(dict.fromkeys(
            str(value) for value in (payload.get('park_ids') or [])
            if str(value) in park_rows))

        if not title:
            return jsonify({"error": "Заголовок обязателен", "code": "NO_TITLE"}), 400
        if not message:
            return jsonify({"error": "Текст рассылки обязателен", "code": "NO_MESSAGE"}), 400
        if not park_ids:
            return jsonify({"error": "Выберите хотя бы одну диспетчерскую",
                            "code": "NO_PARKS"}), 400

        max_title = min([park_rows[p].get('max_title') or 120 for p in park_ids])
        max_message = min([park_rows[p].get('max_message') or 1500 for p in park_ids])
        if len(title) > max_title:
            return jsonify({"error": "Заголовок длиннее {} символов".format(max_title),
                            "code": "TITLE_TOO_LONG"}), 400
        if len(message) > max_message:
            return jsonify({"error": "Текст длиннее {} символов".format(max_message),
                            "code": "MESSAGE_TOO_LONG"}), 400

        client = make_client()

        # Охват на момент отправки (он попадёт в журнал и в отчёт) и снимок
        # журнала каждого парка (по нему потом узнаём свою рассылку) — ДО первой
        # отправки и параллельно. Пока диспетчерских было пять, это шло по
        # очереди внутри цикла отправки; с аккаунтом рассылок их до девяноста, и
        # четыре запроса подряд на парк растягивали отправку на две с лишним
        # минуты. Здесь нет ничего, что меняло бы кабинет, поэтому параллелить
        # безопасно — в отличие от самих отправок.
        #
        # Протухшую сессию пропускаем наверх отсюда, ДО карточки рассылки: иначе
        # в журнале осталась бы «неудачная рассылка», которую никто не начинал.
        #
        # Охват — из того же кэша, что и подсчёт в форме: человек только что
        # видел это число в окне подтверждения, и оно же ложится в журнал. Так
        # отправка «всем» не спрашивает кабинет о 89 парках второй раз подряд.
        # Снимок журнала — всегда свежий: по нему ищется id своей рассылки.
        filters_key = count_key(filters)

        def prepare(park_id):
            try:
                estimate = count_park(client, park_id, filters, filters_key)
            except FleetSessionExpired:
                raise
            except FleetError:
                estimate = None
            return park_id, estimate, client.journal_ids(park_id)

        estimates = {}
        snapshots = {}
        with ThreadPoolExecutor(max_workers=COUNT_WORKERS,
                                thread_name_prefix='mailings-prepare') as pool:
            for park_id, estimate, before_ids in pool.map(prepare, park_ids):
                estimates[park_id] = estimate
                snapshots[park_id] = before_ids

        with db._get_cursor() as cursor:
            mailing_id = queries.create_mailing(
                cursor,
                created_by=requester_id,
                created_by_name=(requester or {}).get('name'),
                title=title, message=message,
                message_kk=message_kk or None, message_ru=message_ru or None,
                filters=filters,
                recipients_estimate=sum(v for v in estimates.values() if v) or None,
                idempotency_key=idempotency_key,
            )
            for park_id in park_ids:
                queries.add_target(
                    cursor, mailing_id,
                    park_id=park_id,
                    park_name=park_rows[park_id].get('name'),
                    park_city=park_rows[park_id].get('city'),
                    recipients_estimate=estimates.get(park_id),
                )

        started = datetime.now(timezone.utc) - timedelta(seconds=30)
        started_iso = started.isoformat()

        def claim_fleet_id(park_id, before_ids):
            """Найти в журнале кабинета id только что отправленной рассылки.

            before_ids — снимок журнала ДО отправки: id, которого там не было, и
            есть наш. Это главный признак, потому что у только что созданной
            рассылки кабинет ещё не проставил время (проверено на живой отправке
            07.09.2026), и искать её по времени бесполезно.

            Окно «уже занятых» берём ШИРЕ окна поиска (started минус запас): если
            в этот же парк сегодня уже уходила рассылка с тем же заголовком, её id
            обязан попасть в занятые. Совпади окна — вторая отправка забрала бы
            id первой, и «Отозвать» ударил бы по чужой рассылке.
            """
            with db._get_cursor() as cursor:
                claimed = queries.claimed_fleet_ids(
                    cursor, park_id, since=started - CLAIM_LOOKBACK)
            return client.resolve_mailing_id(park_id, title, since_iso=started_iso,
                                             skip_ids=claimed, before_ids=before_ids)

        def link_sent(park_ids_sent):
            """Разыскать id уже ушедших рассылок — параллельно, после всех
            отправок. Ничего не кидает: рассылка ушла, и неудачный поиск id не
            имеет права сделать вид, что нет (resolve_mailing_id и так глушит
            ошибки кабинета, здесь страховка от всего остального)."""
            def one(park_id):
                try:
                    return park_id, claim_fleet_id(park_id, snapshots.get(park_id))
                except Exception:
                    logging.exception('Рассылки: поиск id в парке %s сорвался', park_id)
                    return park_id, None

            if not park_ids_sent:
                return
            with ThreadPoolExecutor(max_workers=SCAN_WORKERS,
                                    thread_name_prefix='mailings-link') as pool:
                found = list(pool.map(one, park_ids_sent))
            for park_id, fleet_id in found:
                if not fleet_id:
                    continue
                try:
                    with db._get_cursor() as cursor:
                        queries.link_target(cursor, mailing_id, park_id, fleet_id)
                except Exception:
                    logging.exception('Рассылки: не записали id рассылки в парке %s', park_id)

        # Отправляем по одной диспетчерской и после КАЖДОЙ пишем результат в базу.
        # Последовательно, а не пачкой: кабинет считает лимиты на аккаунт, и
        # одновременные отправки — верный способ получить отказ по темпу на
        # ровном месте. Один POST на парк — около полусекунды.
        #
        # id рассылки ищем уже ПОСЛЕ всех отправок и параллельно (link_sent):
        # пока ищем, следующие парки ждали бы зря. Отправленной цель отмечаем
        # сразу — от этой минуты кабинет отсчитывает окно отзыва.
        #
        # try/finally на весь цикл: без него исключение посреди отправки оставляло
        # бы карточку навсегда в статусе «Отправляется», а не дошедшие парки — в
        # «В очереди». Человек видел бы вечно идущую рассылку и отправил заново.
        # В finally же и поиск id: оборвись отправка на середине, уже ушедшие
        # рассылки всё равно должны получить id — иначе их не отозвать.
        sent_unlinked = []
        try:
            for park_id in park_ids:
                token = '{}-{}'.format(idempotency_key, park_id)
                # Снимок журнала, снятый до всех отправок, — по нему узнаём свою
                # рассылку. Не сняли — пустой набор, сопоставление пойдёт запасным
                # путём (по заголовку и времени).
                before_ids = snapshots.get(park_id) or set()
                try:
                    client.send_mailing(park_id, title=title, message=message,
                                        filters=filters, idempotency_token=token)
                except MailingRefused as error:
                    # Отказ кабинета — рассылка НЕ ушла, искать её в журнале
                    # незачем.
                    with db._get_cursor() as cursor:
                        queries.mark_target_failed(cursor, mailing_id, park_id,
                                                   error=str(error), error_code=error.code)
                    continue
                except FleetSessionExpired:
                    with db._get_cursor() as cursor:
                        queries.mark_target_failed(
                            cursor, mailing_id, park_id,
                            error='Связь с кабинетом прервалась',
                            error_code='session_expired')
                    raise
                except FleetError as error:
                    # А вот здесь рассылка МОГЛА уйти: обрыв на ответе, таймаут,
                    # 500 после доставки. Прежде чем записать отказ, ищем её в
                    # журнале кабинета — нашли, значит ушла, и записать «ошибку»
                    # было бы враньём, из-за которого её ещё и отозвать нельзя.
                    logging.warning('Рассылки: отправка в парк %s не удалась (%s)',
                                    park_id, error)
                    recovered = None
                    try:
                        recovered = claim_fleet_id(park_id, before_ids)
                    except FleetError:
                        recovered = None
                    with db._get_cursor() as cursor:
                        if recovered:
                            queries.mark_target_sent(cursor, mailing_id, park_id,
                                                     fleet_mailing_id=recovered)
                        else:
                            queries.mark_target_failed(cursor, mailing_id, park_id,
                                                       error='Кабинет ответил ошибкой',
                                                       error_code='fleet_error')
                    continue

                # Ушло. Отмечаем сразу; id для прочтений и отзыва разыщет
                # link_sent. Не найдёт — отправка всё равно записана: рассылка
                # у людей.
                with db._get_cursor() as cursor:
                    queries.mark_target_sent(cursor, mailing_id, park_id)
                sent_unlinked.append(park_id)
        finally:
            link_sent(sent_unlinked)
            with db._get_cursor() as cursor:
                # Сначала закрываем недошедшие цели, потом считаем сводный
                # статус: иначе прерванная отправка оставила бы половину строк
                # в «В очереди», а карточку — в «Отправляется», и человек не
                # понял бы, ушло ли хоть что-нибудь.
                queries.abandon_pending_targets(cursor, mailing_id)
                queries.finish_mailing(cursor, mailing_id)

        with db._get_cursor() as cursor:
            status = queries.finish_mailing(cursor, mailing_id)
            detail = queries.mailing_detail(cursor, mailing_id)

        return jsonify({
            'status': status,
            'mailing_id': mailing_id,
            'sent_total': _sent_total(detail),
            'targets': detail.get('targets') or [],
        })

    @section_route('/journal')
    def driver_mailings_journal(requester_id, requester):
        try:
            limit = min(int(request.args.get('limit') or 20), JOURNAL_MAX_LIMIT)
            offset = max(int(request.args.get('offset') or 0), 0)
        except (TypeError, ValueError):
            limit, offset = 20, 0
        with db._get_cursor() as cursor:
            items, total = queries.journal(cursor, limit=limit, offset=offset)
        return jsonify({'status': 'success', 'items': attach_read_stats(items), 'total': total})

    @section_route('/journal/<int:mailing_id>')
    def driver_mailings_journal_item(requester_id, requester, mailing_id):
        with db._get_cursor() as cursor:
            detail = queries.mailing_detail(cursor, mailing_id)
        if not detail:
            return jsonify({"error": "Рассылка не найдена"}), 404
        return jsonify({'status': 'success', 'item': attach_read_stats([detail])[0]})

    @section_route('/journal/<int:mailing_id>/revoke', methods=('POST',), sending=True)
    def driver_mailings_revoke(requester_id, requester, mailing_id):
        with db._get_cursor() as cursor:
            detail = queries.mailing_detail(cursor, mailing_id)
        if not detail:
            return jsonify({"error": "Рассылка не найдена"}), 404

        client = make_client()
        revoked = 0
        errors = []
        for target in detail.get('targets') or []:
            if target.get('status') != 'sent' or not target.get('fleet_mailing_id'):
                continue
            try:
                client.revoke_mailing(target['park_id'], target['fleet_mailing_id'])
            except FleetSessionExpired:
                raise
            except FleetError as error:
                # Чаще всего это «окно закрылось». Кабинет решает, отзывать или
                # нет, и его отказ по одной диспетчерской не отменяет отзыв в
                # остальных.
                logging.warning('Рассылки: отзыв в парке %s не прошёл (%s)',
                                target.get('park_id'), error)
                errors.append(target.get('park_name') or target.get('park_id'))
                continue
            with db._get_cursor() as cursor:
                queries.mark_target_revoked(cursor, mailing_id, target['park_id'])
            revoked += 1

        with db._get_cursor() as cursor:
            status = queries.finish_mailing(cursor, mailing_id)
        return jsonify({'status': status, 'revoked': revoked, 'failed': errors})

    # ── шаблоны ──────────────────────────────────────────────────────────────

    @section_route('/templates', methods=('GET', 'POST'))
    def driver_mailings_templates(requester_id, requester):
        if request.method == 'GET':
            with db._get_cursor() as cursor:
                return jsonify({'status': 'success', 'items': queries.templates(cursor)})

        if not access.can_manage_templates(requester):
            return jsonify({"error": "Шаблоны меняют те же, кто отправляет"}), 403
        payload = request.get_json(silent=True) or {}
        name = str(payload.get('name') or '').strip()
        if not name:
            return jsonify({"error": "У шаблона должно быть название"}), 400
        with db._get_cursor() as cursor:
            item = queries.create_template(
                cursor,
                name=name[:80],
                title=str(payload.get('title') or ''),
                message=str(payload.get('message') or ''),
                message_kk=str(payload.get('message_kk') or '') or None,
                message_ru=str(payload.get('message_ru') or '') or None,
                filters=catalog.normalize_filters(payload.get('filters')),
                park_ids=[str(value) for value in (payload.get('park_ids') or [])],
                created_by=requester_id,
                created_by_name=(requester or {}).get('name'),
            )
        return jsonify({'status': 'success', 'item': item}), 201

    @section_route('/templates/<int:template_id>', methods=('PATCH', 'DELETE'))
    def driver_mailings_template_item(requester_id, requester, template_id):
        if not access.can_manage_templates(requester):
            return jsonify({"error": "Шаблоны меняют те же, кто отправляет"}), 403
        if request.method == 'DELETE':
            with db._get_cursor() as cursor:
                removed = queries.delete_template(cursor, template_id)
            if not removed:
                return jsonify({"error": "Шаблон не найден"}), 404
            return jsonify({'status': 'success'})

        payload = request.get_json(silent=True) or {}
        fields = {}
        for key in ('name', 'title', 'message', 'message_kk', 'message_ru'):
            if key in payload:
                fields[key] = str(payload.get(key) or '')
        if 'filters' in payload:
            fields['filters'] = catalog.normalize_filters(payload.get('filters'))
        if 'park_ids' in payload:
            fields['park_ids'] = [str(value) for value in (payload.get('park_ids') or [])]
        with db._get_cursor() as cursor:
            item = queries.update_template(cursor, template_id, **fields)
        if not item:
            return jsonify({"error": "Шаблон не найден"}), 404
        return jsonify({'status': 'success', 'item': item})

    # ── фоновая проверка сбоев ───────────────────────────────────────────────

    def watch_alerts(now=None):
        """Одна проверка: спросить кабинет о свежих рассылках, где он ещё не
        сказал последнего слова, и сообщить подписчикам о новых сбоях.

        Кабинет спрашивает тот же attach_read_stats, что и журнал, — он же
        запоминает «в очереди / разослана» и помечает потерянное. Нет
        подписчиков — нет и походов в кабинет. Сеть никогда не идёт под
        открытым курсором: столбим в базе, шлём, записываем итог.
        """
        now = now or datetime.now(timezone.utc)
        since = now - ALERT_LOOKBACK
        if send_telegram is None:
            return {'subscribers': 0, 'alerts': 0}
        with db._get_cursor() as cursor:
            # Право на раздел — тем же правилом, что у ручек: отозвали допуск —
            # уведомления прекращаются сами, без ручной чистки подписки.
            subscribers = [person for person in queries.alert_subscribers(cursor)
                           if person['telegram_id']
                           and access.can_view_section(queries.access_context(cursor, person['id']))]
        if not subscribers:
            return {'subscribers': 0, 'alerts': 0}

        with db._get_cursor() as cursor:
            pending = queries.mailings_to_watch(cursor, since)
        if pending:
            attach_read_stats(pending)
        with db._get_cursor() as cursor:
            items = queries.mailings_for_alerts(cursor, since)

        alerts = 0
        for item in items:
            problems = alert_problems(item, now)
            if not problems:
                continue
            with db._get_cursor() as cursor:
                claimed = queries.claim_alerts(cursor, item['id'], [k for k in ALERT_KINDS if k in problems])
            if not claimed:
                continue
            text = alert_text(item, {kind: rows for kind, rows in problems.items() if kind in claimed})
            delivered = 0
            for person in subscribers:
                try:
                    if _telegram_delivered(send_telegram(person['telegram_id'], text)):
                        delivered += 1
                except Exception:  # noqa: BLE001 — сеть: следующему подписчику это не мешает
                    logging.warning('Рассылки: уведомление о сбое не ушло пользователю %s', person['id'])
            with db._get_cursor() as cursor:
                queries.note_alert_delivered(cursor, item['id'], claimed, delivered)
            logging.info('Рассылки: о сбое рассылки %s (%s) сообщено %s из %s',
                         item['id'], ', '.join(sorted(claimed)), delivered, len(subscribers))
            alerts += 1
        return {'subscribers': len(subscribers), 'alerts': alerts}

    bp.watch_alerts = watch_alerts
    return bp
