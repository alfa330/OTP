# -*- coding: utf-8 -*-
"""Заявки водителей с сайта — в базу автообзвона Тез КЦ, первыми в очереди.

Владелец 09.12.2026: «Сейчас у Тез все лиды падают в битрикс и обработка происходит там… в аккаунте [Тильды] есть
проект Tez Taxi Driver и нужно сделать так что бы лиды падали оттуда к нам а не в битрикс и сделать возможность их
обработки как базы тез кц приоритетом»; после разбора (за 30 дней касание было у 52 % заявок, медиана — 57 минут, в
основном техподдержка) — «Отдельно пока что снимать битрикс не нужно, просто делай подключение». Битрикс остаётся
вторым получателем заявок, пока его не выключат.

Путь заявки:
  * Тильда (проект «Tez Driver», tez-driver.kz) шлёт каждую заявку приёмщиком «Webhook»: POST формой (или JSON — по
    галочке) на /api/dial_list/external/tilda, ключ партнёра — заголовком X-Api-Key (область «Заявки водителей с
    сайта», partner_keys). При подключении приёмщика Тильда шлёт test=test и ждёт 200 — отвечаем без записи. Ответа
    она ждёт 5 секунд и повторяет ещё дважды через минуту.
  * Сырая заявка — строкой dial_list_site_leads (журнал; повторная отправка той же заявки — по tranid, номеру заявки
    Тильды) и сразу раскладывается в базу (process). Не разложилась (ждали замок, сбой) — строка остаётся pending или
    error, её добирает sweep (планировщик раз в 5 минут). Тильде всё равно 200: заявка уже у нас.
  * Отдел — отдел ключа, если у него автообзвон Тез (profile 'tez'); иначе единственный такой отдел. База — вся база
    отдела (department_settings._period: к месяцу база Тез не привязана, владелец 12.12.2026), как у файла.
  * Водитель — строкой базы месяца (номер уникален в месяце отдела). Новый — в файл «Заявки с сайта» этого месяца
    (dial_list_lead_batches.source = 'site', один на отдел и месяц); закрепление — как у файла (_INHERIT_PIN_SQL: номер
    закреплён в другом месяце — за тем же оператором). Уже в базе — та же строка, заявка снова «горячая»; обработанного
    (done или попытки кончились) возвращает в список с нуля попыток — как «Вернуть в список» руководителя; строку,
    которая сейчас у оператора, не трогает (она и так в его списке); исключённого руководителем и вышедшего на линию —
    не трогает вовсе (kept).
  * Горячая заявка (hot_sql): заявка есть, а разговора после неё нет — нет строки выдачи с исходом answered, закрытой
    после заявки. Автоцикл отдаёт её следующему свободному оператору сразу после его наступивших сроков (перезвоны),
    «Ещё» — первой после его закреплённых (_POOL_SQL), отметки файлов «в работу» её не держат (batch_focus).
    Закреплённую за оператором (у Тез — до увольнения) получает только он.
  * В iCORE Phone — подпись срока строки и карточки звонка («Заявка с сайта сегодня, 15:58 · приглашение друга,
    рус.»): телефон её только показывает, выпуск телефона не нужен. В журнале на сайте — событие «Заявка с сайта» с
    ответами анкеты и страницей формы.
  * В базу успешек (tez_leads, вкладка «Успешки») — тот же номер в месяц заявки (по Алматы), загрузкой «Заявки с сайта»
    (mirror): своим потоком, потому что замок месяца успешек держит ночная сверка, а Тильда ждёт ответа 5 секунд.

Номера и имена водителей не пишутся ни в журнал вызовов ключа, ни в лог.

Формы тарифа «Комфорт» (comfort-ru, comfort-kk) — НЕ в базу Тез КЦ. Владелец 10.12.2026, по карточкам IC-367 (лиды из
форм — в ОП) и IC-368 (запросы с comfort-kk и comfort-ru — в ТП): «нужно что бы им не поступали все кроме этих форм, по
ним есть отдельная задача»; на вопрос «в базу Тез КЦ — все формы, кроме comfort-kk и comfort-ru?» — «Да». Такая заявка
остаётся в журнале со статусом skipped (for_tp): страница — по адресу формы (Referer, и служебным именем pageNNN.html:
Тильда открывает ту же страницу и так), форма — по номеру блока, если адреса нет. Тильда по-прежнему шлёт её и в
Битрикс — ТП работает там, пока IC-368 не сделана.
"""

import json
import logging
import re
import threading
import time
from datetime import timedelta, timezone
from urllib.parse import urlsplit

from common.kz_phone import normalize_kz_phone

from . import pins

log = logging.getLogger(__name__)

SOURCE_TILDA = 'tilda'
# Файл заявок месяца в «Загрузках за месяц» (dial_list_lead_batches.source) и загрузка базы успешек.
BATCH_SOURCE = 'site'
BATCH_FILE_NAME = 'Заявки с сайта'
TEZ_PROFILE = 'tez'

