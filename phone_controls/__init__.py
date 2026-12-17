# -*- coding: utf-8 -*-
"""Что оператору можно в звонке из iCORE Phone — решение владельца 18.12.2026, после переноса СЗоВ на станцию ОП:

* «Нужно выключить возможность передачи звонков между операторами СЗоВ основа, только основа ОП может передать звонок
  основе СЗоВ»;
* «в разделе контакты есть полные контролы такие как видео звонок экспорт импорт их нужно убрать»;
* «надо выключить возможность добавить кого то ещё в звонок»; «запись звонка так же надо отключить».

Как прочитано:
* СЗоВ — без перевода (и без переадресации входящего: это тот же перевод), без конференции и без записи разговора на
  свой компьютер. Решает отдел сотрудника, а не линия, на которой он сидит: оператор СЗоВ на обзвоне — тоже СЗоВ;
* всем — без видеозвонка и без импорта и экспорта контактов и истории звонков: ни одному отделу они не нужны, а
  выгрузка — это номера клиентов на флешке;
* на СЗоВ переводит только Основа отдела продаж (группа статусов osnova): остальным группам ОП и другим отделам СЗоВ
  в списке «кому перевести» не показывается.
Запись разговоров на станции остаётся: по ней работает оценка звонков.

Телефон 3.22.83+ получает это ключом controls в /api/operator/sip_settings, прячет кнопки и не выполняет команды.
Телефон старше ключ не читает; ему остаётся отказ сервера в списке «кому перевести». Замок — станция (коды ##, *2,
*1, перевод из телефона, право transfer в FOP2): телефон закрывает кнопки, а не АТС.
"""

CONTROLS = ('transfer', 'conference', 'record', 'video', 'contacts_io')

# Чего нет ни у кого.
NOBODY = frozenset({'video', 'contacts_io'})
# Чего нет у отдела (departments.code).
BY_DEPARTMENT = {'szov': frozenset({'transfer', 'conference', 'record'})}

SZOV = 'szov'
SALES = 'op'
# Группы статусов отдела продаж, которым видна СЗоВ в списке «кому перевести».
SALES_GROUPS_TO_SZOV = frozenset({'osnova'})

TRANSFER_OFF_TEXT = 'Перевод звонков вашему отделу выключен'


def _code(value):
    return str(value or '').strip().lower()


def controls_for(department_code):
    """{возможность: разрешена ли} для сотрудника отдела department_code (пусто — отдела нет: общие правила)."""
    off = NOBODY | BY_DEPARTMENT.get(_code(department_code), frozenset())
    return {name: name not in off for name in CONTROLS}


def may_transfer_to_szov(department_code, status_group):
    """Видна ли СЗоВ в списке «кому перевести»: только Основе отдела продаж."""
    return _code(department_code) == SALES and _code(status_group) in SALES_GROUPS_TO_SZOV


def filter_colleagues(colleagues, department_code, status_group, code_by_department):
    """Коллеги из phone_transfer.list_colleagues без тех, на кого этому оператору переводить нельзя.

    colleagues — [(id, name, number, department, department_id)]; code_by_department — {department_id: code}."""
    to_szov = may_transfer_to_szov(department_code, status_group)
    return [row for row in colleagues
            if to_szov or _code(code_by_department.get(row[4])) != SZOV]


__all__ = ['CONTROLS', 'NOBODY', 'BY_DEPARTMENT', 'SZOV', 'SALES', 'SALES_GROUPS_TO_SZOV', 'TRANSFER_OFF_TEXT',
           'controls_for', 'may_transfer_to_szov', 'filter_colleagues']
