# -*- coding: utf-8 -*-
"""SQL раздела «Шаттл».

Обращения читаются из crm_tickets по тематике (индекс idx_crm_tickets_scenario:
scenario_key, created_at DESC — его завела ещё разбивка «Обращений» по
тематикам). Своё у раздела — только выгрузки (shuttle/schema.py).

Новое и обработанное различает одно условие: есть ли у обращения живая строка
в shuttle_export_items. Отменённое оператором обращение (status = 'cancelled')
регистрировать не нужно — в «Новые» и в выгрузку оно не попадает; отменённое
уже после выгрузки остаётся в обработанных с пометкой.
"""

import re

from crm.queries import load_access_context  # noqa: F401 — тот же профиль и периметр

# Тематика «Обращений», которую ведёт доска (crm/scenarios.py: SHUTTLE_REGISTRATION).
SCENARIO_KEY = 'shuttle_registration'

# Ответы тематики, которые нужны доске и файлу, — в порядке владельца:
# водитель, driver_id, ВУ, машина, парк, телефон.
ANSWER_KEYS = ('driver_name', 'driver_id', 'driver_licence', 'driver_car',
               'driver_park', 'contact_number')

# Сколько новых показываем на доске. Выгрузка берёт ВСЕ новые, сколько бы их
# ни было: потолок только у списка на экране.
NEW_LIST_LIMIT = 500

_NOW = "(CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')"

_ITEM_COLUMNS = """
    t.id, t.created_at, t.created_by_name, t.answers, t.client_name,
    t.client_phone, t.status,
    e.id, e.created_at, e.created_by_name, e.items_count
"""

_ITEM_SELECT = "SELECT " + _ITEM_COLUMNS + """
      FROM crm_tickets t
      LEFT JOIN shuttle_export_items i ON i.ticket_id = t.id AND i.active
      LEFT JOIN shuttle_exports e ON e.id = i.export_id
"""

# Поиск: потолок длины — чтобы вставленный по ошибке абзац не превращался в
# запрос на килобайт.
SEARCH_MAX_CHARS = 100


def _like(text):
    return '%' + text.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'


def search_clause(q):
    """Условие поиска для WHERE и его параметры: ('', {}) — поиска нет.

    Ищут по тому, что знают о водителе: ФИО, driver_id (вставленный из Флита
    заглавными тоже — ILIKE), ВУ, машина, парк. Телефон — по цифрам, потому что
    его диктуют как придётся: «8 701…», «701 123…», а в обращении он записан
    «+7 701 123 45 67». Ведущая 8 — междугородний префикс вместо +7, ей
    соответствует 7 (так и «8 705 555» без конца номера находит «+7 705 555…»);
    от длинного номера берутся последние 10 цифр.
    """
    text = ' '.join(str(q or '').split())[:SEARCH_MAX_CHARS]
    if not text:
        return '', {}
    params = {'q_like': _like(text)}
    parts = ["concat_ws(' ', t.answers->>'driver_name', t.answers->>'driver_id', "
             "t.answers->>'driver_licence', t.answers->>'driver_car', "
             "t.answers->>'driver_park', t.client_name) ILIKE %(q_like)s"]
    digits = re.sub(r'\D', '', text)
    if digits.startswith('8'):
        digits = '7' + digits[1:]
    if len(digits) >= 4:
        params['q_digits'] = '%' + digits[-10:] + '%'
        parts.append("regexp_replace(coalesce(t.answers->>'contact_number', t.client_phone, ''), "
                     "'[^0-9]', '', 'g') LIKE %(q_digits)s")
    return ' AND (' + ' OR '.join(parts) + ')', params


def _text(value):
    return ' '.join(str(value or '').split())


def _iso(value):
    return value.isoformat(timespec='seconds') if value else None


