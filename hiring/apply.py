# -*- coding: utf-8 -*-
"""Анкета кандидата по QR (задача IC-373): страница icorehub.kz/job без входа в портал — карточка в общем пуле
«Воронки найма» с источником «QR-анкета».

Владелец 10.12.2026: «своя страница, да имя спрашивать, класть в общий список и с пометкой, нужно максимальная
степень безопасности чтобы не было спама». QR стоит в финале рекламного ролика вакансии оператора контакт-центра
(ТЗ ролика: «В анкете: возраст, свободное владение казахским и русским, удобное время смен, телефон»).

Здесь — правила без сети: поля анкеты, пометка «не подходит», задача на вычисление, отпечатки телефона и адреса,
потолки и запросы журнала. Приём одной транзакцией — HiringService.apply_form, ручки — routes.build_hiring_apply_blueprint,
страница — src/job/.

Ручка открыта всему интернету, поэтому защита слоями; каждый слой дёшев для человека и дорог для бота:

1. Задача на вычисление (proof of work, как у ALTCHA): страница берёт задачу и, пока человек заполняет анкету, в фоне
   перебирает числа, пока SHA-256(salt + число) не совпадёт с challenge. Задача подписана HMAC ключом сервера — выдача
   ничего не пишет в базу, и поток запросов задач её не нагружает. Без решения отправка не принимается.
2. Сложность растёт с потоком: чем больше анкет за 10 минут, тем дольше перебор (до ×64 при наплыве).
3. Задача одноразовая (hiring_apply_nonces) и живёт 30 минут; отправка раньше 3 секунд после выдачи — признак
   скрипта: страница сама так быстро не шлёт.
4. Поле-ловушка, которого человек не видит: заполнено — ответ «принято», а в воронку ничего не идёт.
5. Строгие поля: казахстанский номер, имя буквами, возраст числом, ответы — только из списков.
6. С одного телефона — одна анкета в сутки: повтор отвечает «принято», но карточку и рекрутера не трогает.
7. С одного адреса — не больше 30 анкет за 10 минут. Адрес — только публичный: за шлюзом прода приложение видит
   внутренний адрес шлюза, и тогда этот слой молчит, иначе он стал бы общим потолком на всех.
8. Общий потолок — 300 карточек в час (новых и повторов): сверх него «попробуй позже», воронку не завалит, что бы ни
   случилось. Тихие повторы и телефоны сотрудников в воронку ничего не кладут — потолок не тратят, иначе бот закрыл бы
   анкету людям, не заведя ни одной карточки. На потолке база не пишет ничего, а решённая задача остаётся годной.
9. Ответ наружу один — «принято»: по нему не узнать, сотрудник ли это, есть ли карточка, сработала ли ловушка.
10. Журнал (hiring_apply_log) без номеров и адресов — только их HMAC-отпечатки для счётчиков; живёт 30 дней.

Выключить приём — выключить источник «QR-анкета» в «Настройки → Источники»: страница скажет, что приём закрыт.
"""

import collections
import contextlib
import hashlib
import hmac
import ipaddress
import re
import secrets
import threading
import time
import unicodedata

# ─── Поля анкеты ──────────────────────────────────────────────────────────────

NAME_MIN, NAME_MAX = 2, 60
AGE_MIN, AGE_MAX = 14, 80
# Пометка «не подходит» по возрасту. В ТЗ ролика и в воронке порога нет (есть только причина отказа «Не подходит по
# возрасту»); 18 — совершеннолетие: смены в ролике «с 10 до 21 или ночью», а ночью несовершеннолетним работать нельзя.
# Другой порог — эта цифра и та же в src/job/jobForm.js (тест сверяет).
ADULT_AGE = 18
# Вопросы с выбором — коды и подписи, как на странице (src/job/jobForm.js, тест сверяет буквально).
LANGUAGES = (('both', 'Да, на обоих'), ('ru', 'Только на русском'), ('kk', 'Только на казахском'))
SHIFTS = (('morning', 'Утро'), ('day', 'День'), ('evening', 'Вечер'), ('night', 'Ночь'), ('any', 'В любое время'))
# «В любое время» (владелец 11.12.2026) покрывает все смены: рядом с ним отдельные смены — лишние, в карточку уходит оно одно.
SHIFT_ANY = 'any'
# Пометка «не подходит» (владелец: «класть в общий список и с пометкой») — коды по порядку показа. Подписи — у
# интерфейса (hiringMeta.js FORM_UNFIT_LABELS).
UNFIT_CODES = ('age', 'no_kk', 'no_ru')
VACANCY_TEXT = 'Оператор контакт-центра'
ACTOR = 'Анкета по QR'
# Поле-ловушка: на странице его не видно (вне экрана, без фокуса, без автозаполнения), заполняет только бот.
HONEYPOT_FIELD = 'website'
MAX_BODY = 8 * 1024

