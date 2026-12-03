"""Права раздела «Тайный Санта». Чистая логика: ни базы, ни Flask.

    играет        работающий сотрудник отдела, который участвует в этом сезоне,
                  — в любой роли и должности, от стажёра до главы: отдел играет
                  целиком, отделы между собой не смешиваются;
    ставит сроки  глава отдела — для своего отдела, если он в игре: когда
                  заканчивается приём писем, с какого дня тянут и когда дарят
                  (владелец 02.12.2026); видит учёт сотрудников своего отдела;
    ведёт игру    супер-админ — включает отделы в игру, видит все отделы и может
                  поправить их сроки; для контроля игры видит пары, пожелания и
                  подписи (владелец 03.12.2026). Глава отдела в игре — то же для
                  своей группы: сроки, сумма, кто кого вытянул (владелец 03.12.2026:
                  «для руководителей нужно подключить админ панель именно с их
                  группой… видеть какой участник кому попался» — СЗоВ, ОП, Тез КЦ).
                  Участникам пары не показываются: для них игра тайная.

Наборы разделов «только это» (удалённый КЦ, отделы-проекты, АХО…) раздел не
прячут: у него свой круг, и выбранный отдел по решению владельца играет весь.
Зеркало правила во фронте — флаг secret_santa_access в профиле (его считает
section_open_for в routes.py этими же функциями).

Контекст (ctx) — словарь queries.load_context: role, status, department_id,
department_enabled, headed_department_ids, headed_enabled_ids.
"""

from parcels.access import normalize_role

from . import rules


def can_manage(ctx):
    """Включать отделы в игру — супер-админ (владелец 02.12.2026: «суперадмин
    может включить для конкретного отдела этот ивент»)."""
    return bool(ctx) and normalize_role(ctx.get('role')) == 'super_admin'


def can_see_pairs(ctx, department_id):
    """Кто кого вытянул, пожелания и подписи в учёте отдела: супер-админ — любого,
    глава отдела в игре — своей группы (владелец 03.12.2026: «суперадмины должны
    видеть у кого кто попался… игру нужно контролировать»; «у руководителей будет
    админ панель своей группы… видеть какой участник кому попался»). Глава —
    по записи в «Отделах» (head_user_id), без имён и номеров учёток в коде."""
    return can_schedule(ctx, department_id)


def plays(ctx):
    """Играет ли человек в этом сезоне: работает, числится в отделе, отдел
    выбран в настройках. Роль и должность не важны — отдел играет целиком."""
    if not ctx or not ctx.get('department_id'):
        return False
    if not rules.is_playing_status(ctx.get('status')):
        return False
    return bool(ctx.get('department_enabled'))


def scheduled_department_ids(ctx):
    """Отделы, где человек ставит сроки как глава: возглавляет и отдел в игре."""
    if not ctx:
        return []
    return list(ctx.get('headed_enabled_ids') or [])


def can_schedule(ctx, department_id):
    """Ставить сроки и смотреть учёт отдела: супер-админ — любого, глава —
    своего (если отдел в игре)."""
    if department_id is None:
        return False
    return can_manage(ctx) or int(department_id) in scheduled_department_ids(ctx)


def can_open_section(ctx):
    """Пускать ли в раздел. Проверяется на каждом роуте: спрятанный пункт меню
    доступом не является."""
    return plays(ctx) or can_manage(ctx) or bool(scheduled_department_ids(ctx))


def capabilities(ctx):
    """Сводка для экрана: кнопки рисуются по ней, а не по роли."""
    opened = can_open_section(ctx)
    return {
        'can_open': opened,
        'plays': opened and plays(ctx),
        'can_manage': opened and can_manage(ctx),
        # Шестерёнка настроек: супер-админу — отделы игры, главе — сроки своих отделов.
        'can_settings': opened and (can_manage(ctx) or bool(scheduled_department_ids(ctx))),
        'scheduled_department_ids': scheduled_department_ids(ctx) if opened else [],
    }
