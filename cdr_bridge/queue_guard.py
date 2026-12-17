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

Пауза по статусу iCORE (2.2.0)
------------------------------
07.12.2026, разбор «звонки ОП пропущены без причины»: статус телефона доходит до станции через
FOP2, и иногда не доходит. Перерыв, нажатый в первые секунды после запуска телефона (до входа в
FOP2) или восстановленный после перезапуска, станция не получает: вход в FOP2 ставит номер во все
очереди БЕЗ паузы, а телефон стоит в «не беспокоить» и отбивает каждый входящий (6752 07.12
00:53–01:24 — 268 отбитых вызовов, четыре клиента ждали 44–316 с и ушли; ещё три таких случая за
неделю). Оператор «Потока» в «Исходе» для FOP2 «доступен», а телефон входящие тоже отбивает.
Портал присылает коннектору статусы телефонов (номер → статус и сколько секунд в нём), и сторож
сверяет их с паузами очередей:
* статус из ICORE_PAUSE_STATUSES дольше ICORE_PAUSE_GRACE_SECONDS, а участник без паузы и не в
  разговоре — пауза во всех очередях (QueuePause без Queue) с причиной «iCORE: <статус>»;
* участник на паузе с ЭТОЙ причиной, а статус — «готов» дольше ICORE_UNPAUSE_GRACE_SECONDS —
  пауза снимается. Чужие паузы (Break, Wrapup, Training от FOP2) сторож не трогает никогда.
Статусы от портала старше ICORE_STATUSES_MAX_AGE — портал молчит, сторож не судит.

Две проверки подряд (2.2.1). 08.12.2026, первые сутки после выкладки: обе паузы сторожа (6751 в 05:13
и 6726 в 11:28) достались операторам, которые 11 и 4 секунды назад вернулись в «готов». FOP2 снимает
паузу сразу, а статус телефона доходит до портала и отдаётся из его кэша позже — сторож видел ещё
«перерыв». Телефон за секунду вернул в FOP2 свой статус, звонки не пострадали, но так быть не должно:
пауза — только если расхождение видно на проверках подряд и карта статусов на последней пришла позже
первой отметки хотя бы на ICORE_PAUSE_FRESH_SECONDS (PauseWatch), на деле — со второй проверки. Паузу,
которую снимают (телефон возвращает свой статус, человек на станции), сторож ставит одному номеру не
больше ICORE_PAUSE_MAX_PER_HOUR раз в час, дальше — сообщение, а не спор.

Не отвечает — убрать (2.2.0)
---------------------------
Очередь со стратегией `leastrecent` отдаёт каждый звонок тому, кто дольше всех без звонка, а номер,
который звонит и не отвечает, всегда «дольше всех» (02.12.2026 SIP 6651 на станции «Eshan Almas»:
клиент ждал 300 с, очередь 43 раза звонила только ему при шести свободных операторах; так же 6764
04–06.12 и Admin_OP 06.12). Отбой «занято» так не держит — очередь сразу берёт следующего, поэтому
считается только звон до конца: NOANSWER_LIMIT раз подряд звонил дольше NOANSWER_RING_MS и не взял
трубку — номер убирается из очередей. Предохранитель — не больше NOANSWER_MAX_PER_HOUR номеров в
час: больше — похоже на сбой станции или сети, тогда только сообщение.

Входящие очереди — только разрешённым (2.2.0)
--------------------------------------------
Владелец 07.12.2026: «для всех кроме основы рег в очереди входа полностью должен быть закрыт» и
«максимально безопасно от непонятных ситуаций несанкционированной регистрации людей на линии».
Настройка iCORE этого не обеспечивает: вход в FOP2 из браузера номером идёт мимо телефона
(02–03.12 SIP 6651 «Eshan Almas», 06.12 Admin_OP), уволенные и удалённые номера висят в очередях
неделями (6360, 6502, 6525, 6708), новый «Поток» входит, пока FOP2 не выключат руками (6781).
Портал присылает список: номера, которым iCORE разрешает очереди (оператор или стажёр, не уволен,
локальная АТС, действующий вход в FOP2 — по умолчанию «Основа», «Настройки SIP»), и входящие
очереди ОП (куда за 14 дней приходили входящие). Динамический участник входящей очереди ОП с
номером не из списка две проверки подряд убирается (QueueRemove); статичный — сообщение «правка в
FreePBX». Предохранители: список старше ALLOW_MAX_AGE или меньше ALLOW_MIN_EXTS номеров — не судим;
больше ALLOW_MAX_REMOVALS номеров разом — только сообщение (похоже на сбой списка).

