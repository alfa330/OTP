# -*- coding: utf-8 -*-
"""Необязательная проверка настоящим SQL: DIAL_LIST_TEST_PORT — порт локального Postgres.

Таксопарк и ID водителя у «Удаленного КЦ» (владелец, 15.12.2026: «надо сделать отображение айди водителя и таксопарк»)
на настоящей схеме раздела: запись по ИИН (dial_list/driver_info.py) меняет только эти два поля и только у своей базы;
другой водитель на том же номере не получает чужой парк; телефон видит строку водителя в очереди и в идущем звонке.

Окружение — `hosted` из test_dial_list_activation_postgres.py (удалённый КЦ 1954 и его оператор на линии 901). Запуск:

    DIAL_LIST_TEST_PORT=55493 python -m pytest tests/test_dial_list_driver_info_postgres.py

Люди, номера, ИИН и ID выдуманы (учебный блок номеров).
"""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

import test_dial_list_activation_postgres as act  # noqa: E402
from dial_list import driver_info  # noqa: E402
from dial_list import service as dial_service  # noqa: E402
from sign_links import iin as iin_rules  # noqa: E402

pytestmark = act.pytestmark
hosted = act.hosted
RCC, RCC_OWN = act.RCC, act.RCC_OWN
A, B, C = 'a' * 32, 'b' * 32, 'c' * 32
PHONE_VERSION = '3.22.79'


def iin(n):
    """Настоящий по контрольной цифре ИИН: 1988-03-17 + номер."""
    for tail in range(10):
        first = f'8803173{n:03d}{tail}'
        check = iin_rules._checksum(first)
        if check is not None:
            return first + str(check)
    raise AssertionError(n)


def _load(env, *drivers, period=None):
    """Водители (номер по счёту, ИИН по счёту) — загрузкой базы удалённого КЦ."""
    rows = [(i + 2, f'Водитель {n}', f'7700555{n:04d}', f'7700555{n:04d}', iin(k), 'Алматы')
            for i, (n, k) in enumerate(drivers)]
    return env.svc.import_leads(RCC, 1, 'rcc.xlsx', rows, period=period)


def _row(env, n, columns='park_name, driver_id', period=None):
    period = period or env.svc.department_settings(RCC)["_period"]
    return env.one(f"SELECT {columns} FROM dial_list_leads WHERE department_id = %s AND period = %s AND phone_norm = %s",
                   (RCC, period, f'7700555{n:04d}'))


def test_write_by_iin_changes_only_the_two_fields(hosted):
    env, svc = hosted, hosted.svc
    other_month = date(2026, 1, 1)
    _load(env, (1, 1), (2, 2), (3, 3))
    _load(env, (1, 1), period=other_month)
    keep = 'full_name, city, status, updated_at, upload_count, last_batch_id, iin'
    before = _row(env, 1, keep)
    batches = env.one("SELECT COUNT(*) FROM dial_list_lead_batches WHERE department_id = %s", (RCC,))
    roster = env.one("SELECT COUNT(*) FROM dial_list_report_roster WHERE department_id = %s", (RCC,))

    counts = svc.save_driver_info(RCC, {iin(1): ('Jana (Алматы)', A), iin(2): ('', B), iin(9): ('Tenge (Астана)', C)})

    assert {k: counts[k] for k in ("drivers", "matched", "updated")} == {"drivers": 3, "matched": 2, "updated": 2}
    assert _row(env, 1) == ('Jana (Алматы)', A) and _row(env, 2) == ('', B) and _row(env, 3) == ('', '')
    assert _row(env, 1, keep) == before
    assert _row(env, 1, period=other_month) == ('', '')                # база другого месяца — своя
    assert env.one("SELECT COUNT(*) FROM dial_list_lead_batches WHERE department_id = %s", (RCC,)) == batches
    assert env.one("SELECT COUNT(*) FROM dial_list_report_roster WHERE department_id = %s", (RCC,)) == roster
    # Повтор ничего не переписывает, а пустое не затирает известное.
    assert svc.save_driver_info(RCC, {iin(1): ('Jana (Алматы)', A)})["updated"] == 0
    assert svc.save_driver_info(RCC, {iin(1): ('', C)})["updated"] == 1
    assert _row(env, 1) == ('Jana (Алматы)', C)