def _item(row):
    (ticket_id, created_at, created_by_name, answers, client_name, client_phone,
     status, export_id, exported_at, exported_by_name, export_count) = row
    answers = answers if isinstance(answers, dict) else {}
    return {
        'id': ticket_id,
        'created_at': created_at,
        'created_by_name': created_by_name or '',
        # Имя и телефон есть и в самом обращении (client_name / client_phone —
        # по ним «Обращения» ищут): если ответа почему-то нет, берём оттуда.
        'driver_name': _text(answers.get('driver_name')) or _text(client_name),
        # Во Флите id строчными: скопированное отсюда должно найтись там.
        'driver_id': _text(answers.get('driver_id')).lower(),
        'driver_licence': _text(answers.get('driver_licence')),
        'driver_car': _text(answers.get('driver_car')),
        'driver_park': _text(answers.get('driver_park')),
        'driver_phone': _text(answers.get('contact_number')) or _text(client_phone),
        'cancelled': status == 'cancelled',
        'export_id': export_id,
        'exported_at': exported_at,
        'exported_by_name': exported_by_name or '',
        # Сколько всего ушло в ту выгрузку — для шапки группы в «Обработанных».
        'export_count': int(export_count or 0),
    }


def public_item(item):
    """Строка доски для JSON: даты — строкой ISO (время Алматы, без пояса)."""
    data = dict(item)
    for key in ('created_at', 'exported_at'):
        data[key] = _iso(data.get(key))
    return data


def counters(cursor, q=''):
    """Сколько новых и обработанных — всего или найденных поиском."""
    where, params = search_clause(q)
    cursor.execute(
        """
        SELECT COUNT(*) FILTER (WHERE i.ticket_id IS NULL AND t.status <> 'cancelled'),
               COUNT(*) FILTER (WHERE i.ticket_id IS NOT NULL)
          FROM crm_tickets t
          LEFT JOIN shuttle_export_items i ON i.ticket_id = t.id AND i.active
         WHERE t.scenario_key = %(scenario)s
        """ + where,
        dict(params, scenario=SCENARIO_KEY),
    )
    new, done = cursor.fetchone()
    return {'new': int(new or 0), 'done': int(done or 0)}


def list_new(cursor, limit=NEW_LIST_LIMIT, q=''):
    """Новые — от свежих к старым."""
    where, params = search_clause(q)
    cursor.execute(
        _ITEM_SELECT + """
         WHERE t.scenario_key = %(scenario)s
           AND i.ticket_id IS NULL
           AND t.status <> 'cancelled'
        """ + where + """
         ORDER BY t.created_at DESC, t.id DESC
         LIMIT %(limit)s
        """,
        dict(params, scenario=SCENARIO_KEY, limit=int(limit)),
    )
    return [_item(row) for row in cursor.fetchall()]


def list_done(cursor, *, limit, offset=0, q=''):
    """Обработанные — по свежести выгрузки, внутри выгрузки — по свежести
    обращения: последняя выгрузка наверху, как её и ищут. Экран делит их на
    группы по выгрузке — порядок держит строки одной выгрузки подряд."""
    where, params = search_clause(q)
    cursor.execute(
        _ITEM_SELECT + """
         WHERE t.scenario_key = %(scenario)s
           AND i.ticket_id IS NOT NULL
        """ + where + """
         ORDER BY e.created_at DESC, e.id DESC, t.created_at DESC, t.id DESC
         LIMIT %(limit)s OFFSET %(offset)s
        """,
        dict(params, scenario=SCENARIO_KEY, limit=int(limit), offset=int(offset)),
    )
    return [_item(row) for row in cursor.fetchall()]