_SPACES = re.compile(r'\s+')
# Слова из букв (казахские тоже — это буквы Юникода), между словами — пробел, дефис, апостроф или точка с пробелом
# («А. Серикова»): ни цифр, ни ссылок, ни знаков.
_NAME = re.compile(r"^[^\W\d_]+(?:(?:[\-'’ʼ.] ?| )[^\W\d_]+)*\.?$")
_AGE = re.compile(r'^\d{1,3}$')
_PHONE_DIGITS = re.compile(r'\D+')

ERRORS = {
    'name': 'Напиши имя буквами',
    'phone': 'Нужен казахстанский номер: +7 7XX XXX XX XX',
    'age': 'Укажи возраст числом',
    'age_range': 'Проверь возраст',
    'languages': 'Выбери ответ',
    'shifts': 'Выбери хотя бы одно время',
    'consent': 'Без согласия мы не сможем позвонить',
}


def normalize_phone(value):
    """+77XXXXXXXXX или None: только казахстанский номер (после +7 — семёрка), 10 цифр, 11 с ведущей 7 или 8, «+7».
    Российские +7 9XX и городские +7 4XX сюда не проходят — по ним вакансия в Алматы не звонит."""
    digits = _PHONE_DIGITS.sub('', str(value or ''))
    if len(digits) == 11 and digits[0] in '78':
        digits = digits[1:]
    if len(digits) != 10 or digits[0] != '7':
        return None
    return '+7' + digits


def clean_name(value):
    if not isinstance(value, str):
        return None
    name = _SPACES.sub(' ', unicodedata.normalize('NFC', value)).strip()
    if not NAME_MIN <= len(name) <= NAME_MAX or not _NAME.match(name):
        return None
    # [^\W\d_] пускает и числовые знаки вроде «²» или «Ⅻ» — буквами считаем только буквы, как \p{L} на странице.
    if not all(char.isalpha() or char in " -'’ʼ." for char in name):
        return None
    if sum(1 for char in name if char.isalpha()) < NAME_MIN:
        return None
    return name


def clean_form(raw):
    """Анкета страницы → (анкета, ошибки по полям). Ошибки — тексты под полем, те же, что показывает страница."""
    raw = raw if isinstance(raw, dict) else {}
    form, errors = {}, {}
    name = clean_name(raw.get('name'))
    if name:
        form['name'] = name
    else:
        errors['name'] = ERRORS['name']
    phone = normalize_phone(raw.get('phone')) if isinstance(raw.get('phone'), str) else None
    if phone:
        form['phone'] = phone
    else:
        errors['phone'] = ERRORS['phone']
    age = raw.get('age')
    if isinstance(age, str) and _AGE.match(age.strip()):
        age = int(age.strip())
    if isinstance(age, int) and not isinstance(age, bool):
        if AGE_MIN <= age <= AGE_MAX:
            form['age'] = age
        else:
            errors['age'] = ERRORS['age_range']
    else:
        errors['age'] = ERRORS['age']
    language = raw.get('languages')
    if language in dict(LANGUAGES):
        form['languages'] = language
    else:
        errors['languages'] = ERRORS['languages']
    shifts = raw.get('shifts')
    picked = set(shifts) if isinstance(shifts, list) and all(isinstance(item, str) for item in shifts) else set()
    codes = [code for code, _label in SHIFTS if code in picked]
    if codes and len(picked) == len(codes):
        form['shifts'] = [SHIFT_ANY] if SHIFT_ANY in codes else codes
    else:
        errors['shifts'] = ERRORS['shifts']
    if raw.get('consent') is True:
        form['consent'] = True
    else:
        errors['consent'] = ERRORS['consent']
    return form, errors


def unfit_reasons(form):
    """Почему кандидат не подходит — коды UNFIT_CODES по порядку; пусто — подходит. Только по ответам анкеты."""
    reasons = []
    if int(form['age']) < ADULT_AGE:
        reasons.append('age')
    if form['languages'] == 'ru':
        reasons.append('no_kk')
    elif form['languages'] == 'kk':
        reasons.append('no_ru')
    return reasons


