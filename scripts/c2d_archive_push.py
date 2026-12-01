"""Архив Chat2Desk — в портал: переписка в базу, файлы в Google Cloud (SZOV-16).

Архив собирает scripts/chat2desk_archive.py: сырьё суток лежит в его кэше
(~/.cache/chat2desk-archive), а фото, аудио, видео и документы — в папке архива
(<архив>/<ГГГГ-ММ>/files/<ГГГГ-ММ-ДД>/<id сообщения>[_N].<расширение>). Этот скрипт
переносит и то и другое туда, где архив читают люди, — в раздел «Чаты ОП» →
«Архив Chat2Desk»:

    files   файлы → закрытый бакет GCS (по умолчанию otp-chat2desk-archive), объект
            <ГГГГ-ММ-ДД>/<имя файла> — тот же путь, что в папке архива, без «ГГГГ-ММ/files/».
            Уже лежащие в бакете с тем же размером пропускаются: обрыв не стоит повторной
            заливки. Бакет создаётся, если его нет (закрытый: единый доступ, публичный — запрещён).
    data    переписка суток → POST /api/c2d_archive/import (под супер-админом портала). Сутки,
            которые портал уже принял и сверил, пропускаются (--redo — перезалить).

Файлы отдаются людям только подписанными ссылками на час, бакет наружу закрыт.

    python3 scripts/c2d_archive_push.py files --archive "~/Downloads/Архив Chat2Desk — новый формат"
    python3 scripts/c2d_archive_push.py data --from 2026-09-01 --to 2026-11-30

Учётные данные — из окружения, иначе из .env.codex.local: GOOGLE_APPLICATION_CREDENTIALS_CONTENT
(файлы), SHERZAD_LOGIN/SHERZAD_PASSWORD (портал; вход проверяется — нужен супер-админ).
"""

import argparse
import gzip
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from c2d_archive import files as archive_files  # noqa: E402

DEFAULT_ARCHIVE = os.path.expanduser('~/Downloads/Архив Chat2Desk — новый формат')
DEFAULT_CACHE = os.path.join(os.path.expanduser('~'), '.cache', 'chat2desk-archive')
DEFAULT_PORTAL = 'https://api.icorehub.kz'
UPLOAD_WORKERS = 16


def read_env_file(path=os.path.join(ROOT, '.env.codex.local')):
    """{ключ: значение} из .env-файла; многострочный JSON после «=» читается целиком."""
    if not os.path.exists(path):
        return {}
    text = open(path, encoding='utf-8').read()
    result, decoder, position = {}, json.JSONDecoder(), 0
    while position < len(text):
        end = text.find('\n', position)
        end = len(text) if end < 0 else end
        line = text[position:end].strip()
        next_position = end + 1
        if line and not line.startswith('#') and '=' in line:
            key, value = line.split('=', 1)
            key, value = key.strip(), value.strip()
            if not value:
                # Значение-JSON на следующих строках (так лежит ключ сервисной учётки).
                rest = text[next_position:].lstrip()
                if rest.startswith('{'):
                    try:
                        parsed, used = decoder.raw_decode(rest)
                        value = json.dumps(parsed)
                        next_position = len(text) - len(rest) + used
                    except ValueError:
                        pass
            elif value.startswith('{'):
                try:
                    parsed, used = decoder.raw_decode(text[text.index('{', position):])
                    value = json.dumps(parsed)
                    next_position = text.index('{', position) + used
                except ValueError:
                    pass
            result[key] = value
        position = next_position
    return result


def setting(name, env_file):
    return os.environ.get(name) or env_file.get(name) or ''


# ── файлы → GCS ──────────────────────────────────────────────────────────────

def gcs_client(env_file):
    from google.cloud import storage
    from google.oauth2 import service_account
    info = json.loads(setting('GOOGLE_APPLICATION_CREDENTIALS_CONTENT', env_file) or '{}')
    if not info:
        raise SystemExit('Нет GOOGLE_APPLICATION_CREDENTIALS_CONTENT (окружение или .env.codex.local)')
    credentials = service_account.Credentials.from_service_account_info(info)
    return storage.Client(credentials=credentials, project=info.get('project_id'))


def ensure_bucket(client, name, location='EUROPE-WEST3'):
    """Закрытый бакет архива: единый доступ на уровне бакета, публичный доступ запрещён."""
    from google.api_core.exceptions import NotFound
    try:
        return client.get_bucket(name)
    except NotFound:
        pass
    bucket = client.bucket(name)
    bucket.storage_class = 'STANDARD'
    bucket.iam_configuration.uniform_bucket_level_access_enabled = True
    bucket.iam_configuration.public_access_prevention = 'enforced'
    bucket.labels = {'purpose': 'chat2desk-archive'}
    created = client.create_bucket(bucket, location=location)
    print(f'Создан бакет {name} ({location})', flush=True)
    return created


