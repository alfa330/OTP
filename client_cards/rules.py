# -*- coding: utf-8 -*-
"""Правила «Карточки клиента». Чистая логика: ни базы, ни Flask, ни сети.

Здесь то, что должно быть верно при любом запросе и что проверяется без стенда:

* ключ номера — один на звонок, привязку и историю;
* ссылка на аккаунт Тез: вид (водитель / клиент) и ID берутся из адреса админки;
* состояние карточки считается из её отметок времени, а не хранится словом;
* когда алерт о росте обращений уходит руководителю, а когда — нет.
"""

import math
import re
from datetime import datetime, time as clock_time, timedelta
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from common.kz_phone import normalize_kz_phone

ALMATY = ZoneInfo('Asia/Almaty')


def now_almaty():
    """Наивное время Алматы — в таком виде оно лежит во всех таблицах раздела."""
    return datetime.now(ALMATY).replace(tzinfo=None)


def clean_text(value, limit):
    """Текст человека: без управляющих символов, с обрезкой. Переводы строк остаются."""
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', str(value or ''))
    return text.strip()[:limit]


# ─── Номер телефона ──────────────────────────────────────────────────────────

# Короче семи цифр — внутренний номер станции (оператор звонит коллеге): карточку
# по такому звонку не заводим. Длиннее пятнадцати — не номер (E.164).
PHONE_MIN_DIGITS = 7
PHONE_MAX_DIGITS = 15


def phone_key(raw):
    """Ключ номера: только цифры, казахстанский — в виде 77XXXXXXXXX.

    Один и тот же номер приходит по-разному: станция отдаёт «77012345678»,
    оператор набирает «8 701 234 56 78», в Тез он записан «+7701…». Ключ у всех
    трёх один — иначе привязка аккаунта к номеру не нашлась бы при следующем
    звонке. Зарубежный номер остаётся цифрами как есть. None — номера нет:
    внутренний, пустой или мусор.
    """
    digits = re.sub(r'\D', '', str(raw or ''))
    if not digits:
        return None
    kz = normalize_kz_phone(digits)
    if kz:
        return kz
    # Международный префикс «00» и наша «8» вместо «7» перед одиннадцатью цифрами.
    if digits.startswith('00'):
        digits = digits[2:]
    if len(digits) == 11 and digits[0] == '8':
        digits = '7' + digits[1:]
    if not PHONE_MIN_DIGITS <= len(digits) <= PHONE_MAX_DIGITS:
        return None
    return digits


def format_phone(key):
    """Ключ номера для глаз: «+7 701 234-56-78»; не наш формат — «+цифры»."""
    digits = re.sub(r'\D', '', str(key or ''))
    if not digits:
        return ''
    if len(digits) == 11 and digits[0] == '7':
        return '+7 %s %s-%s-%s' % (digits[1:4], digits[4:7], digits[7:9], digits[9:11])
    return '+' + digits


# ─── Аккаунт Тез ─────────────────────────────────────────────────────────────

KIND_DRIVER = 'driver'
KIND_CLIENT = 'client'
KINDS = (KIND_DRIVER, KIND_CLIENT)
KIND_LABELS = {KIND_DRIVER: 'Водитель', KIND_CLIENT: 'Клиент'}

# Аккаунта нет вовсе: звонивший не зарегистрирован в Тез (ошибся номером, спрашивает про
# регистрацию). Оператор отмечает это сам — «Аккаунта нет» (решение владельца 12.11.2026:
# без отметки такие карточки нельзя было сохранить, и они копились «не заполненными»).
# Это вид только самой карточки (client_cards.account_kind при пустом account_id): у
# аккаунтов и привязок такого вида не бывает, поэтому в KINDS его нет.
KIND_NONE = 'none'
NO_ACCOUNT_LABEL = 'Аккаунта нет'

# У водителей, клиентов и третьих лиц — свои причины обращений (владелец, 13.11.2026:
# «разделение по причинам обращений — Клиент/Водитель… собственную ветку для каждой», и
# следом: «в ветку Клиент, Водитель нужно добавить 3 лицо»). Ветка — признак причины
# (client_card_categories.audience); подтема берёт его у своей основной причины.
#
# Третье лицо — звонит не сам водитель и не сам клиент: родственник, очевидец, другая
# служба. Своего аккаунта в Тез у него нет, но звонить он может по чужому, поэтому его
# ветка подходит карточке всегда — и с выбранным аккаунтом, и с отметкой «Аккаунта нет».
#
# С выбранным аккаунтом карточке подходят причины его ветки и ветки «Третье лицо». Без
# аккаунта («Аккаунта нет») кто звонит, называет оператор — причина из любой ветки.
AUDIENCE_THIRD = 'third'
AUDIENCES = (KIND_DRIVER, KIND_CLIENT, AUDIENCE_THIRD)
AUDIENCE_LABELS = {KIND_DRIVER: 'Водитель', KIND_CLIENT: 'Клиент', AUDIENCE_THIRD: 'Третье лицо'}
# Столбцы и плитки отчёта «кто обращается» (владелец, 18.12.2026: «деление между клиентами, водителями и
# посторонним обращением»): по ветке причины заполненной карточки, как лист «Причины».
AUDIENCE_GROUP_LABELS = {KIND_DRIVER: 'Водители', KIND_CLIENT: 'Клиенты', AUDIENCE_THIRD: 'Третьи лица'}
AUDIENCE_DEFAULT = KIND_DRIVER


def normalize_audience(value):
    """Ветка причин из запроса: 'driver' | 'client' | 'third'. Не прислали — ветка водителей."""
    if value in (None, ''):
        return AUDIENCE_DEFAULT
    if value not in AUDIENCES:
        raise ValueError('Ветка причин указана неверно: нужен водитель, клиент или третье лицо')
    return value


def account_audiences(kind):
    """Ветки причин, подходящие аккаунту вида kind: его собственная и «Третье лицо»."""
    return (kind, AUDIENCE_THIRD) if kind in KINDS else None


def card_audiences(card):
    """Из каких веток карточке подходят причины (см. account_audiences).

    None — аккаунт ещё не выбран или отмечено «Аккаунта нет»: подходит любая ветка.
    """
    return account_audiences(card.get('account_kind')) if card.get('account_id') else None


# Ссылка на аккаунт в админке Тез. С 18.12.2026 — новая админка (владелец: прежние ссылки «неправильно
# работают», прислал примеры):
#   https://tez-admin.tezapp.org/#/show-driver?detail=driver%3A70001&view=overview     — водитель
#   https://tez-admin.tezapp.org/#/passengers?detail=passenger%3A300001&view=overview  — клиент (пассажир)
# Аккаунт задаёт параметр detail «вид:ID» в якоре; раздел перед «?» и view — только что открыто на экране.
# Ссылки прежней админки (владелец, 12.11.2026: admin.tezapp.org/admin/drivers/<id>, …/admin/clients/<id>)
# принимаем по-прежнему — номер аккаунта в них тот же, а такие ссылки остались в переписке, — но сами
# их больше не собираем.
TEZ_ADMIN_HOST = 'tez-admin.tezapp.org'
OLD_ADMIN_HOST = 'admin.tezapp.org'
ADMIN_HOSTS = (TEZ_ADMIN_HOST, OLD_ADMIN_HOST)
DEFAULT_ADMIN_URL = 'https://' + TEZ_ADMIN_HOST
_KIND_PAGES = {KIND_DRIVER: ('show-driver', 'driver'), KIND_CLIENT: ('passengers', 'passenger')}
_DETAIL_KINDS = {prefix: kind for kind, (_page, prefix) in _KIND_PAGES.items()}
_DETAIL = re.compile(r'^(driver|passenger):(\d{1,12})$', re.IGNORECASE)
_OLD_LINK_SECTIONS = {'drivers': KIND_DRIVER, 'clients': KIND_CLIENT}
_OLD_LINK_PATH = re.compile(r'^/admin/(drivers|clients)/(\d{1,12})(?:[/?#]|$)')
LINK_MAX_LENGTH = 500


class LinkError(ValueError):
    """Ссылка не ведёт на аккаунт Тез. Текст — для оператора."""


def admin_base(value=None):
    """Адрес админки для ссылок (TEZ_ADMIN_URL) без «/» на конце; пусто — новая админка.

    Адрес прежней админки отсюда не берём: новые ссылки по нему не откроются, а в окружении
    он мог остаться с тех пор, как ссылки вели туда.
    """
    base = str(value or '').strip().rstrip('/')
    if base and '://' not in base:
        base = 'https://' + base
    host = (urlsplit(base).hostname or '').lower() if base else ''
    return base if host and host != OLD_ADMIN_HOST else DEFAULT_ADMIN_URL


def account_url(kind, tez_id, base=DEFAULT_ADMIN_URL):
    """Адрес аккаунта в админке Тез, вкладка «Обзор»: водитель — его карточка, клиент — пассажир."""
    page = _KIND_PAGES.get(kind)
    if not page or not tez_id:
        return None
    return '%s/#/%s?detail=%s%%3A%d&view=overview' % (admin_base(base), page[0], page[1], int(tez_id))


LINK_EXAMPLE = account_url(KIND_DRIVER, 12345)


def _detail_account(fragment):
    """Аккаунт из якоря новой админки: «/show-driver?detail=driver%3A70001&view=overview» → ('driver', 70001)."""
    values = parse_qs(str(fragment or '').partition('?')[2]).get('detail') or ['']
    found = _DETAIL.match(values[0].strip())
    return (_DETAIL_KINDS[found.group(1).lower()], int(found.group(2))) if found else None


def parse_account_link(text, hosts=ADMIN_HOSTS):
    """Ссылка из админки Тез → (вид, ID). LinkError — это не ссылка на аккаунт.

    Оператор копирует адрес из строки браузера, поэтому принимаем его как есть: с любой
    вкладкой (view) и параметрами, без «https://»; ссылку прежней админки — с «/edit»,
    параметрами и якорем. Чужой сайт и чужой раздел админки не принимаем: ID без вида
    аккаунта ничего не значит, а закрепить за номером можно только то, что потом откроется.
    """
    raw = str(text or '').strip()
    if not raw:
        raise LinkError('Вставьте ссылку на аккаунт из админки Тез')
    if len(raw) > LINK_MAX_LENGTH or re.search(r'\s', raw):
        raise LinkError('Это не похоже на ссылку. Пример: %s' % LINK_EXAMPLE)
    parts = urlsplit(raw if '://' in raw else 'https://' + raw)
    host = (parts.hostname or '').lower()
    allowed = {str(item).lower() for item in hosts}
    if parts.scheme not in ('http', 'https') or host not in allowed:
        raise LinkError('Нужна ссылка из админки Тез. Пример: %s' % LINK_EXAMPLE)
    account = _detail_account(parts.fragment)
    if account is None:
        match = _OLD_LINK_PATH.match(parts.path or '')
        account = (_OLD_LINK_SECTIONS[match.group(1)], int(match.group(2))) if match else None
    if account is None or account[1] <= 0:
        raise LinkError('Откройте аккаунт водителя или клиента в админке Тез и скопируйте '
                        'адрес страницы. Пример: %s' % LINK_EXAMPLE)
    return account


