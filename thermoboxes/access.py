"""Права раздела «Термокороба». Чистая логика: ни базы, ни Flask.

Постановка #363: «Данные заполняют сотрудники фронт-офисов, КЦ их только
просматривает», памятку «редактирует только Супервайзер». С 03.12.2026
(владелец, при снятии пилота): «открыть доступ для СЗоВ и ОП, только просмотр
данного раздела», «фронт-офисам тоже; выгрузка доступна только руководителям
отделов, у обычных сотрудников и супервайзеров только просмотр, даже не могут
принудительно обновить». На портал это ложится так:

    фронт-офисы (front_office)   смотрят; правят остатки и условия — когда
                                 правку вернут в раздел (сейчас данные — из
                                 Google-таблицы, SHEET_MIRROR)
    колл-центр СЗоВ (szov)       смотрят («КЦ» — это СЗоВ, решение владельца
                                 по соседнему «Учёту воды», 29.09.2026)
    отдел продаж (op)            смотрят
    глава любого из трёх         ещё и выгрузка в Excel
    супервайзер (sv)             смотрит; памятку правит СВ фронт-офисов или
                                 СЗоВ — когда правку вернут в раздел
    глобальный админ             всё, и «Обновить из таблицы»
    тренер                       не входит: у тренера свой набор разделов

Граница «только свой офис» не проводится, как в «Посылках» и «Учёте воды»:
сотрудники к офисам в iCore не привязаны, а подменять коллегу из соседнего
города приходится каждый отпуск.

QR-подтверждения у раздела нет: на экране адреса офисов и числа, ни одного
водителя — закрывать нечего, а лишний замок только задержит оператора КЦ,
которому курьер звонит прямо сейчас.

Хелперы ролей общие с «Посылками»: семантика «глава отдела ≠ глобальный админ»
у портала одна.
"""

from parcels.access import is_department_head, is_global_admin, normalize_role

# ЗЕРКАЛО (24.11.2026): «сделать так, чтобы таблица читалась и обновлялась» —
# данные приходят из Google-таблицы (thermoboxes/sync.py), раздел их только
# показывает. Пока флаг стоит, правка остатков, условий, состава таблицы и
# памятки в iCore закрыта для всех: следующее чтение листа затёрло бы её.
# Права ниже (can_edit, can_manage, can_edit_memo) — на случай, если правку
# вернут в раздел; снять флаг — вернуть их без переписывания.
SHEET_MIRROR = True

EDIT_DEPARTMENT_CODE = 'front_office'   # заполняют данные
CALL_CENTER_CODE = 'szov'               # колл-центр: смотрят
SALES_CODE = 'op'                       # отдел продаж: смотрит

SECTION_DEPARTMENT_CODES = (EDIT_DEPARTMENT_CODE, CALL_CENTER_CODE, SALES_CODE)
# Памятку правил бы СВ отделов из постановки #363; отдел продаж её не получал.
MEMO_DEPARTMENT_CODES = (EDIT_DEPARTMENT_CODE, CALL_CENTER_CODE)

_SUPERVISOR_ROLES = ('sv', 'supervisor')


def _codes(values):
    return {str(code).strip().lower() for code in (values or []) if code}


def _belongs_to(ctx, code):
    """Человек в этом отделе — своим членством или как его глава."""
    if code in _codes(ctx.get('headed_department_codes')):
        return True
    return str(ctx.get('department_code') or '').strip().lower() == code


def can_open_section(ctx):
    """Пускать ли в раздел. Проверяется на КАЖДОМ роуте: спрятанный пункт меню
    доступом не является. Зеркало — canAccessThermoboxesSectionForUser."""
    if is_global_admin(ctx):
        return True
    if normalize_role(ctx.get('role')) == 'trainer':
        return False
    return any(_belongs_to(ctx, code) for code in SECTION_DEPARTMENT_CODES)


def can_edit(ctx):
    """Править остатки и условия выдачи — фронт-офисы и глобальный админ.

    СЗоВ сюда не попадает ни в какой роли, включая СВ и главу: «КЦ только
    просматривает».
    """
    if is_global_admin(ctx):
        return True
    return _belongs_to(ctx, EDIT_DEPARTMENT_CODE)


def can_manage(ctx):
    """Завести офис в таблицу или убрать его — глава фронт-офисов и
    глобальный админ. Сотрудник офиса правит строки, но состав таблицы — это
    решение руководителя."""
    if is_global_admin(ctx):
        return True
    return is_department_head(ctx) and EDIT_DEPARTMENT_CODE in _codes(
        ctx.get('headed_department_codes'))


def can_edit_memo(ctx):
    """Памятка — «редактирует блок только Супервайзер».

    СВ фронт-офисов или СЗоВ (у фронт-офисов СВ пока нет, но роль
    предусмотрена) и глобальный админ. Глава отдела сюда не входит: постановка
    называет именно супервайзера. Отдел продаж памятку только читает.
    """
    if is_global_admin(ctx):
        return True
    if normalize_role(ctx.get('role')) not in _SUPERVISOR_ROLES:
        return False
    return any(_belongs_to(ctx, code) for code in MEMO_DEPARTMENT_CODES)


def can_export(ctx):
    """Выгрузка в Excel — руководитель любого из отделов раздела и глобальный
    админ. Сотрудник и супервайзер только смотрят (владелец 03.12.2026:
    «выгрузка доступна только руководителям отделов»)."""
    if is_global_admin(ctx):
        return True
    return is_department_head(ctx) and bool(
        _codes(ctx.get('headed_department_codes')) & set(SECTION_DEPARTMENT_CODES))


def can_sync(ctx):
    """Перечитать Google-таблицу сейчас, не дожидаясь планового чтения, и
    видеть, какие строки листа не перенеслись, — глобальный админ: он же
    разбирается с доступом к таблице и справочником офисов."""
    return is_global_admin(ctx)


def capabilities(ctx):
    """Сводка для фронта: экран рисует кнопки по ней, а не по роли.

    Кто в раздел не пущен (чужой отдел, тренер), не получает и прав внутри: иначе
    сводка обещала бы кнопки, на которые каждая ручка ответит 403.
    """
    opened = can_open_section(ctx)
    writable = opened and not SHEET_MIRROR
    return {
        'can_open': opened,
        'can_edit': writable and can_edit(ctx),
        'can_manage': writable and can_manage(ctx),
        'can_edit_memo': writable and can_edit_memo(ctx),
        'can_export': opened and can_export(ctx),
        'can_sync': opened and SHEET_MIRROR and can_sync(ctx),
    }