Два отдела на станции (2.3.0)
-----------------------------
С переносом СЗоВ с Oktell (12.2026) у каждого отдела свои очереди и свои номера. Портал присылает
рядом со списком ОП списки остальных отделов (`zones`). Вход в FOP2 ставит номер во все очереди,
которые ему видны, и ошибка прав FOP2 поставила бы продавцов в очереди водителей, а операторов
СЗоВ — в очереди ОП. Номер из списка ДРУГОГО отдела опознан наверняка — это не сбой списка, поэтому
предел «не больше десяти разом» на него не действует: после перечитки FOP2 таких бывает полсотни.

Модуль чистый: ни сети, ни базы. Станцию спрашивает коннектор (cdr_bridge/pbx_connector.py).
"""

import re
from collections import deque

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
ACTION_PAUSED = 'paused'        # пауза по статусу iCORE
ACTION_UNPAUSED = 'unpaused'    # снята своя пауза: в iCORE снова «готов»
ACTIONS = (ACTION_REMOVED, ACTION_FAILED, ACTION_STATIC, ACTION_FOUND, ACTION_BLOCKED, ACTION_MANUAL,
           ACTION_PAUSED, ACTION_UNPAUSED)

# ── пауза по статусу iCORE ───────────────────────────────────────────────────
ICORE_PAUSE_PREFIX = 'iCORE: '
# Статусы телефона, в которых он входящие отбивает (DND): очередь им звонить не должна. «занят» и
# «соединение» — разговор и набор: станция видит их сама, это не повод для паузы.
ICORE_PAUSE_STATUSES = frozenset(('перерыв', 'тех причина', 'тренинг', 'офлайн', 'выключен', 'исход',
                                  'перезвон'))
ICORE_READY_STATUS = 'готов'
# FOP2 ставит паузу сам за секунду-две после смены статуса; сторож ждёт дольше, чтобы с ним не гоняться.
ICORE_PAUSE_GRACE_SECONDS = 30
ICORE_UNPAUSE_GRACE_SECONDS = 10
# Статусы от портала старше — портал недоступен: решать по ним нельзя.
ICORE_STATUSES_MAX_AGE = 180
# Пауза — когда расхождение видно и на карте статусов, пришедшей позже первой отметки хотя бы на столько:
# кэш статусов на портале — 10 с, плюс доставка статуса с телефона. На деле — со второй проверки.
ICORE_PAUSE_FRESH_SECONDS = 15
# Больше пауз одному номеру за час — её снимают (телефон возвращает в FOP2 свой статус): не спорить.
ICORE_PAUSE_MAX_PER_HOUR = 3
# Участник в разговоре, на звонке или на удержании — паузу сторож не ставит.
BUSY_DEVICE_STATES = frozenset((DEVICE_INUSE, DEVICE_BUSY, DEVICE_RINGING, DEVICE_RINGINUSE, DEVICE_ONHOLD))

# ── не отвечает ──────────────────────────────────────────────────────────────
# Звон дольше этого и без ответа — «звонил и не взял»: автоответ «Основы» — 2 с, отказ «занято» — 0 с,
# таймаут очередей ОП — 5 или 15 с.
NOANSWER_RING_MS = 4000
NOANSWER_LIMIT = 3
NOANSWER_RESET_SECONDS = 900      # прошлый «не взял» старше — счёт заново
NOANSWER_MAX_PER_HOUR = 5

# ── входящие очереди — только разрешённым ───────────────────────────────────
ALLOW_CONFIRM_RUNS = 2            # две проверки подряд (раз в минуту) — человека могли перевести минуту назад
ALLOW_MIN_EXTS = 3                # список короче — сбой на портале, а не «никому нельзя»
ALLOW_MAX_REMOVALS = 10           # разных номеров за одну проверку больше — только сообщение
ALLOW_MAX_AGE = 300               # список от портала старше — портал молчит, не судим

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


# ── пауза по статусу iCORE ───────────────────────────────────────────────────

def normalize_icore_statuses(raw, received_at, now):
    """Карта статусов от портала → {номер: (статус, секунд в нём на момент now)}.

    raw: {номер: [статус, секунд в нём на момент ответа портала]}. received_at — когда пришёл ответ
    (часы коннектора). Карта старше ICORE_STATUSES_MAX_AGE — пустая: портал молчит, судить нельзя."""
    if not isinstance(raw, dict) or received_at is None or now - received_at > ICORE_STATUSES_MAX_AGE:
        return {}
    elapsed = max(0.0, now - received_at)
    out = {}
    for ext, value in raw.items():
        ext = str(ext or '').strip()
        if not pbx_calls.EXT_RE.match(ext) or not isinstance(value, (list, tuple)) or len(value) < 2:
            continue
        status = str(value[0] or '').strip().lower()
        try:
            age = float(value[1]) + elapsed
        except (TypeError, ValueError):
            continue
        if status:
            out[ext] = (status, age)
    return out


def _by_interface(members):
    """Участники по интерфейсу: QueuePause без Queue действует сразу во всех очередях участника."""
    out = {}
    for member in members:
        if not member.get('ext') or not removable(member):
            continue
        row = out.setdefault(member['interface'], {
            'interface': member['interface'], 'ext': member['ext'], 'name': member.get('name') or '',
            'queues': [], 'unpaused': [], 'ours': [], 'dynamic': False, 'busy': False,
            'status': member.get('status')})
        row['queues'].append(member['queue'])
        if member.get('membership') == 'dynamic':
            row['dynamic'] = True
        if member.get('in_call') or member.get('status') in BUSY_DEVICE_STATES:
            row['busy'] = True
        if not member.get('paused'):
            row['unpaused'].append(member['queue'])
        elif str(member.get('paused_reason') or '').startswith(ICORE_PAUSE_PREFIX):
            row['ours'].append(member['queue'])
    return out


def icore_pause_plan(members, statuses):
    """Что сделать с паузами по статусам iCORE.

    members — из parse_queue_status; statuses — normalize_icore_statuses(...).
    → {'pause': [(участник, статус)], 'unpause': [(участник, статус)]}, участник — по интерфейсу
    ({interface, ext, name, queues, unpaused, ours, dynamic, busy}).

    Пауза: динамический участник без паузы хотя бы в одной очереди, не в разговоре, а телефон дольше
    ICORE_PAUSE_GRACE_SECONDS в статусе, где входящие отбиваются. Снятие: на паузе с причиной сторожа
    хотя бы в одной очереди, а телефон дольше ICORE_UNPAUSE_GRACE_SECONDS «готов». Номер без статуса
    в карте (нет iCORE Phone, телефон молчит) — не трогается."""
    plan = {'pause': [], 'unpause': []}
    if not statuses:
        return plan
    for row in sorted(_by_interface(members).values(), key=lambda r: r['interface']):
        found = statuses.get(row['ext'])
        if not found or not row['dynamic']:
            continue
        status, age = found
        if (status in ICORE_PAUSE_STATUSES and age >= ICORE_PAUSE_GRACE_SECONDS
                and row['unpaused'] and not row['busy']):
            plan['pause'].append((row, status))
        elif status == ICORE_READY_STATUS and age >= ICORE_UNPAUSE_GRACE_SECONDS and row['ours']:
            plan['unpause'].append((row, status))
    return plan


def icore_pause_reason(status):
    """Причина паузы сторожа — по ней сторож потом узнаёт свою паузу (ICORE_PAUSE_PREFIX)."""
    return (ICORE_PAUSE_PREFIX + str(status or '?'))[:60]


class PauseWatch:
    """Пауза по iCORE — только подтверждённая (2.2.1): «в iCORE перерыв, а станция держит свободным»
    видно на проверках подряд, и карта статусов на последней пришла позже первой отметки хотя бы на
    fresh_seconds — расхождение пережило обновление карты, а не старая карта у человека, который только
    что вернулся в «готов». Одному интерфейсу — не больше max_per_hour пауз за час: паузу снимают — не
    спорить."""

    def __init__(self, fresh_seconds=ICORE_PAUSE_FRESH_SECONDS, max_per_hour=ICORE_PAUSE_MAX_PER_HOUR):
        self.fresh_seconds = float(fresh_seconds)
        self.max_per_hour = int(max_per_hour)
        self.since = {}     # интерфейс → первая отметка подряд
        self.pauses = {}    # интерфейс → когда сторож ставил паузу, за последний час

    def review(self, planned, received_at, now):
        """planned — icore_pause_plan(...)['pause'] этой проверки; received_at — когда пришла карта
        статусов (часы коннектора). → {'pause': подтверждённые, 'capped': упёрлись в предел часа}."""
        keys = {row['interface'] for row, _status in planned}
        self.since = {key: at for key, at in self.since.items() if key in keys}
        self.pauses = {key: kept for key, kept in (
            (key, [at for at in times if now - at < 3600]) for key, times in self.pauses.items()) if kept}
        out = {'pause': [], 'capped': []}
        for row, status in planned:
            first = self.since.setdefault(row['interface'], now)
            if received_at is None or received_at - first < self.fresh_seconds:
                continue
            if len(self.pauses.get(row['interface'], ())) >= self.max_per_hour:
                out['capped'].append((row, status))
            else:
                out['pause'].append((row, status))
        return out

    def paused(self, interface, now):
        """Пауза поставлена: отметки подряд — заново, пауза — в счёт предела часа."""
        self.since.pop(interface, None)
        self.pauses.setdefault(interface, []).append(now)


# ── не отвечает ──────────────────────────────────────────────────────────────

class NoAnswerWatch:
    """Счёт «звонил до конца и не взял трубку» подряд, по интерфейсу участника.

    Отбой «занято» (звон короче NOANSWER_RING_MS) счёт не трогает: так отказывает телефон на перерыве
    или в разговоре, и очередь при этом сразу берёт следующего. Ответ (AgentConnect) счёт обнуляет;
    прошлый «не взял» старше NOANSWER_RESET_SECONDS — счёт с начала."""

    def __init__(self, limit=NOANSWER_LIMIT, ring_ms=NOANSWER_RING_MS, reset_seconds=NOANSWER_RESET_SECONDS,
                 max_per_hour=NOANSWER_MAX_PER_HOUR):
        self.limit = int(limit)
        self.ring_ms = int(ring_ms)
        self.reset_seconds = float(reset_seconds)
        self.max_per_hour = int(max_per_hour)
        self.streak = {}          # интерфейс → {count, last, ext, name, queues, ring_ms}
        self.removals = deque()   # когда сторож убирал «неотвечающих» (для предела в час)

    def ring_no_answer(self, interface, ext, name, queue, ring_ms, now):
        """AgentRingNoAnswer. → True, если интерфейс набрал предел (пора убирать)."""
        interface = str(interface or '').strip()
        if not interface or not ext:
            return False
        try:
            ring_ms = int(float(ring_ms))
        except (TypeError, ValueError):
            return False
        if ring_ms < self.ring_ms:
            return False
        row = self.streak.get(interface)
        if row is None or now - row['last'] > self.reset_seconds:
            row = self.streak[interface] = {'count': 0, 'last': now, 'ext': ext, 'name': name or '',
                                            'queues': set(), 'ring_ms': 0}
        row['count'] += 1
        row['last'] = now
        row['ring_ms'] = max(row['ring_ms'], ring_ms)
        if queue:
            row['queues'].add(str(queue))
        if name:
            row['name'] = name
        return row['count'] >= self.limit

    def answered(self, interface):
        """AgentConnect: человек снял трубку — счёт с начала."""
        self.streak.pop(str(interface or '').strip(), None)

    def due(self, now):
        """Интерфейсы, набравшие предел (свежие), — по порядку."""
        return sorted(interface for interface, row in self.streak.items()
                      if row['count'] >= self.limit and now - row['last'] <= self.reset_seconds)

    def info(self, interface):
        return self.streak.get(interface)

    def capped(self, now):
        """Предел «убрано за час» исчерпан — дальше только сообщать."""
        while self.removals and now - self.removals[0] > 3600:
            self.removals.popleft()
        return len(self.removals) >= self.max_per_hour

    def done(self, interface, now, removed=True):
        """Интерфейс обработан (убран или решено не убирать) — счёт по нему с начала."""
        self.streak.pop(interface, None)
        if removed:
            self.removals.append(now)


# ── входящие очереди — только разрешённым ───────────────────────────────────

def _allow_rule(raw):
    return {
        'exts': {str(e).strip() for e in (raw.get('exts') or []) if pbx_calls.EXT_RE.match(str(e or '').strip())},
        'queues': {str(q).strip() for q in (raw.get('queues') or []) if _QUEUE_NAME_RE.match(str(q or '').strip())},
    }


def normalize_queue_allow(raw, received_at, now):
    """Список от портала → {'exts': номера, 'queues': входящие очереди ОП} или None (нет, старый,
    подозрительно мал — не судим). С 2.3.0 рядом бывает 'zones' — [{'name', 'exts', 'queues'}]
    остальных отделов станции; отдел без имени или без очередей пропускается."""
    if not isinstance(raw, dict) or received_at is None or now - received_at > ALLOW_MAX_AGE:
        return None
    allow = _allow_rule(raw)
    if len(allow['exts']) < ALLOW_MIN_EXTS or not allow['queues']:
        return None
    zones = [dict(_allow_rule(item), name=str(item.get('name') or '').strip()[:24])
             for item in raw.get('zones') or [] if isinstance(item, dict)]
    zones = [zone for zone in zones if zone['name'] and zone['queues']]
    if zones:
        allow['zones'] = zones
    return allow


def unallowed(members, allow, queue_names=()):
    """Участники входящих очередей отдела с номером не из его списка. Только вида «агент FreePBX
    / телефон с номером станции» (removable): внешние номера и чужие схемы сторож не судит; в
    разговоре — не сейчас. Номер из списка другого отдела получает foreign — {'queue_of', 'ext_of'}.
    У отдела с подозрительно коротким списком судим только таких: его людей мы ещё не знаем."""
    if not allow:
        return []
    rules = [dict(allow, name='ОП')] + list(allow.get('zones') or [])
    out = []
    for member in members:
        if member.get('in_call') or not removable(member, queue_names):
            continue
        rule = next((item for item in rules if member['queue'] in item['queues']), None)
        if rule is None or member['ext'] in rule['exts']:
            continue
        other = next((item for item in rules if item is not rule and member['ext'] in item['exts']), None)
        if other is not None:
            out.append(dict(member, foreign={'queue_of': rule['name'], 'ext_of': other['name']}))
        elif len(rule['exts']) >= ALLOW_MIN_EXTS:
            out.append(member)
    return out


def unallowed_reason(member):
    """Почему номеру в этой очереди не место — словами для журнала «Очереди»."""
    foreign = member.get('foreign')
    if foreign:
        return 'это номер отдела «%s», в очередях «%s» он не принимает' % (foreign['ext_of'], foreign['queue_of'])
    return 'номера нет среди тех, кому iCORE разрешает входящие очереди (вход в FOP2 в «Настройках SIP»)'


class AllowWatch:
    """Счёт «не из списка» подряд по участнику (очередь, интерфейс): приговор — на ALLOW_CONFIRM_RUNS."""

    def __init__(self, confirm_runs=ALLOW_CONFIRM_RUNS, max_removals=ALLOW_MAX_REMOVALS):
        self.confirm_runs = int(confirm_runs)
        self.max_removals = int(max_removals)
        self.streak = {}

    def review(self, found):
        """found — unallowed(...) этой проверки. → {'remove': подтверждённые, 'blocked': причина или ''}."""
        keys = {(m['queue'], m['interface']) for m in found}
        self.streak = {key: count for key, count in self.streak.items() if key in keys}
        for key in keys:
            self.streak[key] = self.streak.get(key, 0) + 1
        confirmed = [m for m in found if self.streak[(m['queue'], m['interface'])] >= self.confirm_runs]
        # Номер другого отдела опознан его списком — предел массовой уборки не про него.
        known = [m for m in confirmed if m.get('foreign')]
        unknown = [m for m in confirmed if not m.get('foreign')]
        numbers = sorted({m['ext'] for m in unknown})
        if len(numbers) > self.max_removals:
            for member in unknown:
                self.forget(member)
            return {'remove': known, 'blocked': 'в входящих очередях %d номеров не из списка iCORE (%s…) — похоже на '
                                                'сбой списка, ничего не трогаю' % (len(numbers), ', '.join(numbers[:10]))}
        return {'remove': confirmed, 'blocked': ''}

    def forget(self, member):
        self.streak.pop((member['queue'], member['interface']), None)