# Статус аккаунта в ответе TEZ APP (accounts/lookup, их задача TT-2989): код — для логики,
# подпись «как в админке» приходит рядом готовой (status_text). Наш список подписей —
# запасной, на случай пустой подписи. Тон — что оператору надо заметить сразу: красным
# то, с чем человек в Тез работать не может, жёлтым — может не полностью или ждёт
# проверки. «Проверен» и «Активен» — без тона: норма не подсвечивается. Незнакомый код
# тоже без тона, а подписью — что прислали.
ACCOUNT_STATUS_DELETED = 'deleted'
ACCOUNT_STATUS_LABELS = {
    ACCOUNT_STATUS_DELETED: 'Удалён', 'blocked': 'Заблокирован',
    'active': 'Активен', 'verified': 'Проверен',
    'waiting_verification': 'Ожидает проверки', 'new': 'Новый',
    'incomplete_profile': 'Профиль не заполнен', 'profile_in_edit': 'Профиль на правке',
    'car_photos_expired': 'Фото авто устарели', 'rejected': 'Отклонён',
    'rejected_by_iin': 'Отклонён по ИИН', 'active_limited': 'Допущен с ограничениями',
}
TONE_RED, TONE_AMBER, TONE_PLAIN = 'red', 'amber', 'slate'
_ACCOUNT_STATUS_TONES = {
    ACCOUNT_STATUS_DELETED: TONE_RED, 'blocked': TONE_RED, 'rejected': TONE_RED, 'rejected_by_iin': TONE_RED,
    'waiting_verification': TONE_AMBER, 'new': TONE_AMBER, 'incomplete_profile': TONE_AMBER,
    'profile_in_edit': TONE_AMBER, 'car_photos_expired': TONE_AMBER, 'active_limited': TONE_AMBER,
}


def account_status_label(status, text=None):
    """Подпись статуса для оператора: от TEZ APP, иначе наша по коду, иначе сам код."""
    return clean_text(text, 120) or ACCOUNT_STATUS_LABELS.get(status) or clean_text(status, 64) or None


def account_status_tone(status):
    return _ACCOUNT_STATUS_TONES.get(status, TONE_PLAIN)


# Казахстанский мобильный: 7 + код оператора + семь цифр. TEZ APP ищет аккаунты только по
# таким номерам, на остальные отвечает 400 (городской, зарубежный). Список кодов — чтобы
# заметить отказ по номеру, который TEZ APP принять должен был: это уже не «номер не тот»,
# а разошедшийся договор. Запрос в TEZ APP от этого списка не зависит.
_KZ_MOBILE = re.compile(r'7(70\d|747|75[01]|76[0-4]|77[1-8])\d{7}')


def is_kz_mobile(key):
    return bool(_KZ_MOBILE.fullmatch(str(key or '')))


# ─── Карточка звонка ─────────────────────────────────────────────────────────

DIRECTION_IN = 'in'
DIRECTION_OUT = 'out'
DIRECTIONS = (DIRECTION_IN, DIRECTION_OUT)
# Обращение по переписке «Чатов Тез» (владелец, 18.12.2026: «так же как у линии нужно что бы по номеру
# подтягивалась карточка с возможностью создавать запросы»): карточку заводит открытый оператором чат,
# не звонок. Ключ — 'chat:<аккаунт>:<канал>:<чат>:<момент>' в call_key; звонковых отметок у неё нет.
# Это не третье направление фильтров: клиент написал сам — обращение входящее (причины входящих, запрос
# с направлением 'in', фильтр «Входящие» — см. inbound_directions), а DIRECTIONS остаются значениями
# фильтра «Входящие / Исходящие».
DIRECTION_CHAT = 'chat'
# Направления звонка: только их принимает телефон (/phone/calls) — карточку чата заводит чат.
CALL_DIRECTIONS = DIRECTIONS
DIRECTION_LABELS = {DIRECTION_IN: 'Входящий', DIRECTION_OUT: 'Исходящий', DIRECTION_CHAT: 'Чат'}
CHAT_KEY_PREFIX = 'chat:'
CHAT_KEY_LIMIT = 120
# Направление звонка (владелец, 18.12.2026: «такой же вид запросов только для исход направления и отдельный
# отчёт по ним», затем «без какого либо переключения, а просто пометка что это исход, так же фильтры нужные»).
# У исходящих звонков своё дерево причин; пока оно пустое, карточка исходящего звонка берёт причины входящих.
# Запрос помнит направление звонка своей карточки (у запроса из чата Тез — входящий): в списках он с пометкой
# «Исход», а списки, журнал, «Аналитика» и отчёты отбирают направление фильтром «Входящие / Исходящие».
DIRECTION_TITLES = {DIRECTION_IN: 'Входящие', DIRECTION_OUT: 'Исходящие'}


def normalize_direction(value):
    """Направление из адреса или формы: 'in' | 'out'; другое или пусто — None (оба вместе)."""
    text = str(value or '').strip().lower()
    return text if text in DIRECTIONS else None


def inbound_directions(direction):
    """Какие виды карточек отбирает фильтр направления: «Входящие» — входящие звонки и обращения из чатов
    (клиент обратился сам), «Исходящие» — исходящие звонки."""
    return (DIRECTION_IN, DIRECTION_CHAT) if direction == DIRECTION_IN else (direction,)


def request_direction(card_direction):
    """Направление запроса по виду его карточки: исходящий звонок — 'out', остальное (входящий звонок,
    переписка) — 'in'."""
    return DIRECTION_OUT if card_direction == DIRECTION_OUT else DIRECTION_IN


# Канал обращения (владелец, 18.12.2026: «так же чаты/линия отдельно»): линия — звонки, входящие и исходящие;
# чаты — переписки (карточка DIRECTION_CHAT: «Чаты Тез» в WhatsApp и чат Тез по API партнёра). Фильтр «Линия /
# Чаты» отчёта — рядом с «Входящие / Исходящие»; без него — оба канала вместе. Запрос — в канале своей карточки,
# запрос из чата Тез по API партнёра — в чатах.
CHANNEL_LINE = 'line'
CHANNEL_CHAT = 'chat'
CHANNELS = (CHANNEL_LINE, CHANNEL_CHAT)
CHANNEL_LABELS = {CHANNEL_LINE: 'Линия', CHANNEL_CHAT: 'Чаты'}


def normalize_channel(value):
    """Канал из адреса: 'line' | 'chat'; другое или пусто — None (оба вместе)."""
    text = str(value or '').strip().lower()
    return text if text in CHANNELS else None


def channel_directions(channel):
    """Виды карточек канала: линия — звонки, чаты — переписки."""
    return CALL_DIRECTIONS if channel == CHANNEL_LINE else (DIRECTION_CHAT,)


# Хранятся три состояния; остальное считается из отметок времени (card_state).
STATUS_OPEN = 'open'    # звонок идёт или карточка ждёт заполнения
STATUS_DONE = 'done'    # заполнена
STATUS_VOID = 'void'    # звонок не состоялся — в отчёты и историю не идёт
STATUSES = (STATUS_OPEN, STATUS_DONE, STATUS_VOID)

STATE_RINGING = 'ringing'   # звонит, ещё не ответили
STATE_TALKING = 'talking'   # разговор
STATE_WRAPUP = 'wrapup'     # постобработка: время на заполнение ещё идёт
STATE_OVERDUE = 'overdue'   # не заполнена за время постобработки
STATE_DONE = 'done'
STATE_VOID = 'void'
STATE_CHAT = 'chat'         # обращение по переписке ещё не сохранено
STATE_LABELS = {
    STATE_RINGING: 'Звонок', STATE_TALKING: 'Разговор', STATE_WRAPUP: 'Постобработка',
    STATE_OVERDUE: 'Не заполнена', STATE_DONE: 'Заполнена', STATE_VOID: 'Не состоялся',
    STATE_CHAT: 'Переписка',
}

# Телефон мог не донести конец звонка (упал, пропала сеть). Звонок дольше этого
# считаем законченным — карточка не должна вечно числиться «в разговоре».
CALL_MAX_HOURS = 4

COMMENT_LIMIT = 4000
TOPICS_LIMIT = 5


def wrapup_deadline(card):
    """До какого момента идёт постобработка. None — звонок ещё не кончился."""
    ended = card.get('ended_at')
    if not ended:
        return None
    return ended + timedelta(seconds=int(card.get('wrapup_sec') or 0))


def card_state(card, now):
    """Что с карточкой сейчас — по её отметкам времени."""
    status = card.get('status')
    if status == STATUS_VOID:
        return STATE_VOID
    if status == STATUS_DONE:
        return STATE_DONE
    if card.get('direction') == DIRECTION_CHAT:
        # У переписки нет гудков, разговора и постобработки: она идёт, пока оператор не сохранит.
        return STATE_CHAT
    if not card.get('ended_at'):
        started = card.get('created_at')
        if started and now - started > timedelta(hours=CALL_MAX_HOURS):
            return STATE_OVERDUE
        return STATE_TALKING if card.get('answered_at') else STATE_RINGING
    return STATE_WRAPUP if now < wrapup_deadline(card) else STATE_OVERDUE


def is_untouched(card):
    """Оператор ничего не записал: ни причины, ни комментария.

    Выбранный аккаунт записью не считается: его выбирают ещё на гудках (а единственный
    привязанный подставляется сам) — до того, как стало ясно, состоится ли разговор.
    """
    return not (card.get('topics') or str(card.get('comment') or '').strip())


def chat_key_prefix(chat_key):
    """Начало call_key всех карточек одного чата: 'chat:<ключ чата>:'. None — ключа нет."""
    key = clean_text(chat_key, CHAT_KEY_LIMIT)
    return f'{CHAT_KEY_PREFIX}{key}:' if key else None


def void_on_end(card):
    """Звонок кончился без разговора, и в карточке пусто — она не состоялась.

    Непринятый входящий и недозвон не должны висеть «не заполненными» и попадать в
    отчёт по причинам. Если оператор успел что-то записать (скажем, «не дозвонился,
    перезвонить»), карточка остаётся — это его запись.
    """
    return not card.get('answered_at') and is_untouched(card)


def has_no_account(card):
    """Оператор отметил, что у звонившего нет аккаунта в Тез (см. KIND_NONE)."""
    return not card.get('account_id') and card.get('account_kind') == KIND_NONE