def test_big_list_goes_in_chunks(hosted, monkeypatch):
    env, svc = hosted, hosted.svc
    monkeypatch.setattr(driver_info, 'WRITE_CHUNK', 2)
    _load(env, *((n, n) for n in range(1, 6)))
    counts = svc.save_driver_info(RCC, {iin(n): (f'Парк {n}', '') for n in range(1, 6)})
    assert (counts["matched"], counts["updated"]) == (5, 5)
    assert [_row(env, n)[0] for n in range(1, 6)] == [f'Парк {n}' for n in range(1, 6)]


def test_another_driver_on_the_number_gets_no_foreign_park(hosted):
    env, svc = hosted, hosted.svc
    _load(env, (1, 1), (2, 2))
    svc.save_driver_info(RCC, {iin(1): ('Jana (Алматы)', A), iin(2): ('iTaxi (Астана)', B)})
    # Тот же водитель ещё раз — парк и ID на месте.
    _load(env, (1, 1))
    assert _row(env, 1) == ('Jana (Алматы)', A)
    # Другой ИИН на номере 1 — парк и ID прежнего стёрты; сосед не задет.
    _load(env, (1, 5))
    assert _row(env, 1, 'iin, park_name, driver_id') == (iin(5), '', '')
    assert _row(env, 2) == ('iTaxi (Астана)', B)
    # Подписавшему ИИН загрузка не меняет — и его парк остаётся его.
    env.q("UPDATE dial_list_leads SET signed_at = CURRENT_TIMESTAMP WHERE phone_norm = '77005550002'")
    _load(env, (2, 6))
    assert _row(env, 2, 'iin, park_name, driver_id') == (iin(2), 'iTaxi (Астана)', B)


def test_phone_sees_park_and_id_in_the_queue_and_in_the_call(hosted):
    env, svc = hosted, hosted.svc
    _load(env, (1, 1), (2, 2), (3, 3))
    svc.save_driver_info(RCC, {iin(1): ('Jana (Алматы)', A)})
    # У второго файла не было — ID из Sapar; о третьем не знаем ничего.
    env.q("UPDATE dial_list_leads SET yandex_driver_ids = %s WHERE phone_norm = '77005550002'", (f'{B}, {C}',))
    items = {i["full_name"]: i for i in svc.issue_next_portion(RCC_OWN, phone_version=PHONE_VERSION)["portion"]["items"]}
    assert items['Водитель 1']["driver"]["label"] == f'Парк: Jana (Алматы) · ID: {A}'
    assert (items['Водитель 1']["driver"]["park"], items['Водитель 1']["driver"]["driver_id"]) == ('Jana (Алматы)', A)
    assert items['Водитель 2']["driver"]["label"] == f'ID: {B}'
    assert "driver" not in items['Водитель 3']
    assert all("phone" not in i for i in items.values())

    svc.start_call(RCC_OWN, items['Водитель 1']["assignment_id"])
    active = svc.get_state(RCC_OWN, phone_version=PHONE_VERSION)["active_attempt"]
    assert (active["full_name"], active["driver"]["park"], active["driver"]["driver_id"]) == (
        'Водитель 1', 'Jana (Алматы)', A)
    assert "phone" not in active


def test_autodial_departments_are_refused(hosted):
    """У «Активации» ID водителя — из её файла и ведёт проверку поездок: этой ручкой его не трогаем."""
    act._enroll_szov(hosted)
    with pytest.raises(dial_service.DialListError) as refused:
        hosted.svc.save_driver_info(act.SZOV, {iin(1): ('Jana (Алматы)', A)})
    assert refused.value.status == 400
