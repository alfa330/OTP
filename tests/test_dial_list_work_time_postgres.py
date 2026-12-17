# -*- coding: utf-8 -*-
"""Необязательная проверка настоящим SQL: DIAL_LIST_TEST_PORT — порт локального Postgres.

«Время работы» раздела «Удаленный КЦ» (владелец, 17.12.2026): запросы dial_list/work_time.py исполняются на настоящей схеме
раздела, книга собирается настоящим DialListService.work_time_export. tests/test_dial_list_work_time.py проверяет правило,
а здесь — что до него доходит: свои и чужие обзвоны, тестовые номера, статусы двух источников и их схлопывание, статус до
начала периода, ночная смена, отдел человека в день звонка и группы главы «Регионов».

Ни боевых учёток, ни импорта приложения: только 127.0.0.1, своя схема со случайным именем, в конце она удаляется:

    DIAL_LIST_TEST_PORT=55441 python -m pytest tests/test_dial_list_work_time_postgres.py

Люди и номера выдуманы.
"""
import os
import sys
from datetime import date, datetime, timedelta
from unittest import mock

import pytest
from openpyxl import load_workbook

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dial_list import service as dial_service  # noqa: E402
from dial_list import work_time  # noqa: E402
from tests.test_dial_list_calls_export_postgres import (  # noqa: E402,F401 — db: фикстура схемы раздела
    ALMATY, GUEST, OWN, PORT, RCC, _Seed, db,
)

pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (DIAL_LIST_TEST_PORT)')

SZOV, FRONT, ACTIVATION = 1, 909, 1000000
REGION, REGION_2 = 421, 422

TABLES = '''
    CREATE TABLE operator_status_events (id bigserial PRIMARY KEY, operator_id integer NOT NULL,
        event_at timestamp NOT NULL, status_key varchar(128) NOT NULL, event_kind varchar(16) DEFAULT 'status',
        client_event_id varchar(64));
    CREATE TABLE work_shifts (id serial PRIMARY KEY, operator_id integer NOT NULL, shift_date date NOT NULL,
        start_time time NOT NULL, end_time time NOT NULL);
    INSERT INTO groups (id, name, department_id) VALUES (50, 'Группа СЗоВ', 1);
'''


class _World(_Seed):
    def __init__(self, db):
        super().__init__(db)
        self.run(TABLES)
        self.events = 0

    def run(self, sql, params=None):
        with self.db._get_cursor() as cur:
            cur.execute(sql, params)

    def phone(self, operator, *changes, live=True, kind='status'):
        """События статуса: ('14 10:00', 'перезвон') — день октября и время по Алматы."""
        for moment, key in changes:
            self.events += 1
            self.run("INSERT INTO operator_status_events (operator_id, event_at, status_key, event_kind, client_event_id)"
                     " VALUES (%s, %s, %s, %s, %s)", (operator, _local(moment), key, kind, f'e{self.events}' if live else None))

    def talk(self, lead, operator, start, end, billsec=30, **over):
        """Звонок с концом от телефона; billsec — разговор."""
        attempt = self.call(lead, operator, _local(start).replace(tzinfo=ALMATY), billsec=billsec, **over)
        self.run("UPDATE dial_list_attempts SET phone_ended_at = %s WHERE id = %s",
                 (_local(end).replace(tzinfo=ALMATY), attempt))
        return attempt

    def shift(self, operator, day, start, end):
        self.run("INSERT INTO work_shifts (operator_id, shift_date, start_time, end_time) VALUES (%s, %s, %s, %s)",
                 (operator, date(2026, 10, day), start, end))

    def member(self, operator, group, start, end=None):
        self.run("INSERT INTO group_operator_memberships (group_id, operator_id, start_date, end_date) VALUES (%s, %s, %s, %s)",
                 (group, operator, date(2026, 10, start), end and date(2026, 10, end)))


def _local(moment):
    day, clock = moment.split()
    parts = [int(x) for x in clock.split(':')] + [0]
    return datetime(2026, 10, int(day), *parts[:3])


def _sec(value):
    if isinstance(value, timedelta):
        return round(value.total_seconds())
    if hasattr(value, 'hour'):
        return value.hour * 3600 + value.minute * 60 + value.second
    return round(float(value or 0) * 86400)


