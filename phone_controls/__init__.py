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
Следом (выбор владельца в тот же час): у всех — без сообщений между номерами и голосовой почты; у операторов (роль
оператора и стажёра) — без журнала телефона на диске (номера клиентов в файле) и без настроек телефона, кроме звука.
Руководителям настройки остаются: им чинить звук и номер.
И услуга, а не запрет: СЗоВ — номер входящего сразу в буфер обмена, без «+» в начале (copy_incoming; владелец:
«у поступившего звонка номер сразу копировался в буфер обмена и без лидирующего +»). Другим отделам — по слову
владельца, одной строкой в COPY_INCOMING: им копирование перезаписывало бы буфер посреди работы.
Запись разговоров на станции остаётся: по ней работает оценка звонков.

Телефон 3.22.83+ получает это ключом controls в /api/operator/sip_settings, прячет кнопки и не выполняет команды.
Телефон старше ключ не читает; ему остаётся отказ сервера в списке «кому перевести». Замок — станция (коды ##, *2,
*1, перевод из телефона, право transfer в FOP2): телефон закрывает кнопки, а не АТС.

«Перевод на ТП» (владелец 18.12.2026, после повторной проверки СЗоВ: перевод на оператора в перерыве или «Исходе»
сбрасывал клиента): «Надо сделать просто кнопку перевод на тп а снизу отображать только активных операторов и станция
переводит на того кто сейчас активен или ждет какое то время если все заняты, главное даже если во время перевода на
конкретного опера он оказался занят то искать хотя бы одного активного оператора. Так же нужно отображать что это
перевод звонка». ТП — СЗоВ, «станция переводит» — очередь станции: она сама отдаёт звонок свободному, а свободных нет —
держит клиента в ожидании. Номер очереди — переменная PHONE_TRANSFER_TEAM_QUEUE: очередь заводит администратор АТС,
до того кнопки нет. Список «кому перевести» на станции ОП и СЗоВ — только свободные (phone_transfer, only_free).
"""

import os

CONTROLS = ('transfer', 'conference', 'record', 'video', 'contacts_io', 'messages', 'voicemail', 'local_log', 'settings')

# Чего нет ни у кого.
NOBODY = frozenset({'video', 'contacts_io', 'messages', 'voicemail'})
# Чего нет у операторов.
OPERATORS = frozenset({'local_log', 'settings'})
OPERATOR_ROLES = frozenset({'operator', 'trainee'})
# Чего нет у отдела (departments.code).
BY_DEPARTMENT = {'szov': frozenset({'transfer', 'conference', 'record'})}

# Кому номер входящего сразу в буфер обмена (departments.code).
COPY_INCOMING = frozenset({'szov'})

SZOV = 'szov'
SALES = 'op'
# Группы статусов отдела продаж, которым видна СЗоВ в списке «кому перевести».
SALES_GROUPS_TO_SZOV = frozenset({'osnova'})

TRANSFER_OFF_TEXT = 'Перевод звонков вашему отделу выключен'

# Кнопка «Перевод на ТП»: очередь СЗоВ на станции, куда переводят «на отдел», а не на человека. Номер — здесь, когда
# очередь заведут на станции; переменная окружения перебивает его без выпуска. Пусто — кнопки нет.
TEAM_QUEUE_ENV = 'PHONE_TRANSFER_TEAM_QUEUE'
TEAM_QUEUE_DEFAULT = ''
TEAM_TITLE = 'Перевод на ТП'


def _code(value):
    return str(value or '').strip().lower()


def controls_for(department_code, role=None):
    """{возможность: разрешена ли} для сотрудника отдела department_code с ролью role (пусто — отдела нет: общие
    правила; роль не оператора — руководительская)."""
    off = NOBODY | BY_DEPARTMENT.get(_code(department_code), frozenset())
    if _code(role) in OPERATOR_ROLES:
        off |= OPERATORS
    controls = {name: name not in off for name in CONTROLS}
    controls['copy_incoming'] = _code(department_code) in COPY_INCOMING
    return controls


def may_transfer_to_szov(department_code, status_group):
    """Видна ли СЗоВ в списке «кому перевести»: только Основе отдела продаж."""
    return _code(department_code) == SALES and _code(status_group) in SALES_GROUPS_TO_SZOV


def transfer_team(department_code, status_group, environ=None):
    """Кнопка «Перевод на ТП» в окне перевода: {number, title} или None — на СЗоВ этому оператору переводить нельзя или
    очередь на станции ещё не заведена (переменная пуста или не номер)."""
    if not may_transfer_to_szov(department_code, status_group):
        return None
    number = str((os.environ if environ is None else environ).get(TEAM_QUEUE_ENV) or TEAM_QUEUE_DEFAULT).strip()
    if not number.isdigit():
        return None
    return {'number': number, 'title': TEAM_TITLE}


def filter_colleagues(colleagues, department_code, status_group, code_by_department):
    """Коллеги из phone_transfer.list_colleagues без тех, на кого этому оператору переводить нельзя.

    colleagues — [(id, name, number, department, department_id)]; code_by_department — {department_id: code}."""
    to_szov = may_transfer_to_szov(department_code, status_group)
    return [row for row in colleagues
            if to_szov or _code(code_by_department.get(row[4])) != SZOV]


__all__ = ['CONTROLS', 'NOBODY', 'OPERATORS', 'OPERATOR_ROLES', 'BY_DEPARTMENT', 'COPY_INCOMING', 'SZOV', 'SALES', 'SALES_GROUPS_TO_SZOV', 'TRANSFER_OFF_TEXT',
           'TEAM_QUEUE_ENV', 'TEAM_TITLE', 'controls_for', 'may_transfer_to_szov', 'transfer_team', 'filter_colleagues']
