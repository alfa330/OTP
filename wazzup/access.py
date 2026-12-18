"""Раздел «Чаты ОП» в режиме обработки: кому он открыт и чем подтверждается.

Постановка владельца 08.10.2026. Писать клиентам из iCORE могут двое:

* верификатор — рядовой оператор отдела продаж, чья группа на сегодня считается
  по модели «Верификатор». Раздел у него открывается ОБЫЧНЫМ QR портала — тем же,
  что «Вики» и «Обращения»: супервайзер, админ или глава отдела сканирует его
  одним сканом, без кода. Доступ живёт, пока жива сессия портала на этом
  устройстве, — как у остальных разделов за QR;
* супер-админ — без подтверждения.

Остальная аудитория раздела (админы, главы ОП, СЗоВ и маркетинга, СВ продаж)
осталась на просмотре переписки — её считает `_verifier_chats_guard` в
bot_schedule2.py, сюда она не входит.

С 20.10.2026 (владелец) пишет и группа «Поток» — рядовой оператор отдела продаж,
чья группа на сегодня считается по модели «Поток»: только в канал +77070253322
«Help Taxi» (POTOK_CHANNEL_IDS), доступ — тем же обычным QR от супервайзера,
смены и статусов у него нет. Раньше «Поток» писал водителям из окна Wazzup в своей
CRM; теперь номер в аккаунте «op», и окно ему даёт «Чаты ОП» (в том числе
встроенными в CRM).

С 23.10.2026 (владелец: «дать доступ писать через crm всем кто есть в crm сохраняя
правила проверки фио, не только потоку») в окне CRM пишет любой, кого CRM открыла:
сессия, полученная по ссылке CRM или входом паролем в окне с подписью CRM
(wazzup_crm_sessions, embed_auth.py), получает режим «crm» — номер CRM
(CRM_CHANNEL_IDS), без смены, как у «Потока». Ссылка открывает его без QR, вход
паролем — после обычного QR. Режим даётся только тому, кто сам в разделе не пишет
(смотрит или раздела не имеет): верификатор, «Поток» и супер-админ остаются при своём.

Обычный QR — решение владельца 09.10.2026 («чтобы раздел открывался через
обычный QR и его могли открывать супервайзеры»). До него у чатов был отдельный
ключ: свой код (`OTPW:`, своя подпись), а супервайзер вводил ещё и временный код
из Telegram главы отдела. Тот путь (`wazzup_chat_access` и ручки скана ниже)
оставлен: уже выданные им подтверждения продолжают действовать, а
`load_operator_state` принимает любое из двух.

Модуль чистый: ни Flask, ни подключения к базе. SQL получает курсор вызывающего.
"""
import base64
import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone

SALES_DEPARTMENT_CODE = 'op'
VERIFIER_MODEL = 'op_verificator'
POTOK_MODEL = 'op_potok'
# +77070253322 «Help Taxi» — единственный канал группы «Поток» (владелец, 20.10.2026).
POTOK_CHANNEL_IDS = frozenset({'6983db13-ae8e-4b27-b09d-6c10ae4f54cf'})
# Стажёра здесь нет намеренно: QR ему портал не выдаёт нигде, кроме «Чатов
# водителей», и переписку с клиентами от имени компании он не ведёт.
OPERATOR_ROLES = frozenset({'operator'})
DISMISSED_STATUSES = frozenset({'fired', 'dismissal'})