def _days(stream):
    """«Детализация» → {(оператор, отдел или None, день): строка словарём}."""
    sheet = load_workbook(stream, data_only=True)['Детализация']
    head = [c.value for c in sheet[4]]
    rows = [dict(zip(head, [c.value for c in line])) for line in sheet.iter_rows(min_row=5)]
    return {(r['Оператор'], r.get('Отдел'), r['Дата'].day): r for r in rows}


@pytest.fixture
def world(db):  # noqa: F811 — фикстура из соседнего теста
    return _World(db)


def _export(world, first=14, last=16, **kwargs):
    svc = dial_service.DialListService(world.db)
    # Пачка в одного оператора: отчёт не зависит от того, как люди легли по запросам.
    with mock.patch.object(work_time, 'OPERATORS_CHUNK', 1):
        return svc.work_time_export(RCC, date(2026, 10, first), date(2026, 10, last), **kwargs)


def test_time_is_counted_from_calls(world):
    ivanov, petrov = world.lead(RCC, 'Иванов Иван', '77015550001'), world.lead(RCC, 'Петров Пётр', '77015550002')
    tester = world.lead(RCC, 'Тестовый номер', '77019999999')          # «Реестр тестовых номеров»
    stranger = world.lead(ACTIVATION, 'Водитель активации', '77015550003')  # другой обзвон тех же людей
    world.shift(GUEST, 13, '20:00', '04:00')                             # ночная смена накануне накрывает 00:01
    world.shift(GUEST, 14, '10:00', '20:00')
    # Статус стоит с вечера накануне — до начала периода; «занят» ↔ «перезвон» — одна и та же работа.
    world.phone(GUEST, ('13 23:00', 'Перезвон'), ('14 00:01', 'занят'), ('14 00:02', 'перезвон'), ('14 00:03', 'выключен'),
                ('14 10:00', 'перезвон'), ('14 10:20', 'перерыв'), ('14 10:30', 'перезвон'), ('14 11:00', 'готов'),
                ('14 12:00', 'выключен'))
    world.phone(GUEST, ('14 10:21', 'взятие чата'), kind='action')       # действие чатника состояния не меняет
    world.phone(GUEST, ('14 10:40', 'готов'), ('14 10:45', 'выключен'), live=False)  # принимал звонки в Oktell
    world.talk(ivanov, GUEST, '14 00:01', '14 00:02')
    world.talk(ivanov, GUEST, '14 10:00', '14 10:10', billsec=500)
    world.talk(tester, GUEST, '14 10:12', '14 10:13')                    # звонка тестового номера в отчёте нет
    world.talk(petrov, GUEST, '14 11:00', '14 11:02', billsec=9)         # ответили, но короче 10 секунд — не дозвон
    world.talk(stranger, GUEST, '14 11:04', '14 11:10', billsec=300)     # чужой обзвон
    world.call(petrov, GUEST, _local('14 11:12').replace(tzinfo=ALMATY), state='failed', disposition='')
    # День, где АТС отклонила всё, — не день обзвона.
    world.call(petrov, GUEST, _local('15 10:00').replace(tzinfo=ALMATY), state='failed', disposition='')

    stream, written, home = _export(world)
    assert (written, home) == (1, '')
    row = _days(stream)[('Гостев Глеб', None, 14)]
    minutes = {key: _sec(row[key]) / 60 for key in ('Отработано', 'В звонках', 'Простой', 'Перерыв', 'Вне смены', 'Не на обзвоне')}
    # 00:00–00:03 (минута до звонка, звонок, минута после); 10:00–10:13; 10:57–11:04 (три минуты до звонка, звонок, две до
    # чужого); отказ АТС в 11:12 — нулевой, после него три минуты. Пауза после чужого звонка — не наша.
    assert minutes['Отработано'] == 3 + 13 + 7 + 3
    assert minutes['В звонках'] == 1 + 10 + 2
    # 10:13–10:20 и 10:30–10:57 без пяти минут Oktell; ночью до 10:00 телефон был закрыт.
    assert (minutes['Простой'], minutes['Перерыв'], minutes['Вне смены']) == (7 + 27 - 5, 10, 0)
    assert (row['Звонков'], row['Ответили'], row['Дозвонов']) == (3, 3, 1)  # Иванов — один раз, Петров — короткий
    assert _sec(row['Из них разговор']) == 30 + 500 + 9
    assert (row['Смена по графику'], _sec(row['Начал']), _sec(row['Закончил'])) == ('10:00–20:00', 0, (11 * 60 + 15) * 60)
    # Всё вместе — ровно от начала до конца.
    parts = ('Отработано', 'Простой', 'Перерыв', 'Тренинг, тех. причина', 'Офлайн', 'Не на обзвоне')
    assert sum(_sec(row[key]) for key in parts) == _sec(row['Закончил']) - _sec(row['Начал'])


