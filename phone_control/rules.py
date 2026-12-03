# -*- coding: utf-8 -*-
"""Правила «пульса» iCORE Phone — чистые функции: ни базы, ни сети.

Пульс — короткий запрос телефона раз в heartbeat_s секунд (POST /api/operator/phone/heartbeat). Он
несёт три вещи сразу (владелец 03.12.2026):
  * один телефон на оператора: «при открытии icore phone с одного устройства с других устройств просто
    выкидывало». Первый пульс после входа или запуска — заявка (claim): этот компьютер становится
    рабочим, прежние — вытесненными. Вытесненный узнаёт об этом своим следующим пульсом и выходит из
    аккаунта, не трогая статус оператора (его уже ведёт новый компьютер);
  * команды руководителя: «возможность удаленно менять статусы операторов и разлогиневать их».
    Портал кладёт команду, телефон забирает её пульсом, исполняет и отвечает в следующем пульсе;
  * живость: когда компьютер в последний раз выходил на связь, его версия и статус на нём.

Все моменты здесь — осознанные (aware) datetime; база хранит их в TIMESTAMPTZ.
"""
import re
from datetime import timedelta

HEARTBEAT_DEFAULT_SEC = 10
HEARTBEAT_MIN_SEC = 5
HEARTBEAT_MAX_SEC = 120
# Когда пульс выключен рубильником, телефон всё равно спрашивает — но редко: включили обратно — заработает
# без выпуска.
HEARTBEAT_DISABLED_SEC = 300
# Телефон «на связи», если пульс был не раньше стольких интервалов назад (и не меньше ONLINE_MIN_SEC):
# один-два пропуска — это сеть, а не выключенный компьютер.
ONLINE_FACTOR = 3
ONLINE_MIN_SEC = 30
# Сколько команда ждёт телефон. Руководитель смотрит на табло сейчас: команда, исполненная через час, когда
# оператор уже сам сменил статус, хуже, чем отказ.
COMMAND_TTL_DEFAULT_SEC = 120
COMMAND_TTL_MIN_SEC = 30
COMMAND_TTL_MAX_SEC = 900

KIND_SET_STATUS = 'set_status'
KIND_LOGOUT = 'logout'
KINDS = (KIND_SET_STATUS, KIND_LOGOUT)

# Коды статусов — те же, что у телефона в status_profile (ICoreStatusFromCode): телефон знает их все.
STATUS_LABELS = {
    'active': 'Активный',
    'outbound': 'Исход',
    'break': 'Перерыв',
    'training': 'Тренинг',
    'tech_break': 'Технический перерыв',
    'offline': 'Офлайн',
    'autodial': 'Автодозвон',
}
STATUS_ORDER = ('active', 'outbound', 'break', 'training', 'tech_break', 'offline', 'autodial')
# Что руководитель может поставить удалённо. «Автодозвон» — не просто статус, а смена SIP-номера с выходом из
# FOP2: это оператор включает сам. «Офлайн» — можно всегда, даже если в меню оператора его нет: это «не
# работает», выйти из него оператор может своим выбором статуса.
COMMANDABLE = ('active', 'outbound', 'break', 'training', 'tech_break', 'offline')

# Заявка компьютера в первом пульсе. open — оператор открыл телефон (запуск, вход): этот компьютер становится
# рабочим, прочие вытесняются. resume — телефон сам перезапустился (обновление, смена режима): рабочим он
# становится, только если другого рабочего компьютера на связи нет — иначе вытесняется сам. Без этого
# телефон, забытый включённым на старом компьютере, после автообновления выкинул бы оператора с нового.
CLAIM_OPEN = 'open'
CLAIM_RESUME = 'resume'
CLAIMS = (CLAIM_OPEN, CLAIM_RESUME)

RESULT_OK = 'ok'
RESULT_REJECTED = 'rejected'
RESULT_EXPIRED = 'expired'
RESULT_CANCELLED = 'cancelled'
RESULT_SUPERSEDED = 'superseded'

DEVICE_ID_RE = re.compile(r'^[A-Za-z0-9{}\-]{8,64}$')
TEXT_LIMITS = {'machine': 64, 'win_user': 64, 'version': 32, 'status': 32, 'text': 255}


def clean_device_id(value):
    """Идентификатор компьютера, который телефон хранит в реестре (GUID). None — не годится."""
    text = str(value or '').strip()
    return text if DEVICE_ID_RE.match(text) else None


def clean_text(value, limit):
    """Строка из тела запроса: без управляющих символов, обрезанная до limit."""
    text = ''.join(ch for ch in str(value or '') if ch >= ' ' and ch != '\x7f').strip()
    return text[:limit]


