"""Архив переписки Chat2Desk в Excel — книга на месяц, без потерь (SZOV-16, задача #480).

Зачем. СЗоВ ушла из Chat2Desk в Syntony (с 18.11.2026), и историю переписки надо
сохранить у себя — «минимум за 3 месяца, если можно, больше». В нашей базе её нет:
c2d_requests живёт 45 дней, переписка лежит только у оценённых чатов. Syntony
историю до подключения номеров не знает: у WABA-номеров её не переносит и сам WhatsApp.

Что получается в папке --out на каждый месяц:

    ГГГГ-ММ/Chat2Desk <месяц> <год>.xlsx — одна книга на месяц:
        «О выгрузке»   какие сутки в книге, сверка с Chat2Desk по каждым суткам, как читать
        «Чаты»         оглавление: чат в строке (начало, таксопарк, водитель, телефон,
                       оператор, первый ответ); «Открыть» ведёт к его переписке; справа
                       свёрнуты все поля отчёта request_stats как есть
        «Переписка»    чат за чатом: серая строка-заголовок, под ней сообщения по времени
                       (время, кто, текст, файл); автоответы и отметки Chat2Desk — серым;
                       справа свёрнуты все поля сообщения как есть
        «Операторы», «Каналы»   справочники Chat2Desk на момент выгрузки
    ГГГГ-ММ/files/ГГГГ-ММ-ДД/<id сообщения>.<расширение> — фото, аудио, PDF, видео как есть,
        без пережатия («Файл» в книге открывает их; --no-files — ссылки на Chat2Desk)

Решения владельца 30.11.2026: не JSON — «компактное и удобное, чтобы никакая информация
не затерялась»; переписка блоками; книга на месяц; файлы все и без сжатия (пережатие дало
бы всего −13 %: фото и видео уже сжал WhatsApp, выигрыш только на голосовых).

Скачанные сутки лежат в служебном кэше (--cache, по умолчанию ~/.cache/chat2desk-archive,
вне архива): месячная книга собирается из него, а обрыв прогона не стоит повторных
запросов к Chat2Desk. Сутки, которые уже в кэше и сошлись, повторно не качаются (--redo).

КАК КАЧАЕТСЯ (проверено живьём 30.11.2026 на 17.11 — 8 832 сообщения, сошлось):

* /v1/messages с датами (dd-mm-yyyy, граница — по Алматы) отдаёт первые 200 сообщений
  суток и meta.total. finish_date ВКЛЮЧИТЕЛЬНЫЙ: «17-11-2026 … 17-11-2026» — ровно сутки
  17.11, а «17-11 … 18-11» — двое суток (12 516). Первый прогон на этом и «не сошёлся»;
* дальше листаем только start_id по возрастанию: offset/page у /v1/messages вендор
  молча игнорирует, а start_id с датами не сочетается;
* выходим, когда страница ушла за конец суток; сохранено должно совпасть с meta.total,
  иначе в книге прямо написано «НЕ СОШЛОСЬ»;
* отчёт request_stats (имя и телефон водителя, оператор, время ответа) — за D, а за D−1
  и D+1 только если в нём нашлись не все чаты суток; соседние сутки его делят.

Квота у Chat2Desk общая на компанию: 100 тыс. запросов в месяц, обнуляется 1-го.
Сутки СЗоВ до переезда ≈ 55 запросов. Файлы квоту не тратят: хранилище отдаёт их без ключа.

    python3 scripts/chat2desk_archive.py --quota
    python3 scripts/chat2desk_archive.py --day 2026-11-17 --out "~/Downloads/Архив Chat2Desk"
    python3 scripts/chat2desk_archive.py --from 2026-09-01 --to 2026-11-30 --out DIR

Токен — CHAT2DESK_API_TOKEN из окружения, иначе из .env.codex.local в корне.
"""

import argparse
import gzip
import json
import os
import re
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from urllib.parse import urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _load_env(path):
    """Только CHAT2DESK_* — остальные секреты файла скрипту не нужны."""
    if not os.path.exists(path):
        return
    with open(path, encoding='utf-8') as handle:
        for line in handle:
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, value = line.split('=', 1)
            key = key.strip()
            if key.startswith('CHAT2DESK_'):
                os.environ.setdefault(key, value.strip())


_load_env(os.path.join(ROOT, '.env.codex.local'))

import requests  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.cell import WriteOnlyCell  # noqa: E402
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE  # noqa: E402
from openpyxl.styles import Alignment, Font, PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402
from openpyxl.worksheet.hyperlink import Hyperlink  # noqa: E402

from driver_chats import chat2desk as c2d  # noqa: E402
from fleet_edm.report import suppress_text_warning  # noqa: E402

PAGE = c2d.MESSAGES_PAGE_LIMIT            # 200 — больше вендор не отдаёт
EXTRA_PAGES_AFTER_END = 3                 # дочитать за концом суток, если не сошлось
EXCEL_TEXT_LIMIT = 32767                  # предел ячейки Excel
FILE_WORKERS = 8
# Ниже стольких гигабайт свободного места файлы не качаются (переписка — качается):
# 30.11.2026 на Маке было 20 ГБ свободных, а файлов за 3 месяца ≈ 13 ГБ.
MIN_FREE_GB = 3.0
STOP_AFTER_FAILED_DAYS = 3
DEFAULT_CACHE = os.path.join(os.path.expanduser('~'), '.cache', 'chat2desk-archive')
MONTHS = ('январь', 'февраль', 'март', 'апрель', 'май', 'июнь', 'июль', 'август',
          'сентябрь', 'октябрь', 'ноябрь', 'декабрь')

WHO_LABELS = {
    'from_client': 'Водитель',
    'to_client': 'Оператор',
    'comment': 'Заметка',
    'autoreply': 'Автоответ',
    'system': 'Система',
}
SERVICE_KINDS = ('autoreply', 'system')

