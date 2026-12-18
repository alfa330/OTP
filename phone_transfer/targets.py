# -*- coding: utf-8 -*-
"""Список коллег для перевода звонка: SQL и сборка строк. Описание — в phone_transfer/__init__.py."""

# Живой статус iCORE Phone (нормализованный ключ события, как в каталоге табло Тез) → состояние строки перевода,
# подпись и разряд сортировки. Свободный — тот, кто примет звонок сейчас.
STATES = {
    'готов': ('free', 'Свободен', 0),
    'занят': ('busy', 'В разговоре', 1),
    'соединение': ('busy', 'Соединение', 1),
    'автодозвон': ('busy', 'Автодозвон', 1),
    'исход': ('busy', 'Исход', 1),
    'перезвон': ('busy', 'Исход', 1),
    'тренинг': ('away', 'Тренинг', 2),
    'тех причина': ('away', 'Техническая пауза', 2),
    'перерыв': ('away', 'Перерыв', 2),
    'офлайн': ('offline', 'Офлайн', 3),
    'выключен': ('offline', 'Не в сети', 3),
}
UNKNOWN = ('unknown', 'Нет данных', 4)
INACTIVE_STATUSES = ('fired', 'dismissal')
TARGETS_MAX = 500

# Сотрудники с внутренним номером на той же АТС: провайдер отдела и сервер (личный домен сотрудника, иначе отдела)
# совпадают с линией оператора. Уволенные и сам оператор — нет.
_COLLEAGUES_SQL = """
    SELECT u.id, u.name, u.sip_number, COALESCE(d.name, ''), u.department_id
    FROM users u
    LEFT JOIN departments d ON d.id = u.department_id
    LEFT JOIN sip_department_config c ON c.department_id = u.department_id
    LEFT JOIN user_sip_settings s ON s.user_id = u.id
    WHERE u.id <> %(me)s
      AND COALESCE(u.sip_number, '') <> ''
      AND COALESCE(u.status, '') NOT IN %(inactive)s
      AND COALESCE(c.provider, 'asterisk') = %(provider)s
      AND LOWER(COALESCE(NULLIF(s.sip_domain, ''), NULLIF(c.sip_server, ''), '')) = LOWER(%(server)s)
    ORDER BY u.name
    LIMIT %(limit)s
"""


def list_colleagues(cursor, requester_id, provider, server):
    """[(id, name, number, department, department_id)] — коллеги на той же АТС. Сервер линии пуст — никого: на
    неизвестную АТС переводить не на кого."""
    server = str(server or '').strip()
    if not server:
        return []
    cursor.execute(_COLLEAGUES_SQL, {
        'me': int(requester_id), 'inactive': INACTIVE_STATUSES, 'provider': str(provider or 'asterisk'),
        'server': server, 'limit': TARGETS_MAX,
    })
    return [(int(r[0]), r[1] or '', str(r[2] or '').strip(), r[3] or '', r[4]) for r in cursor.fetchall()]


def _state(live):
    """Живой статус → (состояние, подпись, разряд, секунд в статусе)."""
    if not live:
        return UNKNOWN + (None,)
    key = str(live.get('status_key') or '').strip().lower()
    state, label, rank = STATES.get(key, UNKNOWN)
    return state, label, rank, live.get('seconds')


def build_targets(colleagues, live_statuses, directions=None, only_free=False):
    """Строки для телефона: свободные сверху, внутри — по ФИО. directions — {user_id: 'ОП' | 'ТП'} у Тез КЦ.

    only_free — только свободные (станция ОП и СЗоВ, владелец 18.12.2026: «снизу отображать только активных
    операторов»): перевод на того, кто на перерыве, в «Исходе» или в разговоре, телефон отклоняет, и клиент пропадает."""
    live_statuses = live_statuses or {}
    directions = directions or {}
    rows = []
    for user_id, name, number, department, _department_id in colleagues:
        state, label, rank, seconds = _state(live_statuses.get(user_id))
        if only_free and state != 'free':
            continue
        rows.append({
            'id': user_id,
            'name': name or '—',
            'number': number,
            'department': department,
            'group': directions.get(user_id, ''),
            'state': state,
            'state_label': label,
            'state_seconds': int(seconds) if isinstance(seconds, (int, float)) else None,
            '_rank': rank,
        })
    rows.sort(key=lambda r: (r['_rank'], r['name'].lower(), r['number']))
    for row in rows:
        row.pop('_rank', None)
    return rows