def test_department_is_the_group_on_the_day_of_the_call(world):
    lead = world.lead(RCC, 'Иванов Иван', '77015550001')
    world.member(GUEST, 50, 1, 14)      # до 14-го — группа СЗоВ, с 15-го — удалённый КЦ; карточка — СЗоВ
    world.member(GUEST, 39, 15)
    for operator, day in ((GUEST, 14), (GUEST, 15), (OWN, 14), (REGION, 14)):
        world.talk(lead, operator, f'{day} 10:00', f'{day} 10:05')
    world.run("UPDATE users SET role = 'sv' WHERE id = %s", (OWN,))      # СВ без группы — отдел из карточки

    svc = dial_service.DialListService(world.db)
    people = svc.work_time_options(RCC, date(2026, 10, 14), date(2026, 10, 16))
    assert [(d['id'], [o['id'] for o in d['operators']]) for d in people] == [(SZOV, [GUEST]), (RCC, [GUEST, OWN]), (FRONT, [REGION])]

    everyone = _days(_export(world)[0])
    assert set(everyone) == {('Гостев Глеб', 'СЗоВ', 14), ('Гостев Глеб', 'Удаленный КЦ', 15),
                             ('Своев Сава (СВ)', 'Удаленный КЦ', 14), ('Регионова Рая', 'Фронт офисы', 14)}
    # Смены в графике нет: всё отработанное — вне смены, и клетка говорит об этом словами.
    assert everyone[('Регионова Рая', 'Фронт офисы', 14)]['Смена по графику'] == 'нет в графике'
    stream, written, home = _export(world, home_department_id=RCC)
    assert (written, home) == (2, 'Удаленный КЦ')
    assert set(_days(stream)) == {('Гостев Глеб', None, 15), ('Своев Сава (СВ)', None, 14)}
    assert set(_days(_export(world, operator_ids=[GUEST])[0])) == {('Гостев Глеб', 'СЗоВ', 14), ('Гостев Глеб', 'Удаленный КЦ', 15)}
    # Отбор, по которому никто не звонил, и дни без звонков — не пустой файл.
    assert _export(world, home_department_id=SZOV, operator_ids=[OWN]) == (None, 0, '')
    assert _export(world, first=16) == (None, 0, '')


def test_head_of_regions_sees_only_days_in_her_groups(world):
    lead = world.lead(RCC, 'Иванов Иван', '77015550001')
    world.member(REGION, 37, 1, 14)                                      # 15-го Рая уже не в группе
    for operator, day in ((REGION, 14), (REGION, 15), (REGION_2, 14), (GUEST, 14)):
        world.talk(lead, operator, f'{day} 10:00', f'{day} 10:05')
    groups = [{'id': 37, 'name': 'Группа Регионы', 'active': True}, {'id': 38, 'name': 'Старая группа офисов', 'active': False}]
    stream, written, _home = _export(world, groups=groups)
    assert written == 1 and set(_days(stream)) == {('Регионова Рая', None, 14)}
    stream.seek(0)
    assert load_workbook(stream)['Итоги']['A2'].value == 'Группа Регионы · 14.10.2026 — 16.10.2026'
    svc = dial_service.DialListService(world.db)
    assert svc.work_time_options(RCC, date(2026, 10, 14), date(2026, 10, 16), groups=groups) == [
        {'id': FRONT, 'name': 'Фронт офисы', 'operators': [{'id': REGION, 'name': 'Регионова Рая'}]}]
    assert _export(world, groups=[]) == (None, 0, '')                    # групп нет — никого, а не весь отдел


def test_other_profiles_are_refused(world):
    world.run("INSERT INTO dial_list_department_settings (department_id, profile) VALUES (560, 'tez')")
    svc = dial_service.DialListService(world.db)
    with pytest.raises(dial_service.DialListError) as refused:
        svc.work_time_options(560, date(2026, 10, 14), date(2026, 10, 14))
    assert (refused.value.status, str(refused.value)) == (409, work_time.NOT_REMOTE_CC)