# Сырые поля в свёрнутой части листов — в этом порядке, неизвестные новые — следом по
# алфавиту. У сообщения не дублируем то, что видимая колонка хранит один в один.
MESSAGE_RAW_SKIP = {'text', 'created'}
MESSAGE_RAW_ORDER = [
    'id', 'request_id', 'dialog_id', 'client_id', 'channel_id', 'operator_id', 'type',
    'transport', 'status', 'read', 'recipient_status', 'remote_id', 'is_new', 'photo', 'video',
    'audio', 'pdf', 'attachments', 'coordinates', 'extra_data', 'ai_tips',
]
STATS_RAW_ORDER = [
    'request_id', 'request_type', 'request_start', 'request_end', 'request_time',
    'working_request_time', 'reaction_time', 'working_reaction_time', 'reply_start', 'replies',
    'average_replies_time', 'total_replies_time', 'incoming_messages', 'outgoing_messages',
    'incoming_menu_messages', 'outgoing_menu_messages', 'request_start_mode', 'request_starter',
    'request_terminator', 'request_tags', 'channel_id', 'channel_name', 'channel_phone',
    'transport', 'client_id', 'client_name', 'phone', 'assigned_name', 'assigned_phone',
    'client_is_new', 'client_country', 'client_region', 'client_tags', 'client_comment',
    'client_custom_fields', 'operator_id', 'operator_name', 'operator_role',
    'score_operator_id', 'score_operator_name', 'rating_scale_name', 'rating_scale_score',
    'rating_text',
]


# ── API ──────────────────────────────────────────────────────────────────────

class Api:
    """Вызовы Chat2Desk с повтором на сетевых сбоях, 429 и 5xx и счётчиком запросов."""

    def __init__(self, attempts=6):
        self.calls = 0
        self.attempts = attempts

    def get(self, path, params):
        for attempt in range(self.attempts):
            self.calls += 1
            try:
                return c2d._request('GET', path, params=params, timeout=90)
            except c2d.Chat2DeskError as exc:
                text = str(exc)
                if not ('лимит' in text or 'HTTP 5' in text) or attempt == self.attempts - 1:
                    raise
            except requests.RequestException:
                if attempt == self.attempts - 1:
                    raise
            time.sleep(min(120, 5 * 2 ** attempt))
        raise RuntimeError('недостижимо')


def _api_date(day):
    return day.strftime('%d-%m-%Y')


def _created(row):
    return c2d._parse_created(row.get('created'))


def fetch_day_messages(api, day):
    """(сообщения суток по Алматы по возрастанию id, meta.total вендора).

    Сообщение с временем вне суток в выборку не берётся: его посчитают свои сутки.
    """
    start = datetime(day.year, day.month, day.day)
    end = start + timedelta(days=1)
    # finish_date включительный — окно ровно в одни сутки задаётся одной датой дважды.
    payload = api.get('/v1/messages', {'start_date': _api_date(day), 'finish_date': _api_date(day),
                                       'order': 'asc', 'limit': PAGE})
    total = int(((payload.get('meta') or {}).get('total')) or 0)
    rows = payload.get('data') or []
    kept = {}
    beyond = False

    def take(page):
        nonlocal beyond
        for row in page:
            created = _created(row)
            if created is None:
                continue
            if created >= end:
                beyond = True
            elif created >= start:
                kept[int(row['id'])] = row

    take(rows)
    last_id = max((int(r['id']) for r in rows), default=None)
    extra = 0
    while len(rows) == PAGE and last_id is not None:
        if beyond:
            if len(kept) >= total or extra >= EXTRA_PAGES_AFTER_END:
                break
            extra += 1
        rows = (api.get('/v1/messages', {'start_id': last_id + 1, 'order': 'asc',
                                         'limit': PAGE}).get('data') or [])
        if not rows:
            break
        ids = [int(r['id']) for r in rows]
        # Страховка от молчаливой смены поведения вендора: start_id обязан вести
        # вперёд. Отдай он снова «первые 200» (как offset), мы бы крутились на месте.
        if min(ids) <= last_id:
            raise RuntimeError(f'start_id={last_id + 1} не листает вперёд: пришли id от {min(ids)}')
        take(rows)
        last_id = max(ids)
    messages = sorted(kept.values(), key=lambda r: int(r['id']))
    return messages, total


def fetch_request_stats(api, day):
    """Строки отчёта request_stats за дату отчёта (листается offset — у статистики он работает)."""
    rows, offset = [], 0
    while True:
        payload = api.get('/v1/statistics', {'report': 'request_stats', 'date': day.isoformat(),
                                             'limit': PAGE, 'offset': offset})
        page = payload.get('data') if isinstance(payload, dict) else payload
        page = page if isinstance(page, list) else []
        if not page:
            break
        rows.extend(page)
        offset += len(page)
        total = (payload.get('meta') or {}).get('total') if isinstance(payload, dict) else None
        if len(page) < PAGE or (total is not None and offset >= int(total)):
            break
    return rows


def fetch_directory(api, path):
    """Справочник целиком (операторы, каналы). Если offset вендор игнорирует — берём, что дал."""
    rows, seen, offset = [], set(), 0
    while True:
        payload = api.get(path, {'limit': PAGE, 'offset': offset})
        page = [r for r in (payload.get('data') or []) if isinstance(r, dict)]
        fresh = [r for r in page if r.get('id') not in seen]
        if not fresh:
            break
        rows.extend(fresh)
        seen.update(r.get('id') for r in fresh)
        offset += len(page)
        total = (payload.get('meta') or {}).get('total')
        if len(page) < PAGE or (total is not None and offset >= int(total)):
            break
    return rows


# ── поля ─────────────────────────────────────────────────────────────────────

def _digits(value):
    return re.sub(r'\D', '', str(value or ''))


def driver_phone(stats_row):
    """Номер водителя цифрами. У WhatsApp-клиента «[wa_gupshup] KZ.…» номер — в assigned_phone."""
    phone = str(stats_row.get('phone') or '').strip()
    if phone and not phone.startswith('[') and 10 <= len(_digits(phone)) <= 15:
        return _digits(phone)
    assigned = _digits(stats_row.get('assigned_phone'))
    if 10 <= len(assigned) <= 15:
        return assigned
    return _digits(phone) or None