def card_answers(form):
    """Ответы в карточку (hiring_cards.form_answers): имя и телефон — в своих колонках, согласие — сама отправка."""
    return {'age': int(form['age']), 'languages': form['languages'], 'shifts': list(form['shifts']),
            'unfit': unfit_reasons(form)}


# ─── Задача на вычисление ─────────────────────────────────────────────────────

CHALLENGE_TTL = 30 * 60
MIN_FILL_SECONDS = 3
CLOCK_SKEW = 5
# Перебор в среднем — половина maxnumber хешей. Замер 10.12.2026: SHA-256 страницы (src/job/pow.js) — 3,7 млн хешей/с
# в node на Mac M-серии; телефоны в 3–10 раз медленнее. База — около секунды на телефоне, и то в фоне, пока человек
# пишет имя.
BASE_MAXNUMBER = 1_000_000
# Анкет за 10 минут → множитель перебора: живой поток после показа ролика в аудитории (десятки за 10 минут) — ×2–×8,
# секунды в фоне; полторы сотни — это уже не люди, ×32 — десятки секунд на каждую попытку.
DIFFICULTY = ((150, 32), (60, 8), (20, 2))
_SALT = re.compile(r'^[0-9a-f]{24}\.(\d{10})\.(\d{1,9})\.$')
_HEX64 = re.compile(r'^[0-9a-f]{64}$')


class Keys:
    """Ключи из секрета сервера: на подпись задач и на отпечатки — разные, назначения не смешиваются. Секрет общий у
    всех копий API (JWT_SECRET), иначе задачу, выданную одной копией, не приняла бы другая."""

    def __init__(self, secret):
        raw = secret.encode('utf-8') if isinstance(secret, str) else bytes(secret or b'')
        if len(raw) < 16:
            raise ValueError('hiring apply: секрет короче 16 байт')
        self.pow = hmac.new(raw, b'hiring-apply/pow/v1', hashlib.sha256).digest()
        self.ids = hmac.new(raw, b'hiring-apply/ids/v1', hashlib.sha256).digest()


def maxnumber_for(recent, per_minute=0):
    """Сложность задачи — что строже: по анкетам за 10 минут (DIFFICULTY, из базы) или по задачам, выданным процессом за
    минуту (PRESSURE): поток запросов сам делает каждую следующую задачу дороже."""
    factor = 1
    for table, value in ((DIFFICULTY, recent), (PRESSURE, per_minute)):
        for threshold, multiplier in table:
            if value >= threshold:
                factor = max(factor, multiplier)
                break
    return BASE_MAXNUMBER * factor


def _sign(keys, challenge):
    return hmac.new(keys.pow, challenge.encode('ascii'), hashlib.sha256).hexdigest()


def issue_challenge(keys, *, now, maxnumber):
    """Задача для страницы. Соль несёт время выдачи и maxnumber и кончается точкой: число дописывается после неё, и
    границу соли и числа не сдвинуть. Подпись — на challenge, а он зависит от соли: подменить время или сложность
    нельзя, не найдя второй прообраз SHA-256."""
    salt = '%s.%d.%d.' % (secrets.token_hex(12), int(now), int(maxnumber))
    number = secrets.randbelow(int(maxnumber) + 1)
    challenge = hashlib.sha256((salt + str(number)).encode('ascii')).hexdigest()
    return {'algorithm': 'SHA-256', 'salt': salt, 'challenge': challenge, 'maxnumber': int(maxnumber),
            'signature': _sign(keys, challenge)}


