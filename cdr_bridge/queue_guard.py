# -*- coding: utf-8 -*-
"""Сторож очередей станции: номер, которого на АТС больше нет, убирается из очередей.

Зачем
-----
06.12.2026 из чата ОП: «звонки не поступают со вчера… айвиар бесконечно крутит, поступает только
глобал и ноль». 04.12 в 11:07 оператору «Потока» сменили номер 6764 → 6777. На станции 6764
удалили, а из входящих очередей (3000, 3001, 3006, 3007, 3008, 3010, 3030, 3034, 3035, 3037, 3041)
он не ушёл. Очередь со стратегией `leastrecent` выбирает того, кто дольше всех без звонка, а номер,
который никогда не берёт трубку, всегда «дольше всех». Получалось 5 секунд звона в пустоту, пауза
и снова он: двое суток живым операторам станция почти не звонила. Из 463 звонков «Центра
регистрации» разговоров было 15, а 420 ушли на 6764. Пока на 6764 сидел телефон в «Исходе», он
отвечал «занято», и очередь сразу шла дальше — вреда не было.

Мёртвый участник — все условия сразу
------------------------------------
* интерфейс — стандартный агент FreePBX `Local/<номер>@from-queue/n` или телефон `PJSIP/<номер>`
  (остальное — внешние номера, чужие схемы — сторож не трогает никогда);
* номер — не номер очереди станции (очередь в очереди — не человек);
* номера нет в справочнике станции (`asterisk.users` — то, что видно в FreePBX);
* и нет его подсказки (hint) в живом плане набора: ExtensionState отвечает `Status: -1` с пустым
  `Hint` — Asterisk не знает, куда звонить на этот номер. Два независимых источника: базу
  читает FreePBX, план набора — сам Asterisk после «Apply Config»;
* участник не в разговоре;
* так видно CONFIRM_RUNS проверок подряд (раз в минуту, то есть не меньше двух минут): номер,
  который переносят в FreePBX, или «Apply Config» посреди проверки за смерть не сойдут.

Состояние устройства (Status) в приговор не входит: у удалённого номера станция может держать
его устаревшим («свободен»), а именно такой номер очередь и выбирает. Оно только показывается.

Предохранители — тогда ничего не убирается, только сообщение
------------------------------------------------------------
* справочник станции не прочитан или подозрительно мал (меньше MIN_DIRECTORY номеров);
* из справочника между двумя проверками разом пропало больше MAX_SUDDEN_LOSS номеров, которые
  стоят в очередях, — похоже на сбой чтения. Если номера и правда удалили пачкой, на следующей
  проверке они уже не «пропавшие», а давно отсутствующие, и уборка идёт своим чередом.
  Старый мусор так не тормозит: 06.12.2026 на станции кроме 6764 нашлось ещё 11 удалённых номеров
  в очередях (6360, 6525, 6708 на паузе во входящих и восемь в неработающей 7001) — первая версия
  с порогом «больше трёх мёртвых разом» стояла бы из-за них вечно;
* мёртвых номеров больше MAX_DEAD_NUMBERS — так много не бывает, только сообщить;
* участник статичный, то есть вписан в настройки очереди FreePBX. QueueRemove его не уберёт, а
  после «Apply Config» он вернётся: нужна правка в FreePBX, о ней и сообщаем.

Модуль чистый: ни сети, ни базы. Станцию спрашивает коннектор (cdr_bridge/pbx_connector.py).
"""

import re

from cdr import pbx_calls

# Проверка раз в минуту: мёртвым номер становится на третьей подряд — через две минуты.
CHECK_SECONDS = 60.0
CONFIRM_RUNS = 3
MAX_SUDDEN_LOSS = 3
MAX_DEAD_NUMBERS = 50
MIN_DIRECTORY = 20
# Сообщение о том, что сторож не может убрать номер сам (статичный участник, сработал
# предохранитель, режим «только сообщать»), повторяется не чаще, чем раз в столько секунд.
REPEAT_NOTICE_SECONDS = 6 * 3600

MODE_AUTO, MODE_REPORT, MODE_OFF = 'auto', 'report', 'off'
MODES = (MODE_AUTO, MODE_REPORT, MODE_OFF)