def operator_display(row):
    name = ' '.join(str(p).strip() for p in (row.get('first_name'), row.get('last_name')) if p)
    return name.strip() or str(row.get('name') or row.get('email') or '').strip()


def attachment_links(msg):
    """[(подпись, ссылка)] вложений сообщения, без повторов.

    Вендор кладёт один и тот же файл дважды — в photo/audio/pdf и в attachments
    (на 17.11 так у всех 1 057 сообщений с файлом), поэтому повтор ссылки
    отбрасываем, а подпись берём из типизированного поля.
    """
    links, seen = [], set()
    candidates = [(label, msg.get(field)) for field, label in
                  (('photo', 'фото'), ('video', 'видео'), ('audio', 'аудио'), ('pdf', 'PDF'))]
    candidates += [(str(att.get('name') or 'файл'), att.get('link'))
                   for att in (msg.get('attachments') or []) if isinstance(att, dict)]
    for label, raw in candidates:
        url = c2d._media_url(raw)
        if url and url not in seen:
            seen.add(url)
            links.append((label, url))
    return links


def chat_key(msg):
    if msg.get('request_id'):
        return ('r', int(msg['request_id']))
    return ('d', int(msg.get('dialog_id') or 0), int(msg.get('client_id') or 0))


def group_by_chat(messages):
    """Сообщения по чатам: чат за чатом в порядке первого сообщения, внутри — по времени.
    Чат через полночь собирается в один блок: книга — на месяц, а не на сутки."""
    groups = {}
    for msg in messages:
        groups.setdefault(chat_key(msg), []).append(msg)
    ordered = []
    for key, items in groups.items():
        items.sort(key=lambda m: (_created(m) or datetime.min, int(m['id'])))
        ordered.append((key, items))
    ordered.sort(key=lambda kv: (_created(kv[1][0]) or datetime.min, int(kv[1][0]['id'])))
    return ordered


def _clean_text(value):
    """Строка для ячейки: без управляющих символов, которых Excel не хранит."""
    return ILLEGAL_CHARACTERS_RE.sub('', str(value or ''))


def split_text(value):
    """(текст в предел ячейки, остаток или None). Остаток ляжет в свёрнутую колонку."""
    text = _clean_text(value)
    if len(text) <= EXCEL_TEXT_LIMIT:
        return text, None
    return text[:EXCEL_TEXT_LIMIT], text[EXCEL_TEXT_LIMIT:EXCEL_TEXT_LIMIT * 2]


def raw_cell(value):
    """Сырое значение вендора -> ячейка. Вложенное — строками «ключ=значение», без JSON."""
    if value is None or value == '' or value == [] or value == {}:
        return None
    if isinstance(value, bool):
        return 'да' if value else 'нет'
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, dict):
        return _clean_text('; '.join(f'{k}={raw_cell(v) if raw_cell(v) is not None else ""}'
                                     for k, v in value.items()))[:EXCEL_TEXT_LIMIT]
    if isinstance(value, (list, tuple)):
        return _clean_text('\n'.join(str(raw_cell(v)) for v in value
                                     if raw_cell(v) is not None))[:EXCEL_TEXT_LIMIT] or None
    return _clean_text(value)[:EXCEL_TEXT_LIMIT]


def _number(value):
    try:
        return float(value) if value not in (None, '') else None
    except (TypeError, ValueError):
        return None


def _seconds(value):
    number = _number(value)
    return number / 86400 if number is not None and number >= 0 else None


def _duration_text(seconds):
    number = _number(seconds)
    if number is None or number < 0:
        return None
    number = int(round(number))
    return f'{number // 3600}:{number // 60 % 60:02d}:{number % 60:02d}'


def stats_time(value):
    """Время из отчёта request_stats -> naive Алматы.

    НЕ как у сообщений. Сообщение вендор отдаёт в UTC с пометкой « UTC», а время
    отчёта приходит без пояса и уже местное — так его читает и ночной синк
    (_chat2desk_parse_datetime: строку без пояса берёт как есть). Сверено 30.11.2026:
    начало обращения совпало с первым сообщением минута в минуту у всех 621 чата.
    """
    text = str(value or '').strip()
    if not text:
        return None
    text = text.replace(' UTC', '+00:00').replace('Z', '+00:00')
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        try:
            parsed = datetime.strptime(text, '%d.%m.%Y %H:%M:%S')
        except ValueError:
            return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None) + timedelta(hours=5)
    return parsed


def assemble(messages, stats_by_request, stats_by_client, operators, channels):
    """[(ключ, [сообщения], сведения о чате)] — общая основа листов «Чаты» и «Переписка»."""
    result = []
    for key, items in group_by_chat(messages):
        head = items[0]
        stats = stats_by_request.get(int(head['request_id'])) if head.get('request_id') else None
        client_stats = stats or stats_by_client.get(int(head.get('client_id') or 0)) or {}
        channel_id = head.get('channel_id')
        channel = (channels.get(int(channel_id)) if channel_id else None) or (
            str((stats or {}).get('channel_name') or '').strip() or
            (f'канал {channel_id}' if channel_id else ''))
        info = {
            'request_id': int(head['request_id']) if head.get('request_id') else None,
            'channel': channel,
            'driver': c2d.clean_client_name(client_stats.get('client_name')),
            'phone': driver_phone(client_stats) if client_stats else None,
            'operator': str((stats or {}).get('operator_name') or '').strip() or None,
            'start': (stats_time(stats.get('request_start')) if stats else None) or _created(head),
            'reaction': _seconds((stats or {}).get('reaction_time')),
            'reaction_text': _duration_text((stats or {}).get('reaction_time')),
            'rating': _number((stats or {}).get('rating_scale_score')),
            'rating_text': str((stats or {}).get('rating_text') or '').strip() or None,
            'count': len(items),
            '_raw': stats or {},
        }
        rows = []
        for msg in items:
            kind = str(msg.get('type') or '').strip() or 'autoreply'
            name = None
            if kind in ('to_client', 'comment') and msg.get('operator_id') is not None:
                name = operators.get(int(msg['operator_id']))
            who = WHO_LABELS.get(kind, kind)
            if kind == 'to_client' and name:
                who = name
            elif kind == 'comment':
                who = f'Заметка: {name}' if name else 'Заметка оператора'
            text, overflow = split_text(msg.get('text'))
            raw = {k: v for k, v in msg.items() if k not in MESSAGE_RAW_SKIP}
            if overflow:
                raw['text_continued'] = overflow
            created = _created(msg)
            rows.append({
                'id': int(msg['id']),
                'day': created.date() if created else None,
                'created': created,
                'kind': kind,
                'who': who,
                'text': text or None,
                'links': attachment_links(msg),
                '_raw': raw,
            })
        result.append((key, rows, info))
    return result


