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
    контроль      руководитель отдела в игре — в своей группе, владелец портала и
    игры          Руслан — во всех отделах (владелец 08.12.2026: «для других
                  разделов сделать такие же контролы… все что есть у сзов сделать
                  и у других, доступы будут у руководителей и у нас с русланом»;
                  до того всё это было только в СЗоВ и у отдельных учёток):
                  — до дня жеребьёвки задаёт, кому кто попадётся; для участника
                    это обычная жеребьёвка, заданных пар больше не видит никто —
                    ни участники, ни остальные супер-админы;
                  — меняет пожелание участника в учёте (сам участник своё не
                    меняет);
                  — отмечает галочкой, принёс ли человек подарок подопечному;
                    отметки видят все, кому открыт учёт с парами (руководитель и
                    супер-админы), они же выгружают учёт в Excel; участникам
                    отметки не показываются;
                  — убирает сотрудника из игры этого года и возвращает его; кого
                    убрали, видят все, кому открыт учёт отдела;
                  — читает журнал изменений: руководитель — своей группы,
                    владелец портала и Руслан — всех отделов.
    впускает      супер-админ — открывает вступление после срока сотруднику,
    опоздавших    который не успел (владелец 07.12.2026: «сделай суперадминам
                  такую возможность таким сотрудникам открывать доступ
                  участвовать в игре»).

Наборы разделов «только это» (удалённый КЦ, отделы-проекты, АХО…) раздел не
прячут: у него свой круг, и выбранный отдел по решению владельца играет весь
(СЗоВ — составом).
Зеркало правила во фронте — флаг secret_santa_access в профиле (его считает
section_open_for в routes.py этими же функциями).

Контекст (ctx) — словарь queries.load_context: role, status, department_id (отдел
игры или, вне игры, из карточки), department_enabled (в игре отдела, который
участвует), in_roster, headed_department_ids, headed_enabled_ids, enabled_department_ids.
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


# Контроль игры (владелец 08.12.2026: «для других разделов сделать такие же контролы…
# все что есть у сзов сделать и у других, доступы будут у руководителей и у нас с
# русланом»). Прежде заданные пары, «Принёс подарок» и выгрузка были только в СЗоВ (код
# szov), а правка пожеланий, «убрать из игры» и журнал — у отдельных учёток; теперь —
# одно правило для всех отделов в игре.
#
# Кроме руководителя группы — владелец портала (448) и Руслан (2): во всех отделах,
# где им открыт учёт с парами (они супер-админы — любой отдел). Учётки — по id, как
# SECTION_ALLOWED_USER_IDS в payments/access.py; остальные супер-админы видят учёт,
# отметки и выгрузку, но ничего в нём не меняют.
LEAD_USER_IDS = (448, 2)


def can_control(ctx, department_id):
    """Менять игру отдела department_id — задавать пары, править пожелания, отмечать
    подарки, убирать из игры и возвращать: руководитель отдела в игре — своей
    группы (head_user_id в «Отделах»), владелец портала и Руслан — там, где им
    открыт учёт отдела с парами (can_see_pairs)."""
    if not ctx or department_id is None:
        return False
    department_id = int(department_id)
    if department_id in scheduled_department_ids(ctx):
        return True
    return int(ctx.get('user_id') or 0) in LEAD_USER_IDS and can_see_pairs(ctx, department_id)


def can_preset(ctx, department_id):
    """Задавать, кому кто попадётся (до дня жеребьёвки), — can_control в отделе,
    который в игре (ctx['enabled_department_ids']). Для участника это обычная
    жеребьёвка; заданных пар больше не видит никто, даже остальные супер-админы."""
    if not ctx or department_id is None:
        return False
    if int(department_id) not in (ctx.get('enabled_department_ids') or []):
        return False
    return can_control(ctx, department_id)


def can_open_late_join(ctx):
    """Открыть сотруднику вступление после срока — супер-админ (владелец
    07.12.2026: «сделай суперадминам такую возможность»). Главы отделов — нет."""
    return can_manage(ctx)


def can_edit_wish(ctx, department_id):
    """Поменять пожелание участника отдела department_id — can_control. Сам участник
    своё пожелание не меняет."""
    return can_control(ctx, department_id)


def can_see_gifts(ctx, department):
    """Колонка «Принёс подарок» и выгрузка учёта в Excel — всем, кому открыт учёт
    отдела с парами: руководителю группы и супер-админам. department —
    queries.department_info."""
    return bool(department) and can_see_pairs(ctx, department.get('id'))


def can_mark_gift(ctx, department):
    """Отметить, что человек принёс подарок подопечному, — can_control. Остальные
    супер-админы видят отметки, но не ставят их."""
    return bool(department) and can_control(ctx, department.get('id'))


def can_exclude(ctx, department_id):
    """Убрать из игры этого года сотрудника отдела department_id или вернуть его —
    can_control. Кого убрали, видят все, кому открыт учёт отдела."""
    return can_control(ctx, department_id)


def log_department_ids(ctx):
    """Отделы журнала: None — все (владелец портала и Руслан), иначе — отделы,
    которые человек возглавляет и которые в игре: его группа ([] — журнал закрыт).
    Остальным супер-админам журнал закрыт, как и раньше."""
    if not ctx:
        return []
    if int(ctx.get('user_id') or 0) in LEAD_USER_IDS and can_manage(ctx):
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
    return [d for d in ctx.get('enabled_department_ids') or [] if can_preset(ctx, d)]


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