def completion_error(card):
    """Чего не хватает, чтобы сохранить карточку. None — можно сохранять.

    Порядок тот же, что на экране: сначала аккаунт, потом причина (задача #335,
    п. 2–3: без аккаунта оператор не продолжает, причины выбираются после него).
    Аккаунта может не быть вовсе — тогда оператор отмечает это сам («Аккаунта нет»),
    и карточка сохраняется без него; молча, без отметки, — нельзя.
    """
    if not card.get('account_id') and not has_no_account(card):
        return 'Выберите аккаунт, вставьте ссылку на него или отметьте «Аккаунта нет»'
    if not card.get('topics'):
        return 'Выберите причину обращения'
    return None


def call_end(card, now):
    """Когда кончился звонок карточки. None — он ещё идёт.

    Телефон мог не донести конец звонка (упал, пропала сеть) — тогда концом считается
    предел длины звонка (CALL_MAX_HOURS), как только он прошёл: карточка не числится
    «в разговоре» вечно (см. card_state), и её запись можно искать.
    """
    if card.get('ended_at'):
        return card['ended_at']
    started = card.get('created_at')
    limit = started + timedelta(hours=CALL_MAX_HOURS) if started else None
    return limit if limit and now > limit else None


def record_problem(card, now):
    """Почему у карточки нет записи разговора. None — запись у АТС должна быть.

    Запись появляется после конца разговора: пока звонок идёт, её ещё нет, а у звонка
    без ответа не бывает вовсе.
    """
    if card.get('direction') == DIRECTION_CHAT:
        # Обращение по переписке: звонка у АТС нет, а поиск по номеру и времени нашёл бы чужой.
        return 'Обращение по переписке — записи разговора нет'
    if card.get('status') == STATUS_VOID or not card.get('answered_at'):
        return 'Разговора не было — записи нет'
    if call_end(card, now) is None:
        return 'Запись появится, когда звонок закончится'
    return None


# ─── Дерево причин ───────────────────────────────────────────────────────────
#
# Причины — дерево (владелец, 13.11.2026): основная причина («Запрос», «Консультация»,
# «Жалоба», «Предложение») → подтема 1-го уровня («Проблема с заказом») → подтема 2-го
# уровня («Не может завершить заказ») → и глубже, если отделу понадобится. Оператор
# выбирает самый глубокий уровень своей ветки.
#
# В карточке причина хранится парой: основная причина (category_id) и выбранная подтема
# ЛЮБОГО уровня (subcategory_id; пусто — выбрана сама основная причина, у которой подтем
# нет). Промежуточные уровни восстанавливаются по справочнику — category_path.
#
# Потолок глубины — чтобы дерево оставалось деревом: в окне карточки шириной с телефон
# шестой уровень отступов уже не читается. Понадобится глубже — меняется это число.
CATEGORY_MAX_DEPTH = 5


def category_path(index, node_id):
    """Путь от основной причины до узла: [id основной, …, id узла].

    index — {id: {'parent_id', …}}. None — узла нет или цепочка родителей оборвана.
    """
    path, seen = [], set()
    current = node_id
    while current is not None:
        node = index.get(current)
        if node is None or current in seen:
            return None
        seen.add(current)
        path.append(current)
        current = node.get('parent_id')
    path.reverse()
    return path


def category_children(index):
    """{id родителя (None — основные причины): [id подтем]} — одним проходом по справочнику."""
    children = {}
    for node_id, node in index.items():
        children.setdefault(node.get('parent_id'), []).append(node_id)
    return children


def category_subtree(index, node_id, children=None):
    """Сам узел и все его подтемы любого уровня — множеством id."""
    children = children if children is not None else category_children(index)
    result, stack = set(), [node_id]
    while stack:
        current = stack.pop()
        if current in result:
            continue
        result.add(current)
        stack.extend(children.get(current, ()))
    return result


def category_titles(index, node_id):
    """Названия по пути от основной причины до узла: ['Запрос', 'Проблема с заказом', …]."""
    path = category_path(index, node_id) or [node_id]
    return [str((index.get(item) or {}).get('title') or 'Причина %s' % item) for item in path]


PATH_SEPARATOR = ' → '
# Длина причины в запросе: client_card_requests.topic_title VARCHAR(400).
REQUEST_TOPIC_LIMIT = 400


def topic_path_text(titles, limit=REQUEST_TOPIC_LIMIT):
    """Причина одной строкой по пути: «Запрос → Проблема с заказом → Не может завершить заказ».

    Не влезает в limit — уходят верхние уровни: самое точное название стоит в конце пути.
    """
    parts = [str(title) for title in titles or () if title]
    text = PATH_SEPARATOR.join(parts)
    while len(text) > limit and len(parts) > 1:
        parts = parts[1:]
        text = '…' + PATH_SEPARATOR + PATH_SEPARATOR.join(parts)
    return text[:limit]


def split_topic_path(text):
    """Причина строкой («Запрос → L2 (ООЗ) → Финансовые запросы») → названия уровней.
    Срезанные сверху уровни («… → …», topic_path_text) не возвращаются."""
    return [part.strip() for part in str(text or '').split(PATH_SEPARATOR) if part.strip() and part.strip() != '…']


def registry_topic(titles, type_title=None, destination_title=None, truncated=False):
    """Отдел, категория и тематика запроса — колонки реестра (владелец, 18.12.2026, отчёт для главы ООЗ:
    «айди вод/пасс, категория, тематика»; затем: «отдел по ветке причины… в один столбец Финансовые
    запросы, рядом в другом столбце подтема Вопросы по стоимости заказа»). (отдел, категория, тематика).

    titles — уровни причины от основной. Дерево запросов Тез КЦ: основная причина → отдел → категория →
    подтема: «Запрос в другие отделы → L2 (ООЗ) → Финансовые запросы → Вопросы по стоимости заказа».
    Отдел — отдел-получатель запроса, а без него — второй уровень; категория — третий уровень, а если
    отдел завёл тип запроса — тип; тематика — подтема (четвёртый уровень и глубже). Причина в один
    уровень — сама тематика. Путь, срезанный сверху (truncated, topic_path_text), по уровням не
    разложить: тематика — последний уровень, категория — уровень над ним."""
    parts = [str(title).strip() for title in titles or () if str(title or '').strip()]
    if truncated or len(parts) < 2:
        return (destination_title or '', type_title or (parts[-2] if len(parts) > 1 else ''), parts[-1] if parts else '')
    department = destination_title or parts[1]
    rest = parts[2:]
    if type_title:
        # Тип — категория отдела; уровни ниже отдела, кроме совпадающего с типом, — тематика.
        return department, type_title, PATH_SEPARATOR.join(part for part in rest if part != type_title)
    return department, (rest[0] if rest else ''), PATH_SEPARATOR.join(rest[1:])


# Отчёты вкладки «Отчёт» (владелец, 17–18.12.2026): «Обращения»; «Тематика по городам» и «Ошибки в
# категориях» — для главы Тез КЦ; «Реестр запросов» — для главы ООЗ.
REPORT_CARDS, REPORT_CITIES, REPORT_REGISTRY, REPORT_CORRECTIONS = 'cards', 'cities', 'registry', 'corrections'
REPORT_VIEWS = (REPORT_CARDS, REPORT_CITIES, REPORT_REGISTRY, REPORT_CORRECTIONS)


def report_views(manage, registry):
    """Какие отчёты человеку открыты: руководителю отдела — все (реестр — если ему открыты запросы
    отдела); тем, кто ведёт запросы, но не руководит (глава ООЗ), — один реестр."""
    if manage:
        return [view for view in REPORT_VIEWS if registry or view != REPORT_REGISTRY]
    return [REPORT_REGISTRY] if registry else []


# Реестр запросов за период — не больше стольких строк: месяц Тез КЦ — сотни запросов, год — тысячи.
REGISTRY_LIMIT = 5000
# «Список обращений» выгрузки отчёта — не больше стольких строк: месяц Тез КЦ — несколько тысяч обращений.
REPORT_LIST_LIMIT = 20000


def _pivot_city_rank(city):
    """Порядок столбцов сводной: города, потом «Город не указан» (''), последним — «Аккаунта нет»."""
    return 2 if city == NO_ACCOUNT_LABEL else (1 if not city else 0)


def city_pivot(rows, index, *, roots):
    """Сводная «тема × город» листа «Темы по городам» (владелец, 18.12.2026, по образцу его таблицы
    «Типы обращений» / «Тематика обращений»): [(id причины, id обращения или запроса, город)] →
    ({ветка «кто обращается»: {cities, rows, totals, total}}, сколько строк без причины в справочнике).

    roots=True — строка на основную причину: обращение с двумя её подтемами считается у неё один раз;
    roots=False — строка на саму выбранную причину (тематика запроса). Строки и города — по убыванию;
    «Город не указан» ('') и «Аккаунта нет» — после городов. totals и total — разные обращения: с двумя
    основными причинами обращение входит в строки обеих, а в итог — один раз."""
    cells, people, unknown = {}, {}, set()
    for node, item, city in rows:
        path = category_path(index, node) if node is not None else None
        if not path:
            unknown.add(item)
            continue
        audience = index[path[0]].get('audience') or AUDIENCE_DEFAULT
        key, city = (path[0] if roots else path[-1]), city or ''
        cells.setdefault(audience, {}).setdefault(key, {}).setdefault(city, set()).add(item)
        people.setdefault(audience, {}).setdefault(city, set()).add(item)
    blocks = {}
    for audience, by_key in cells.items():
        totals = {city: len(items) for city, items in people[audience].items()}
        cities = sorted(totals, key=lambda city: (_pivot_city_rank(city), -totals[city], city))
        block_rows = [{'id': key, 'title': index[key].get('title') or '',
                       'cities': {city: len(items) for city, items in by_city.items()},
                       'total': len(set().union(*by_city.values()))} for key, by_city in by_key.items()]
        # Одинаковые названия в разных ветках («Другое») — с родителем: строки сводной не путаются.
        repeated = {title for title in [row['title'] for row in block_rows]
                    if [row['title'] for row in block_rows].count(title) > 1}
        for row in block_rows:
            parent = index[row['id']].get('parent_id')
            if row['title'] in repeated and parent in index:
                row['title'] = (index[parent].get('title') or '') + PATH_SEPARATOR + row['title']
        block_rows.sort(key=lambda row: (-row['total'], row['title'], row['id']))
        blocks[audience] = {'cities': cities, 'rows': block_rows, 'totals': totals,
                            'total': len(set().union(*people[audience].values()))}
    return blocks, len(unknown)
NO_ACCOUNT_KIND_LABEL = 'Без аккаунта'


