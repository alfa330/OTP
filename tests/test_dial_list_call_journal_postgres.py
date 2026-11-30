# -*- coding: utf-8 -*-
"""Журнал звонков Тез КЦ (задача #469, п. 2) на настоящем PostgreSQL: зеркало звонков Binotel (tez_lead_calls) —
поиск по номеру и по ФИО, фильтры оператора, даты, направления и статуса, номер целиком или хвостом, итог автообзвона
у его звонка, список операторов для фильтра, запись только у разговора.

Запуск: DIAL_LIST_TEST_PORT=<порт локального PostgreSQL> pytest tests/test_dial_list_call_journal_postgres.py"""
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dial_list import call_journal  # noqa: E402
from test_dial_list_tez_postgres import (GUARDED, OPERATOR, OTHER, PORT, env, settle_now)  # noqa: E402,F401

pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (DIAL_LIST_TEST_PORT)')

ALMATY = timezone(timedelta(hours=5))
CALLS_DDL = '''
    CREATE TABLE tez_lead_calls (
        general_call_id VARCHAR(32) PRIMARY KEY,
        phone_norm VARCHAR(16) NOT NULL,
        started_at TIMESTAMP WITH TIME ZONE NOT NULL,
        call_type SMALLINT NOT NULL DEFAULT -1,
        billsec INTEGER NOT NULL DEFAULT 0,
        waitsec INTEGER NOT NULL DEFAULT 0,
        disposition VARCHAR(32) NOT NULL DEFAULT '',
        internal_number VARCHAR(64) NOT NULL DEFAULT '',
        employee_name TEXT NOT NULL DEFAULT '',
        employee_email TEXT NOT NULL DEFAULT '',
        operator_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        is_qualifying BOOLEAN NOT NULL DEFAULT FALSE,
        fetched_at TIMESTAMP NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')
    )
'''


def _at(day, hour):
    return datetime(2026, 11, day, hour, 0, tzinfo=ALMATY)


def _calls(env, rows):
    if not env.one("SELECT to_regclass('tez_lead_calls')")[0]:
        env.q(CALLS_DDL)
    for r in rows:
        env.q("""INSERT INTO tez_lead_calls (general_call_id, phone_norm, started_at, call_type, billsec, waitsec,
                                             disposition, internal_number, employee_name, operator_id)
                 VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""", r)


def _page(env, **kwargs):
    with env.db._get_cursor() as cur:
        return call_journal.list_calls(cur, **kwargs)