# Состояния устройства Asterisk (enum ast_device_state) — поле Status у QueueMember.
DEVICE_UNKNOWN = 0
DEVICE_NOT_INUSE = 1
DEVICE_INUSE = 2
DEVICE_BUSY = 3
DEVICE_INVALID = 4
DEVICE_UNAVAILABLE = 5
DEVICE_RINGING = 6
DEVICE_RINGINUSE = 7
DEVICE_ONHOLD = 8
# Устройство «не живое»: станция не знает такого, телефон не зарегистрирован, или состояние
# неизвестно. У номера, на котором сидит телефон, — одно из остальных.
NOT_LIVE_STATES = frozenset((DEVICE_UNKNOWN, DEVICE_INVALID, DEVICE_UNAVAILABLE))

# Что сторож сообщает порталу (queue_events.action).
ACTION_REMOVED = 'removed'      # убрал сам
ACTION_FAILED = 'failed'        # пытался убрать, станция отказала
ACTION_STATIC = 'static'        # мёртвый, но вписан в настройки очереди — нужна правка в FreePBX
ACTION_FOUND = 'found'          # мёртвый, режим «только сообщать»
ACTION_BLOCKED = 'blocked'      # сработал предохранитель — ничего не тронуто
ACTION_MANUAL = 'manual'        # убран по кнопке с портала
ACTIONS = (ACTION_REMOVED, ACTION_FAILED, ACTION_STATIC, ACTION_FOUND, ACTION_BLOCKED, ACTION_MANUAL)

_HINT_RE = re.compile(r'^hint:([^@]+)@(.+)$')
_QUEUE_NAME_RE = re.compile(r'^[0-9A-Za-z_\-]{1,32}$')
# Кого сторож вообще может счесть мёртвым: агент FreePBX и телефон напрямую.
_REMOVABLE_RE = re.compile(r'^(?:Local/(\d{3,5})@from-queue(?:/n)?|PJSIP/(\d{3,5}))$')
DEFAULT_HINT_CONTEXT = 'ext-local'


def normalize_mode(value):
    """Режим от портала → один из MODES; незнакомое — «только сообщать»: убирать без явного
    разрешения портала нельзя."""
    value = str(value or '').strip().lower()
    return value if value in MODES else MODE_REPORT


def _int(value, default=0):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def member_ext(location, state_interface=''):
    """Внутренний номер участника: `Local/6764@from-queue/n`, `PJSIP/6764`, `hint:6764@ext-local`.
    Не номер станции (внешний номер, чужой интерфейс) — ''."""
    ext = pbx_calls.ext_of_interface(location)
    if ext:
        return ext
    match = _HINT_RE.match(str(state_interface or '').strip())
    if match and pbx_calls.EXT_RE.match(match.group(1)):
        return match.group(1)
    return ''


def hint_context(state_interface):
    """Контекст подсказки номера: из `hint:6764@ext-local`, иначе стандартный у FreePBX."""
    match = _HINT_RE.match(str(state_interface or '').strip())
    return match.group(2) if match else DEFAULT_HINT_CONTEXT


def parse_queue_status(items):
    """События ответа QueueStatus → (участники, параметры очередей).

    Участник: {queue, interface, state_interface, ext, name, membership, penalty, status, paused,
    paused_reason, calls_taken, last_call, in_call}. Параметры: {очередь: {strategy, calls,
    completed, abandoned, holdtime, talktime}}. Чужие события (QueueEntry — ждущие клиенты) и
    строки без очереди или интерфейса пропускаются."""
    members, params = [], {}
    for item in items or []:
        if not isinstance(item, dict):
            continue
        event = item.get('Event')
        queue = str(item.get('Queue') or '').strip()
        if not queue or not _QUEUE_NAME_RE.match(queue):
            continue
        if event == 'QueueParams':
            params[queue] = {
                'strategy': str(item.get('Strategy') or '')[:24],
                'calls': _int(item.get('Calls')),
                'completed': _int(item.get('Completed')),
                'abandoned': _int(item.get('Abandoned')),
                'holdtime': _int(item.get('Holdtime')),
                'talktime': _int(item.get('TalkTime')),
            }
        elif event == 'QueueMember':
            location = str(item.get('Location') or item.get('Interface') or '').strip()
            if not location:
                continue
            state_interface = str(item.get('StateInterface') or '').strip()
            members.append({
                'queue': queue,
                'interface': location[:120],
                'state_interface': state_interface[:120],
                'ext': member_ext(location, state_interface),
                'name': str(item.get('Name') or item.get('MemberName') or '').strip()[:80],
                'membership': str(item.get('Membership') or '').strip().lower()[:12],
                'penalty': _int(item.get('Penalty')),
                'status': _int(item.get('Status'), DEVICE_UNKNOWN),
                'paused': str(item.get('Paused') or '0').strip() == '1',
                'paused_reason': str(item.get('PausedReason') or '').strip()[:60],
                'calls_taken': _int(item.get('CallsTaken')),
                'last_call': _int(item.get('LastCall')),
                'in_call': str(item.get('InCall') or '0').strip() == '1',
            })
    members.sort(key=lambda m: (m['queue'], m['ext'] or m['interface']))
    return members, params