MODE_FULL = 'full'
MODE_OPERATOR = 'operator'
MODE_POTOK = 'potok'
MODE_CRM = 'crm'
# «Чаты Тез» (владелец, 18.12.2026: «полностью как в разделе архивные чаты»): рядовой оператор Тез КЦ
# пишет водителям в аккаунте 'tez' — после обычного QR портала, как верификатор у «Верификаторов».
# Смотрят переписку без QR глобальные админы, глава Тез КЦ и СВ Тез КЦ (как «Чаты ChatApp»); пишет
# из них, как и в «Архивных чатах», только супер-админ.
MODE_TEZ = 'tez'
TEZ_ACCOUNT = 'tez'
TEZ_DEPARTMENT_CODE = 'tez'
# Номер CRM «Потока» — его события iCORE пересылает в CRM (syntony.py), в него и пишут из окна CRM.
CRM_CHANNEL_IDS = POTOK_CHANNEL_IDS
# Режимы, в которых раздел открывается за QR и только в своём аккаунте (MODE_ACCOUNTS).
GATED_MODES = frozenset({MODE_OPERATOR, MODE_POTOK, MODE_CRM, MODE_TEZ})
# Аккаунт, которым ограничен режим за QR: верификатор, «Поток» и окно CRM — «op», оператор Тез — 'tez'.
MODE_ACCOUNTS = {MODE_OPERATOR: 'op', MODE_POTOK: 'op', MODE_CRM: 'op', MODE_TEZ: TEZ_ACCOUNT}
# Чьи ответы засчитываются в показатели (свой id автора): операторы — верификатор, «Поток» и оператор Тез.
# Пишущий из окна CRM без своего права в разделе, как и супер-админ, в них не входит.
CREDITED_MODES = frozenset({MODE_OPERATOR, MODE_POTOK, MODE_TEZ})

QR_PREFIX = 'OTPW:'
QR_TTL_SECONDS = 300
_QR_DOMAIN = b'wazzup-chat-access\x00'
_QR_BODY_BYTES = 24
_QR_SIGNATURE_BYTES = 8

CODE_DIGITS = 6
# Десять минут, а не пять: код читает один человек (глава отдела), а вводит
# другой (супервайзер у стола оператора) — между ними звонок или сообщение.
CODE_TTL_SECONDS = 600
CODE_MAX_ATTEMPTS = 5
CODE_RESEND_SECONDS = 60
# Сколько раз на один скан можно выслать код. Потолок не даёт завалить главу
# отдела сообщениями одной кнопкой «Отправить ещё раз».
CODE_MAX_SENDS = 3

# Автор сообщений, отправленных из iCORE, в `wazzup_messages.author_id`. Ключ
# Wazzup у аккаунта «op» не подписывает отправителя: эхо приходит от «Admin» без
# id автора, и показатели (аналитика раздела, «Табло ОП · Чат», «Воронка ОП»,
# ИИ-оценка) такой ответ никому не засчитывают. Свой id автора с готовой
# привязкой к сотруднику возвращает ответ его хозяину.
ICORE_AUTHOR_PREFIX = 'icore:'


def normalize(value):
    return str(value or '').strip().lower()


def is_dismissed(status):
    return normalize(status) in DISMISSED_STATUSES


def is_verifier(role, department_code, day_model, status=None):
    """Рядовой верификатор отдела продаж — тот, кому раздел открывается за кодом.

    day_model — модель расчёта ДНЯ: группы, в которой человек состоит сегодня, а
    без членства — его направления (та же лестница, что у учёта часов и у
    «Табло ОП · Чат»). По направлению судить нельзя: часть верификаторов
    числится в «Основе ОП»."""
    return (normalize(role) in OPERATOR_ROLES
            and normalize(department_code) == SALES_DEPARTMENT_CODE
            and normalize(day_model) == VERIFIER_MODEL
            and not is_dismissed(status))


def is_potok_operator(role, department_code, day_model, status=None):
    """Рядовой оператор группы «Поток» отдела продаж — по модели группы на сегодня,
    той же лестницей, что у верификатора."""
    return (normalize(role) in OPERATOR_ROLES
            and normalize(department_code) == SALES_DEPARTMENT_CODE
            and normalize(day_model) == POTOK_MODEL
            and not is_dismissed(status))


def processes_without_gate(role, status=None):
    """Кому обработка открыта без скана и кода. Пока — только супер-админам."""
    return normalize(role) == 'super_admin' and not is_dismissed(status)