def local_files(archive):
    """[(объект в бакете, путь на диске, размер)] всех файлов архива по месяцам."""
    found = []
    for month in sorted(os.listdir(archive)):
        files_dir = os.path.join(archive, month, 'files')
        if not os.path.isdir(files_dir):
            continue
        for day in sorted(os.listdir(files_dir)):
            day_dir = os.path.join(files_dir, day)
            if not os.path.isdir(day_dir):
                continue
            for name in sorted(os.listdir(day_dir)):
                if name.startswith('.') or name.endswith('.part'):
                    continue
                path = os.path.join(day_dir, name)
                if os.path.isfile(path):
                    found.append((f'{day}/{name}', path, os.path.getsize(path)))
    return found


def push_files(args, env_file):
    client = gcs_client(env_file)
    bucket = ensure_bucket(client, args.bucket)
    wanted = local_files(os.path.expanduser(args.archive))
    days = sorted({name.split('/', 1)[0] for name, _p, _s in wanted})
    if args.day_from:
        days = [d for d in days if d >= args.day_from]
    if args.day_to:
        days = [d for d in days if d <= args.day_to]
    print(f'Файлов в архиве: {len(wanted)}, суток: {len(days)}', flush=True)
    local = threading.local()

    def thread_bucket():
        if getattr(local, 'bucket', None) is None:
            local.bucket = gcs_client(env_file).bucket(args.bucket)
        return local.bucket

    def upload(item):
        name, path, size = item
        blob = thread_bucket().blob(name)
        blob.cache_control = 'private, max-age=86400'
        for attempt in range(4):
            try:
                blob.upload_from_filename(path, content_type=archive_files.content_type(name),
                                          if_generation_match=0, timeout=300)
                return size
            except Exception as exc:  # noqa: BLE001
                if exc.__class__.__name__ == 'PreconditionFailed':
                    return 0  # уже лежит — залито прошлым запуском
                if attempt == 3:
                    print(f'  не залит {name}: {exc}', flush=True)
                    return None
                time.sleep(3 * (attempt + 1))

    total_bytes = total_files = failed = 0
    started = time.monotonic()
    for day in days:
        present = {blob.name: blob.size for blob in client.list_blobs(bucket, prefix=f'{day}/')}
        todo = [item for item in wanted if item[0].startswith(f'{day}/')
                and present.get(item[0]) != item[2]]
        if not todo:
            continue
        with ThreadPoolExecutor(args.workers) as pool:
            for future in as_completed([pool.submit(upload, item) for item in todo]):
                size = future.result()
                if size is None:
                    failed += 1
                else:
                    total_bytes += size
                    total_files += 1
        elapsed = max(1.0, time.monotonic() - started)
        print(f'{day}: +{len(todo)} файлов · всего {total_files} · {total_bytes / 1e9:.2f} ГБ · '
              f'{total_bytes / 1e6 / elapsed:.1f} МБ/с · не залито {failed}', flush=True)
    print(f'Готово: залито {total_files} файлов, {total_bytes / 1e9:.2f} ГБ, не залито {failed}', flush=True)
    return 1 if failed else 0


# ── переписка → портал ───────────────────────────────────────────────────────

CHUNK_BYTES = 2_000_000          # сжатая часть суток; при 413 делится пополам


def archive_module():
    """scripts/chat2desk_archive.py — те же правила сборки чата, что у месячной книги."""
    scripts_dir = os.path.join(ROOT, 'scripts')
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import chat2desk_archive
    return chat2desk_archive