ENDPOINT = 'POST /api/dial_list/external/tilda'
PERIOD_TZ = timezone(timedelta(hours=5))  # Asia/Almaty

MAX_BODY_BYTES = 64 * 1024
MAX_FIELDS = 40
MAX_VALUE = 500
# Добор: сколько строк за проход, за сколько дней, сколько попыток на строку.
SWEEP_LIMIT = 50
SWEEP_DAYS = 3
MIRROR_DAYS = 30
MAX_TRIES = 10
MIRROR_CLAIM_MINUTES = 10
# Замок строки водителя держит идущий звонок оператора (доли секунды); дольше ждать нельзя — Тильда ждёт 5 с.
LOCK_TIMEOUT = '3s'

PENDING = 'pending'      # принята, ещё не разложена
LOADED = 'loaded'        # новый водитель в базе месяца
REPEAT = 'repeat'        # водитель уже был в базе месяца — снова горячий
REOPENED = 'reopened'    # был обработан — заявка вернула его в список
KEPT = 'kept'            # исключён руководителем или уже вышел на линию — строку не трогали
INVALID = 'invalid'      # номер не разобран
ERROR = 'error'          # сбой раскладки — добор повторит
SKIPPED = 'skipped'      # форма не для базы Тез КЦ (comfort — запросы в ТП, IC-368): осталась в журнале
PLACED = (LOADED, REPEAT, REOPENED, KEPT)

STATUS_TITLES = {
    LOADED: 'новый водитель в базе', REPEAT: 'водитель уже в базе — снова первым в очереди',
    REOPENED: 'обработанный водитель возвращён в список', KEPT: 'водитель исключён или уже на линии — без звонка',
    INVALID: 'номер не разобран', ERROR: 'не разложена — повторим', PENDING: 'ждёт раскладки',
    SKIPPED: 'форма «Комфорт» — для ТП, в базу Тез КЦ не кладём',
}

# Страницы и формы, заявки которых не для базы Тез КЦ (владелец 10.12.2026, см. начало модуля): comfort-ru (54042157)
# и comfort-kk (55065213) — по адресу и служебному имени страницы; их формы — номерами блоков (у страницы по две).
TP_PAGES = frozenset({'comfort-ru', 'comfort-kk', 'page54042157.html', 'page55065213.html'})
TP_FORMS = frozenset({'form793934103', 'form793934201', 'form799817288', 'form799817295'})

# ── разбор заявки Тильды ──────────────────────────────────────────────────────────────────────────────────────────
# Ключи — «имена переменных» полей формы: стандартные приходят с большой буквы (Name, Phone), свои — как назвал автор
# (у Tez Driver — form_type, lang, status; в разделе «Заявки» Тильда пишет их и как «FORM TYPE»). Сравниваем без
# регистра, пробел и дефис = подчёркивание.
NAME_KEYS = ('name', 'fio', 'full_name', 'fullname', 'имя', 'фио')
PHONE_KEYS = ('phone', 'tel', 'telephone', 'mobile', 'телефон')
CITY_KEYS = ('city', 'город')
# Служебные поля Тильды и всё, что похоже на ключ доступа (ключ «методом POST»), — не поля анкеты и не хранятся.
SERVICE_KEYS = frozenset({
    'tranid', 'formid', 'formname', 'cookies', 'test', 'referer', 'payment', 'paymentid', 'paymentsystem',
    'x_api_key', 'api_key', 'apikey', 'key', 'token', 'secret', 'authorization',
    'form_spec_comments',   # ловушка Тильды для ботов (скрытое поле form-spec-comments)
})
SECRET_HINTS = ('api_key', 'apikey', 'token', 'secret', 'password', 'authorization')

# Всё, что не буква и не цифра, — подчёркивание; по краям не остаётся. У форм Tez Driver скрытое поле называется
# «FORM TYPE:» — с двоеточием (09.12.2026, разметка comfort-ru), в разделе «Заявки» Тильда пишет его «FORM TYPE».
_KEY_SPACES = re.compile(r'[\W_]+')
_TARIFF = re.compile(r'^\s*заявка\s+на\s+тариф\s+(.+?)\s*$', re.I)
# Ответ «кто вы» анкеты Tez Driver (рус. и каз.) — коротко для карточки.
STATUS_WORDS = {
    'я новый водитель': 'новый водитель',
    'мен жаңа жүргізушімін': 'новый водитель',
    'я уже зарегистрирован в tezdriver': 'уже в TezDriver',
    'мен tez driver қолданбасында тіркелдім': 'уже в TezDriver',
}
LANG_WORDS = {'rus': 'рус.', 'ru': 'рус.', 'kaz': 'каз.', 'kz': 'каз.', 'kk': 'каз.'}