def check_solution(keys, solution, *, now):
    """Решение страницы → (вердикт, nonce, до какого момента unix задача жива). Вердикт: ok; too_fast — раньше
    MIN_FILL_SECONDS после выдачи (так шлёт скрипт, страница ждёт сама); expired — задача старше CHALLENGE_TTL (страница
    берёт новую и шлёт ещё раз); bad — подпись, формат или число не сходятся."""
    if not isinstance(solution, dict):
        return 'bad', None, None
    salt, challenge = solution.get('salt'), solution.get('challenge')
    signature, number = solution.get('signature'), solution.get('number')
    if not (isinstance(salt, str) and isinstance(challenge, str) and isinstance(signature, str)):
        return 'bad', None, None
    match = _SALT.match(salt)
    if not match or not _HEX64.match(challenge) or not _HEX64.match(signature):
        return 'bad', None, None
    if isinstance(number, bool) or not isinstance(number, int) or not 0 <= number <= int(match.group(2)):
        return 'bad', None, None
    if not hmac.compare_digest(_sign(keys, challenge), signature):
        return 'bad', None, None
    if not hmac.compare_digest(hashlib.sha256((salt + str(number)).encode('ascii')).hexdigest(), challenge):
        return 'bad', None, None
    issued = int(match.group(1))
    age = now - issued
    if age < -CLOCK_SKEW:
        return 'bad', None, None
    if age > CHALLENGE_TTL:
        return 'expired', None, None
    if age < MIN_FILL_SECONDS:
        return 'too_fast', None, None
    return 'ok', challenge, issued + CHALLENGE_TTL


# ─── Отпечатки ────────────────────────────────────────────────────────────────

def phone_key(keys, phone):
    """Отпечаток телефона для журнала: равные номера — равные отпечатки, сам номер без ключа сервера не восстановить."""
    return hmac.new(keys.ids, ('phone:' + str(phone)).encode('utf-8'), hashlib.sha256).hexdigest()[:32]


def client_key(keys, address):
    """Отпечаток адреса посетителя или None. Только публичный адрес: внутренний — это шлюз или прокси перед приложением,
    общий у всех, и счёт по нему стал бы общим потолком. IPv6 — по сети /64: один абонент получает её целиком."""
    try:
        ip = ipaddress.ip_address(str(address or '').strip())
    except ValueError:
        return None
    if not ip.is_global:
        return None
    scope = str(ipaddress.ip_network('%s/64' % ip, strict=False)) if ip.version == 6 else str(ip)
    return hmac.new(keys.ids, ('ip:' + scope).encode('ascii'), hashlib.sha256).hexdigest()[:32]


# ─── Поток запросов: защита от DDoS на уровне приложения ──────────────────────
# Ручка открыта всем, а живёт в том же процессе, что весь портал. Адреса посетителя приложение не видит (waitress
# вырезает X-Forwarded-For, см. client_key), поэтому потолки здесь — на процесс, не на адрес. Их дело — чтобы поток на
# анкету, даже с честно решёнными задачами, не занял потоки сервера и соединения с базой, на которых держится портал:
# сверх потолка — сразу 429 «много анкет», без базы. Живой поток (показ ролика) — единицы запросов в секунду, до
# потолков ему далеко. Объёмную атаку (забитый канал, тысячи адресов) приложение не отобьёт — это шлюз кластера и облако.
GET_RATE, GET_BURST = 50, 100      # задач в секунду на процесс и запас рывка
POST_RATE, POST_BURST = 5, 15      # анкет в секунду на процесс — до базы
DB_SLOTS = 3                       # анкет одновременно в базе на процесс (пул — 40 соединений, остальное порталу)
FLOOD_RETRY_AFTER = 60
# Задач, выданных процессом за минуту → множитель перебора (как DIFFICULTY по анкетам за 10 минут): после показа ролика
# живых — десятки в минуту на обе копии API; сотни в минуту на одну — это уже поток.
PRESSURE = ((600, 32), (180, 8), (60, 2))