def registry_row(request, account=None, labels=None, admin_url=None):
    """Строка «Реестра запросов» (владелец, 18.12.2026, для главы ООЗ) — в его порядке колонок:
    кто обратился и его ID в Тез, отдел, категория и тематика (registry_topic по причине запроса),
    имя, телефон, номер заказа, ответственный, оператор, итог, когда закрыт — дата и время отдельно,
    описание оператора, статус и номер запроса, город, дата и время создания — отдельно.
    Направление звонка — пометкой «Исход» (18.12.2026), источник — «Звонок» или «Чат Тез»."""
    account = account or {}
    kind = account.get('kind')
    title = str(request.get('topic_title') or '').strip()
    department, category, topic = registry_topic(split_topic_path(title), request.get('type_title'),
                                                 request.get('destination_title'), truncated=title.startswith('…'))
    created = request.get('created_at')
    tez_id = account.get('tez_id')
    closed = request.get('stage') in REQUEST_STAGES_CLOSED
    closed_at = request.get('resolved_at') if closed else None
    return {
        'id': int(request['id']),
        'kind': kind,
        'kind_label': KIND_LABELS.get(kind) or NO_ACCOUNT_KIND_LABEL,
        'tez_id': int(tez_id) if tez_id is not None else None,
        'account_url': account_url(kind, tez_id, admin_url or DEFAULT_ADMIN_URL) if kind and tez_id else None,
        'department': department,
        'category': category,
        'topic': topic,
        'body': request.get('body') or '',
        'stage': request.get('stage'),
        'stage_label': stage_label(request.get('stage'), labels),
        'city': request.get('city') or account.get('city') or '',
        'created_at': created,
        'date': created.date() if created else None,
        'time': created.time().replace(second=0, microsecond=0) if created else None,
        'name': account.get('full_name') or '',
        'phone': format_phone(request.get('phone')) or (request.get('phone') or ''),
        'order_number': request.get('order_number') or '',
        # Ответственный; у закрытого без него — кто закрыл (до 18.12.2026 закрытый сразу из «Нового» оставался
        # без ответственного, см. ClientCardsService._stage_fields).
        'assignee': request.get('assignee_name') or (request.get('resolved_by_name') if closed else '') or '',
        'author': request.get('created_by_name') or '',
        'resolution': request.get('resolution') or '',
        'closed_date': closed_at.date() if closed_at else None,
        'closed_time': closed_at.time().replace(second=0, microsecond=0) if closed_at else None,
        'direction': request.get('direction') or DIRECTION_IN,
        'source': request.get('source') or SOURCE_CARD,
        # Вид карточки запроса: из переписки «Чатов Тез» — источник «WhatsApp» (source_label).
        'card_direction': request.get('card_direction'),
    }


# «Тематика по городам» (18.12.2026): тон ячейки — сколько обращений, четыре ступени одного цвета: чем
# больше, тем темнее, самая тёмная — числа рядом с самым большим в таблице. Ступени — по корню из доли от
# самого большого числа: иначе одно большое число оставило бы всю таблицу в самой светлой ступени. Доля
# от обращений города тону не подходит: в городе с тремя звонками один звонок — уже треть, и ячейка
# с единицей выглядела бы главным очагом. Те же ступени — на экране (cardRules.heatLevel).
HEAT_LEVELS = 4


def heat_level(count, max_count):
    """Ступень тона ячейки 1–4 по count от самого большого числа таблицы; 0 — тона нет."""
    if not count or not max_count or count <= 0:
        return 0
    ratio = min(1.0, float(count) / float(max_count))
    return max(1, min(HEAT_LEVELS, int(math.ceil(HEAT_LEVELS * math.sqrt(ratio) - 1e-9))))


def corrections_details(items):
    """По строкам исправлений («Ошибки в категориях»): самая частая ошибка каждого оператора и кто
    ошибался в каждой паре. ({id оператора: {from_title, to_title, count}},
    {(было, стало): [{operator_id, name, count}]}). Строки идут от свежих к старым, поэтому при
    равенстве счёта выигрывает ошибка, которую сделали последней."""
    by_operator, by_pair, names = {}, {}, {}
    for item in items or ():
        pair = (item.get('from_title') or '', item.get('to_title') or '')
        operator = item.get('operator_id')
        names.setdefault(operator, item.get('operator_name') or '')
        counts = by_operator.setdefault(operator, {})
        counts[pair] = counts.get(pair, 0) + 1
        people = by_pair.setdefault(pair, {})
        people[operator] = people.get(operator, 0) + 1
    top = {}
    for operator, counts in by_operator.items():
        pair, count = max(counts.items(), key=lambda entry: entry[1])
        top[operator] = {'from_title': pair[0], 'to_title': pair[1], 'count': count}
    who = {pair: sorted(({'operator_id': operator, 'name': names.get(operator) or '', 'count': count}
                         for operator, count in people.items()), key=lambda entry: (-entry['count'], entry['name']))
           for pair, people in by_pair.items()}
    return top, who


def topic_diff(from_title, to_title):
    """Что именно исправили в причине (отчёт «Ошибки в категориях»): (общее начало пути,
    что выбрал оператор после него, на что исправили). «Запрос → L2 (ООЗ) → Изменение статуса
    заказа → Завершение заказа» и «… → Отмена заказа» → (['Запрос', 'L2 (ООЗ)', 'Изменение
    статуса заказа'], ['Завершение заказа'], ['Отмена заказа']). Последний уровень в общее
    начало не уходит никогда: без него не видно, что было выбрано."""
    before, after = split_topic_path(from_title), split_topic_path(to_title)
    common = 0
    while common < min(len(before), len(after)) - 1 and before[common] == after[common]:
        common += 1
    return before[:common], before[common:], after[common:]


def rollup_people(rows, index):
    """[(id выбранной причины, человек)] → {id узла: множество людей} по всем уровням.

    Человек, обратившийся по подтеме, считается и у каждого её предка — по одному разу,
    сколько бы подтем этой ветки он ни назвал. Отсюда и число «по причине целиком»: это
    разные люди на всю ветку, а не сумма её подтем.
    """
    people, paths = {}, {}
    for node_id, person in rows:
        path = paths.get(node_id)
        if path is None:
            path = paths[node_id] = category_path(index, node_id) or [node_id]
        for item in path:
            people.setdefault(item, set()).add(person)
    return people


_AUDIENCE_PICKED = {KIND_DRIVER: 'выбран водитель', KIND_CLIENT: 'выбран клиент'}


def topics_of_audiences(topics, tree, audiences):
    """Причины карточки из веток audiences: [(category_id, subcategory_id | None)].

    Остальные — из чужой ветки: аккаунт карточки сменили с водителя на клиента (или
    наоборот), и прежние причины ему больше не подходят.
    """
    return [(topic['category_id'], topic.get('subcategory_id')) for topic in topics or ()
            if (tree.get(topic['category_id']) or {}).get('audience') in audiences]


def normalize_topics(raw, tree, audiences=None):
    """Выбранные причины → [(category_id, subcategory_id | None)] без повторов.

    tree — {id: {'parent_id', 'is_active', 'has_children', 'audience'}}: справочник отдела.
    category_id — основная причина, subcategory_id — выбранная подтема любого уровня.
    audiences — из каких веток карточке подходят причины (card_audiences); None — из любых.
    ValueError — причины нет в справочнике, она (или уровень над ней) скрыта, она из
    чужой ветки, подтема не из этой ветки или у выбранного узла есть видимые подтемы:
    выбирается самый глубокий уровень. Скрытую причину нельзя выбрать заново, но в
    старой карточке она остаётся.
    """
    result, seen = [], set()
    for item in raw or ():
        try:
            category_id = int((item or {}).get('category_id'))
            sub_raw = (item or {}).get('subcategory_id')
            subcategory_id = int(sub_raw) if sub_raw not in (None, '') else None
        except (TypeError, ValueError, AttributeError):
            raise ValueError('Причина обращения указана неверно')
        category = tree.get(category_id)
        if not category or category.get('parent_id') is not None or not category.get('is_active'):
            raise ValueError('Такой причины нет в справочнике — обновите карточку')
        if audiences and category.get('audience') not in audiences:
            raise ValueError('В карточке %s — причина из ветки «%s» сюда не подходит'
                             % (_AUDIENCE_PICKED[audiences[0]], AUDIENCE_LABELS.get(category.get('audience'), '?')))
        if subcategory_id is None:
            if category.get('has_children'):
                raise ValueError('У этой причины есть подтемы — выберите одну из них')
        else:
            branch = category_path(tree, subcategory_id)
            if (not branch or len(branch) < 2 or branch[0] != category_id
                    or not all(tree[node_id].get('is_active') for node_id in branch)):
                raise ValueError('Такой подтемы нет в справочнике — обновите карточку')
            if tree[subcategory_id].get('has_children'):
                raise ValueError('У этой подтемы есть свои подтемы — выберите одну из них')
        key = (category_id, subcategory_id)
        if key in seen:
            continue
        seen.add(key)
        result.append(key)
    if len(result) > TOPICS_LIMIT:
        raise ValueError('Не больше %d причин в одной карточке' % TOPICS_LIMIT)
    return result


# ─── Запросы в другие отделы ─────────────────────────────────────────────────

REQUEST_OPEN = 'open'            # отправлен, ответа нет
REQUEST_ANSWERED = 'answered'    # есть ответ из отдела
REQUEST_RESOLVED = 'resolved'    # оператор закрыл: вопрос решён
REQUEST_CANCELLED = 'cancelled'  # оператор отменил
REQUEST_STATUSES = (REQUEST_OPEN, REQUEST_ANSWERED, REQUEST_RESOLVED, REQUEST_CANCELLED)
REQUEST_CLOSED = (REQUEST_RESOLVED, REQUEST_CANCELLED)
REQUEST_STATUS_LABELS = {
    REQUEST_OPEN: 'Ждёт ответа', REQUEST_ANSWERED: 'Есть ответ',
    REQUEST_RESOLVED: 'Решён', REQUEST_CANCELLED: 'Отменён',
}

# Период списка «Запросы» с точным временем (владелец, 18.12.2026: «нужно сделать чтобы можно было выбрать
# день и точное время, от этого до этого»). Время — у границ периода, в наивном времени Алматы, как и всё в
# таблицах раздела: «с 09:00» — с этого часа первого дня, «по 13:00» — до 13:00 последнего, минута 13:00 входит.
_CLOCK_RE = re.compile(r'^([01]?\d|2[0-3]):([0-5]\d)$')


def parse_clock(value):
    """'ЧЧ:ММ' → время суток; всё прочее (пусто, «25:00», «9.30») — None, фильтра по времени нет."""
    match = _CLOCK_RE.match(str(value or '').strip())
    return clock_time(int(match.group(1)), int(match.group(2))) if match else None


def request_period(date_from, date_to, time_from=None, time_to=None):
    """Границы периода списка: (начало, конец) — начало входит, конец нет; None — края нет.

    Дни включительно; время — у границ (см. выше). Без дня время не действует: «с 09:00» неизвестно какого
    дня. Перепутанные края (по 09:00 раньше, чем с 13:00 того же дня) меняются местами — минуты те же.
    """
    start = datetime.combine(date_from, time_from or clock_time.min) if date_from else None
    if not date_to:
        end = None
    elif time_to:
        end = datetime.combine(date_to, time_to) + timedelta(minutes=1)
    else:
        end = datetime.combine(date_to, clock_time.min) + timedelta(days=1)
    if start and end and end <= start:
        start, end = end - timedelta(minutes=1), start + timedelta(minutes=1)
    return start, end