def norm_key(key):
    """Имя поля → вид для сравнения: нижний регистр, всё между буквами и цифрами — одно подчёркивание, по краям — ничего
    («FORM TYPE:» → form_type, «tildaspec-phone-part[]» → tildaspec_phone_part)."""
    return _KEY_SPACES.sub('_', str(key or '').strip().lower()).strip('_')


def _text(value):
    if isinstance(value, (list, tuple)):
        return ', '.join(part for part in (_text(v) for v in value) if part)[:MAX_VALUE]
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)[:MAX_VALUE]
    if value is None:
        return ''
    return ' '.join(str(value).split())[:MAX_VALUE]


def flatten(raw):
    """Тело запроса Тильды (форма — MultiDict, JSON — dict) → {имя поля: строка}. Повтор имени — первое значение."""
    if raw is None:
        return {}
    if hasattr(raw, 'to_dict'):
        items = raw.to_dict(flat=False).items()
    elif isinstance(raw, dict):
        items = raw.items()
    else:
        return {}
    out = {}
    for key, value in items:
        name = norm_key(key)
        if name and name not in out:
            out[name] = _text(value)
    return out


def _first(flat, keys):
    for key in keys:
        value = flat.get(key)
        if value:
            return value
    return ''


def is_test(flat):
    """Проверка адреса при подключении приёмщика: test=test и ни одного поля заявки."""
    return flat.get('test', '').lower() == 'test' and not _first(flat, PHONE_KEYS) and not _first(flat, NAME_KEYS)


def _secret_like(name):
    return name in SERVICE_KEYS or name.startswith('tildaspec') or any(hint in name for hint in SECRET_HINTS)


def card_info(fields):
    """Ответы анкеты коротко — для карточки оператора: «тариф Комфорт, новый водитель, каз.». Чего нет — пропускаем.
    Форма «Пригласите друзей» (registraciya-voditeley-tez-taxi, atyrau): телефон — номер друга, которого зовут в
    водители, скрытые REF_Name / REF_Phone — того, кто пригласил: в карточке «приглашение друга»."""
    parts = []
    if fields.get('ref_phone') or fields.get('ref_name'):
        parts.append('приглашение друга')
    form_type = fields.get('form_type') or fields.get('formtype') or ''
    if form_type:
        match = _TARIFF.match(form_type)
        parts.append(f'тариф {match.group(1)}' if match else form_type[:60])
    status = fields.get('status') or ''
    if status:
        parts.append(STATUS_WORDS.get(status.strip().lower(), status[:60]))
    lang = fields.get('lang') or ''
    if lang:
        parts.append(LANG_WORDS.get(lang.strip().lower(), lang[:12]))
    return ', '.join(parts)[:200]


def short_page(url):
    """Адрес страницы формы без схемы, параметров и якоря: «tez-driver.kz/comfort-kk»."""
    text = str(url or '').strip()
    if not text:
        return ''
    try:
        parts = urlsplit(text if '://' in text else '//' + text)
    except ValueError:
        return text[:120]
    host = (parts.hostname or '').lower()
    if host.startswith('www.'):
        host = host[4:]
    path = (parts.path or '').rstrip('/')
    return (host + path)[:120]


def page_slug(url):
    """Последняя часть пути страницы, строчными, без параметров, якоря и косой черты в конце: «comfort-kk»,
    «page54042157.html». Домен не важен (tez-driver.kz, www., tez-driver.tilda.ws). Пути нет — пусто."""
    text = str(url or '').strip()
    if not text:
        return ''
    try:
        path = urlsplit(text if '://' in text else '//' + text).path or ''
    except ValueError:
        return ''
    return path.rstrip('/').rsplit('/', 1)[-1].strip().lower()


def for_tp(page_url, form_id=''):
    """Заявка с формы тарифа «Комфорт» (comfort-ru, comfort-kk) — запрос для ТП, не для базы Тез КЦ (TP_PAGES,
    TP_FORMS). Адреса нет — решает номер формы."""
    return page_slug(page_url) in TP_PAGES or str(form_id or '').strip().lower() in TP_FORMS


def parse(raw, referer=''):
    """Заявка Тильды → поля для журнала. Номер — общим нормализатором (11 цифр, 77…); нет — None."""
    flat = flatten(raw)
    phone_raw = _first(flat, PHONE_KEYS)
    if not phone_raw:
        phone_raw = next((v for k, v in flat.items() if v and ('phone' in k or 'телефон' in k)), '')
    fields = {}
    for name, value in flat.items():
        if not value or _secret_like(name) or name in fields:
            continue
        if len(fields) >= MAX_FIELDS:
            break
        fields[name] = value
    page_url = str(referer or '').strip()[:500]
    return {
        'tranid': flat.get('tranid', '')[:64],
        'form_id': flat.get('formid', '')[:64],
        'name': _first(flat, NAME_KEYS)[:255],
        'phone_raw': phone_raw[:64],
        'phone_norm': normalize_kz_phone(phone_raw),
        'city': ' '.join(_first(flat, CITY_KEYS).split())[:64],
        'fields': fields,
        'info': card_info(fields),
        'page_url': page_url,
        'page': short_page(page_url),
        'test': is_test(flat),
    }


