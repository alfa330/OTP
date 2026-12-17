# -*- coding: utf-8 -*-
"""Правила связи iCORE Phone с сервером — чистые функции: ни базы, ни сети.

Владелец 03.12.2026: «при открытии icore phone с одного устройства с других устройств просто выкидывало»
и «возможность удаленно менять статусы операторов и разлогиневать их». Про первый вариант — опрос раз в
10 с — «Можно ли более мало ресурсно затратный и архитектурно правильный вариант использовать?», выбор:
«Пуш но максимально безопасный вариант, самый безопасный». Поэтому связь — постоянный канал (live.py):
  * сверка — POST /api/operator/phone/sync: при запуске и входе (заявка, claim), по тычку канала, с итогом
    команды. Первая сверка после входа или запуска делает компьютер рабочим, прежние — вытесненными;
    вытесненный узнаёт об этом тычком и выходит из аккаунта, не трогая статус оператора (его уже ведёт
    новый компьютер);
  * команды руководителя: портал кладёт команду и тычет телефон, тот забирает её сверкой, исполняет и
    отвечает следующей сверкой;
  * «на связи» — поток открыт (is_online). Телефон, у которого поток не держится (прокси режет SSE), сам
    сверяется раз в poll_s секунд — запасной путь, а не основной.

Все моменты здесь — осознанные (aware) datetime; база хранит их в TIMESTAMPTZ.
"""
import re
from datetime import timedelta

# Запасной опрос: только у телефона, чей поток не держится. Основной путь — поток, опроса нет.
POLL_DEFAULT_SEC = 60
POLL_MIN_SEC = 30
POLL_MAX_SEC = 600
# Связь выключена рубильником: телефон всё равно спрашивает — но редко: включили обратно — заработает без
# выпуска.
POLL_DISABLED_SEC = 300
# Поток: предел жизни и пауза комментария — те же, что у live.py (сервер и телефон считают одинаково).
STREAM_MAX_SEC = 600
STREAM_HEARTBEAT_SEC = 25
# Поток закрылся — компьютер ещё столько «на связи»: телефон переподключается за секунды (bye по пределу
# жизни, перезапуск пода при выкладке).
STREAM_RECONNECT_GRACE_SEC = 30
# Поток «открыт» дольше предела жизни — его под умер, не успев отметить закрытие: не в счёт.
STREAM_STALE_SEC = STREAM_MAX_SEC + 60
# Сколько команда ждёт телефон. Руководитель смотрит на табло сейчас: команда, исполненная через час, когда
# оператор уже сам сменил статус, хуже, чем отказ.
COMMAND_TTL_DEFAULT_SEC = 120
COMMAND_TTL_MIN_SEC = 30
COMMAND_TTL_MAX_SEC = 900

KIND_SET_STATUS = 'set_status'
KIND_LOGOUT = 'logout'
KINDS = (KIND_SET_STATUS, KIND_LOGOUT)
# Человеку сменили АТС (phone_control/relogin.py): телефон STATION_MIN_VERSION+ перечитывает учётку и перезапускается
# сам, без нового входа. Руководителю в меню статуса эта команда не нужна — её нет в KINDS.
KIND_STATION = 'station'
STATION_MIN_VERSION = (3, 22, 83)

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

# Заявка компьютера в первой сверке. open — оператор открыл телефон (запуск, вход): этот компьютер становится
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
    """Код статуса команды или сверки. None — незнакомый."""
    code = str(value or '').strip().lower()
    return code if code in STATUS_LABELS else None


def clean_claim(value):
    """Заявка из тела сверки: open | resume | None. true — тоже open."""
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


def poll_seconds(raw):
    """Пауза запасного опроса (телефон без потока). Мусор — по умолчанию."""
    try:
        value = int(str(raw).strip()) if raw not in (None, '') else POLL_DEFAULT_SEC
    except (TypeError, ValueError):
        value = POLL_DEFAULT_SEC
    return max(POLL_MIN_SEC, min(POLL_MAX_SEC, value))


def command_ttl_seconds(raw):
    try:
        value = int(str(raw).strip()) if raw not in (None, '') else COMMAND_TTL_DEFAULT_SEC
    except (TypeError, ValueError):
        value = COMMAND_TTL_DEFAULT_SEC
    return max(COMMAND_TTL_MIN_SEC, min(COMMAND_TTL_MAX_SEC, value))


def sync_online_seconds(poll_sec):
    """Телефон без потока «на связи», если сверялся не раньше двух пауз опроса назад (одна пропущенная —
    это сеть, а не выключенный компьютер)."""
    return 2 * int(poll_sec or POLL_DEFAULT_SEC) + 30


def stream_open_now(device, now):
    """Поток компьютера открыт сейчас (или только что закрылся и телефон переподключается)."""
    if not device or not device.get('stream_id'):
        return False
    closed = device.get('stream_closed_at')
    if closed is not None:
        return (now - closed).total_seconds() <= STREAM_RECONNECT_GRACE_SEC
    opened = device.get('stream_at')
    return opened is not None and (now - opened).total_seconds() <= STREAM_STALE_SEC


def is_online(device, now, poll_sec=POLL_DEFAULT_SEC):
    """«На связи»: открыт поток — или телефон без потока сверялся недавно (запасной опрос, первая сверка
    до открытия потока)."""
    if not device:
        return False
    if stream_open_now(device, now):
        return True
    last_seen = device.get('last_seen_at')
    return last_seen is not None and (now - last_seen).total_seconds() <= sync_online_seconds(poll_sec)


def is_active(device):
    """Рабочий компьютер оператора: заявлен, не вытеснен другим и не вышел из аккаунта."""
    return bool(device and device.get('claimed_at') is not None and device.get('superseded_at') is None
                and device.get('logged_out_at') is None)


def pick_device(devices, now, poll_sec=POLL_DEFAULT_SEC):
    """Какой компьютер оператора показать руководителю и куда слать команду: рабочий на связи, иначе
    рабочий вообще, иначе последний выходивший на связь. None — связи не было ни разу (старый телефон)."""
    devices = [d for d in (devices or []) if d]
    if not devices:
        return None

    def rank(device):
        return (1 if is_active(device) and is_online(device, now, poll_sec) else 0,
                1 if is_active(device) else 0,
                device.get('last_seen_at').timestamp() if device.get('last_seen_at') else 0.0)

    return max(devices, key=rank)


def event_allowed(device, event_at):
    """Пускать ли запрос телефона с этого компьютера.

    device   — строка компьютера (None — сверки с него не было: старый телефон или первый запрос после
               запуска, ещё до первой сверки; такие пускаем, как раньше);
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


def knows_station(device):
    """Телефон этого компьютера умеет команду KIND_STATION."""
    parts = re.findall(r'\d+', str((device or {}).get('version') or ''))
    return tuple(int(part) for part in parts[:3]) >= STATION_MIN_VERSION


def describe_command(kind, status):
    if kind == KIND_STATION:
        return 'перейти на другую АТС'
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
