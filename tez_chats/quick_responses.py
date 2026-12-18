# -*- coding: utf-8 -*-
"""Быстрые ответы ChatApp в окне шаблонов «Чатов Тез».

Владелец 18.12.2026: «Подтяни все шаблоны с чатапа и использование шаблонов через -». Быстрые ответы —
тексты, которыми операторы Тез КЦ отвечают водителям в ChatApp («Автоматизация → Быстрые ответы»):
разделы ChatApp («Регистрация», «Пополнение баланса»…) по одному-три ответа. Окно шаблонов
(wazzup/templates.py) показывает их разделами, как ChatApp, рядом с общими шаблонами iCORE и
одобренными шаблонами WhatsApp (send.py); из поля ввода окно открывает «-» (и, как раньше, «/»).

Копия — в tez_quick_responses: окно шаблонов открывается на каждое «-», а текст ChatApp отдаёт только по
одному ответу. Сторож (sync.py) обновляет копию раз в REFRESH_SECONDS под своей арендой: разделы и
ответы раздела — каждый раз (запрос на раздел), текст — только у нового или изменённого ответа
(updatedAt). Ответ, удалённый в ChatApp, уходит из копии, только если ChatApp отдал все разделы: сбой
одного раздела копию не чистит.

Разметка. Текст ChatApp — из его редактора: **жирный** и [подпись](ссылка). WhatsApp такой разметки не
знает: окно ChatApp само меняет ** на * (так его ответы и лежат в архиве), а ссылку отправляет как есть,
со скобками, — операторы потом дописывали адрес руками. Поэтому в поле ввода ответ встаёт уже в виде
WhatsApp: *жирный* и «подпись: ссылка».
"""

import logging
import re
import time

logger = logging.getLogger(__name__)

TABLE = 'tez_quick_responses'
REFRESH_SECONDS = 300
# Пауза между запросами: у ChatApp 50 запросов в секунду на IP, с ними же работают автообзвон и сбор.
PAUSE_SECONDS = 0.05
# Предел поля ввода и сообщения WhatsApp.
MAX_TEXT = 4096
MAX_NAME = 250
MAX_DEPTH = 5
GROUP_SEPARATOR = ' / '
DEFAULT_GROUP = 'Быстрые ответы ChatApp'

_BOLD = re.compile(r'\*\*([^\n]+?)\*\*')
_LINK = re.compile(r'\[([^\[\]\n]*)\]\(\s*([^\s()]+)\s*\)')
# После этих знаков пробел к адресу не нужен: WhatsApp сам не берёт их в ссылку.
_URL_STOP = set('.,;:!?)»"\'')