def approves_without_code(role, headed_department_ids, operator_department_id):
    """Кто открывает доступ без Telegram-кода после проверки периметра подтверждения."""
    return (normalize(role) in {'admin', 'super_admin'}
            or (operator_department_id is not None
                and operator_department_id in (headed_department_ids or ())))


def clean_session_id(value):
    """id сессии строкой uuid или None.

    Сессия приходит из access-токена, и «нет сессии» выглядит по-разному: None,
    пустая строка, а у токена без sid — строка 'None'. В запрос она идёт с
    приведением к uuid, и любое из этих значений уронило бы его вместо того,
    чтобы просто оставить доступ закрытым."""
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, AttributeError, TypeError):
        return None


def icore_author_id(user_id):
    return f'{ICORE_AUTHOR_PREFIX}{int(user_id)}'


def is_icore_author(author_id):
    return str(author_id or '').startswith(ICORE_AUTHOR_PREFIX)


# ── Состояние человека одним запросом ────────────────────────────────────────

_OPERATOR_STATE_SQL = """
    SELECT LOWER(COALESCE(u.role, '')),
           LOWER(COALESCE(u.status, '')),
           CASE WHEN u.department_id = %(sales_department_id)s THEN %(sales_code)s
                ELSE LOWER(COALESCE(dep.code, '')) END,
           LOWER(COALESCE(gm.calculation_model_code, dir.calculation_model_code, '')),
           EXISTS (
               SELECT 1
                 FROM user_sessions s
                WHERE s.session_id = %(session_id)s::uuid
                  AND s.user_id = u.id
                  AND s.revoked_at IS NULL
                  AND s.expires_at > (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
                  AND (s.sensitive_data_unlocked
                       OR EXISTS (SELECT 1
                                    FROM wazzup_chat_access a
                                   WHERE a.session_id = s.session_id
                                     AND a.user_id = u.id
                                     AND a.revoked_at IS NULL))
           )
      FROM users u
      LEFT JOIN departments dep ON dep.id = u.department_id
      LEFT JOIN directions dir ON dir.id = u.direction_id
      LEFT JOIN LATERAL (
            SELECT gr.calculation_model_code
              FROM group_operator_memberships gom
              JOIN groups gr ON gr.id = gom.group_id
             WHERE gom.operator_id = u.id
               AND gom.start_date <= %(day)s::date
               AND (gom.end_date IS NULL OR gom.end_date >= %(day)s::date)
             ORDER BY gom.start_date DESC, gom.id DESC
             LIMIT 1
      ) gm ON TRUE
     WHERE u.id = %(user_id)s
"""


def load_operator_state(cursor, user_id, session_id, day, sales_department_id):
    """{'verifier': bool, 'potok': bool, 'unlocked': bool} — один запрос на всё.

    potok — оператор группы «Поток» (is_potok_operator). unlocked — сессия
    верификатора или «Потока» подтверждена обычным QR портала
    (`sensitive_data_unlocked`, тот же признак, что открывает «Вики») или прежним
    кодом чатов.

    Отдел продаж узнаём и по id: код в справочнике заполнен не везде, а по
    одному полю человек молча терялся бы (то же правило в `_department_code_of_user`).
    day — дата Алматы из Python, а не CURRENT_DATE: часы базы в UTC, и до 05:00
    она жила бы вчерашним составом группы."""
    session = clean_session_id(session_id)
    cursor.execute(_OPERATOR_STATE_SQL, {
        'user_id': int(user_id),
        # Сессии нет — подставляем заведомо чужой id: запрос один на оба вопроса,
        # и без сессии он обязан ответить «верификатор, но закрыто».
        'session_id': session or '00000000-0000-0000-0000-000000000000',
        'day': day,
        'sales_department_id': int(sales_department_id),
        'sales_code': SALES_DEPARTMENT_CODE,
    })
    row = cursor.fetchone()
    if not row:
        return {'verifier': False, 'potok': False, 'unlocked': False}
    verifier = is_verifier(row[0], row[2], row[3], row[1])
    potok = is_potok_operator(row[0], row[2], row[3], row[1])
    return {'verifier': verifier, 'potok': potok,
            'unlocked': bool((verifier or potok) and session and row[4])}


