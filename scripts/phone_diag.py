# -*- coding: utf-8 -*-
"""Журнал iCORE Phone с сервера — без просьбы к оператору (phone_diag/, с 01.12.2026).

Телефон 3.22.72+ сам присылает icore-diag.log раз в несколько минут; сервер хранит его неделю. Скрипт входит
учёткой суперадмина (ADMIN_LOGIN/ADMIN_PASSWORD — через хранилище секретов) и скачивает журнал по номеру SIP,
логину или id сотрудника. Файлы — в outputs/phone_diag/ (каталог в .gitignore: в журнале номера клиентов),
старше 7 дней скрипт удаляет сам — дольше, чем на сервере, журнал здесь не живёт.

    python scripts/otp_secrets.py run --only ADMIN_LOGIN,ADMIN_PASSWORD -- python scripts/phone_diag.py --list
    python scripts/otp_secrets.py run --only ADMIN_LOGIN,ADMIN_PASSWORD -- python scripts/phone_diag.py --sip 6766 --days
    python scripts/otp_secrets.py run --only ADMIN_LOGIN,ADMIN_PASSWORD -- python scripts/phone_diag.py --sip 6766 \
        --date 2026-11-29 [--from 12:30 --to 15:10] [--phone]

--phone — без дампов SIP (строки телефона: статусы, звонки, отказы, регистрация), --grep — показать строки
с подстрокой прямо в консоли (например --grep "ОТКАЗ входящему").
"""
import argparse
import os
import re
import sys
import time
from pathlib import Path

import requests

DEFAULT_API_BASE_URL = 'https://api.icorehub.kz'
ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / 'outputs' / 'phone_diag'
# Скачанные журналы (в них номера клиентов) на машине разработчика живут не дольше, чем на сервере.
KEEP_DAYS = 7


def drop_old_downloads(out_dir):
    if not out_dir.is_dir():
        return
    cutoff = time.time() - KEEP_DAYS * 86400
    for path in out_dir.glob('icore-diag-*.log'):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            pass


def login(session, base):
    user, password = os.getenv('ADMIN_LOGIN'), os.getenv('ADMIN_PASSWORD')
    if not user or not password:
        raise SystemExit('Нет ADMIN_LOGIN/ADMIN_PASSWORD — запускайте через scripts/otp_secrets.py run')
    response = session.post(f'{base}/api/login', json={'login': user, 'password': password,
                                                        'auth_transport': 'bearer'}, timeout=60)
    if response.status_code != 200:
        raise SystemExit(f'Вход не удался: {response.status_code} {response.text[:200]}')
    payload = response.json()
    token, me = payload.get('access_token'), (payload.get('user') or {})
    if not token or not me.get('id'):
        raise SystemExit('Вход вернул неожиданный ответ')
    # Cookies входа включают защиту Origin — работаем только по Bearer (как task_board.py).
    session.cookies.clear()
    session.headers.update({'Authorization': f'Bearer {token}', 'X-User-Id': str(me['id'])})


def who_params(args):
    if args.user_id:
        return {'user_id': args.user_id}
    if args.sip:
        return {'sip': args.sip}
    if args.login:
        return {'login': args.login}
    raise SystemExit('Нужен --sip, --login или --user-id')


def get_json(session, base, path, params=None):
    response = session.get(f'{base}{path}', params=params or {}, timeout=120)
    if response.status_code >= 400:
        try:
            message = response.json().get('error')
        except ValueError:
            message = response.text[:300]
        raise SystemExit(f'GET {path} → {response.status_code}: {message}')
    return response.json()


def main():
    parser = argparse.ArgumentParser(description='Журнал iCORE Phone с сервера')
    parser.add_argument('--sip')
    parser.add_argument('--login')
    parser.add_argument('--user-id')
    parser.add_argument('--list', action='store_true', help='чьи телефоны присылали журнал')
    parser.add_argument('--q', help='фильтр списка: часть ФИО, логин или номер')
    parser.add_argument('--days', action='store_true', help='за какие дни журнал есть')
    parser.add_argument('--date', help='день ГГГГ-ММ-ДД')
    parser.add_argument('--from', dest='start', help='с ЧЧ:ММ')
    parser.add_argument('--to', dest='end', help='по ЧЧ:ММ (включительно)')
    parser.add_argument('--phone', action='store_true', help='без дампов SIP')
    parser.add_argument('--grep', help='показать строки с подстрокой')
    parser.add_argument('--out', help=f'каталог (по умолчанию {OUT_DIR})')
    parser.add_argument('--base-url', default=os.getenv('OTP_API_BASE_URL') or DEFAULT_API_BASE_URL)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding='utf-8')
    base = args.base_url.rstrip('/')
    session = requests.Session()
    login(session, base)

    if args.list:
        payload = get_json(session, base, '/api/admin/phone-diag/phones', {'q': args.q or ''})
        for item in payload.get('items') or []:
            print(f"{item['sip_number'] or '-':>6}  {item['name']:<36}  {item['machine'] or '?':<12} "
                  f"{item['version'] or '?':<8}  выгрузка {item['last_received_at']}")
        print(f"— {len(payload.get('items') or [])}, хранится {payload.get('retention_days')} дн.")
        return

    params = who_params(args)
    if args.days or not args.date:
        payload = get_json(session, base, '/api/admin/phone-diag/days', params)
        user = payload.get('user') or {}
        print(f"{user.get('name')} (id {user.get('id')}, SIP {user.get('sip_number') or '-'})")
        for day in payload.get('days') or []:
            print(f"  {day['date']}  {day['first_line_at']} – {day['last_line_at']}  "
                  f"{day['raw_bytes'] // 1024} КБ  {', '.join(day.get('machines') or [])}")
        if not args.date:
            return

    params.update({'date': args.date})
    if args.start:
        params['from'] = args.start
    if args.end:
        params['to'] = args.end
    if args.phone:
        params['view'] = 'phone'
    response = session.get(f'{base}/api/admin/phone-diag/log', params=params, timeout=300)
    if response.status_code >= 400:
        try:
            message = response.json().get('error')
        except ValueError:
            message = response.text[:300]
        raise SystemExit(f'Журнал не скачан: {response.status_code} {message}')
    match = re.search(r'filename="([^"]+)"', response.headers.get('Content-Disposition') or '')
    name = match.group(1) if match else f'icore-diag-{args.date}.log'
    out_dir = Path(args.out) if args.out else OUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    drop_old_downloads(out_dir)
    path = out_dir / name
    path.write_bytes(response.content)
    text = response.content.decode('utf-8-sig', 'replace')
    print(f'{path}  ({len(response.content) // 1024} КБ, строк {text.count(chr(10))})')
    if args.grep:
        for line in text.splitlines():
            if args.grep in line:
                print(line)


if __name__ == '__main__':
    main()