def init_schema(cursor):
    cursor.execute(f"""
        CREATE TABLE IF NOT EXISTS {TABLE} (
            response_id BIGINT PRIMARY KEY,
            list_id BIGINT NOT NULL,
            list_name TEXT NOT NULL DEFAULT '',
            list_sort INTEGER,
            parent_id BIGINT,
            name TEXT NOT NULL DEFAULT '',
            body TEXT NOT NULL DEFAULT '',
            sort INTEGER,
            updated_at BIGINT NOT NULL DEFAULT 0,
            changed_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def whatsapp_text(text):
    """Разметка редактора ChatApp → разметка WhatsApp: **жирный** → *жирный*, [подпись](ссылка) →
    «подпись: ссылка» (адрес WhatsApp сам делает ссылкой)."""
    text = str(text or '').replace('\r\n', '\n').replace('\r', '\n')

    def bold(match):
        inner = match.group(1).strip()
        return f'*{inner}*' if inner else ''

    def link(match):
        label, url = match.group(1).strip(), match.group(2)
        if not label or label == url:
            out = url
        else:
            out = f"{label}{'' if label.endswith(':') else ':'} {url}"
        following = match.string[match.end():match.end() + 1]
        if following and not following.isspace() and following not in _URL_STOP:
            # «…(ссылка)⬅️»: без пробела знак после ссылки WhatsApp прилепил бы к адресу.
            out += ' '
        return out

    return _LINK.sub(link, _BOLD.sub(bold, text)).strip()


def fetch(client, known, *, sleep=time.sleep, pause=PAUSE_SECONDS):
    """Ответы ChatApp → (строки копии, все ли разделы прочитаны целиком).

    known — {response_id: (updatedAt, текст)} из копии: текст перечитывается только у нового или
    изменённого ответа. Сбой списка разделов — исключение (копия остаётся как есть)."""
    rows, complete = [], True
    for qlist in client.list_quick_response_lists():
        list_id = _int(qlist.get('id'))
        if list_id is None:
            continue
        list_name = str(qlist.get('name') or '').strip()[:MAX_NAME]
        list_sort = _int(qlist.get('sort'))
        try:
            items = client.list_quick_responses(list_id)
        except Exception as error:  # noqa: BLE001 — раздел не прочитан: удалённое в нём не чистим
            complete = False
            logger.warning('Чаты Тез: раздел быстрых ответов ChatApp %s не прочитан (%s)', list_id,
                           type(error).__name__)
            continue
        if pause:
            sleep(pause)
        for item in items:
            response_id = _int(item.get('id'))
            if response_id is None:
                continue
            updated = _int(item.get('updatedAt')) or 0
            previous = known.get(response_id)
            if previous is not None and updated and previous[0] == updated:
                body = previous[1]
            else:
                try:
                    full = client.get_quick_response(list_id, response_id)
                except Exception as error:  # noqa: BLE001 — перечитаем в следующий раз
                    complete = False
                    logger.warning('Чаты Тез: быстрый ответ ChatApp %s не прочитан (%s)', response_id,
                                   type(error).__name__)
                    if previous is None:
                        continue
                    # Старый текст со старой отметкой: следующий прогон перечитает ответ снова.
                    updated, body = previous
                else:
                    body = str(full.get('text') or '')
                if pause:
                    sleep(pause)
            rows.append({
                'response_id': response_id, 'list_id': list_id, 'list_name': list_name, 'list_sort': list_sort,
                'parent_id': _int(item.get('parentId')), 'name': str(item.get('name') or '').strip()[:MAX_NAME],
                'body': body, 'sort': _int(item.get('sort')), 'updated_at': updated,
            })
    return rows, complete


_COLUMNS = ('list_id', 'list_name', 'list_sort', 'parent_id', 'name', 'body', 'sort', 'updated_at')


def save(cursor, rows, complete):
    """Копия ← строки ChatApp → число изменённых строк. Удалённые в ChatApp — только при полном чтении."""
    changed = 0
    current = ', '.join(f'{TABLE}.{column}' for column in _COLUMNS)
    incoming = ', '.join(f'EXCLUDED.{column}' for column in _COLUMNS)
    for row in rows:
        cursor.execute(f"""
            INSERT INTO {TABLE} (response_id, {', '.join(_COLUMNS)}, changed_at)
            VALUES (%s, {', '.join(['%s'] * len(_COLUMNS))}, now())
            ON CONFLICT (response_id) DO UPDATE SET
                {', '.join(f'{column} = EXCLUDED.{column}' for column in _COLUMNS)}, changed_at = now()
            WHERE ({current}) IS DISTINCT FROM ({incoming})
        """, (row['response_id'], *(row[column] for column in _COLUMNS)))
        changed += max(0, cursor.rowcount)
    if complete:
        cursor.execute(f"DELETE FROM {TABLE} WHERE NOT (response_id = ANY(%s::bigint[]))",
                       ([row['response_id'] for row in rows],))
        changed += max(0, cursor.rowcount)
    return changed


def refresh(db, client, *, sleep=time.sleep):
    """Обновить копию → {'responses', 'changed', 'complete'}. Запросы к ChatApp — при закрытом соединении
    с базой: ожидание чужого сервера не держит пул."""
    with db._get_cursor() as cursor:
        cursor.execute(f'SELECT response_id, updated_at, body FROM {TABLE}')
        known = {int(row[0]): (int(row[1] or 0), row[2] or '') for row in cursor.fetchall()}
    rows, complete = fetch(client, known, sleep=sleep)
    with db._get_cursor() as cursor:
        changed = save(cursor, rows, complete)
    return {'responses': len(rows), 'changed': changed, 'complete': complete}


def _order(row):
    _rid, list_id, _list_name, list_sort, _parent, _name, _body, sort = row
    return (list_sort is None, list_sort or 0, list_id, sort is None, sort or 0, _rid)


def items(cursor):
    """Ответы копии для окна шаблонов: разделы в порядке ChatApp; папка внутри раздела — в названии
    раздела («Раздел / Папка»); папки без текста в окно не попадают."""
    cursor.execute(f'SELECT response_id, list_id, list_name, list_sort, parent_id, name, body, sort FROM {TABLE}')
    rows = [tuple(row) for row in cursor.fetchall()]
    by_id = {row[0]: row for row in rows}

    def group(row):
        names, seen, parent = [], {row[0]}, row[4]
        while parent is not None and parent in by_id and parent not in seen and len(names) < MAX_DEPTH:
            seen.add(parent)
            names.append(by_id[parent][5])
            parent = by_id[parent][4]
        parts = [part for part in [row[2], *reversed(names)] if part]
        return GROUP_SEPARATOR.join(parts) or DEFAULT_GROUP

    result = []
    for row in sorted(rows, key=_order):
        text = whatsapp_text(row[6])
        if not text:
            continue
        too_long = len(text) > MAX_TEXT
        result.append({
            'id': f'qr-{row[0]}', 'source': 'chatapp', 'kind': 'text', 'group': group(row),
            'title': row[5] or 'Без названия', 'text': text, 'templateCode': None, 'channels': [],
            'variables': [], 'supported': not too_long,
            'unsupportedReason': (f'Ответ длиннее {MAX_TEXT} знаков — WhatsApp его не примет. Сократите его в ChatApp.'
                                  if too_long else None),
            'buttons': [],
        })
    return result