def hint_missing(reply):
    """Ответ ExtensionState → True (подсказки нет: номера в плане набора нет), False (есть),
    None (ответ не понять — считать «не знаю», то есть не мёртвый)."""
    if not isinstance(reply, dict) or reply.get('Response') != 'Success':
        return None
    status = str(reply.get('Status') or '').strip()
    hint = str(reply.get('Hint') or '').strip()
    if status == '-1' and not hint:
        return True
    if hint or (status and status != '-1'):
        return False
    return None


def directory_plausible(directory):
    """Справочник станции годится для приговора: прочитан и не подозрительно мал."""
    return directory is not None and len(directory) >= MIN_DIRECTORY


def removable(member, queue_names=()):
    """Участник такого вида, что сторож вправе его судить: агент FreePBX или телефон с номером
    станции, и номер — не номер очереди."""
    match = _REMOVABLE_RE.match(str(member.get('interface') or ''))
    if not match:
        return False
    ext = match.group(1) or match.group(2)
    return bool(ext) and ext == member.get('ext') and ext not in set(queue_names or ())


def suspects(members, directory, queue_names=()):
    """{номер: контекст подсказки} участников, которых нет в справочнике станции: их и надо
    проверить по плану набора. Справочник не прочитан или мал — подозреваемых нет: без него
    приговора не будет."""
    if not directory_plausible(directory):
        return {}
    out = {}
    for member in members:
        ext = member['ext']
        if ext and ext not in directory and ext not in out and removable(member, queue_names):
            out[ext] = hint_context(member['state_interface'])
    return out