# ── файлы ────────────────────────────────────────────────────────────────────

def _extension(url):
    name = urlsplit(url).path.rsplit('/', 1)[-1]
    ext = name.rsplit('.', 1)[-1].lower() if '.' in name else ''
    return ('.' + ext) if re.fullmatch(r'[a-z0-9]{1,5}', ext) else ''


FILE_KINDS = (('фото', {'jpg', 'jpeg', 'png', 'gif', 'webp', 'heic', 'bmp'}),
              ('видео', {'mp4', 'mov', '3gp', 'avi', 'webm', 'mkv'}),
              ('аудио', {'ogg', 'oga', 'opus', 'mp3', 'm4a', 'aac', 'wav', 'amr'}),
              ('PDF', {'pdf'}))


def file_kind(url):
    """Подпись «Файл» по расширению — для второго и дальше вложения сообщения: у них вендор
    отдаёт только служебное имя хранилища («<хеш>_name_<base64>_.png»)."""
    ext = _extension(url).lstrip('.')
    return next((kind for kind, extensions in FILE_KINDS if ext in extensions), 'файл')


def file_relpath(day, message_id, index, count, url):
    """Путь файла от папки месяца: files/ГГГГ-ММ-ДД/<id сообщения>[_N].<расширение>."""
    suffix = f'_{index}' if count > 1 else ''
    return f'files/{day.isoformat()}/{message_id}{suffix}{_extension(url)}'


def day_file_pairs(messages, day):
    """[(ссылка Chat2Desk, путь)] всех вложений суток."""
    pairs = []
    for msg in messages:
        links = attachment_links(msg)
        for index, (_label, url) in enumerate(links, start=1):
            pairs.append((url, file_relpath(day, int(msg['id']), index, len(links), url)))
    return pairs


def download_files(pairs, base, session=None, attempts=3):
    """Качает файлы в base/<путь>; уже скачанные не трогает. -> (скачанные пути, байт)."""
    session = session or requests.Session()

    def fetch(pair):
        url, relative = pair
        target = os.path.join(base, relative)
        if os.path.exists(target) and os.path.getsize(target) > 0:
            return relative, os.path.getsize(target)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        for attempt in range(attempts):
            try:
                with session.get(url, stream=True, timeout=(10, 120)) as response:
                    if response.status_code != 200:
                        raise requests.HTTPError(str(response.status_code))
                    partial = target + '.part'
                    size = 0
                    with open(partial, 'wb') as handle:
                        for chunk in response.iter_content(1 << 16):
                            handle.write(chunk)
                            size += len(chunk)
                    # Длину сверяем только у несжатого ответа: при gzip Content-Length —
                    # размер сжатого тела, а iter_content отдаёт распакованное.
                    if not response.headers.get('Content-Encoding'):
                        expected = int(response.headers.get('Content-Length') or size)
                        if size != expected:
                            raise requests.HTTPError(f'обрыв: {size} из {expected}')
                    os.replace(partial, target)
                    return relative, size
            except requests.RequestException:
                time.sleep(2 * (attempt + 1))
        return None, 0

    done, total_bytes = set(), 0
    with ThreadPoolExecutor(FILE_WORKERS) as pool:
        for relative, size in pool.map(fetch, pairs):
            if relative:
                done.add(relative)
                total_bytes += size
    return done, total_bytes


# ── кэш скачанного ───────────────────────────────────────────────────────────

class Cache:
    """Скачанные сутки, отчёты и справочники — сжатыми файлами вне архива.

    Это не выгрузка, а сырьё для её сборки: месячная книга пересобирается из кэша без
    запросов к Chat2Desk, а прерванный прогон продолжается с первого нескачанного дня.
    """

    def __init__(self, root):
        self.root = root
        os.makedirs(root, exist_ok=True)

    def _path(self, name):
        return os.path.join(self.root, f'{name}.json.gz')

    def load(self, name):
        path = self._path(name)
        if not os.path.exists(path):
            return None
        with gzip.open(path, 'rt', encoding='utf-8') as handle:
            return json.load(handle)

    def save(self, name, data):
        path = self._path(name)
        with gzip.open(path + '.part', 'wt', encoding='utf-8') as handle:
            json.dump(data, handle, ensure_ascii=False)
        os.replace(path + '.part', path)

    def month_days(self, year, month):
        prefix = f'day-{year:04d}-{month:02d}-'
        return sorted(date.fromisoformat(name[4:14]) for name in os.listdir(self.root)
                      if name.startswith(prefix) and name.endswith('.json.gz'))


# ── Excel ────────────────────────────────────────────────────────────────────