def test_journal_finds_by_number_and_name_and_filters(env, settle_now):
    """«Поиск и фильтрация по номеру телефона, оператору, дате»: ОП — по привязке зеркала, ТП — по имени Binotel;
    у звонка автообзвона — итог оператора; оператору Тез номер целиком, руководителю — хвостом."""
    env.enroll()
    env.leads(1)
    # Звонок автообзвона с итогом «Отказ» и комментарием — его generalCallID попадёт и в зеркало.
    nxt = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)["next"]
    call = env.svc.start_call(OPERATOR, nxt["assignment_id"], auto=True, operator_status='active')
    env.finish(call, 'ANSWER', 45)
    env.svc.set_attempt_outcome(OPERATOR, call["attempt_id"], env.outcome('Отказ'), 'дорого, перезвонить в мае')
    gid = env.one("SELECT general_call_id FROM dial_list_attempts WHERE id = %s", (call["attempt_id"],))[0]
    _calls(env, [
        (gid, '77010000001', _at(29, 10), 1, 45, 7, 'ANSWER', '601', 'Ашимова Айгерим', OPERATOR),
        ('g-tp-missed', '77050000002', _at(29, 11), 0, 0, 25, 'CANCEL', '701', 'Иванова Техподдержка', None),
        ('g-tp-talk', '77010000001', _at(30, 9), 0, 30, 5, 'ANSWER', '701', 'Иванова Техподдержка', None),
        ('g-old', '77770000003', datetime(2026, 10, 1, 12, 0, tzinfo=ALMATY), 1, 0, 30, 'NOANSWER', '602',
         'Серикова Сауле', OTHER),
    ])

    page = _page(env, masked=False, with_operators=True)
    assert [i["id"] for i in page["items"]] == ['g-tp-talk', 'g-tp-missed', gid, 'g-old']
    assert page["total"] == 4
    first = page["items"][0]
    assert (first["direction"], first["phone"], first["operator"], first["answered"], first["recording"]) == (
        'in', '+7 701 000 00 01', 'Иванова Техподдержка', True, True)
    missed = page["items"][1]
    assert (missed["answered"], missed["recording"], missed["waitsec"]) == (False, False, 25)
    dialed = page["items"][2]
    assert (dialed["direction"], dialed["operator"], dialed["outcome"]["name"], dialed["outcome"]["comment"]) == (
        'out', 'Ашимова Айгерим', 'Отказ', 'дорого, перезвонить в мае')
    assert 'outcome' not in first
    # Операторы для фильтра — по алфавиту, со звонками за 90 дней; ОП и ТП вместе.
    assert [(o["name"], o["calls"]) for o in page["operators"]] == [
        ('Ашимова Айгерим', 1), ('Иванова Техподдержка', 2), ('Серикова Сауле', 1)]
    assert page["since"] and page["fetched_at"]

    def ids(**kwargs):
        return [i["id"] for i in _page(env, masked=False, **kwargs)["items"]]

    # Номер — любым куском и видом; с 8 — и как с 7.
    assert ids(q='8 701 000 00 01') == ['g-tp-talk', gid]
    assert ids(q='+7 (705) 000-00-02') == ['g-tp-missed']
    assert ids(q='0003') == ['g-old']
    assert ids(q='99') == []                       # две цифры — не номер, и в ФИО их нет
    # ФИО оператора (ТП — по имени Binotel).
    assert ids(q='иванова') == ['g-tp-talk', 'g-tp-missed']
    assert ids(operator='Ашимова Айгерим') == [gid]
    # Даты (по Алматы), направление, статус.
    assert ids(date_from='2026-11-30', date_to='2026-11-30') == ['g-tp-talk']
    assert ids(date_from='2026-11-29', date_to='2026-11-29') == ['g-tp-missed', gid]
    assert ids(date_from='2026-11-30', date_to='2026-11-29') == ['g-tp-talk', 'g-tp-missed', gid]   # перепутали — меняем
    assert ids(direction='out') == [gid, 'g-old']
    assert ids(status='missed') == ['g-tp-missed', 'g-old']
    assert ids(status='answered', direction='in') == ['g-tp-talk']
    # Страницы.
    second = _page(env, masked=False, limit=2, offset=2)
    assert ([i["id"] for i in second["items"]], second["total"]) == ([gid, 'g-old'], 4)
    # Руководителю — хвостом.
    assert _page(env, masked=True, q='0002')["items"][0]["phone"] == '+7 ••• ••• 00 02'
    # Плохие значения — понятный отказ.
    for bad in ({"direction": 'up'}, {"status": 'lost'}, {"date_from": '30.11.2026'}, {"limit": 'много'}):
        with pytest.raises(call_journal.JournalError) as err:
            _page(env, masked=False, **bad)
        assert err.value.status == 400

    # Прямой звонок Тез (с 26.11.2026 — все): у попытки нет generalCallID — итог находится по номеру водителя и времени
    # («Позвонить» — за секунды до начала звонка у Binotel). Входящий с того же номера в то же время итога не берёт.
    requested = env.one("SELECT requested_at FROM dial_list_attempts WHERE id = %s", (call["attempt_id"],))[0]
    env.q("UPDATE dial_list_attempts SET general_call_id = NULL, direct = TRUE WHERE id = %s", (call["attempt_id"],))
    _calls(env, [
        ('g-direct', '77010000001', requested + timedelta(seconds=6), 1, 30, 4, 'ANSWER', '601', 'Ашимова Айгерим',
         OPERATOR),
        ('g-direct-far', '77010000001', requested + timedelta(minutes=10), 1, 30, 4, 'ANSWER', '601', 'Ашимова Айгерим',
         OPERATOR),
        ('g-direct-in', '77010000001', requested + timedelta(seconds=20), 0, 30, 4, 'ANSWER', '701',
         'Иванова Техподдержка', None),
    ])
    by_id = {i["id"]: i for i in _page(env, masked=False, limit=100)["items"]}
    assert (by_id['g-direct']["outcome"]["name"], by_id['g-direct']["outcome"]["comment"]) == (
        'Отказ', 'дорого, перезвонить в мае')
    assert 'outcome' not in by_id['g-direct-far'] and 'outcome' not in by_id['g-direct-in']
    assert 'outcome' not in by_id[gid]   # у прежней записи generalCallID попытки больше нет

    # Запись — только у разговора.
    with env.db._get_cursor() as cur:
        assert call_journal.call_for_recording(cur, 'g-tp-talk') == ('g-tp-talk', 30)
        for bad_id, status in (('g-tp-missed', 404), ('нет-такого', 404), ('', 404), ("x' OR 1=1", 404)):
            with pytest.raises(call_journal.JournalError) as err:
                call_journal.call_for_recording(cur, bad_id)
            assert err.value.status == status