# ── «Чаты Тез» ───────────────────────────────────────────────────────────────

def is_tez_operator(role, department_code, status=None):
    """Рядовой оператор Тез КЦ — тот, кто пишет водителям в «Чатах Тез» (после QR). Стажёра нет —
    как и у верификатора, переписку с клиентами от имени компании он не ведёт."""
    return (normalize(role) in OPERATOR_ROLES
            and normalize(department_code) == TEZ_DEPARTMENT_CODE
            and not is_dismissed(status))


_TEZ_STATE_SQL = """
    SELECT LOWER(COALESCE(u.role, '')),
           LOWER(COALESCE(u.status, '')),
           CASE WHEN u.department_id = %(tez_department_id)s THEN %(tez_code)s
                ELSE LOWER(COALESCE(dep.code, '')) END,
           EXISTS (
               SELECT 1
                 FROM user_sessions s
                WHERE s.session_id = %(session_id)s::uuid
                  AND s.user_id = u.id
                  AND s.revoked_at IS NULL
                  AND s.expires_at > (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
                  AND s.sensitive_data_unlocked
           )
      FROM users u
      LEFT JOIN departments dep ON dep.id = u.department_id
     WHERE u.id = %(user_id)s
"""


def load_tez_operator_state(cursor, user_id, session_id, tez_department_id=None):
    """{'operator': bool, 'unlocked': bool} — оператор ли Тез КЦ и подтверждена ли сессия обычным QR
    портала (sensitive_data_unlocked — тот же признак, что открывает «Вики», «Запросы КЦ» и карточку
    клиента в телефоне). Отдел узнаём и по id: код в справочнике заполнен не везде."""
    session = clean_session_id(session_id)
    cursor.execute(_TEZ_STATE_SQL, {
        'user_id': int(user_id),
        'session_id': session or '00000000-0000-0000-0000-000000000000',
        'tez_department_id': int(tez_department_id) if tez_department_id is not None else -1,
        'tez_code': TEZ_DEPARTMENT_CODE,
    })
    row = cursor.fetchone()
    if not row:
        return {'operator': False, 'unlocked': False}
    operator = is_tez_operator(row[0], row[2], row[1])
    return {'operator': operator, 'unlocked': bool(operator and session and row[3])}


# ── Окно CRM ─────────────────────────────────────────────────────────────────

def crm_window_applies(state):
    """Получает ли человек в сессии окна CRM режим «crm»: только если сам в разделе не
    пишет — смотрит (full без обработки) или раздела не имеет. Верификатор, «Поток» и
    супер-админ остаются при своём режиме и своих правилах."""
    mode = state.get('mode')
    if mode in (MODE_OPERATOR, MODE_POTOK):
        return False
    return not (mode == MODE_FULL and state.get('can_process'))


_CRM_WINDOW_SQL = """
    SELECT EXISTS (SELECT 1 FROM wazzup_crm_sessions c
                    WHERE c.session_id = %(session_id)s::uuid AND c.user_id = %(user_id)s),
           EXISTS (SELECT 1 FROM user_sessions s
                    WHERE s.session_id = %(session_id)s::uuid
                      AND s.user_id = %(user_id)s
                      AND s.revoked_at IS NULL
                      AND s.expires_at > (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
                      AND (s.sensitive_data_unlocked
                           OR EXISTS (SELECT 1 FROM wazzup_chat_access a
                                       WHERE a.session_id = s.session_id
                                         AND a.user_id = s.user_id
                                         AND a.revoked_at IS NULL)))
"""