# (ключ, заголовок, ширина, вид). Вид: when — дата-время, span — длительность,
# wrap — длинный текст с переносом, jump — ссылка на блок «Переписки».
TOC_COLUMNS = [
    ('start', 'Начало', 17, 'when'), ('channel', 'Таксопарк', 22, ''),
    ('driver', 'Водитель', 26, ''), ('phone', 'Телефон', 14, ''),
    ('operator', 'Оператор', 24, ''), ('reaction', 'Первый ответ', 14, 'span'),
    ('count', 'Сообщений', 12, ''), ('rating', 'Оценка', 8, ''),
    ('rating_text', 'Отзыв', 30, 'wrap'), ('open', 'Переписка', 11, 'jump'),
]
OPERATOR_COLUMNS = [
    ('name', 'Оператор', 28, ''), ('email', 'Почта', 28, ''), ('role', 'Роль', 14, ''),
    ('rights', 'Права', 18, ''),
]
CHANNEL_COLUMNS = [
    ('name', 'Таксопарк', 28, ''), ('phone', 'Номер', 16, ''), ('transports', 'Мессенджеры', 24, ''),
]
FORMATS = {'when': 'dd.mm.yyyy hh:mm:ss', 'span': '[h]:mm:ss'}
MESSAGE_TIME_FORMAT = 'dd.mm hh:mm:ss'
CHAT_TIME_FORMAT = 'dd.mm.yyyy hh:mm'
RAW_WIDTH = 16
BOLD = Font(bold=True)
GRAY = Font(color='808080')
ITALIC = Font(italic=True)
HEADER_FILL = PatternFill('solid', fgColor='EDEDED')
WRAP = Alignment(wrap_text=True, vertical='top')


def _raw_keys(rows, order):
    """Сырые поля, непустые хотя бы в одной строке: известные — по порядку, новые — по алфавиту."""
    present = set()
    for row in rows:
        present.update(k for k, v in row['_raw'].items() if raw_cell(v) is not None)
    return [k for k in order if k in present] + sorted(present - set(order))


def _cell(ws, value, *, kind='', font=None, fill=None, link=None, jump=None, wrap=False,
          number_format=None):
    """Ячейка потоковой книги. Строку «=…» помечаем текстом: иначе openpyxl запишет формулу."""
    formula_like = isinstance(value, str) and value.startswith('=')
    if not (kind or font or fill or link or jump or wrap or number_format or formula_like):
        return value
    cell = WriteOnlyCell(ws, value=value)
    if formula_like:
        cell.data_type = 's'
    if number_format or kind in FORMATS:
        cell.number_format = number_format or FORMATS[kind]
    if wrap or kind == 'wrap':
        cell.alignment = WRAP
    if link or jump:
        cell.hyperlink = link if link else Hyperlink(ref='', location=jump)
        cell.style = 'Hyperlink'
    if font:
        cell.font = font
    if fill:
        cell.fill = fill
    return cell


def _fold(ws, first_column, count):
    """Колонки first_column…+count — свёрнутой группой; «+» над последней видимой."""
    for index in range(first_column, first_column + count):
        dimension = ws.column_dimensions[get_column_letter(index)]
        dimension.width = RAW_WIDTH
        dimension.outlineLevel = 1
        dimension.hidden = True
    if count:
        ws.sheet_properties.outlinePr.summaryRight = False


def _write_table(wb, title, columns, rows, raw_order=()):
    """Лист из строк-словарей: слева читаемые колонки (пустые во всех строках не выводятся),
    справа — сырые поля вендора свёрнутой группой. -> диапазон для <ignoredErrors>."""
    ws = wb.create_sheet(title)
    used = [c for c in columns if any(r.get(c[0]) not in (None, '') for r in rows)] or columns[:1]
    raw = _raw_keys(rows, list(raw_order))
    for index, (_key, _title, width, _kind) in enumerate(used, start=1):
        ws.column_dimensions[get_column_letter(index)].width = width
    _fold(ws, len(used) + 1, len(raw))
    ws.freeze_panes = 'A2'
    ws.append([_cell(ws, t, font=BOLD) for _k, t, _w, _kind in used] + list(raw))
    for row in rows:
        values = [_cell(ws, row.get(key), kind=kind,
                        jump=f"'Переписка'!A{row['jump']}" if kind == 'jump' and row.get('jump') else None)
                  for key, _t, _w, kind in used]
        values += [_cell(ws, raw_cell(row['_raw'].get(key))) for key in raw]
        ws.append(values)
    last = get_column_letter(len(used) + len(raw))
    ws.auto_filter.ref = f'A1:{last}{len(rows) + 1}'
    return f'A2:{last}{max(len(rows) + 1, 2)}'


def _chat_title(info):
    parts = [info['driver'] or 'водитель без имени']
    if info['phone']:
        parts.append(info['phone'])
    parts.append(f"оператор {info['operator']}" if info['operator'] else 'без оператора')
    if info['reaction_text']:
        parts.append(f"первый ответ {info['reaction_text']}")
    return ' · '.join(parts)


def _write_conversation(wb, chats, file_target):
    """«Переписка»: строка-заголовок чата, под ней его сообщения. -> диапазон для <ignoredErrors>."""
    ws = wb.create_sheet('Переписка')
    messages = [msg for _key, items, _info in chats for msg in items]
    raw = _raw_keys(messages, MESSAGE_RAW_ORDER)
    has_files = any(msg['links'] for msg in messages)
    visible = [('Время', 15), ('Кто', 24), ('Текст', 90)] + ([('Файл', 10)] if has_files else [])
    for index, (_title, width) in enumerate(visible, start=1):
        ws.column_dimensions[get_column_letter(index)].width = width
    _fold(ws, len(visible) + 1, len(raw))
    ws.freeze_panes = 'A2'
    ws.append([_cell(ws, title, font=BOLD) for title, _width in visible] + list(raw))
    rows = 1
    for _key, items, info in chats:
        header = [_cell(ws, info['start'], font=BOLD, fill=HEADER_FILL, number_format=CHAT_TIME_FORMAT),
                  _cell(ws, info['channel'] or None, font=BOLD, fill=HEADER_FILL),
                  _cell(ws, _chat_title(info), font=BOLD, fill=HEADER_FILL)]
        if has_files:
            header.append(_cell(ws, None, fill=HEADER_FILL))
        ws.append(header)
        rows += 1
        for msg in items:
            font = GRAY if msg['kind'] in SERVICE_KINDS else ITALIC if msg['kind'] == 'comment' else None
            values = [_cell(ws, msg['created'], font=font, number_format=MESSAGE_TIME_FORMAT),
                      _cell(ws, msg['who'], font=font),
                      _cell(ws, msg['text'], font=font, wrap=True)]
            if has_files:
                links = msg['links']
                if links:
                    label = links[0][0] if len(links) == 1 else f'{links[0][0]} +{len(links) - 1}'
                    values.append(_cell(ws, label, link=file_target(msg, 1, len(links), links[0][1])))
                else:
                    values.append(None)
            values += [_cell(ws, raw_cell(msg['_raw'].get(key))) for key in raw]
            ws.append(values)
            rows += 1
            # Несколько скриншотов одним сообщением: в ячейке одна ссылка, поэтому каждый
            # следующий файл — своей строкой под сообщением (строки считает chat_rows_positions).
            count = len(msg['links'])
            for index, (_label, url) in enumerate(msg['links'][1:], start=2):
                ws.append([None, None, _cell(ws, f'ещё вложение {index} из {count}', font=GRAY),
                           _cell(ws, file_kind(url), link=file_target(msg, index, count, url))])
                rows += 1
    last = get_column_letter(len(visible) + len(raw))
    return f'A2:{last}{max(rows, 2)}'