class Guard:
    """Память между проверками: сколько проверок подряд участник мёртв и о чём уже сообщали."""

    def __init__(self, confirm_runs=CONFIRM_RUNS, max_dead_numbers=MAX_DEAD_NUMBERS,
                 max_sudden_loss=MAX_SUDDEN_LOSS, repeat_notice_seconds=REPEAT_NOTICE_SECONDS):
        self.confirm_runs = int(confirm_runs)
        self.max_dead_numbers = int(max_dead_numbers)
        self.max_sudden_loss = int(max_sudden_loss)
        self.repeat_notice_seconds = float(repeat_notice_seconds)
        self.streak = {}        # (queue, interface) → проверок подряд «мёртв»
        self.noticed = {}       # (что, очередь, интерфейс) → когда сообщили
        self.last_directory = None  # справочник прошлой проверки: кто из него «пропал» только что

    @staticmethod
    def _dead_now(member, directory, hints, queue_names):
        ext = member['ext']
        if not ext or ext in directory or not removable(member, queue_names):
            return False
        if hints.get(ext) is not True:
            return False
        return not member['in_call']

    def review(self, members, directory, hints, queue_names=()):
        """Одна проверка. members — из parse_queue_status; directory — set номеров станции или None;
        hints — {номер: hint_missing(...)} по подозреваемым; queue_names — номера очередей станции.

        → {'dead': [участники, мёртвые CONFIRM_RUNS проверок подряд], 'blocked': причина или '',
           'watch': [мёртвые, но ещё не подтверждённые]}."""
        if not directory_plausible(directory):
            # Без справочника приговоров нет, и счёт «подряд» обрывается: после сбоя чтения
            # номер должен заново набрать все проверки.
            self.streak = {}
            reason = ('справочник номеров станции не прочитан' if directory is None
                      else 'в справочнике станции подозрительно мало номеров (%d)' % len(directory))
            return {'dead': [], 'watch': [], 'blocked': reason}
        hints = hints or {}
        queue_names = set(queue_names or ())
        dead_now = [m for m in members if self._dead_now(m, directory, hints, queue_names)]
        dead_keys = {(m['queue'], m['interface']) for m in dead_now}
        # Кто перестал быть мёртвым хоть на одну проверку — считает заново.
        self.streak = {key: count for key, count in self.streak.items() if key in dead_keys}
        for member in dead_now:
            key = (member['queue'], member['interface'])
            self.streak[key] = self.streak.get(key, 0) + 1
        numbers = sorted({m['ext'] for m in dead_now})
        previous, self.last_directory = self.last_directory, set(directory)
        # Только что пропавшие: в прошлой проверке номер в справочнике был. Много таких разом —
        # сбой чтения справочника, а не уборка. Счёт обнуляется: если номера и правда удалили
        # пачкой, на следующей проверке они уже не «только что пропавшие» и пойдут своим чередом.
        sudden = [n for n in numbers if previous is not None and n in previous]
        if len(sudden) > self.max_sudden_loss:
            self.streak = {}
            return {'dead': [], 'watch': dead_now,
                    'blocked': 'из справочника станции разом пропали %d номеров из очередей (%s) — похоже '
                               'на сбой чтения, ничего не трогаю' % (len(sudden), ', '.join(sudden[:10]))}
        if len(numbers) > self.max_dead_numbers:
            self.streak = {}
            return {'dead': [], 'watch': dead_now,
                    'blocked': 'в очередях %d номеров, которых нет на станции (%s…) — так много не бывает, '
                               'ничего не трогаю' % (len(numbers), ', '.join(numbers[:10]))}
        confirmed = [m for m in dead_now if self.streak[(m['queue'], m['interface'])] >= self.confirm_runs]
        watch = [m for m in dead_now if self.streak[(m['queue'], m['interface'])] < self.confirm_runs]
        return {'dead': confirmed, 'watch': watch, 'blocked': ''}

    def forget(self, member):
        """Участник убран — счёт по нему больше не нужен."""
        self.streak.pop((member['queue'], member['interface']), None)

    def should_notice(self, kind, queue, interface, now):
        """Сообщать ли снова: одно и то же «не могу убрать» — не чаще repeat_notice_seconds."""
        key = (kind, queue, interface)
        last = self.noticed.get(key)
        if last is not None and now - last < self.repeat_notice_seconds:
            return False
        self.noticed[key] = now
        # Старые отметки не копятся: номер, о котором сообщали сутки назад, давно мог уйти.
        edge = now - 4 * self.repeat_notice_seconds
        for stale in [k for k, at in self.noticed.items() if at < edge]:
            self.noticed.pop(stale, None)
        return True


def snapshot_members(members, directory):
    """Участники для портала: то, что видно на экране «Очереди», и есть ли номер на станции
    (None — справочник не прочитан, сказать нельзя)."""
    out = []
    for member in members:
        ext = member['ext']
        on_station = None
        if directory is not None and ext:
            on_station = ext in directory
        out.append({
            'queue': member['queue'], 'interface': member['interface'], 'ext': ext,
            'name': member['name'], 'membership': member['membership'], 'status': member['status'],
            'paused': member['paused'], 'paused_reason': member['paused_reason'],
            'calls_taken': member['calls_taken'], 'last_call': member['last_call'],
            'in_call': member['in_call'], 'on_station': on_station,
        })
    return out


def snapshot_signature(members, params):
    """Отпечаток состава для «изменилось ли»: кто в какой очереди, как вписан, живое ли
    устройство, есть ли номер на станции. Пауза, разговор и счётчики звонков в него не входят:
    они меняются после каждого звонка (пауза «Wrapup»), и состав уходил бы порталу каждую
    минуту. Их освежает отправка раз в QUEUES_REPORT_SECONDS."""
    rows = tuple((m['queue'], m['interface'], m['membership'],
                  m['status'] in NOT_LIVE_STATES, m.get('on_station')) for m in members)
    strategies = tuple(sorted((q, p.get('strategy')) for q, p in (params or {}).items()))
    return hash((rows, strategies))


def event(action, member=None, message='', at=None, queue='', interface='', ext=''):
    """Событие сторожа для портала."""
    member = member or {}
    return {
        'action': action,
        'queue': str(member.get('queue') or queue or '')[:32],
        'interface': str(member.get('interface') or interface or '')[:120],
        'ext': str(member.get('ext') or ext or '')[:8],
        'name': str(member.get('name') or '')[:80],
        'membership': str(member.get('membership') or '')[:12],
        'message': str(message or '')[:300],
        'at': at,
    }