# Стадии доски «Запросы» — колонки слева направо. Владелец, 19.11.2026: «такую канбан-доску
# вместо раздела запросов, заголовки можно такие же» — доска отдела обработки запросов в
# Битрикс24, по которой там ведут запросы техподдержки Тез КЦ.
#
# Стадия — главное состояние запроса: её видят оператор и доска, по ней запрос закрыт или
# открыт. Статус (open/answered/resolved/cancelled) живёт рядом и выводится из неё
# (request_status_for_stage): «есть ответ» по-прежнему отличает запрос, на который ответили.
STAGE_NEW = 'new'
STAGE_IN_WORK = 'in_work'
STAGE_NEEDS_INFO = 'needs_info'
STAGE_DEVELOPERS = 'developers'
STAGE_ANALYSTS = 'analysts'
STAGE_TWO_GIS = 'two_gis'
STAGE_FAILED = 'failed'
STAGE_RESOLVED = 'resolved'
REQUEST_STAGES = (STAGE_NEW, STAGE_IN_WORK, STAGE_NEEDS_INFO, STAGE_DEVELOPERS, STAGE_ANALYSTS,
                  STAGE_TWO_GIS, STAGE_FAILED, STAGE_RESOLVED)
# Подписи по умолчанию — основные статусы из ТЗ IC-370 (п. 5: «Новый, В работе, Требуется
# информация, Решён, Отменён»; владелец 17.12.2026: «нужно сделать всё по ТЗ»). До IC-370 были
# заголовки доски Битрикс24 («Новое обращение», «Сделка провалена», «Решено»). Отдел меняет
# подписи у себя в «Настройках» (stage_labels), промежуточные стадии скрыты по умолчанию.
REQUEST_STAGE_LABELS = {
    STAGE_NEW: 'Новый', STAGE_IN_WORK: 'В работе', STAGE_NEEDS_INFO: 'Требуется информация',
    STAGE_DEVELOPERS: 'Передано разработчикам', STAGE_ANALYSTS: 'Передано аналитикам',
    STAGE_TWO_GIS: 'Передано в 2ГИС', STAGE_FAILED: 'Отменён', STAGE_RESOLVED: 'Решён',
}
REQUEST_STAGES_CLOSED = (STAGE_FAILED, STAGE_RESOLVED)
# О каких переносах автору запроса загорается «непрочитано»: от него ждут информацию или
# запрос закрыт. Передачи внутри доски (в работу, разработчикам…) его не дёргают — это шум.
REQUEST_STAGES_NOTIFY_AUTHOR = (STAGE_NEEDS_INFO, STAGE_FAILED, STAGE_RESOLVED)
_CLOSED_STATUS = {STAGE_RESOLVED: REQUEST_RESOLVED, STAGE_FAILED: REQUEST_CANCELLED}


def request_status_for_stage(stage, answered=False):
    """Статус запроса по стадии доски: закрытая стадия — «решён» или «отменён», открытая —
    «есть ответ», если отдел уже отвечал, иначе «ждёт ответа»."""
    if stage in _CLOSED_STATUS:
        return _CLOSED_STATUS[stage]
    return REQUEST_ANSWERED if answered else REQUEST_OPEN


def closed_status_for_stage(stage):
    """Статус закрытой стадии или None — стадия открытая (статус тогда решает «есть ответ»)."""
    return _CLOSED_STATUS.get(stage)


def stage_label(stage, labels=None):
    """Подпись стадии: своя у отдела (настройки раздела, IC-370), иначе по умолчанию."""
    own = (labels or {}).get(stage) if isinstance(labels, dict) else None
    return own or REQUEST_STAGE_LABELS.get(stage, stage or '')


def request_stages(labels=None, hidden=()):
    """Стадии для экрана: [{value, label, hidden}] в порядке колонок.

    hidden — промежуточные стадии, которые отдел у себя скрыл (STAGES_HIDEABLE): их нет в
    меню статуса, но запрос, уже стоящий в такой стадии, по-прежнему подписан как надо.
    """
    hidden = set(hidden or ())
    return [{'value': stage, 'label': stage_label(stage, labels), 'hidden': stage in hidden}
            for stage in REQUEST_STAGES]


# Вкладка «Запросы» раздела — список строками (владелец, 07.12.2026: «Раздел запросы надо
# переделать в формате строк (сейчас колонки) с запросами и статусами с основной информацией,
# фильтрацией всей нужной»). Порядок строк:
#   created — сначала новые запросы: строка не прыгает от каждого ответа и переноса;
#   oldest  — сначала старые: разбирать очередь по порядку поступления;
#   updated — недавние изменения (ответ, перенос, сообщение) — так было на доске и так
#             по-прежнему по умолчанию у списка оператора в телефоне.
REQUEST_SORT_CREATED = 'created'
REQUEST_SORT_OLDEST = 'oldest'
REQUEST_SORT_UPDATED = 'updated'
REQUEST_SORTS = (REQUEST_SORT_CREATED, REQUEST_SORT_OLDEST, REQUEST_SORT_UPDATED)
# Фильтр «Отдел»: запросы без отдела-получателя (до IC-370 — «Без группы»: только в портале).
DESTINATION_NONE = 'none'
# Фильтр «Исполнитель»: запросы, которые ещё никто не принял в работу.
ASSIGNEE_NONE = 'none'

# Доставка запроса в Telegram-группу. none — запрос только на доске: группу оператор не
# выбирал (её и нет у отдела), доставлять нечего.
DELIVERY_PENDING = 'pending'
DELIVERY_SENT = 'sent'
DELIVERY_FAILED = 'failed'
DELIVERY_NONE = 'none'

# Строка переписки о переносе запроса по доске (client_card_request_messages.direction).
MESSAGE_STAGE = 'stage'
# Внутренний комментарий (владелец, 18.12.2026: «для оозшников в чатах запросов внутренний комментарий как в
# чат2деск, его не видят операторы, видят суперадмины, руководитель Тез КЦ и весь состав ООЗ»). Строка
# переписки, которую видят только они (access.can_see_notes): в Telegram-группу, партнёру и автору запроса
# она не уходит, «непрочитанное» и свежесть запроса не трогает.
MESSAGE_NOTE = 'note'

REQUEST_BODY_LIMIT = 3500        # вместе с шапкой сообщение должно влезть в 4096 Telegram
REQUEST_FILES_LIMIT = 6
# Потолок файла — предел Bot API на отправку ботом (50 МБ): больше в группу не уйдёт.
REQUEST_FILE_MAX_BYTES = 50 * 1024 * 1024


# ─── Запросы между отделами (IC-370) ─────────────────────────────────────────
#
# Задача IC-370 (Тез КЦ, 08.12.2026): запросы из карточки клиента разбирают сами отделы —
# L2, финансы, регионы, супервайзеры. Владелец, 17.12.2026: «недостающие моменты нужно
# сделать, чтобы они были настраиваемыми» — кто в отделе, сроки, типы запросов и их поля,
# названия статусов, пауза срока: всё это заводит руководитель в «Настройках», а не код.

# Люди отдела-получателя (client_card_destination_members).
MEMBER_EXECUTOR = 'executor'   # берёт запросы своего отдела в работу
MEMBER_LEAD = 'lead'           # видит все запросы отдела, переназначает, узнаёт о просрочке
MEMBER_ROLES = (MEMBER_EXECUTOR, MEMBER_LEAD)
MEMBER_ROLE_LABELS = {MEMBER_EXECUTOR: 'Исполнитель', MEMBER_LEAD: 'Руководитель'}
MEMBERS_LIMIT = 200


def normalize_members(raw):
    """Люди отдела из настроек: [{user_id, role}] → [(user_id, role)] без повторов.

    Один человек — одна роль: повтор с другой ролью берётся последним (так выглядит
    смена роли в списке). ValueError — текст для руководителя.
    """
    result = {}
    for item in raw or ():
        try:
            user_id = int((item or {}).get('user_id'))
        except (TypeError, ValueError, AttributeError):
            raise ValueError('Сотрудник указан неверно')
        if user_id <= 0:
            raise ValueError('Сотрудник указан неверно')
        role = (item or {}).get('role') or MEMBER_EXECUTOR
        if role not in MEMBER_ROLES:
            raise ValueError('Роль в отделе — исполнитель или руководитель')
        result.pop(user_id, None)
        result[user_id] = role
    if len(result) > MEMBERS_LIMIT:
        raise ValueError('В отделе не больше %d человек' % MEMBERS_LIMIT)
    return list(result.items())


# Сроки (п. 7 ТЗ): принять в работу и решить — в минутах; пусто — срока нет. У типа запроса
# свой срок, иначе срок отдела. Потолок — месяц: дольше это уже не срок обработки.
SLA_MAX_MIN = 30 * 24 * 60


def normalize_sla_minutes(value):
    """Срок из настроек: None — без срока, иначе целые минуты 1…месяц. ValueError — не число."""
    if value in (None, ''):
        return None
    try:
        minutes = int(round(float(str(value).replace(',', '.'))))
    except (TypeError, ValueError):
        raise ValueError('Срок — число минут')
    if minutes <= 0:
        return None
    return min(minutes, SLA_MAX_MIN)


def effective_sla(destination, request_type=None):
    """(минут на принятие, минут на решение): у типа свой срок, иначе срок отдела."""
    destination = destination or {}
    request_type = request_type or {}
    accept = request_type.get('accept_min') or destination.get('accept_min') or None
    resolve = request_type.get('resolve_min') or destination.get('resolve_min') or None
    return accept, resolve


def due_at(start, minutes):
    """Когда наступает срок: start + minutes. Срока нет — None."""
    if not start or not minutes:
        return None
    return start + timedelta(minutes=int(minutes))


def resume_due(resolve_due_at, paused_at, now):
    """Срок решения после паузы «Требуется информация»: сдвигается на длину паузы."""
    if not resolve_due_at or not paused_at:
        return resolve_due_at
    return resolve_due_at + max(timedelta(0), now - paused_at)


OVERDUE_ACCEPT = 'accept'     # запрос не приняли в работу вовремя
OVERDUE_RESOLVE = 'resolve'   # запрос не решили вовремя
OVERDUE_LABELS = {OVERDUE_ACCEPT: 'Не принят вовремя', OVERDUE_RESOLVE: 'Срок решения прошёл'}


def request_overdue(request, now):
    """Что просрочено у запроса сейчас: OVERDUE_ACCEPT, OVERDUE_RESOLVE или None.

    Закрытый запрос не просрочен. Срок решения на паузе («Требуется информация» в отделе,
    где пауза включена) не идёт — его просрочки нет, пока ждут автора.
    """
    if not request or request.get('stage') in REQUEST_STAGES_CLOSED:
        return None
    accept_due = request.get('accept_due_at')
    if accept_due and not request.get('accepted_at') and now > accept_due:
        return OVERDUE_ACCEPT
    resolve_due = request.get('resolve_due_at')
    if resolve_due and not request.get('paused_at') and now > resolve_due:
        return OVERDUE_RESOLVE
    return None