def clean_status(value):
    """Код статуса команды или пульса. None — незнакомый."""
    code = str(value or '').strip().lower()
    return code if code in STATUS_LABELS else None


def clean_claim(value):
    """Заявка из тела пульса: open | resume | None. true из ранних сборок — open."""
    if value is True:
        return CLAIM_OPEN
    text = str(value or '').strip().lower()
    return text if text in CLAIMS else None


def clean_statuses(values):
    """Набор статусов, который телефон показывает оператору (для меню руководителя): только знакомые коды,
    по порядку STATUS_ORDER, без повторов."""
    if not isinstance(values, (list, tuple)):
        return []
    known = {clean_status(v) for v in values}
    return [code for code in STATUS_ORDER if code in known]


def heartbeat_seconds(raw):
    try:
        value = int(str(raw).strip()) if raw not in (None, '') else HEARTBEAT_DEFAULT_SEC
    except (TypeError, ValueError):
        value = HEARTBEAT_DEFAULT_SEC
    return max(HEARTBEAT_MIN_SEC, min(HEARTBEAT_MAX_SEC, value))


def command_ttl_seconds(raw):
    try:
        value = int(str(raw).strip()) if raw not in (None, '') else COMMAND_TTL_DEFAULT_SEC
    except (TypeError, ValueError):
        value = COMMAND_TTL_DEFAULT_SEC
    return max(COMMAND_TTL_MIN_SEC, min(COMMAND_TTL_MAX_SEC, value))


def online_window_seconds(heartbeat_sec):
    return max(ONLINE_MIN_SEC, ONLINE_FACTOR * int(heartbeat_sec or HEARTBEAT_DEFAULT_SEC))


def is_online(last_seen_at, now, heartbeat_sec):
    if last_seen_at is None:
        return False
    return (now - last_seen_at).total_seconds() <= online_window_seconds(heartbeat_sec)


def is_active(device):
    """Рабочий компьютер оператора: заявлен, не вытеснен другим и не вышел из аккаунта."""
    return bool(device and device.get('claimed_at') is not None and device.get('superseded_at') is None
                and device.get('logged_out_at') is None)


def pick_device(devices, now, heartbeat_sec):
    """Какой компьютер оператора показать руководителю и куда слать команду: рабочий на связи, иначе
    рабочий вообще, иначе последний выходивший на связь. None — пульса не было ни разу (старый телефон)."""
    devices = [d for d in (devices or []) if d]
    if not devices:
        return None

    def rank(device):
        return (1 if is_active(device) and is_online(device.get('last_seen_at'), now, heartbeat_sec) else 0,
                1 if is_active(device) else 0,
                device.get('last_seen_at').timestamp() if device.get('last_seen_at') else 0.0)

    return max(devices, key=rank)


def event_allowed(device, event_at):
    """Пускать ли запрос телефона с этого компьютера.

    device   — строка компьютера (None — пульса с него не было: старый телефон или первый запрос после
               запуска, ещё до первого пульса; такие пускаем, как раньше);
    event_at — момент события статуса (aware) или None для прочих запросов (настройки).
    Вытесненный компьютер может досылать события, случившиеся ДО вытеснения (очередь на диске пережила
    разрыв сети), — это его законная история. Всё, что после, — уже не его: оператор работает на другом
    компьютере, и статус «выключен» или «перезвон» отсюда сбил бы статус там."""
    if not device:
        return True
    superseded_at = device.get('superseded_at')
    if superseded_at is None:
        return True
    if event_at is None:
        return False
    return event_at < superseded_at


def command_state(command, now):
    """Состояние команды для портала: pending | delivered | ok | rejected | expired | cancelled | superseded."""
    result = str(command.get('result') or '')
    if result:
        return result
    expires_at = command.get('expires_at')
    if expires_at is not None and now >= expires_at:
        return RESULT_EXPIRED
    return 'delivered' if command.get('delivered_at') is not None else 'pending'


def describe_command(kind, status):
    if kind == KIND_LOGOUT:
        return 'Выйти из iCORE Phone'
    return 'Статус «%s»' % STATUS_LABELS.get(status, status or '?')


def parse_acks(values, limit=20):
    """Ответы телефона на команды: [(id, ok, text)]. Мусор отбрасывается молча — телефон повторит."""
    out = []
    if not isinstance(values, list):
        return out
    for item in values[:limit]:
        if not isinstance(item, dict):
            continue
        try:
            command_id = int(item.get('id'))
        except (TypeError, ValueError):
            continue
        if command_id <= 0:
            continue
        out.append((command_id, bool(item.get('ok')), clean_text(item.get('text'), TEXT_LIMITS['text'])))
    return out


def expires_at(now, ttl_sec):
    return now + timedelta(seconds=int(ttl_sec))
