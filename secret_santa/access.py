"""Права раздела «Тайный Санта». Чистая логика: ни базы, ни Flask.

    играет        работающий сотрудник отдела, который участвует в этом сезоне,
                  — в любой роли и должности, от стажёра до главы: отдел играет
                  целиком. Кроме СЗоВ (rules.ROSTER_DEPARTMENT_CODES): там играет
                  состав — руководитель, СВ отдела, их операторы и стажёры
                  (владелец 07.12.2026). Кто в игре, решает queries.roster_sql;
                  здесь — готовый ответ в ctx. Отделы между собой не смешиваются,
                  человек играет в одном отделе;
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
    задаёт пары   глава СЗоВ — до дня жеребьёвки выбирает, кому кто попадётся;
                  для участника это обычная жеребьёвка (владелец 04.12.2026:
                  «функционал сделать для руководителя СзоВ»). То же — владелец
                  портала в тех же отделах («добавь и мне такую возможность») и
                  Руслан (08.12.2026: «так же Руслану открой возможность менять и
                  ставить людей именно Сант как и у меня»). Больше заданных пар не
                  видит никто — ни участники, ни остальные супер-админы.
    впускает      супер-админ — открывает вступление после срока сотруднику,
    опоздавших    который не успел (владелец 07.12.2026: «сделай суперадминам
                  такую возможность таким сотрудникам открывать доступ
                  участвовать в игре»).
    меняет        владелец портала, Руслан и Ару (руководитель СЗоВ) — правят
    пожелания     пожелание участника в учёте отдела (владелец 07.12.2026: «я и
                  Руслан могли поменять пожелание человека»; 08.12.2026: «открой
                  доступ для Ару»). Сам участник своё пожелание не меняет.
    отмечает      руководитель СЗоВ, владелец портала и Руслан — галочкой в
    подарки       учёте, принёс ли человек подарок своему подопечному (владелец
                  07.12.2026: «рукводитель сзов могла отмечать в доп колонке
                  галочкой», затем — «галочку могут ставить, аур, я и руслан»).
                  Отметки видят все, кому открыт учёт СЗоВ целиком (руководитель
                  и супер-админы), они же выгружают его в Excel («кнопку выгрузки
                  для сзов»). Участникам отметки не показываются.
    убирает       владелец портала и Руслан — убирают сотрудника из игры этого
    из игры       года и возвращают его (владелец 08.12.2026: «чтобы я и Руслан
                  могли удалять некоторых сотрудников, чтобы в будущем они не
                  участвовали в жеребьёвке»). Кого убрали, видят все, кому открыт
                  учёт отдела.
    читает        владелец портала и Руслан — всех отделов, Ару — своей группы
    журнал        (владелец 08.12.2026: «журнал изменений, что я и Руслан, так же
                  Ару могли всё видеть»; про Ару на вопрос — «только СЗоВ»).

Наборы разделов «только это» (удалённый КЦ, отделы-проекты, АХО…) раздел не
прячут: у него свой круг, и выбранный отдел по решению владельца играет весь
(СЗоВ — составом).
Зеркало правила во фронте — флаг secret_santa_access в профиле (его считает
section_open_for в routes.py этими же функциями).

Контекст (ctx) — словарь queries.load_context: role, status, department_id (отдел
игры или, вне игры, из карточки), department_enabled (в игре отдела, который
участвует), in_roster, headed_department_ids, headed_enabled_ids, preset_department_ids.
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
    """Играет ли человек в этом сезоне: работает, в игре отдела (по карточке, а в
    СЗоВ — в составе: руководитель, СВ, их операторы и стажёры; queries.roster_sql),
    отдел выбран в настройках."""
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


# Отделы, где задают пары. Отдел — по коду в «Отделах», глава — по
# head_user_id, без имён и номеров учёток в коде (как ICORE_PHONE_HEAD_DEPARTMENT_CODES
# в bot_schedule2.py).
PRESET_DEPARTMENT_CODES = ('szov',)

# Кроме главы — владелец портала (448) и Руслан (2), в тех же отделах (владелец
# 04.12.2026: «добавь и мне такую возможность»; 08.12.2026: «так же Руслану открой
# возможность менять и ставить людей именно Сант как и у меня»). Учётки — по id, как
# SECTION_ALLOWED_USER_IDS в payments/access.py.
PRESET_USER_IDS = (448, 2)


def can_preset(ctx, department_id):
    """Задавать, кому кто попадётся, в отделе department_id (он в игре и из
    PRESET_DEPARTMENT_CODES — ctx['preset_department_ids']): его глава, владелец
    портала и Руслан, если им открыт учёт отдела. Остальные супер-админы — нет:
    функционал сделан для руководителя СЗоВ."""
    if not ctx or department_id is None:
        return False
    department_id = int(department_id)
    if department_id not in (ctx.get('preset_department_ids') or []):
        return False
    if department_id in scheduled_department_ids(ctx):
        return True
    return int(ctx.get('user_id') or 0) in PRESET_USER_IDS and can_schedule(ctx, department_id)


def can_open_late_join(ctx):
    """Открыть сотруднику вступление после срока — супер-админ (владелец
    07.12.2026: «сделай суперадминам такую возможность»). Главы отделов — нет."""
    return can_manage(ctx)


# Менять пожелание участника — владелец портала (448), Руслан (2) и Ару (1,
# руководитель СЗоВ) (владелец 07.12.2026: «нужно сделать такую возможность, чтобы я и
# Руслан могли поменять пожелание человека»; 08.12.2026: «открой доступ для Ару»). Учётки —
# по id, как PRESET_USER_IDS; остальные супер-админы и главы — нет.
WISH_EDIT_USER_IDS = (448, 2, 1)


def can_edit_wish(ctx, department_id):
    """Поменять пожелание участника отдела department_id: владелец портала, Руслан и
    Ару — там, где им открыт учёт отдела с пожеланиями (can_see_pairs): Ару — в
    учёте своей группы, где она руководитель."""
    if not ctx or department_id is None:
        return False
    return int(ctx.get('user_id') or 0) in WISH_EDIT_USER_IDS and can_see_pairs(ctx, department_id)


# Отделы, где у учёта колонка «Принёс подарок» и выгрузка в Excel (владелец 07.12.2026:
# «рукводитель сзов могла отмечать в доп колонке галочкой… и сделать кнопку выгрузки
# для сзов»). Отдел — по коду в «Отделах», как PRESET_DEPARTMENT_CODES.
GIFT_DEPARTMENT_CODES = ('szov',)


def _gift_department(department):
    """department — queries.department_info: отдел с колонкой «Принёс подарок»."""
    return bool(department) and (department.get('code') or '').strip().lower() in GIFT_DEPARTMENT_CODES


def can_see_gifts(ctx, department):
    """Колонка «Принёс подарок» и выгрузка учёта в Excel: отдел из
    GIFT_DEPARTMENT_CODES, учёт с парами открыт (руководитель группы, супер-админ)."""
    return _gift_department(department) and can_see_pairs(ctx, department.get('id'))


# Кроме руководителя СЗоВ галочку ставят владелец портала (448) и Руслан (2)
# (владелец 07.12.2026: «галочку могут ставить, аур, я и руслан»). Учётки — по id, как
# WISH_EDIT_USER_IDS; остальные супер-админы и главы других отделов — нет.
GIFT_MARK_USER_IDS = (448, 2)


def can_mark_gift(ctx, department):
    """Отметить, что человек принёс подарок подопечному: руководитель отдела (СЗоВ)
    в игре, а ещё владелец портала и Руслан — там, где им открыт учёт отдела с
    парами (can_see_pairs). Остальные супер-админы и главы других отделов видят
    отметки, но не ставят их."""
    if not ctx or not _gift_department(department):
        return False
    department_id = int(department.get('id') or 0)
    if department_id in scheduled_department_ids(ctx):
        return True
    return int(ctx.get('user_id') or 0) in GIFT_MARK_USER_IDS and can_see_pairs(ctx, department_id)


# Убрать сотрудника из игры этого года и вернуть его — владелец портала (448) и Руслан
# (2) (владелец 08.12.2026: «чтобы я и Руслан могли удалять некоторых сотрудников»).
# Учётки — по id, как WISH_EDIT_USER_IDS; остальные супер-админы и главы — нет.
EXCLUDE_USER_IDS = (448, 2)


def can_exclude(ctx, department_id):
    """Убрать из игры сотрудника отдела department_id или вернуть его: владелец
    портала и Руслан — там, где им открыт учёт отдела (can_see_pairs)."""
    if not ctx or department_id is None:
        return False
    return int(ctx.get('user_id') or 0) in EXCLUDE_USER_IDS and can_see_pairs(ctx, department_id)


# Журнал изменений — владелец портала (448), Руслан (2) и Ару (1, руководитель СЗоВ)
# (владелец 08.12.2026: «журнал изменений, что я и Руслан, так же Ару могли всё
# видеть»). Владелец и Руслан — супер-админы, ведут игру всех отделов — и журнал у
# них всех отделов; Ару — своей группы (на вопрос владелец ответил «только СЗоВ»).
LOG_USER_IDS = (448, 2, 1)
LOG_ALL_DEPARTMENTS_USER_IDS = (448, 2)


def log_department_ids(ctx):
    """Отделы журнала: None — все; [] — журнал закрыт; иначе — эти отделы (Ару —
    отделы, которые она возглавляет и которые в игре: её группа)."""
    if not ctx:
        return []
    user_id = int(ctx.get('user_id') or 0)
    if user_id not in LOG_USER_IDS:
        return []
    if user_id in LOG_ALL_DEPARTMENTS_USER_IDS and can_manage(ctx):
        return None
    return scheduled_department_ids(ctx)


def can_view_log(ctx):
    departments = log_department_ids(ctx)
    return departments is None or bool(departments)


def log_preset_department_ids(ctx):
    """Где строки заданных пар видны в журнале: только в отделах, где человек сам
    их задаёт (can_preset) — остальным пары не показываются и там."""
    if not ctx:
        return []
    return [d for d in ctx.get('preset_department_ids') or [] if can_preset(ctx, d)]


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