# ── подписи ───────────────────────────────────────────────────────────────────────────────────────────────────────
def when_label(at, today):
    """«сегодня, 15:58» / «вчера, 21:40» / «05.12, 10:13» по Алматы."""
    local = at.astimezone(PERIOD_TZ)
    if local.date() == today:
        return f'сегодня, {local:%H:%M}'
    if local.date() == today - timedelta(days=1):
        return f'вчера, {local:%H:%M}'
    return f'{local:%d.%m}, {local:%H:%M}'


def site_label(at, info, today):
    """Подпись срока строки и карточки звонка в телефоне: «Заявка с сайта сегодня, 15:58 · тариф Комфорт, …»."""
    head = f'Заявка с сайта {when_label(at, today)}'
    return f'{head} · {info}' if info else head


def event_note(info, page):
    """Текст события «Заявка с сайта» в журнале: ответы анкеты и страница формы."""
    return ' · '.join(part for part in (info, page) if part)


# ── «горячая» заявка ──────────────────────────────────────────────────────────────────────────────────────────────
def hot_ids_sql():
    """Подзапрос id водителей с горячей заявкой: заявка с сайта есть, а разговора после неё нет (строки выдачи с
    исходом answered, закрытой не раньше заявки). Разговор считается по строке выдачи, а не по answered_at водителя:
    тот ставится один раз за всю историю (COALESCE), а исход строки чинят поздний ответ Binotel и починки длительности.
    Без связи с внешней строкой — Postgres строит хэш один раз на запрос (подзапрос на каждую строку пула включал JIT,
    pins.active_members_sql). Без «%» и фигурных скобок: вставляется в _POOL_SQL, который проходит через str.format."""
    return ("SELECT sh.id FROM dial_list_leads sh WHERE sh.site_lead_at IS NOT NULL"
            " AND NOT EXISTS (SELECT 1 FROM dial_list_assignments sha WHERE sha.lead_id = sh.id"
            " AND sha.result = 'answered' AND sha.done_at >= sh.site_lead_at)")


def hot_sql(alias='l'):
    """SQL-условие «у водителя строки `alias` горячая заявка с сайта». Всегда TRUE или FALSE, не NULL."""
    return f"({alias}.site_lead_at IS NOT NULL AND {alias}.id IN ({hot_ids_sql()}))"


# ── раскладка ─────────────────────────────────────────────────────────────────────────────────────────────────────
class SiteLeadsError(Exception):
    pass


_INSERT_RAW_SQL = """
    INSERT INTO dial_list_site_leads (source, tranid, form_id, page_url, key_id, key_department_id, phone_norm,
                                      full_name, city, info, fields)
    VALUES (%(source)s, %(tranid)s, %(form_id)s, %(page_url)s, %(key_id)s, %(key_department_id)s, %(phone)s,
            %(name)s, %(city)s, %(info)s, %(fields)s::jsonb)
    ON CONFLICT (source, tranid) WHERE tranid <> '' DO NOTHING
    RETURNING id
"""

# Водитель в базу месяца отдела. Имя и город из анкеты — только если в базе их нет: в файле базы ФИО полное, а в
# анкете — как человек представился. Время заявки — время её прихода к нам (добор раскладывает позже).
_UPSERT_LEAD_SQL = """
    INSERT INTO dial_list_leads (department_id, phone_norm, full_name, first_batch_id, last_batch_id, period, city,
                                 site_lead_at, site_info)
    VALUES (%(department_id)s, %(phone)s, %(name)s, %(batch_id)s, %(batch_id)s, %(period)s, %(city)s, %(at)s,
            %(info)s)
    ON CONFLICT (department_id, period, phone_norm) DO UPDATE SET
        full_name = CASE WHEN dial_list_leads.full_name = '' THEN EXCLUDED.full_name ELSE dial_list_leads.full_name END,
        city = CASE WHEN dial_list_leads.city = '' THEN EXCLUDED.city ELSE dial_list_leads.city END,
        last_batch_id = EXCLUDED.last_batch_id,
        upload_count = dial_list_leads.upload_count + 1,
        site_lead_at = GREATEST(COALESCE(dial_list_leads.site_lead_at, EXCLUDED.site_lead_at), EXCLUDED.site_lead_at),
        site_info = EXCLUDED.site_info,
        updated_at = CURRENT_TIMESTAMP
    RETURNING id, (xmax = 0) AS inserted, status, attempts_total, signed_at, sign_status
"""