class FloodGuard:
    """Потолки потока в памяти процесса: ведро токенов на выдачу задач ('get') и на анкеты ('post'), места для приёма
    в базу и счёт выданных за минуту задач. Потокобезопасно; clock — монотонные секунды (тесты подменяют)."""

    def __init__(self, *, get=(GET_RATE, GET_BURST), post=(POST_RATE, POST_BURST), db_slots=DB_SLOTS,
                 clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        now = clock()
        # Ведро: [токенов, когда считали, токенов в секунду, ёмкость].
        self._buckets = {kind: [float(burst), now, float(rate), float(burst)]
                         for kind, (rate, burst) in (('get', get), ('post', post))}
        self._slots = threading.BoundedSemaphore(db_slots)
        self._issued = collections.deque()
        self._rejected = collections.Counter()
        self._reported = {}

    def allow(self, kind):
        """Взять токен из ведра kind; пусто — False (запрос отбивается без работы)."""
        with self._lock:
            bucket = self._buckets[kind]
            now = self._clock()
            tokens = min(bucket[3], bucket[0] + max(0.0, now - bucket[1]) * bucket[2])
            bucket[1] = now
            if tokens < 1:
                bucket[0] = tokens
                return False
            bucket[0] = tokens - 1
            return True

    def issued(self):
        """Отметить выданную задачу → сколько выдано за последние 60 с, с ней. Очередь не растёт без меры: задачи
        выдаются только через ведро 'get'."""
        with self._lock:
            now = self._clock()
            self._issued.append(now)
            while self._issued[0] <= now - 60:
                self._issued.popleft()
            return len(self._issued)

    def rejected(self, kind):
        """Отметить отбитый запрос → сколько отбито с прошлой строки в журнале, если пора писать (раз в минуту на вид),
        иначе 0: под настоящим потоком строка на каждый запрос сама завалила бы журнал."""
        with self._lock:
            now = self._clock()
            self._rejected[kind] += 1
            if now - self._reported.get(kind, now - 60) < 60:
                return 0
            self._reported[kind] = now
            return self._rejected.pop(kind)

    @contextlib.contextmanager
    def db_slot(self):
        """with guard.db_slot() as got: место для приёма в базу; got False — все места заняты (не ждём)."""
        got = self._slots.acquire(blocking=False)
        try:
            yield got
        finally:
            if got:
                self._slots.release()


# ─── Потолки и журнал ─────────────────────────────────────────────────────────

RECENT_MINUTES = 10
HOURLY_CAP = 300
CLIENT_CAP = 30
PHONE_QUIET_HOURS = 24
LOG_KEEP_DAYS = 30
STATE_CACHE_SECONDS = 15
# Исходы приёма в журнале. Ловушка, ранняя отправка, повтор задачи и потолок в журнал не пишутся: до них не дошло
# ничего, что стоило бы хранить, а запись на каждую попытку бота сама стала бы нагрузкой.
OUTCOMES = ('created', 'repeat', 'employee', 'quiet')


def claim_nonce(cursor, nonce, expires):
    """Задача одноразовая: False — её решение уже приносили."""
    cursor.execute("INSERT INTO hiring_apply_nonces (nonce, expires) VALUES (%s, %s) ON CONFLICT (nonce) DO NOTHING",
                   (nonce, int(expires)))
    return cursor.rowcount == 1


def recent_count(cursor, now):
    cursor.execute("SELECT count(*) FROM hiring_apply_log WHERE at > %s - make_interval(mins => %s)",
                   (now, RECENT_MINUTES))
    return int(cursor.fetchone()[0])


def over_limit(cursor, now, client):
    """Общий потолок за час — по тому, что легло в воронку (новые карточки и повторы), или потолок адреса за 10 минут —
    по всем принятым с него анкетам."""
    cursor.execute("""
        SELECT count(*) FILTER (WHERE outcome IN ('created', 'repeat')),
               count(*) FILTER (WHERE client_key = %(client)s AND at > %(now)s - make_interval(mins => %(recent)s))
          FROM hiring_apply_log WHERE at > %(now)s - interval '1 hour'
    """, {'client': client, 'now': now, 'recent': RECENT_MINUTES})
    hourly, from_client = cursor.fetchone()
    return int(hourly) >= HOURLY_CAP or (client is not None and int(from_client) >= CLIENT_CAP)


def phone_recent(cursor, phone, now):
    """С этого телефона за сутки уже приняли анкету (карточка заведена или отмечен повтор)."""
    cursor.execute("""
        SELECT 1 FROM hiring_apply_log
         WHERE phone_key = %s AND outcome IN ('created', 'repeat') AND at > %s - make_interval(hours => %s) LIMIT 1
    """, (phone, now, PHONE_QUIET_HOURS))
    return cursor.fetchone() is not None


def journal(cursor, now, outcome, phone, client, card_id):
    cursor.execute("""
        INSERT INTO hiring_apply_log (at, outcome, phone_key, client_key, card_id) VALUES (%s, %s, %s, %s, %s)
    """, (now, outcome, phone, client, card_id))


def cleanup(cursor, now, now_unix):
    """Ночная уборка: журнал старше LOG_KEEP_DAYS, отжившие задачи. → (строк журнала, задач)."""
    cursor.execute("DELETE FROM hiring_apply_log WHERE at < %s - make_interval(days => %s)", (now, LOG_KEEP_DAYS))
    removed_log = cursor.rowcount
    cursor.execute("DELETE FROM hiring_apply_nonces WHERE expires < %s", (int(now_unix),))
    return removed_log, cursor.rowcount