def export_new(cursor, *, user_id, user_name):
    """«Выгрузить»: все новые — в новую выгрузку. (id выгрузки, время) или None,
    если новых не осталось.

    Гонка двух нажатий решается уникальным индексом по живым строкам: второй
    INSERT ждёт, пока закоммитится первый, и пропускает уже забранное. Ни одной
    строки не досталось — выгрузки нет, её строка удаляется в той же
    транзакции, и в журнале пустых выгрузок не бывает.
    """
    cursor.execute(
        "INSERT INTO shuttle_exports (created_by, created_by_name) VALUES (%s, %s) "
        "RETURNING id, created_at",
        (user_id, user_name),
    )
    export_id, created_at = cursor.fetchone()
    cursor.execute(
        """
        INSERT INTO shuttle_export_items (export_id, ticket_id)
        SELECT %(export_id)s, t.id
          FROM crm_tickets t
         WHERE t.scenario_key = %(scenario)s
           AND t.status <> 'cancelled'
           AND NOT EXISTS (SELECT 1 FROM shuttle_export_items i
                            WHERE i.ticket_id = t.id AND i.active)
        ON CONFLICT (ticket_id) WHERE active DO NOTHING
        RETURNING ticket_id
        """,
        {'export_id': export_id, 'scenario': SCENARIO_KEY},
    )
    taken = len(cursor.fetchall())
    if not taken:
        cursor.execute('DELETE FROM shuttle_exports WHERE id = %s', (export_id,))
        return None
    cursor.execute('UPDATE shuttle_exports SET items_count = %s WHERE id = %s',
                   (taken, export_id))
    return export_id, created_at


def export_items(cursor, export_id):
    """Что ушло в выгрузку — для файла. Строки и откатанной выгрузки тоже:
    журнал скачивает её такой, какой её получил СВ."""
    cursor.execute(
        """
        SELECT """ + _ITEM_COLUMNS + """
          FROM shuttle_export_items i
          JOIN crm_tickets t ON t.id = i.ticket_id
          JOIN shuttle_exports e ON e.id = i.export_id
         WHERE i.export_id = %(export_id)s
         ORDER BY t.created_at, t.id
        """,
        {'export_id': int(export_id)},
    )
    return [_item(row) for row in cursor.fetchall()]


def get_export(cursor, export_id):
    cursor.execute(
        """
        SELECT id, created_at, created_by_name, items_count,
               rolled_back_at, rolled_back_by_name
          FROM shuttle_exports
         WHERE id = %s
        """,
        (int(export_id),),
    )
    row = cursor.fetchone()
    return _export(row) if row else None


def _export(row):
    export_id, created_at, created_by_name, items_count, rolled_back_at, rolled_back_by_name = row
    return {
        'id': export_id,
        'created_at': created_at,
        'created_by_name': created_by_name or '',
        'items_count': int(items_count or 0),
        'rolled_back_at': rolled_back_at,
        'rolled_back_by_name': rolled_back_by_name or '',
    }


def public_export(item):
    data = dict(item)
    for key in ('created_at', 'rolled_back_at'):
        data[key] = _iso(data.get(key))
    return data


def journal(cursor, *, limit, offset=0):
    """Журнал — выгрузки от свежих к старым, откат — в той же строке."""
    cursor.execute(
        """
        SELECT id, created_at, created_by_name, items_count,
               rolled_back_at, rolled_back_by_name
          FROM shuttle_exports
         ORDER BY created_at DESC, id DESC
         LIMIT %s OFFSET %s
        """,
        (int(limit), int(offset)),
    )
    return [_export(row) for row in cursor.fetchall()]


def journal_total(cursor):
    cursor.execute('SELECT COUNT(*) FROM shuttle_exports')
    return int(cursor.fetchone()[0] or 0)


def rollback(cursor, export_id, *, user_id, user_name):
    """Откат выгрузки: её обращения снова новые. Сколько вернулось — или None,
    если выгрузка уже откатана (второе нажатие, соседняя вкладка).

    Выгрузка помечается, а не удаляется: журнал помнит, кто выгрузил и кто
    откатил, и файл её можно скачать снова.
    """
    cursor.execute(
        "UPDATE shuttle_exports SET rolled_back_at = " + _NOW + ", "
        "rolled_back_by = %s, rolled_back_by_name = %s "
        "WHERE id = %s AND rolled_back_at IS NULL RETURNING id",
        (user_id, user_name, int(export_id)),
    )
    if not cursor.fetchone():
        return None
    cursor.execute(
        'UPDATE shuttle_export_items SET active = FALSE '
        'WHERE export_id = %s AND active RETURNING ticket_id',
        (int(export_id),),
    )
    return len(cursor.fetchall())