def day_payload_chats(arch, cache, day, operators, channels, archive_dir):
    """Чаты суток для /api/c2d_archive/import: сообщения Chat2Desk как есть + `_who`
    (имя оператора) и `_files` (путь файла в бакете; не скачанный — ссылка Chat2Desk)."""
    data = cache.load(f'day-{day.isoformat()}')
    if data is None:
        return None, None
    stats_by_request, stats_by_client = {}, {}
    for report_day in data.get('report_days') or [day.isoformat()]:
        for row in cache.load(f'stats-{report_day}') or []:
            if row.get('request_id'):
                stats_by_request.setdefault(int(row['request_id']), row)
            if row.get('client_id'):
                stats_by_client.setdefault(int(row['client_id']), row)
    month_dir = os.path.join(archive_dir, f'{day:%Y-%m}')
    chats = []
    for key, items in arch.group_by_chat(data['messages']):
        head = items[0]
        request_id = int(head['request_id']) if head.get('request_id') else None
        stats = stats_by_request.get(request_id) if request_id else None
        client_stats = stats or stats_by_client.get(int(head.get('client_id') or 0)) or {}
        channel_id = int(head['channel_id']) if head.get('channel_id') else None
        park = (channels.get(channel_id) if channel_id else None) or (
            str((stats or {}).get('channel_name') or '').strip() or (f'канал {channel_id}' if channel_id else None))
        messages = []
        for message in items:
            item = dict(message)
            kind = str(message.get('type') or '').strip()
            if kind in ('to_client', 'comment') and message.get('operator_id') is not None:
                item['_who'] = operators.get(int(message['operator_id']))
            links = arch.attachment_links(message)
            files = []
            for index, (label, url) in enumerate(links, start=1):
                relative = arch.file_relpath(day, int(message['id']), index, len(links), url)
                if os.path.exists(os.path.join(month_dir, relative)):
                    files.append({'path': relative.split('/', 1)[1], 'label': label})
                else:
                    files.append({'url': url, 'label': label})
            if files:
                item['_files'] = files
            messages.append(item)
        chat_key = (f'r:{request_id}' if request_id else
                    f"d:{int(head.get('dialog_id') or 0)}:{int(head.get('client_id') or 0)}:{day:%Y-%m}")
        start = arch.stats_time(stats.get('request_start')) if stats else None
        reaction = arch._number((stats or {}).get('reaction_time'))
        rating = arch._number((stats or {}).get('rating_scale_score'))
        chats.append({
            'key': chat_key, 'request_id': request_id,
            'dialog_id': int(head['dialog_id']) if head.get('dialog_id') else None,
            'client_id': int(head['client_id']) if head.get('client_id') else None,
            'channel_id': channel_id, 'park': park or None,
            'driver_name': arch.c2d.clean_client_name(client_stats.get('client_name')) or None,
            'phone': arch.driver_phone(client_stats) if client_stats else None,
            'operator_name': str((stats or {}).get('operator_name') or '').strip() or None,
            'start': start.isoformat() if start else None,
            'reaction_sec': int(round(reaction)) if reaction is not None and reaction >= 0 else None,
            'rating': rating, 'rating_text': str((stats or {}).get('rating_text') or '').strip() or None,
            'stats': stats, 'messages': messages,
        })
    day_info = {'day': day.isoformat(), 'vendor_total': data.get('vendor_total'),
                'saved': data.get('saved'), 'ok': bool(data.get('ok'))}
    return chats, day_info