# Обработанный водитель снова в списке — как «Вернуть в список» руководителя у Тез (requeue_lead): попытки с нуля,
# свой срок оператора и пауза повтора сняты.
_REOPEN_SQL = """
    UPDATE dial_list_leads
    SET status = 'new', attempts_total = 0, last_attempt_at = NULL, next_call_at = NULL,
        owner_operator_id = NULL, owner_call_at = NULL, due_kind = '', updated_at = CURRENT_TIMESTAMP
    WHERE id = %s
"""


def _spawn_thread(target, name):
    threading.Thread(target=target, name=name, daemon=True).start()


class SiteLeadsIntake:
    """Приём и раскладка заявок с сайта. service — DialListService (база, настройки отдела, _INHERIT_PIN_SQL, проверка
    поездок); mirror(department_id, year, month, phone_norm, full_name, city) — заявка в базу успешек (tez_leads),
    из монолита; spawn(target, name) — свой поток (тесты подменяют)."""

    def __init__(self, service, mirror=None, spawn=None, clock=time.monotonic):
        self.svc = service
        self.db = service.db
        self.mirror = mirror
        self._spawn = spawn or _spawn_thread
        self._clock = clock
        self._sweep_lock = threading.Lock()

    # ---------------------------------------------------------------- приём
    def receive(self, lead, key=None):
        """Сырая заявка (parse) в журнал и сразу раскладка. Ответ — {'id', 'status'}; 'duplicate' — эту заявку
        (tranid) мы уже приняли. Исключение — только когда заявку не удалось даже записать: тогда Тильда повторит."""
        with self.db._get_cursor() as cur:
            cur.execute(_INSERT_RAW_SQL, {
                'source': SOURCE_TILDA, 'tranid': lead.get('tranid') or '', 'form_id': lead.get('form_id') or '',
                'page_url': lead.get('page_url') or '', 'key_id': (key or {}).get('id'),
                'key_department_id': (key or {}).get('department_id'), 'phone': lead.get('phone_norm') or '',
                'name': lead.get('name') or '', 'city': lead.get('city') or '', 'info': lead.get('info') or '',
                'fields': json.dumps(lead.get('fields') or {}, ensure_ascii=False)})
            row = cur.fetchone()
        if row is None:
            return {'id': None, 'status': 'duplicate'}
        raw_id = int(row[0])
        return {'id': raw_id, 'status': self.process(raw_id)}

    def department_for(self, key_department_id):
        """Куда класть: отдел ключа, если у него автообзвон Тез; иначе единственный такой отдел; иначе None."""
        with self.db._get_cursor() as cur:
            cur.execute("SELECT department_id FROM dial_list_department_settings WHERE profile = %s "
                        "ORDER BY department_id", (TEZ_PROFILE,))
            tez = [int(r[0]) for r in cur.fetchall()]
        if key_department_id is not None and int(key_department_id) in tez:
            return int(key_department_id)
        return tez[0] if len(tez) == 1 else None

    def process(self, raw_id):
        """Разложить заявку в базу отдела. Статус строки журнала; сбой — ERROR с текстом (добор повторит), наружу
        не выходит: заявка уже записана."""
        try:
            return self._process(int(raw_id))
        except Exception as exc:                          # noqa: BLE001
            log.exception('dial_list: заявка с сайта %s не разложена', raw_id)
            try:
                with self.db._get_cursor() as cur:
                    cur.execute("UPDATE dial_list_site_leads SET status = %s, error = %s, tries = tries + 1 "
                                "WHERE id = %s AND status IN (%s, %s)",
                                (ERROR, (str(exc) or type(exc).__name__)[:300], int(raw_id), PENDING, ERROR))
            except Exception:                              # noqa: BLE001
                log.exception('dial_list: сбой заявки с сайта %s не записан', raw_id)
            return ERROR

    def _process(self, raw_id):
        with self.db._get_cursor() as cur:
            cur.execute("SELECT status, phone_norm, key_department_id, page_url, form_id FROM dial_list_site_leads "
                        "WHERE id = %s", (raw_id,))
            row = cur.fetchone()
        if row is None:
            return 'missing'
        if row[0] not in (PENDING, ERROR):
            return row[0]
        if for_tp(row[3], row[4]):
            # Форма «Комфорт» — запрос для ТП (IC-368), не в базу Тез КЦ: заявка остаётся в журнале, водителя не трогаем.
            with self.db._get_cursor() as cur:
                cur.execute("UPDATE dial_list_site_leads SET status = %s, processed_at = CURRENT_TIMESTAMP, error = '' "
                            "WHERE id = %s AND status IN (%s, %s)", (SKIPPED, raw_id, PENDING, ERROR))
            log.info('dial_list: заявка с сайта %s (%s) — форма для ТП, в базу Тез КЦ не легла', raw_id,
                     short_page(row[3]) or row[4] or '-')
            return SKIPPED
        if not row[1]:
            with self.db._get_cursor() as cur:
                cur.execute("UPDATE dial_list_site_leads SET status = %s, processed_at = CURRENT_TIMESTAMP, error = '' "
                            "WHERE id = %s AND status IN (%s, %s)", (INVALID, raw_id, PENDING, ERROR))
            log.info('dial_list: заявка с сайта %s — номер не разобран, в базу не легла', raw_id)
            return INVALID
        department_id = self.department_for(row[2])
        if department_id is None:
            raise SiteLeadsError('Нет отдела с автообзвоном Тез — заявке некуда лечь')
        settings = self.svc.department_settings(department_id)
        period = settings['_period']
        max_attempts = int(settings['max_attempts'])
        with self.db._get_cursor() as cur:
            cur.execute("SET LOCAL lock_timeout = '" + LOCK_TIMEOUT + "'")
            cur.execute("""
                SELECT status, phone_norm, full_name, city, info, received_at, page_url
                FROM dial_list_site_leads WHERE id = %s FOR UPDATE
            """, (raw_id,))
            r = cur.fetchone()
            if r is None or r[0] not in (PENDING, ERROR):
                return r[0] if r else 'missing'
            phone, name, city, info, received_at, page_url = r[1], r[2] or '', r[3] or '', r[4] or '', r[5], r[6]
            batch_id = self._site_batch(cur, department_id, period)
            cur.execute(_UPSERT_LEAD_SQL, {'department_id': department_id, 'phone': phone, 'name': name,
                                           'batch_id': batch_id, 'period': period, 'city': city, 'at': received_at,
                                           'info': info})
            lead_id, inserted, lead_status, attempts_total, signed_at, sign_status = cur.fetchone()
            lead_id = str(lead_id)
            outcome = LOADED if inserted else REPEAT
            if inserted:
                # Номер закреплён за оператором в другом месяце отдела — и здесь за ним (как у файла базы).
                cur.execute(self.svc._INHERIT_PIN_SQL, {'department_id': department_id, 'period': period,
                                                        'lead_ids': [lead_id]})
            elif lead_status == 'excluded' or signed_at is not None or sign_status == 'processing':
                outcome = KEPT
            else:
                cur.execute("SELECT 1 FROM dial_list_assignments WHERE lead_id = %s AND state = 'issued' LIMIT 1",
                            (lead_id,))
                if cur.fetchone() is None:
                    if lead_status == 'done' or int(attempts_total or 0) >= max_attempts:
                        cur.execute(_REOPEN_SQL, (lead_id,))
                        outcome = REOPENED
                    else:
                        # Ждал повтора по расписанию — звонить сейчас: водитель сам оставил заявку.
                        cur.execute("UPDATE dial_list_leads SET next_call_at = NULL "
                                    "WHERE id = %s AND next_call_at > CURRENT_TIMESTAMP", (lead_id,))
            cur.execute("INSERT INTO dial_list_batch_leads (batch_id, lead_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                        (batch_id, lead_id))
            cur.execute("UPDATE dial_list_lead_batches SET rows_total = rows_total + 1, rows_new = rows_new + %s, "
                        "rows_duplicate = rows_duplicate + %s WHERE id = %s",
                        (1 if inserted else 0, 0 if inserted else 1, batch_id))
            cur.execute("""
                UPDATE dial_list_site_leads
                SET status = %s, lead_id = %s, department_id = %s, period = %s, processed_at = CURRENT_TIMESTAMP,
                    error = ''
                WHERE id = %s
            """, (outcome, lead_id, department_id, period, raw_id))
        log.info('dial_list: заявка с сайта %s (%s) → отдел %s, база %s: %s', raw_id, short_page(page_url) or '-',
                 department_id, period.isoformat(), STATUS_TITLES.get(outcome, outcome))
        if outcome in (LOADED, REOPENED):
            try:
                # Аккаунт и поездки в TEZ APP — своим потоком раздела (карточка: «зарегистрирован / нет»).
                self.svc.request_trip_check('заявка с сайта')
            except Exception:                              # noqa: BLE001
                log.exception('dial_list: проверка поездок после заявки с сайта %s не поставлена', raw_id)
        self.mirror_async(raw_id)
        return outcome

    @staticmethod
    def _site_batch(cur, department_id, period):
        """Файл «Заявки с сайта» отдела и месяца — заводится первой заявкой месяца, под замком строки: заявки одного
        месяца раскладываются по очереди (их десяток-другой в день), счётчики файла не теряют прибавок."""
        cur.execute("""
            INSERT INTO dial_list_lead_batches (department_id, file_name, period, source)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (department_id, period) WHERE source = 'site' DO NOTHING
        """, (department_id, BATCH_FILE_NAME, period, BATCH_SOURCE))
        cur.execute("""
            SELECT id FROM dial_list_lead_batches
            WHERE department_id = %s AND period = %s AND source = %s
            FOR UPDATE
        """, (department_id, period, BATCH_SOURCE))
        return str(cur.fetchone()[0])

    # ---------------------------------------------------------------- база успешек
    def mirror_async(self, raw_id):
        if self.mirror is None:
            return False
        self._spawn(lambda: self.mirror_one(raw_id), f'dial-site-mirror-{raw_id}')
        return True

    def mirror_one(self, raw_id):
        """Заявку — в базу успешек (tez_leads) тем же номером в месяц заявки по Алматы (база успешек помесячная, а база
        автообзвона к месяцу не привязана — 12.12.2026). Строку берёт себе (mirror_claimed_at): поток после раскладки и
        добор не положат её дважды. True — положили."""
        if self.mirror is None:
            return False
        with self.db._get_cursor() as cur:
            cur.execute("""
                UPDATE dial_list_site_leads
                SET mirror_claimed_at = CURRENT_TIMESTAMP, mirror_tries = mirror_tries + 1
                WHERE id = %s AND mirrored_at IS NULL AND status IN %s AND department_id IS NOT NULL
                  AND period IS NOT NULL
                  AND (mirror_claimed_at IS NULL
                       OR mirror_claimed_at < CURRENT_TIMESTAMP - make_interval(mins => %s))
                RETURNING department_id, (COALESCE(received_at, CURRENT_TIMESTAMP) AT TIME ZONE 'Asia/Almaty')::date,
                          phone_norm, full_name, city
            """, (int(raw_id), PLACED, MIRROR_CLAIM_MINUTES))
            row = cur.fetchone()
        if row is None:
            return False
        department_id, day, phone, name, city = row
        try:
            self.mirror(int(department_id), day.year, day.month, phone, name or '', city or '')
        except Exception as exc:                          # noqa: BLE001
            log.exception('dial_list: заявка с сайта %s не легла в базу успешек', raw_id)
            with self.db._get_cursor() as cur:
                cur.execute("UPDATE dial_list_site_leads SET mirror_error = %s, mirror_claimed_at = NULL WHERE id = %s",
                            ((str(exc) or type(exc).__name__)[:300], int(raw_id)))
            return False
        with self.db._get_cursor() as cur:
            cur.execute("UPDATE dial_list_site_leads SET mirrored_at = CURRENT_TIMESTAMP, mirror_error = '' "
                        "WHERE id = %s", (int(raw_id),))
        return True

    # ---------------------------------------------------------------- добор
    def sweep(self, limit=SWEEP_LIMIT):
        """Добор: не разложенные заявки (pending, error) за SWEEP_DAYS и не положенные в базу успешек за MIRROR_DAYS —
        не больше MAX_TRIES попыток на строку. Возвращает сводку."""
        with self.db._get_cursor() as cur:
            cur.execute("""
                SELECT id FROM dial_list_site_leads
                WHERE status IN (%s, %s) AND tries < %s
                  AND received_at > CURRENT_TIMESTAMP - make_interval(days => %s)
                ORDER BY received_at LIMIT %s
            """, (PENDING, ERROR, MAX_TRIES, SWEEP_DAYS, int(limit)))
            due = [int(r[0]) for r in cur.fetchall()]
            mirror_due = []
            if self.mirror is not None:
                cur.execute("""
                    SELECT id FROM dial_list_site_leads
                    WHERE status IN %s AND mirrored_at IS NULL AND mirror_tries < %s
                      AND received_at > CURRENT_TIMESTAMP - make_interval(days => %s)
                      AND (mirror_claimed_at IS NULL
                           OR mirror_claimed_at < CURRENT_TIMESTAMP - make_interval(mins => %s))
                    ORDER BY received_at LIMIT %s
                """, (PLACED, MAX_TRIES, MIRROR_DAYS, MIRROR_CLAIM_MINUTES, int(limit)))
                mirror_due = [int(r[0]) for r in cur.fetchall()]
        summary = {'due': len(due), 'placed': 0, 'errors': 0, 'mirror_due': len(mirror_due), 'mirrored': 0}
        for raw_id in due:
            status = self.process(raw_id)
            if status in PLACED or status in (INVALID, SKIPPED):
                summary['placed'] += 1
            elif status == ERROR:
                summary['errors'] += 1
        for raw_id in mirror_due:
            if self.mirror_one(raw_id):
                summary['mirrored'] += 1
        if due or mirror_due:
            log.info('dial_list: добор заявок с сайта — к раскладке %d (разложено %d, сбоев %d), в базу успешек %d '
                     '(положено %d)', summary['due'], summary['placed'], summary['errors'], summary['mirror_due'],
                     summary['mirrored'])
        return summary

    def request_sweep(self, reason=''):
        """Добор своим потоком (планировщик). Идёт прошлый — второй не запускаем."""
        if not self._sweep_lock.acquire(blocking=False):
            return False

        def work():
            try:
                self.sweep()
            except Exception:                              # noqa: BLE001
                log.exception('dial_list: добор заявок с сайта упал (%s)', reason)
            finally:
                self._sweep_lock.release()

        try:
            self._spawn(work, 'dial-site-sweep')
        except Exception:
            self._sweep_lock.release()
            raise
        return True

    # ---------------------------------------------------------------- журнал водителя
    @staticmethod
    def lead_events(cur, lead_id):
        """Заявки водителя — событиями истории журнала («Заявка с сайта»): ответы анкеты и страница формы."""
        cur.execute("""
            SELECT id, received_at, info, page_url FROM dial_list_site_leads
            WHERE lead_id = %s ORDER BY received_at DESC LIMIT 20
        """, (str(lead_id),))
        return [{'id': f's-{r[0]}', 'kind': 'site', 'note': event_note(r[2] or '', short_page(r[3])),
                 'at': r[1].isoformat() if r[1] else None, 'actor': {'id': None, 'name': 'Сайт'}}
                for r in cur.fetchall()]


def free_or_mine_sql(alias, operator_param):
    """Водитель общий или закреплён за этим оператором (pins.py; у Тез — до увольнения)."""
    return f"({alias}.pinned_operator_id = {operator_param} OR {pins.free_sql(alias)})"


# ── ручка для Тильды ──────────────────────────────────────────────────────────────────────────────────────────────
def build_site_leads_blueprint(*, db, intake, partner_auth, partner_scopes, partner_journal, rate_limiter):
    """POST /api/dial_list/external/tilda — заявки приёмщика «Webhook» Тильды по ключу партнёра (область «Заявки
    водителей с сайта»). Ответ Тильде — «ok» и 200, как только заявка записана; не записалась — 500, Тильда повторит.
    GET — проверка адреса без данных и без ключа."""
    from flask import Blueprint, jsonify, request

    bp = Blueprint('dial_list_site_leads', __name__)
    scope = partner_scopes.SITE_LEADS

    def _plain(text, status):
        return text, status, {'Content-Type': 'text/plain; charset=utf-8'}

    @bp.route('/api/dial_list/external/tilda', methods=['GET', 'POST', 'OPTIONS'])
    def tilda_site_leads():
        if request.method == 'OPTIONS':
            return '', 204
        if request.method == 'GET':
            return jsonify({'ok': True, 'service': 'tilda'}), 200
        if (request.content_length or 0) > MAX_BODY_BYTES:
            return _plain('too large', 413)
        started = time.monotonic()
        raw = request.form if request.form else (request.get_json(silent=True, force=True) or {})
        lead = parse(raw, referer=request.headers.get('Referer') or '')
        if lead['test']:
            # Тильда проверяет адрес при подключении приёмщика: test=test, ждёт 200. Ничего не пишем.
            return _plain('ok', 200)
        status, key = partner_auth.lookup(db, partner_auth.presented_from(request.headers), scope=scope)
        if status == partner_auth.NOT_READY:
            return _plain('not ready', 503)
        if status == partner_auth.ERROR:
            return _plain('try later', 503)
        if status in (partner_auth.UNKNOWN, partner_auth.REVOKED):
            return _plain('unauthorized', 401)
        ip = (request.headers.get('X-Forwarded-For') or request.remote_addr or '').split(',')[0].strip()[:64]
        agent = (request.headers.get('User-Agent') or '')[:300]
        if status == partner_auth.NO_SCOPE:
            partner_journal.record(db, key, scope=scope, endpoint=ENDPOINT, outcome='forbidden', http_status=403,
                                   summary='нет области', ip=ip, user_agent=agent)
            return _plain('forbidden', 403)
        allowed, retry_after = rate_limiter.allow(key['id'])
        if not allowed:
            response = _plain('rate limited', 429)
            return response[0], response[1], {**response[2], 'Retry-After': str(int(retry_after or 1))}
        try:
            result = intake.receive(lead, key=key)
        except Exception:                                  # noqa: BLE001
            log.exception('dial_list: заявка с сайта не записана')
            partner_journal.record(db, key, scope=scope, endpoint=ENDPOINT, outcome='error', http_status=500,
                                   latency_ms=int((time.monotonic() - started) * 1000),
                                   summary='не записана', ip=ip, user_agent=agent)
            return _plain('error', 500)
        outcome = result['status']
        page = lead.get('page') or ''
        summary = ('повтор отправки' if outcome == 'duplicate' else STATUS_TITLES.get(outcome, outcome))
        partner_journal.record(
            db, key, scope=scope, endpoint=ENDPOINT,
            outcome='ok' if outcome in PLACED or outcome in ('duplicate', SKIPPED) else (
                'bad_request' if outcome == INVALID else 'error'),
            http_status=200, latency_ms=int((time.monotonic() - started) * 1000),
            summary=(f'{summary} · {page}' if page else summary)[:200], ip=ip, user_agent=agent,
            details={'status': outcome, 'form_id': lead.get('form_id') or '', 'page': page,
                     'info': lead.get('info') or '', 'site_lead_id': result.get('id')})
        return _plain('ok', 200)

    return bp