def load_crm_window_state(cursor, user_id, session_id):
    """{'crm': bool, 'unlocked': bool}: открыта ли сессия из CRM (wazzup_crm_sessions) и
    подтверждён ли в ней доступ — ссылкой CRM (wazzup_chat_access сразу) или обычным QR."""
    session = clean_session_id(session_id)
    if not session:
        return {'crm': False, 'unlocked': False}
    cursor.execute(_CRM_WINDOW_SQL, {'user_id': int(user_id), 'session_id': session})
    row = cursor.fetchone() or (False, False)
    return {'crm': bool(row[0]), 'unlocked': bool(row[0] and row[1])}


# ── Код для сканера ──────────────────────────────────────────────────────────

class QrError(ValueError):
    """Код не принят. reason — 'format' | 'signature' | 'expired'."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _qr_signature(secret, body):
    return hmac.new(str(secret).encode('utf-8'), _QR_DOMAIN + body,
                    hashlib.sha256).digest()[:_QR_SIGNATURE_BYTES]


def build_qr_token(secret, session_id, user_id, now=None, ttl_seconds=QR_TTL_SECONDS):
    """(токен, срок) — той же длины, что код общего доступа: сессия, человек, срок
    и усечённая подпись в base32. Подпись считается со своей меткой, поэтому
    код одного вида не проходит проверку другого."""
    now = now or datetime.now(timezone.utc)
    expires_at = now + timedelta(seconds=int(ttl_seconds))
    body = (uuid.UUID(str(session_id)).bytes
            + int(user_id).to_bytes(4, 'big')
            + int(expires_at.timestamp()).to_bytes(4, 'big'))
    token = base64.b32encode(body + _qr_signature(secret, body)).decode('ascii').rstrip('=')
    return token, expires_at


def is_chat_qr(raw):
    return str(raw or '').strip().upper().startswith(QR_PREFIX)


def strip_qr_prefix(raw):
    token = str(raw or '').strip()
    return token[len(QR_PREFIX):].strip() if is_chat_qr(token) else token


def decode_qr_token(secret, raw, now=None):
    token = strip_qr_prefix(raw)
    if not token:
        raise QrError('format')
    try:
        data = base64.b32decode(token + '=' * (-len(token) % 8), casefold=True)
    except Exception as exc:
        raise QrError('format') from exc
    if len(data) != _QR_BODY_BYTES + _QR_SIGNATURE_BYTES:
        raise QrError('format')
    body, signature = data[:_QR_BODY_BYTES], data[_QR_BODY_BYTES:]
    if not hmac.compare_digest(signature, _qr_signature(secret, body)):
        raise QrError('signature')
    expires_ts = int.from_bytes(body[20:24], 'big')
    now = now or datetime.now(timezone.utc)
    if expires_ts <= int(now.timestamp()):
        raise QrError('expired')
    return {
        'session_id': str(uuid.UUID(bytes=body[:16])),
        'user_id': int.from_bytes(body[16:20], 'big'),
        'expires_at': datetime.fromtimestamp(expires_ts, timezone.utc),
    }


# ── Временный код из Telegram ────────────────────────────────────────────────

def new_code():
    return str(secrets.randbelow(10 ** CODE_DIGITS)).zfill(CODE_DIGITS)


def normalize_code(raw):
    """Шесть цифр или None. Пробелы и дефисы снимаем: код читают вслух и
    диктуют парами, а из Telegram его вставляют как есть."""
    digits = ''.join(ch for ch in str(raw or '') if ch.isdigit())
    return digits if len(digits) == CODE_DIGITS and len(str(raw or '').strip()) <= 16 else None


def hash_code(secret, challenge_id, code):
    """В базе лежит не код, а его отпечаток, привязанный к своему скану: строка
    таблицы, попавшая в чужие руки, кода не выдаёт и к другому скану не подходит."""
    return hmac.new(str(secret).encode('utf-8'),
                    f'{challenge_id}:{code}'.encode('utf-8'), hashlib.sha256).hexdigest()


def code_matches(secret, challenge_id, code, code_hash):
    return hmac.compare_digest(hash_code(secret, challenge_id, code), str(code_hash or ''))