def gz_json(payload):
    return gzip.compress(json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8'), 6)


def chunked(chats, limit=CHUNK_BYTES):
    """Части суток по сжатому размеру (оценка — 1/8 несжатого JSON)."""
    part, size = [], 0
    for chat in chats:
        estimate = len(json.dumps(chat, ensure_ascii=False)) // 8 + 200
        if part and size + estimate > limit:
            yield part
            part, size = [], 0
        part.append(chat)
        size += estimate
    if part:
        yield part


class Portal:
    def __init__(self, base, login, password):
        import requests
        self.base = base.rstrip('/')
        self.session = requests.Session()
        response = self.session.post(f'{self.base}/api/login', json={
            'login': login, 'password': password, 'auth_transport': 'bearer'}, timeout=60)
        if response.status_code != 200:
            raise SystemExit(f'Вход в портал не удался: {response.status_code} {response.text[:200]}')
        payload = response.json()
        user = payload.get('user') or {}
        if user.get('role') != 'super_admin':
            raise SystemExit(f"Нужен супер-админ, а вход — {user.get('name')} ({user.get('role')})")
        self.session.cookies.clear()
        self.session.headers.update({'Authorization': f"Bearer {payload['access_token']}",
                                     'X-User-Id': str(user['id'])})
        self.user_name = user.get('name')

    def get(self, path):
        response = self.session.get(f'{self.base}{path}', timeout=120)
        response.raise_for_status()
        return response.json()

    def post_gz(self, path, payload):
        response = self.session.post(f'{self.base}{path}', data=gz_json(payload), timeout=300, headers={
            'Content-Type': 'application/json', 'Content-Encoding': 'gzip'})
        return response


def push_part(portal, chats, day_info, meta):
    """Часть суток; на 413 делится пополам. Сутки — с последней частью."""
    payload = {'chats': chats, 'day': day_info, 'meta': meta}
    for attempt in range(4):
        response = portal.post_gz('/api/c2d_archive/import', payload)
        if response.status_code == 413 and len(chats) > 1:
            half = len(chats) // 2
            push_part(portal, chats[:half], None, meta)
            push_part(portal, chats[half:], day_info, None)
            return
        if response.status_code == 200:
            return
        if attempt == 3 or response.status_code in (400, 401, 403):
            raise SystemExit(f'Импорт не принят: {response.status_code} {response.text[:300]}')
        time.sleep(5 * (attempt + 1))


def push_data(args, env_file):
    arch = archive_module()
    cache = arch.Cache(os.path.expanduser(args.cache))
    # Стенд — своей учёткой (C2D_PORTAL_LOGIN/PASSWORD), прод — учёткой владельца.
    portal = Portal(args.portal, os.environ.get('C2D_PORTAL_LOGIN') or setting('SHERZAD_LOGIN', env_file),
                    os.environ.get('C2D_PORTAL_PASSWORD') or setting('SHERZAD_PASSWORD', env_file))
    print(f'Портал {args.portal}, вход: {portal.user_name}', flush=True)
    operators_rows, channels_rows = cache.load('operators') or [], cache.load('channels') or []
    operators = {int(r['id']): arch.operator_display(r) for r in operators_rows if r.get('id')}
    channels = {int(r['id']): str(r.get('name') or '').strip()
                for r in channels_rows if r.get('id') and r.get('name')}
    meta = {'operators': operators_rows, 'channels': channels_rows}
    done = {}
    if not args.redo:
        summary = portal.get('/api/c2d_archive/summary')
        done = {row['day']: row for row in summary.get('day_rows') or []}
    day = date.fromisoformat(args.day_from)
    last = date.fromisoformat(args.day_to)
    archive_dir = os.path.expanduser(args.archive)
    started = time.monotonic()
    while day <= last:
        row = done.get(day.isoformat())
        if row and row.get('ok'):
            day += timedelta(days=1)
            continue
        chats, day_info = day_payload_chats(arch, cache, day, operators, channels, archive_dir)
        if chats is None:
            print(f'{day:%d.%m.%Y}: нет в кэше — пропуск', flush=True)
            day += timedelta(days=1)
            continue
        parts = list(chunked(chats))
        for index, part in enumerate(parts):
            final = index == len(parts) - 1
            push_part(portal, part, day_info if final else None, meta)
            meta = None
        print(f'{day:%d.%m.%Y}: чатов {len(chats)}, частей {len(parts)}, сообщений {day_info["saved"]} '
              f'({"сошлось" if day_info["ok"] else "НЕ СОШЛОСЬ"}) · {(time.monotonic() - started) / 60:.1f} мин',
              flush=True)
        day += timedelta(days=1)
    summary = portal.get('/api/c2d_archive/summary')
    print(f"Итог в портале: {summary['from']} — {summary['to']}, суток {summary['days']} "
          f"(сошлось {summary['days_ok']}), чатов {summary['chats']}, сообщений {summary['messages']}, "
          f"файлов {summary['files']}", flush=True)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n', 1)[0])
    sub = parser.add_subparsers(dest='command', required=True)
    files = sub.add_parser('files', help='файлы архива → бакет GCS')
    files.add_argument('--archive', default=DEFAULT_ARCHIVE)
    files.add_argument('--bucket', default=archive_files.DEFAULT_BUCKET)
    files.add_argument('--from', dest='day_from', help='ГГГГ-ММ-ДД — с каких суток')
    files.add_argument('--to', dest='day_to', help='ГГГГ-ММ-ДД — по какие сутки')
    files.add_argument('--workers', type=int, default=UPLOAD_WORKERS)
    data = sub.add_parser('data', help='переписка из кэша → портал')
    data.add_argument('--from', dest='day_from', default='2026-09-01')
    data.add_argument('--to', dest='day_to', default='2026-11-30')
    data.add_argument('--cache', default=DEFAULT_CACHE)
    data.add_argument('--archive', default=DEFAULT_ARCHIVE, help='папка архива — есть ли файл на диске')
    data.add_argument('--portal', default=os.environ.get('OTP_API_BASE_URL') or DEFAULT_PORTAL)
    data.add_argument('--redo', action='store_true', help='перезалить и уже принятые сутки')
    args = parser.parse_args(argv)
    env_file = read_env_file()
    if args.command == 'files':
        return push_files(args, env_file)
    if args.command == 'data':
        return push_data(args, env_file)
    return 2


if __name__ == '__main__':
    sys.exit(main())