# Поля типа запроса (п. 1 ТЗ): «для каждого типа запроса настроить свои обязательные поля,
# чтобы получающий отдел сразу получал необходимые данные». Ключ поля постоянный — правка
# подписи не рвёт связь со старыми запросами; запрос хранит снимок подписи и значения.
FIELD_TEXT = 'text'
FIELD_NUMBER = 'number'
FIELD_DATE = 'date'
FIELD_CHOICE = 'choice'
FIELD_KINDS = (FIELD_TEXT, FIELD_NUMBER, FIELD_DATE, FIELD_CHOICE)
FIELD_KIND_LABELS = {FIELD_TEXT: 'Текст', FIELD_NUMBER: 'Число', FIELD_DATE: 'Дата', FIELD_CHOICE: 'Выбор из списка'}
# Ветки причин, по которым окно запроса подставляет отдел-получатель и тип (17.12.2026,
# владелец: «сделай выбор категорий более удобным»). В дереве Тез КЦ отдел и тип уже названы
# причиной: «Запрос → L2 (ООЗ) → Финансовые запросы → Разморозка баланса». Отдел привязывают
# к ветке «L2 (ООЗ)», тип — к «Финансовые запросы»; выбранная в карточке причина или любая
# её подтема подставляет их сама. Связь — id причины: переименование ветки её не рвёт.
CATEGORY_LINKS_LIMIT = 50


def normalize_category_ids(raw, index):
    """Ветки причин из настроек → отсортированные id без повторов.

    index — {id: {'parent_id', ...}} справочник причин отдела. ValueError — причины нет в
    справочнике этого отдела (чужой отдел или удалена) или веток слишком много.
    """
    if raw in (None, ''):
        return []
    if not isinstance(raw, (list, tuple)):
        raise ValueError('Ветки причин — список')
    result = set()
    for item in raw:
        try:
            category_id = int(item)
        except (TypeError, ValueError):
            raise ValueError('Ветка причин указана неверно')
        if category_id not in (index or {}):
            raise ValueError('Такой причины нет в справочнике отдела')
        result.add(category_id)
    if len(result) > CATEGORY_LINKS_LIMIT:
        raise ValueError('Веток причин — не больше %d' % CATEGORY_LINKS_LIMIT)
    return sorted(result)


TYPE_FIELDS_LIMIT = 12
FIELD_LABEL_LIMIT = 80
FIELD_OPTIONS_LIMIT = 30
FIELD_VALUE_LIMIT = 500
_FIELD_KEY = re.compile(r'^f\d{1,4}$')


def normalize_type_fields(raw):
    """Поля типа из настроек → [{key, label, kind, required, options}].

    Присланный ключ сохраняется (поле переименовали, а не завели заново); нового поля ключ
    — следующий свободный «fN». ValueError — текст для руководителя.
    """
    items = list(raw or ())
    if len(items) > TYPE_FIELDS_LIMIT:
        raise ValueError('У типа не больше %d полей' % TYPE_FIELDS_LIMIT)
    used = {str(item.get('key')) for item in items
            if isinstance(item, dict) and _FIELD_KEY.match(str(item.get('key') or ''))}
    counter = 0
    result, labels = [], set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError('Поле типа указано неверно')
        label = clean_text(item.get('label'), FIELD_LABEL_LIMIT)
        if not label:
            raise ValueError('Напишите название поля')
        if label.lower() in labels:
            raise ValueError('Поле «%s» уже есть у этого типа' % label)
        labels.add(label.lower())
        kind = item.get('kind') or FIELD_TEXT
        if kind not in FIELD_KINDS:
            raise ValueError('Вид поля «%s» указан неверно' % label)
        key = str(item.get('key') or '')
        if not _FIELD_KEY.match(key) or key in {entry['key'] for entry in result}:
            while True:
                counter += 1
                key = 'f%d' % counter
                if key not in used:
                    used.add(key)
                    break
        options = []
        if kind == FIELD_CHOICE:
            seen = set()
            for option in item.get('options') or ():
                text = clean_text(option, FIELD_LABEL_LIMIT)
                if text and text.lower() not in seen:
                    seen.add(text.lower())
                    options.append(text)
            if len(options) < 2:
                raise ValueError('У поля «%s» нужно хотя бы два варианта' % label)
            if len(options) > FIELD_OPTIONS_LIMIT:
                raise ValueError('У поля «%s» не больше %d вариантов' % (label, FIELD_OPTIONS_LIMIT))
        result.append({'key': key, 'label': label, 'kind': kind, 'required': bool(item.get('required')),
                       'options': options})
    return result


def request_field_values(definitions, raw_values):
    """Значения полей типа от оператора → (снимок, ошибки).

    снимок — [{key, label, kind, value}] заполненных полей в порядке типа: подпись едет в
    запрос, чтобы переименование поля не переписало прошлые запросы. ошибки — {key: текст}
    для обязательных пустых и неверно заполненных полей (экран красит их у самого поля).
    """
    values = raw_values if isinstance(raw_values, dict) else {}
    snapshot, errors = [], {}
    for field in definitions or ():
        key = field.get('key')
        raw = values.get(key)
        text = clean_text(raw, FIELD_VALUE_LIMIT) if not isinstance(raw, (int, float)) else str(raw)
        if not text:
            if field.get('required'):
                errors[key] = 'Заполните поле «%s»' % field.get('label')
            continue
        kind = field.get('kind') or FIELD_TEXT
        if kind == FIELD_NUMBER:
            try:
                number = float(text.replace(' ', '').replace(',', '.'))
            except ValueError:
                errors[key] = 'В поле «%s» нужно число' % field.get('label')
                continue
            if number != number or number in (float('inf'), float('-inf')):
                errors[key] = 'В поле «%s» нужно число' % field.get('label')
                continue
            text = ('%d' % number) if number == int(number) else ('%s' % round(number, 4)).rstrip('0')
        elif kind == FIELD_DATE:
            try:
                text = datetime.strptime(text[:10], '%Y-%m-%d').date().isoformat()
            except ValueError:
                errors[key] = 'В поле «%s» нужна дата' % field.get('label')
                continue
        elif kind == FIELD_CHOICE:
            options = field.get('options') or []
            match = next((option for option in options if option.lower() == text.lower()), None)
            if match is None:
                errors[key] = 'В поле «%s» выберите вариант из списка' % field.get('label')
                continue
            text = match
        snapshot.append({'key': key, 'label': field.get('label'), 'kind': kind, 'value': text})
    return snapshot, errors


# Номер заказа (п. 1 ТЗ): «если запрос касается конкретной поездки — указать номер заказа».
ORDER_NUMBER_LIMIT = 64
_ORDER_NUMBER = re.compile(r'^[0-9A-Za-zА-Яа-яЁё#/_.\-]+$')


def clean_order_number(value):
    """Номер заказа без пробелов по краям и внутри. None — не указан; ValueError — не номер."""
    text = re.sub(r'\s+', '', str(value or ''))
    if not text:
        return None
    if len(text) > ORDER_NUMBER_LIMIT or not _ORDER_NUMBER.match(text):
        raise ValueError('Номер заказа — цифры и буквы, без лишних знаков')
    return text


# Статусы (п. 5 ТЗ): «Новый, В работе, Требуется информация, Решён, Отменён» — обязательные,
# скрыть их нельзя. Промежуточные «Передано …» пришли с доски ООЗ в Битрикс24 (19.11.2026) —
# отдел скрывает их у себя, если не пользуется. Названия статусов отдел может поменять на свои.
STAGES_HIDEABLE = (STAGE_DEVELOPERS, STAGE_ANALYSTS, STAGE_TWO_GIS)
STAGE_LABEL_LIMIT = 40


def normalize_stage_labels(raw):
    """Свои названия статусов: {стадия: название} только для известных стадий; пустое
    название — вернуть стандартное (ключ выпадает)."""
    result = {}
    for stage, label in (raw.items() if isinstance(raw, dict) else ()):
        if stage not in REQUEST_STAGES:
            continue
        text = clean_text(label, STAGE_LABEL_LIMIT)
        if text and text != REQUEST_STAGE_LABELS[stage]:
            result[stage] = text
    return result


def normalize_hidden_stages(raw):
    """Скрытые промежуточные стадии в порядке доски; обязательные скрыть нельзя."""
    picked = set(raw or ())
    return [stage for stage in STAGES_HIDEABLE if stage in picked]


# Итог (п. 5): «при завершении запроса обязательно заполняется результат решения»; у отмены —
# причина. Хранится в запросе (resolution) и строкой истории.
RESOLUTION_LIMIT = 2000
RESOLUTION_MIN = 3
STAGES_NEED_RESOLUTION = (STAGE_RESOLVED, STAGE_FAILED)


def resolution_problem(stage, text):
    """Чего не хватает, чтобы закрыть запрос: None — можно."""
    if stage not in STAGES_NEED_RESOLUTION:
        return None
    if len(clean_text(text, RESOLUTION_LIMIT)) >= RESOLUTION_MIN:
        return None
    return ('Напишите результат решения — его увидит автор запроса' if stage == STAGE_RESOLVED
            else 'Напишите причину отмены — её увидит автор запроса')


# Кто видит все запросы отдела, из которого их создают (п. 2: «доступ руководителей и
# супервайзеров настраивается отдельно по ролям»). По умолчанию — оба, как было до IC-370.
SEE_ALL_HEAD = 'head'
SEE_ALL_SV = 'sv'
SEE_ALL_ROLES = (SEE_ALL_HEAD, SEE_ALL_SV)


def normalize_see_all(raw):
    picked = set(raw or ())
    return [role for role in SEE_ALL_ROLES if role in picked]


# Строки истории запроса (п. 9): «кто и когда создал запрос, принял его, изменил статус,
# переназначил или завершил». Стадия — по-прежнему строкой stage; остальное — event.
MESSAGE_EVENT = 'event'
EVENT_TAKEN = 'taken'              # принял(а) в работу
EVENT_ASSIGNED = 'assigned'        # назначил(а) ответственного (note — кого)
EVENT_TRANSFERRED = 'transferred'  # передал(а) в другой отдел (note — «откуда → куда»)
EVENT_REOPENED = 'reopened'        # автор вернул(а) в работу (note — почему)
EVENT_SENT = 'sent'                # переданный запрос ушёл в Telegram-группу нового отдела (note — группа)
EVENT_JOINED = 'joined'            # присоединился(-ась) к запросу (17.12.2026)
EVENT_LEFT = 'left'                # перестал(а) следить за запросом
EVENT_TOPIC_CORRECTED = 'topic'    # исправил(а) причину (note — «было → стало»)
EVENTS = (EVENT_TAKEN, EVENT_ASSIGNED, EVENT_TRANSFERRED, EVENT_REOPENED, EVENT_SENT, EVENT_JOINED, EVENT_LEFT,
          EVENT_TOPIC_CORRECTED)