def chat_rows_positions(chats):
    """Строка заголовка каждого чата на листе «Переписка» (1 — шапка листа). Сообщение
    с N файлами занимает N строк: второй и дальше файл — строкой под ним."""
    positions, row = [], 2
    for _key, items, _info in chats:
        positions.append(row)
        row += 1 + sum(max(1, len(msg['links'])) for msg in items)
    return positions


def _n(value, digits=0):
    """Число с пробелом между разрядами: 8 832. Заменять запятые во всей строке нельзя —
    так пропадали запятые самого текста («рядом с книгой  как есть»)."""
    return f'{value:,.{digits}f}'.replace(',', ' ')


def _days_text(days):
    """[1, 2, 3, 5] ноября -> «1–3, 5.11»."""
    if not days:
        return '—'
    spans, start, prev = [], days[0], days[0]
    for day in days[1:] + [None]:
        if day is not None and (day - prev).days == 1:
            prev = day
            continue
        spans.append(f'{start.day}' if start == prev else f'{start.day}–{prev.day}')
        if day is not None:
            start = prev = day
    return f"{', '.join(spans)}.{days[0].month:02d}"


def build_month_workbook(year, month, chats, day_summaries, *, operators_rows, channels_rows,
                         file_target, files_count=0, files_bytes=0, files_on=True):
    """Книга месяца (BytesIO). file_target(msg, номер, всего, url) -> куда ведёт «Файл»."""
    wb = Workbook(write_only=True)
    about = wb.create_sheet('О выгрузке')
    about.column_dimensions['A'].width = 18
    about.column_dimensions['B'].width = 110
    days = sorted(day_summaries)
    messages_total = sum(s['saved'] for s in day_summaries.values())
    broken = [f"{d:%d.%m} (у Chat2Desk {day_summaries[d]['vendor_total']}, в книге {day_summaries[d]['saved']})"
              for d in days if not day_summaries[d]['ok']]
    check = f"НЕ СОШЛОСЬ: {'; '.join(broken)}" if broken else 'все сутки сошлись'
    channels_count = len({info['channel'] for _k, _items, info in chats if info['channel']})
    if files_on:
        files_line = (f'{_n(files_count)} файлов ({_n(files_bytes / 1e6)} МБ) в папке files рядом с книгой, '
                      'как есть, без пережатия; «Файл» открывает их')
    else:
        files_line = 'не скачивались: «Файл» ведёт в хранилище Chat2Desk и откроется, пока действует аккаунт'
    lines = [
        ('Период', f'{MONTHS[month - 1]} {year}, сутки по Алматы: {_days_text(days)}'),
        ('Источник', f'Chat2Desk, все каналы компании (таксопарков: {channels_count})'),
        ('Сообщений', f'{_n(messages_total)} — сверка с Chat2Desk по каждым суткам: {check}'),
        ('Чатов', _n(len(chats))),
        ('Лист «Чаты»', 'оглавление: один чат в строке; «Открыть» ведёт к его переписке. '
                        'Фильтры в заголовках — поиск по водителю, телефону, оператору, парку'),
        ('Лист «Переписка»', 'чат — серая строка-заголовок (таксопарк, водитель, телефон, оператор), '
                             'под ней сообщения по времени. «Кто»: «Водитель»; имя оператора — его ответ '
                             'водителю; «Заметка: имя» (курсивом) — внутренняя заметка, водитель её не '
                             'видел; «Автоответ» — приветствие и меню парка; «Система» — отметки Chat2Desk: '
                             'чат закрыт, передан. Автоответы и отметки — серым'),
        ('Файлы', files_line),
        ('Все поля', 'справа на листах «Чаты» и «Переписка» свёрнуты колонки со всеми полями Chat2Desk '
                     'как есть (статус доставки, id в WhatsApp, рабочее время ответа и др.) — '
                     'раскрыть кнопкой «+» над заголовками'),
        ('Справочники', 'листы «Операторы» и «Каналы» — справочники Chat2Desk на момент выгрузки'),
        ('Время', 'по Алматы. Чат, начатый в прошлом месяце, — начало в книге прошлого месяца'),
        ('Выгружено', datetime.now().strftime('%d.%m.%Y %H:%M')),
    ]
    for key, text in lines:
        about.append([_cell(about, key, font=BOLD), _cell(about, text, wrap=True)])

    toc = [{**info, 'open': 'Открыть', 'jump': row}
           for (_key, _items, info), row in zip(chats, chat_rows_positions(chats))]
    operators = [{'name': operator_display(r), 'email': r.get('email'), 'role': r.get('role'),
                  'rights': r.get('access_right_name'), '_raw': r} for r in operators_rows]
    channels = [{'name': str(r.get('name') or '').strip(), 'phone': r.get('phone'),
                 'transports': raw_cell(r.get('transports')), '_raw': r} for r in channels_rows]
    ranges = [
        _write_table(wb, 'Чаты', TOC_COLUMNS, toc, STATS_RAW_ORDER),
        _write_conversation(wb, chats, file_target),
        _write_table(wb, 'Операторы', OPERATOR_COLUMNS, operators),
        _write_table(wb, 'Каналы', CHANNEL_COLUMNS, channels),
    ]
    stream = BytesIO()
    wb.save(stream)
    # Телефоны, id и тексты-цифры лежат текстом намеренно — гасим зелёный уголок Excel.
    for sheet_number, sqref in enumerate(ranges, start=2):
        stream = suppress_text_warning(stream, sqref,
                                       sheet_path=f'xl/worksheets/sheet{sheet_number}.xml')
    return stream