EVENT_LABELS = {
    EVENT_TAKEN: 'принял(а) в работу', EVENT_ASSIGNED: 'назначил(а) ответственного',
    EVENT_TRANSFERRED: 'передал(а) в другой отдел', EVENT_REOPENED: 'вернул(а) в работу',
    EVENT_SENT: 'Запрос отправлен в группу', EVENT_JOINED: 'присоединился(-ась) к запросу',
    EVENT_LEFT: 'больше не следит за запросом', EVENT_TOPIC_CORRECTED: 'исправил(а) причину',
}
NOTE_LIMIT = 2000

# Уведомления тем, кто разбирает запросы (п. 6): «при поступлении нового запроса, назначении
# исполнителя, запросе дополнительной информации, получении ответа и завершении обработки».
# Автору (ответ, «Требуется информация», закрытие) — его «непрочитано» в самом запросе.
NOTICE_NEW = 'new'              # новый запрос в отделе (или переданный из другого отдела)
NOTICE_ASSIGNED = 'assigned'    # назначили ответственным
NOTICE_REPLY = 'reply'          # автор написал по запросу или вернул его в работу
NOTICE_OVERDUE = 'overdue'      # срок прошёл (п. 7: ответственному и руководителю)
# Новое в запросе, к которому человек присоединился сам (владелец, 17.12.2026): сообщение в
# переписке, статус, ответственный, передача, исправленная категория.
NOTICE_UPDATE = 'update'
NOTICE_KINDS = (NOTICE_NEW, NOTICE_ASSIGNED, NOTICE_REPLY, NOTICE_OVERDUE, NOTICE_UPDATE)
NOTICE_LABELS = {
    NOTICE_NEW: 'Новый запрос', NOTICE_ASSIGNED: 'Вас назначили ответственным',
    NOTICE_REPLY: 'Автор написал по запросу', NOTICE_OVERDUE: 'Срок прошёл',
    NOTICE_UPDATE: 'Новое в запросе',
}
# Виды, которые получают те, кто разбирает запросы отделов; NOTICE_UPDATE — любой участник.
HANDLER_NOTICE_KINDS = (NOTICE_NEW, NOTICE_ASSIGNED, NOTICE_REPLY, NOTICE_OVERDUE)
# Копия в Telegram — каждый включает себе сам (client_card_notify_prefs); answer — автору:
# ответ, просьба уточнить, запрос закрыт.
TG_ANSWER = 'answer'
TELEGRAM_KINDS = NOTICE_KINDS + (TG_ANSWER,)
TELEGRAM_KIND_LABELS = {
    NOTICE_NEW: 'Новые запросы в моих отделах', NOTICE_ASSIGNED: 'Меня назначили ответственным',
    NOTICE_REPLY: 'Автор написал по запросу, который я веду', NOTICE_OVERDUE: 'Просрочка запросов',
    NOTICE_UPDATE: 'Новое в запросах, к которым я присоединился',
    TG_ANSWER: 'Ответы и статусы по моим запросам',
}


def normalize_telegram_kinds(raw):
    picked = set(raw or ())
    return [kind for kind in TELEGRAM_KINDS if kind in picked]


# Звук уведомлений (владелец, 17.12.2026: «звуковое уведомление, когда запрос обрабатывается и
# поступает, так же выбор нескольких мелодий»). Мелодии играет сам браузер (Web Audio, без
# файлов) — здесь только их имена: экран и сервер сверяют выбор по одному списку.
SOUND_NAMES = ('chime', 'ping', 'double', 'rise', 'soft')
SOUND_LABELS = {'chime': 'Колокольчик', 'ping': 'Короткий сигнал', 'double': 'Двойной',
                'rise': 'Восходящий', 'soft': 'Мягкий'}
SOUND_DEFAULT = 'chime'


def normalize_sound_name(raw):
    """Мелодия из настроек: из списка, иначе ValueError — экран её не предлагал."""
    name = str(raw or '').strip().lower()
    if name not in SOUND_NAMES:
        raise ValueError('Такой мелодии нет')
    return name


# ─── Источник запроса и внешний вход для чата Тез (18.12.2026) ───────────────
#
# Владелец, 18.12.2026: разработчик Тез отправляет запросы из их внутреннего чата в iCORE —
# «а в самих запросах указывать, что источник». Запрос из карточки звонка — 'card'; из чата
# Тез через API партнёра (client_cards/partner.py) — 'tez_chat'. Источник виден в списке,
# в окне запроса, в сообщении группе отдела и в выгрузке; по нему фильтруется список.
SOURCE_CARD = 'card'
SOURCE_TEZ_CHAT = 'tez_chat'
SOURCES = (SOURCE_CARD, SOURCE_TEZ_CHAT)
SOURCE_LABELS = {SOURCE_CARD: 'Звонок', SOURCE_TEZ_CHAT: 'Чат Тез'}
# Строка переписки, написанная через API партнёра (client_card_request_messages.via): её
# партнёру вебхуком не возвращаем — он сам её прислал.
VIA_PARTNER = 'partner'


# Запрос из карточки переписки «Чатов Тез» (WhatsApp Тез КЦ через ChatApp, 18.12.2026). В базе и в API
# партнёра его источник — 'card' (договор с разработчиком Тез знает только card и tez_chat), а подпись и
# фильтр списка различают его по виду карточки (DIRECTION_CHAT): это не звонок и не их «Чат Тез».
SOURCE_WHATSAPP = 'whatsapp'
SOURCE_WHATSAPP_LABEL = 'WhatsApp'
# Что принимает фильтр «Источник» списка запросов.
SOURCE_FILTERS = SOURCES + (SOURCE_WHATSAPP,)


def source_label(source, card_direction=None):
    """Подпись источника; card_direction — вид карточки, из которой создан запрос (если известен)."""
    if (source or SOURCE_CARD) == SOURCE_CARD and card_direction == DIRECTION_CHAT:
        return SOURCE_WHATSAPP_LABEL
    return SOURCE_LABELS.get(source or SOURCE_CARD, SOURCE_LABELS[SOURCE_CARD])


# Идентификаторы партнёра (номер его сообщения, его пользователь): печатные знаки ASCII без
# пробелов — они уходят в адреса ручек и в журнал, кириллица и пробелы там только мешают.
EXTERNAL_ID_LIMIT = 128
_EXTERNAL_ID = re.compile(r'^[A-Za-z0-9._:@#/+=-]{1,128}$')


def clean_external_id(value):
    """Идентификатор партнёра или None (не прислан). ValueError — прислан, но не годится."""
    if value is None:
        return None
    text = str(value).strip() if not isinstance(value, bool) else ''
    if text == '':
        return None
    if not _EXTERNAL_ID.match(text):
        raise ValueError('Идентификатор — до %d знаков: латиница, цифры и . _ : @ # / + = -'
                         % EXTERNAL_ID_LIMIT)
    return text


# Почта — ключ связи учётки iCORE с аккаунтом Тез (владелец: «связи операторских наших
# аккаунтов с их аккаунтами безопасно через email»). Сравнивается без регистра и пробелов.
EMAIL_LIMIT = 254
_EMAIL = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]{2,}$')


def normalize_email(value):
    """Почта для сравнения: строчными, без пробелов по краям. ValueError — не почта."""
    text = str(value or '').strip().lower()
    if not text or len(text) > EMAIL_LIMIT or not _EMAIL.match(text):
        raise ValueError('Нужна почта вида name@example.com')
    return text


def mask_email(email):
    """Почта для чужих глаз: «an***@gmail.com» — понятно, куда ушёл код, но адрес целиком не виден."""
    local, _sep, domain = str(email or '').partition('@')
    if not domain:
        return ''
    shown = local[:2] if len(local) > 3 else local[:1]
    return '%s***@%s' % (shown, domain)


# Связь аккаунта Тез с учёткой iCORE (client_card_partner_links). Тез просит связь, iCORE шлёт
# код на почту сотрудника (и показывает его самому сотруднику в разделе), сотрудник вводит код
# в Тез — так связь появляется, только когда один человек держит и почту, и аккаунт Тез.
LINK_PENDING = 'pending'      # код отправлен, ждём ввода
LINK_ACTIVE = 'active'        # связь действует
LINK_REVOKED = 'revoked'      # снята (Тез, сам сотрудник или руководитель)
LINK_DECLINED = 'declined'    # сотрудник в iCORE ответил «Это не я»
LINK_CANCELLED = 'cancelled'  # вместо неё попросили новую (новый код) — старый код не действует
LINK_EXPIRED = 'expired'      # код не ввели вовремя или ошиблись слишком много раз
LINK_STATUSES = (LINK_PENDING, LINK_ACTIVE, LINK_REVOKED, LINK_DECLINED, LINK_CANCELLED, LINK_EXPIRED)
LINK_CODE_DIGITS = 6
LINK_CODE_TTL_MIN = 15
LINK_CODE_ATTEMPTS = 5
# Сколько раз за час можно попросить код для одного аккаунта Тез и на одну почту: больше —
# это уже перебор или сбой у партнёра, а каждый раз — письмо сотруднику.
LINK_STARTS_PER_HOUR = 5


def generate_link_code():
    """Код из шести цифр: набирается с телефона, перебор упирается в LINK_CODE_ATTEMPTS."""
    import secrets
    return '%0*d' % (LINK_CODE_DIGITS, secrets.randbelow(10 ** LINK_CODE_DIGITS))


def link_code_hash(link_id, code):
    """Хеш кода в базе: сам код хранится только в письме и у сотрудника в разделе.

    Соль — номер связи: одинаковый код у двух связей даёт разные хеши."""
    import hashlib
    digits = re.sub(r'\D', '', str(code or ''))
    return hashlib.sha256(('%s:%s' % (int(link_id), digits)).encode('ascii')).hexdigest()


def link_state(link, now):
    """Состояние связи сейчас: ожидающая с прошедшим сроком кода — уже истёкшая."""
    status = (link or {}).get('status')
    if status == LINK_PENDING:
        expires = link.get('code_expires_at')
        if not expires or now > expires or int(link.get('attempts') or 0) >= LINK_CODE_ATTEMPTS:
            return LINK_EXPIRED
    return status


def format_link_code(code):
    """Код для письма и экрана: «123 456» — так его легче переписать."""
    text = str(code or '')
    return '%s %s' % (text[:3], text[3:]) if len(text) == LINK_CODE_DIGITS else text


# Контекст из чата Тез: какой чат, какое сообщение, где открыть. Адрес — только https и только
# хосты Тез: его увидят сотрудники iCORE, ссылка на чужой сайт была бы готовой приманкой.
CHAT_HOST_SUFFIXES = ('tezapp.org',)
CHAT_TEXT_LIMIT = 160
CHAT_URL_LIMIT = 500


def chat_host_suffixes(raw=None):
    """Домены чата Тез из настройки (CC_REQUESTS_CHAT_HOSTS, через запятую); пусто — tezapp.org."""
    hosts = tuple(item.strip().lower().strip('.') for item in str(raw or '').split(',') if item.strip())
    return hosts or CHAT_HOST_SUFFIXES


def _host_allowed(host, suffixes):
    host = str(host or '').lower().rstrip('.')
    return any(host == suffix or host.endswith('.' + suffix) for suffix in suffixes)


def normalize_chat_ref(raw, *, host_suffixes=CHAT_HOST_SUFFIXES):
    """Чат Тез, из которого пришёл запрос: {id, message_id, title, channel, url} — только
    присланное. None — ничего не прислано. ValueError — прислано, но не годится."""
    if raw in (None, '', {}):
        return None
    if not isinstance(raw, dict):
        raise ValueError('chat — объект: id, message_id, title, channel, url')
    result = {}
    for key in ('id', 'message_id'):
        value = clean_external_id(raw.get(key))
        if value:
            result[key] = value
    for key in ('title', 'channel'):
        value = clean_text(raw.get(key), CHAT_TEXT_LIMIT)
        if value:
            result[key] = value
    url = str(raw.get('url') or '').strip()
    if url:
        parts = urlsplit(url)
        if (len(url) > CHAT_URL_LIMIT or parts.scheme != 'https' or parts.username or parts.password
                or not _host_allowed(parts.hostname, host_suffixes)):
            raise ValueError('chat.url — адрес https:// на домене %s' % ', '.join(host_suffixes))
        result['url'] = url
    return result or None


def chat_link(source_ref, *, host_suffixes=CHAT_HOST_SUFFIXES):
    """Ссылка на чат Тез для экрана — только та, что прошла проверку при записи (и проходит сейчас)."""
    url = str((source_ref or {}).get('url') or '')
    if not url:
        return None
    parts = urlsplit(url)
    if parts.scheme != 'https' or not _host_allowed(parts.hostname, host_suffixes):
        return None
    return url


# Аккаунт из запроса партнёра: Тез зовёт клиента «пассажиром» (их админка — /passengers).
PARTNER_ACCOUNT_KINDS = {'driver': KIND_DRIVER, 'client': KIND_CLIENT, 'passenger': KIND_CLIENT}
TEZ_ID_MAX = 10 ** 12


def partner_account(raw):
    """Аккаунт Тез из запроса партнёра → {kind, tez_id, full_name, phone, city} или None —
    запрос без аккаунта. ValueError — прислан, но не годится."""
    if raw in (None, '', {}):
        return None
    if not isinstance(raw, dict):
        raise ValueError('account — объект: kind и id')
    kind_raw = str(raw.get('kind') or '').strip().lower()
    if kind_raw == KIND_NONE:
        return None
    kind = PARTNER_ACCOUNT_KINDS.get(kind_raw)
    if kind is None:
        raise ValueError('account.kind — driver, client (passenger) или none')
    try:
        tez_id = int(str(raw.get('id')).strip())
    except (TypeError, ValueError):
        raise ValueError('account.id — номер аккаунта в Тез')
    if not 0 < tez_id < TEZ_ID_MAX:
        raise ValueError('account.id — номер аккаунта в Тез')
    phone = phone_key(raw.get('phone')) if raw.get('phone') else None
    return {'kind': kind, 'tez_id': tez_id, 'full_name': clean_text(raw.get('name'), 255) or None,
            'phone': phone, 'city': clean_text(raw.get('city'), 120) or None}


def request_route(index, destinations, types, node_id):
    """Отдел и тип запроса по причине — то же правило, что у окна запроса в карточке
    (cardRules.requestRoute): от причины вверх по дереву, первая привязанная ветка решает;
    на одной ветке тип сильнее отдела. destinations — активные отделы по порядку, types —
    их активные типы. (destination, type) или (None, None)."""
    node, seen = node_id, set()
    while node is not None and node not in seen:
        seen.add(node)
        for destination in destinations or ():
            for item in types or ():
                if item['destination_id'] == destination['id'] and node in (item.get('category_ids') or ()):
                    return destination, item
        for destination in destinations or ():
            if node in (destination.get('category_ids') or ()):
                return destination, None
        node = (index.get(node) or {}).get('parent_id')
    return None, None


# ─── Настройки отдела ────────────────────────────────────────────────────────

WRAPUP_DEFAULT_SEC = 60
WRAPUP_MAX_SEC = 900

ALERT_DEFAULTS = {
    'enabled': True,
    'window_min': 60,       # за какое время считаем обращения
    'min_count': 5,         # меньше стольких обращений — не алерт, как бы ни выросло
    'factor': 2.0,          # во сколько раз больше обычного
    'cooldown_min': 120,    # не повторять по той же причине раньше
    'daily_limit': 4,       # не больше стольких алертов по одной причине за сутки
}
_ALERT_BOUNDS = {
    'window_min': (15, 24 * 60), 'min_count': (2, 500), 'factor': (1.2, 10.0),
    'cooldown_min': (15, 24 * 60), 'daily_limit': (1, 24),
}
# С чем сравниваем «обычно»: то же окно часов за столько прошлых дней.
ALERT_BASELINE_DAYS = 14
# «Рост продолжается» внутри паузы: стало в полтора раза больше и не меньше чем на три,
# и с прошлого сообщения прошло полчаса.
ALERT_GROW_FACTOR = 1.5
ALERT_GROW_MIN_STEP = 3
ALERT_GROW_MIN_GAP_MIN = 30

ALERT_NEW = 'new'           # обращений стало больше обычного
ALERT_GROWING = 'growing'   # после алерта их стало ещё заметно больше
ALERT_STILL = 'still'       # пауза вышла, а обращений по-прежнему больше обычного


def _clamp(value, low, high, default, cast):
    try:
        number = cast(value)
    except (TypeError, ValueError):
        return default
    if number != number:  # NaN
        return default
    return max(low, min(high, number))


def normalize_alerts(raw):
    """Настройки алертов в допустимых границах; чего нет или что не число — по умолчанию."""
    raw = raw if isinstance(raw, dict) else {}
    result = {'enabled': bool(raw.get('enabled', ALERT_DEFAULTS['enabled']))}
    for key, (low, high) in _ALERT_BOUNDS.items():
        cast = float if key == 'factor' else int
        result[key] = _clamp(raw.get(key), low, high, ALERT_DEFAULTS[key], cast)
    result['factor'] = round(result['factor'], 2)
    return result


def normalize_wrapup(value):
    """Время постобработки в секундах: 0 — без постобработки, потолок 15 минут."""
    return _clamp(value, 0, WRAPUP_MAX_SEC, WRAPUP_DEFAULT_SEC, int)


# ─── Алерт о росте обращений ─────────────────────────────────────────────────

def alert_threshold(baseline, settings):
    """Сколько обращений за окно — уже алерт.

    Два условия разом: не меньше min_count (пять звонков — рост, два — случайность) и
    не меньше обычного, умноженного на factor. Обычного нет вовсе (новая причина,
    первые дни) — остаётся только min_count.
    """
    return max(int(settings['min_count']), int(math.ceil(float(baseline or 0) * float(settings['factor']))))


def alert_decision(*, count, baseline, last, sent_today, now, settings):
    """Слать ли алерт по причине. None — нет; иначе {'kind', 'threshold'}.

    count       — сколько РАЗНЫХ людей обратилось по причине за окно (один водитель,
                  позвонивший пять раз, — не рост);
    baseline    — сколько обычно: среднее за то же окно часов прошлых дней;
    last        — прошлый алерт по этой причине {'at', 'count'} или None;
    sent_today  — сколько алертов по причине уже ушло за сегодня.

    Без повода не шлём никогда: ниже порога — тишина. Выше порога шлём один раз, а
    дальше молчим всю паузу (cooldown_min), если обращений не стало ещё заметно
    больше. Пауза вышла, а рост держится — напоминаем, но не чаще дневного предела.
    """
    if not settings.get('enabled'):
        return None
    threshold = alert_threshold(baseline, settings)
    if count < threshold:
        return None
    if sent_today >= int(settings['daily_limit']):
        return None
    if not last or not last.get('at'):
        return {'kind': ALERT_NEW, 'threshold': threshold}
    elapsed = now - last['at']
    cooldown = timedelta(minutes=int(settings['cooldown_min']))
    if elapsed >= cooldown:
        # Между алертами прошло не больше двух пауз — это всё та же волна.
        kind = ALERT_STILL if elapsed < cooldown * 2 else ALERT_NEW
        return {'kind': kind, 'threshold': threshold}
    last_count = int(last.get('count') or 0)
    grown = max(last_count + ALERT_GROW_MIN_STEP, int(math.ceil(last_count * ALERT_GROW_FACTOR)))
    if count >= grown and elapsed >= timedelta(minutes=ALERT_GROW_MIN_GAP_MIN):
        return {'kind': ALERT_GROWING, 'threshold': threshold}
    return None


def pick_alerts(nodes, *, now, settings):
    """Какие причины попадут в одно сообщение руководителю.

    nodes — [{'id', 'parent_id', 'ancestors', 'count', 'baseline', 'last', 'sent_today', …}]
    по узлам дерева причин всех уровней; у каждого — число людей на всю его ветку.
    ancestors — id предков от родителя до основной причины (нет ключа — берётся один
    parent_id). Волна по одной подтеме поднимает и всё, что над ней; два сообщения об
    одном и том же — шум, поэтому идём от самых глубоких уровней к основным причинам:

      * сработала подтема — уровни над ней в этом же заходе не шлём;
      * по подтеме идёт пауза (о ней уже писали) — уровни над ней тоже молчат;
      * по узлу с подтемами шлём, только когда рост размазан по ним: ни одна сама порога
        не взяла и ни по одной не идёт пауза.

    Возвращает узлы с добавленными 'kind' и 'threshold', самые глубокие первыми.
    """
    cooldown = timedelta(minutes=int(settings['cooldown_min']))
    picked, busy = [], set()

    def ancestors(node):
        chain = node.get('ancestors')
        if chain is None:
            chain = [node['parent_id']] if node.get('parent_id') is not None else []
        return chain

    def decide(node):
        return alert_decision(count=node['count'], baseline=node['baseline'], last=node.get('last'),
                              sent_today=node.get('sent_today') or 0, now=now, settings=settings)

    # Устойчивая сортировка: внутри уровня порядок узлов остаётся каким пришёл.
    for node in sorted(nodes, key=lambda item: -len(ancestors(item))):
        chain = ancestors(node)
        last = node.get('last')
        if chain and last and last.get('at') and now - last['at'] < cooldown:
            busy.update(chain)
        if node['id'] in busy:
            continue
        decision = decide(node)
        if decision:
            picked.append({**node, **decision})
            busy.update(chain)
    return picked