# ── запуск ───────────────────────────────────────────────────────────────────

def month_folder(out, year, month):
    return os.path.join(out, f'{year:04d}-{month:02d}')


def book_path(out, year, month):
    return os.path.join(month_folder(out, year, month), f'Chat2Desk {MONTHS[month - 1]} {year}.xlsx')


def free_gb(path):
    return shutil.disk_usage(path).free / 1024 ** 3


def merge_directory(saved, fresh):
    """Справочник Chat2Desk: сохранённые строки + свежие поверх по id, порядок — сохранённый,
    новые — в конце. Строка без id берётся из свежего как есть."""
    merged, order = {}, []
    for row in list(saved or []) + list(fresh or []):
        if not isinstance(row, dict):
            continue
        key = row.get('id', id(row))
        if key not in merged:
            order.append(key)
        merged[key] = row
    return [merged[key] for key in order]


class Archiver:
    def __init__(self, api, out, cache, with_files=True, min_free_gb=MIN_FREE_GB):
        self.api = api
        self.out = out
        self.cache = cache
        self.with_files = with_files
        self.min_free_gb = min_free_gb
        self.files_paused = False
        self._fresh_directories = False

    def directories(self, refresh=False):
        """Справочники: свежие — один раз за прогон, если что-то качаем; иначе из кэша.

        Свежий ответ СЛИВАЕТСЯ с сохранённым по id, а не затирает его: удалённый в Chat2Desk
        канал или оператор остаётся в архиве под своим именем. 01.12.2026, после переезда СЗоВ,
        /v1/channels вернул пустой список — и ноябрьская книга потеряла названия таксопарков."""
        operators, channels = self.cache.load('operators'), self.cache.load('channels')
        if (refresh and not self._fresh_directories) or operators is None or channels is None:
            operators = merge_directory(operators, fetch_directory(self.api, '/v1/operators'))
            channels = merge_directory(channels, fetch_directory(self.api, '/v1/channels'))
            self.cache.save('operators', operators)
            self.cache.save('channels', channels)
            self._fresh_directories = True
        return operators, channels

    def stats_for(self, report_day):
        name = f'stats-{report_day.isoformat()}'
        rows = self.cache.load(name)
        if rows is None:
            rows = fetch_request_stats(self.api, report_day)
            self.cache.save(name, rows)
        return rows

    def ensure_day(self, day, redo=False):
        """Сутки в кэше (скачать, если их нет или не сошлись) и их файлы в архиве."""
        name = f'day-{day.isoformat()}'
        cached = None if redo else self.cache.load(name)
        calls_before = self.api.calls if self.api else 0
        from_cache = bool(cached and cached.get('ok'))
        if not from_cache:
            self.directories(refresh=True)
            messages, total = fetch_day_messages(self.api, day)
            wanted = {int(m['request_id']) for m in messages if m.get('request_id')}
            found, report_days = set(), []
            # Отчёт за D, а за соседние даты — только если в нём нашлись не все чаты суток:
            # чат, начатый накануне, лежит в отчёте вчерашней даты.
            for report_day in (day, day - timedelta(days=1), day + timedelta(days=1)):
                if report_day != day and wanted.issubset(found):
                    break
                report_days.append(report_day.isoformat())
                found.update(int(r['request_id']) for r in self.stats_for(report_day)
                             if r.get('request_id'))
            cached = {'day': day.isoformat(), 'vendor_total': total, 'saved': len(messages),
                      'ok': len(messages) == total, 'report_days': report_days,
                      'messages': messages, 'fetched_at': datetime.now().isoformat(timespec='seconds')}
            self.cache.save(name, cached)
        files, size, planned = set(), 0, 0
        if self.with_files:
            pairs = day_file_pairs(cached['messages'], day)
            planned = len(pairs)
            folder = month_folder(self.out, day.year, day.month)
            os.makedirs(folder, exist_ok=True)
            if free_gb(folder) < self.min_free_gb:
                # Диск почти полон: переписку берём, файлы — нет. Освободить место и
                # повторить тот же запуск — докачает файлы и пересоберёт книгу без запросов API.
                self.files_paused = True
            else:
                files, size = download_files(pairs, folder)
        return {'ok': cached['ok'], 'saved': cached['saved'], 'vendor_total': cached['vendor_total'],
                'from_cache': from_cache, 'files': len(files), 'files_planned': planned,
                'files_mb': size / 1e6,
                'api_calls': (self.api.calls - calls_before) if self.api else 0}

    def build_month(self, year, month):
        """Книга месяца из всех суток этого месяца, что лежат в кэше."""
        days = self.cache.month_days(year, month)
        messages, summaries, report_days = [], {}, []
        for day in days:
            data = self.cache.load(f'day-{day.isoformat()}')
            messages += data['messages']
            summaries[day] = {k: data[k] for k in ('ok', 'saved', 'vendor_total')}
            report_days += [d for d in data.get('report_days') or [day.isoformat()] if d not in report_days]
        stats_by_request, stats_by_client = {}, {}
        for report_day in report_days:
            for row in self.cache.load(f'stats-{report_day}') or []:
                if row.get('request_id'):
                    stats_by_request.setdefault(int(row['request_id']), row)
                if row.get('client_id'):
                    stats_by_client.setdefault(int(row['client_id']), row)
        operators_rows, channels_rows = self.directories()
        operators = {int(r['id']): operator_display(r) for r in operators_rows if r.get('id')}
        channels = {int(r['id']): str(r.get('name') or '').strip()
                    for r in channels_rows if r.get('id') and r.get('name')}
        chats = assemble(messages, stats_by_request, stats_by_client, operators, channels)

        folder = month_folder(self.out, year, month)
        present = {}

        def file_target(msg, index, count, url):
            if not self.with_files or msg['day'] is None:
                return url
            relative = file_relpath(msg['day'], msg['id'], index, count, url)
            if relative not in present:
                present[relative] = os.path.exists(os.path.join(folder, relative))
            return relative if present[relative] else url

        files_count = files_bytes = 0
        if self.with_files:
            for _key, items, _info in chats:
                for msg in items:
                    for index, (_label, url) in enumerate(msg['links'], start=1):
                        relative = file_relpath(msg['day'], msg['id'], index, len(msg['links']), url)
                        path = os.path.join(folder, relative)
                        if os.path.exists(path):
                            files_count += 1
                            files_bytes += os.path.getsize(path)
        stream = build_month_workbook(year, month, chats, summaries, operators_rows=operators_rows,
                                      channels_rows=channels_rows, file_target=file_target,
                                      files_count=files_count, files_bytes=files_bytes,
                                      files_on=self.with_files)
        os.makedirs(folder, exist_ok=True)
        path = book_path(self.out, year, month)
        with open(path + '.part', 'wb') as handle:
            handle.write(stream.getvalue())
        os.replace(path + '.part', path)
        return path, {'days': len(days), 'chats': len(chats), 'messages': len(messages),
                      'files': files_count, 'book_mb': os.path.getsize(path) / 1e6}


def _parse_day(value):
    return datetime.strptime(value, '%Y-%m-%d').date()


def main(argv=None):
    parser = argparse.ArgumentParser(description='Архив переписки Chat2Desk в Excel, книга на месяц (SZOV-16)')
    parser.add_argument('--quota', action='store_true', help='остаток квоты API (1 запрос) и выход')
    parser.add_argument('--day', type=_parse_day, help='одни сутки, ГГГГ-ММ-ДД')
    parser.add_argument('--from', dest='date_from', type=_parse_day, help='с какого дня, ГГГГ-ММ-ДД')
    parser.add_argument('--to', dest='date_to', type=_parse_day, help='по какой день включительно')
    parser.add_argument('--out', help='папка архива')
    parser.add_argument('--cache', default=DEFAULT_CACHE, help=f'служебный кэш (по умолчанию {DEFAULT_CACHE})')
    parser.add_argument('--no-files', action='store_true', help='не качать фото и файлы')
    parser.add_argument('--redo', action='store_true', help='перекачать сутки, уже лежащие в кэше')
    parser.add_argument('--min-free-gb', type=float, default=MIN_FREE_GB,
                        help=f'не качать файлы, если свободно меньше (по умолчанию {MIN_FREE_GB:g} ГБ)')
    args = parser.parse_args(argv)

    if not c2d._token():
        raise SystemExit('Нет CHAT2DESK_API_TOKEN (окружение или .env.codex.local)')
    api = Api()
    if args.quota:
        print(json.dumps(c2d.api_info(), ensure_ascii=False))
        return 0
    if args.day:
        days = [args.day]
    elif args.date_from and args.date_to:
        # От новых к старым: если квота кончится посередине, свежие месяцы уже лежат.
        span = (args.date_to - args.date_from).days
        days = [args.date_to - timedelta(days=i) for i in range(span + 1)]
    else:
        parser.error('нужен --day или пара --from/--to')
    if not args.out:
        parser.error('нужен --out')
    out = os.path.expanduser(args.out)
    os.makedirs(out, exist_ok=True)

    archiver = Archiver(api, out, Cache(os.path.expanduser(args.cache)), with_files=not args.no_files,
                        min_free_gb=args.min_free_gb)

    def build(year, month):
        if not archiver.cache.month_days(year, month):
            return
        path, s = archiver.build_month(year, month)
        print(f"== {MONTHS[month - 1]} {year}: суток {s['days']}, чатов {s['chats']}, сообщений {s['messages']}, "
              f"файлов {s['files']}; книга {s['book_mb']:.1f} МБ — {path}", flush=True)

    failed, in_a_row, current = [], 0, None
    started = time.time()
    for day in days:
        # Книга месяца — как только его сутки пройдены: свежий месяц готов, пока качаются старые.
        if current and (day.year, day.month) != current:
            build(*current)
        current = (day.year, day.month)
        try:
            s = archiver.ensure_day(day, redo=args.redo)
        except Exception as exc:  # noqa: BLE001 — сбой одних суток не роняет весь прогон
            failed.append(day)
            in_a_row += 1
            print(f'{day:%d.%m.%Y}: СБОЙ — {exc}', flush=True)
            if in_a_row >= STOP_AFTER_FAILED_DAYS:
                print(f'{STOP_AFTER_FAILED_DAYS} сбоя подряд — останавливаюсь', flush=True)
                break
            continue
        in_a_row = 0
        mark = 'сошлось' if s['ok'] else f"НЕ СОШЛОСЬ (у Chat2Desk {s['vendor_total']})"
        source = 'из кэша' if s['from_cache'] else f"запросов API {s['api_calls']}"
        files = (f"; файлов {s['files']} из {s['files_planned']} ({s['files_mb']:.0f} МБ)"
                 if s['files_planned'] else '')
        print(f"{day:%d.%m.%Y}: сообщений {s['saved']} — {mark}{files}; {source}; "
              f"всего запросов {api.calls}, {(time.time() - started) / 60:.0f} мин", flush=True)
    if current:
        build(*current)
    if archiver.files_paused:
        print(f'ВНИМАНИЕ: свободного места меньше {args.min_free_gb:g} ГБ — часть файлов не скачана', flush=True)
    if failed:
        print('Сбой суток: ' + ', '.join(f'{d:%d.%m}' for d in failed) + ' — повторить тот же запуск', flush=True)
    print(f'Всего запросов API: {api.calls}', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
