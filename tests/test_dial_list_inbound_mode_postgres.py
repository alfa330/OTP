# -*- coding: utf-8 -*-
"""Режим «Вход» на линии удалённого КЦ — на настоящем PostgreSQL.

Владелец 18.12.2026: «У тех, кто на удалённом КЦ, надо сделать переключение режимов, чтобы они на линии могли принимать
вход». Линия обзвона остаётся за человеком, а телефон работает на АТС его отдела (СЗоВ — FreePBX). Переключает сам
сотрудник из меню статуса телефона или руководитель во вкладке «Линии».

Окружение — `hosted` из test_dial_list_activation_postgres.py (СЗоВ на линиях удалённого КЦ). Запуск:

    DIAL_LIST_TEST_PORT=55493 python -m pytest tests/test_dial_list_inbound_mode_postgres.py

Люди и номера выдуманы.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import test_dial_list_activation_postgres as act  # noqa: E402
from dial_list import service as dial_service  # noqa: E402

pytestmark = act.pytestmark
hosted = act.hosted
SZOV, RCC, RCC_OWN, SZOV_GUEST = act.SZOV, act.RCC, act.RCC_OWN, act.SZOV_GUEST
NEW_PHONE, OLD_PHONE = '3.22.83', '3.22.82'


@pytest.fixture
def station(hosted):
    """У СЗоВ своя АТС и номер сотрудника на ней; телефоны, которым сменили АТС, — в env.moved."""
    act._enroll_szov(hosted)
    hosted.q("UPDATE sip_department_config SET sip_server = '10.0.0.5' WHERE department_id = %s", (SZOV,))
    hosted.q("UPDATE users SET sip_number = '955' WHERE id = %s", (SZOV_GUEST,))
    hosted.moved = []
    hosted.svc.on_station_changed = lambda user_id, by: hosted.moved.append((user_id, by)) or 'station'
    return hosted


def test_supervisor_turns_inbound_on_and_the_seat_stays(station):
    svc = station.svc
    block = svc.line_modes_block(RCC)
    assert block["inbound"] == {"name": 'Вход', "users": [], "ready": {str(SZOV_GUEST): '955'}}
    result = svc.set_line_modes(RCC, 'inbound', user_ids=[SZOV_GUEST], changed_by=1)
    assert (result["mode"], result["changed"], result["skipped"], result["station_changed"]) == (
        'inbound', 1, [], [SZOV_GUEST])
    assert result["line_modes"]["inbound"]["users"] == [SZOV_GUEST]
    # Телефон и обзвон его больше не видят на линии — он работает на АТС своего отдела…
    assert svc.line_member(SZOV_GUEST) is None
    assert svc.work_operator(SZOV_GUEST)["department_provider"] == 'asterisk'
    assert svc.work_operator(SZOV_GUEST)["sip_number"] == '955'
    # …а линия по-прежнему его: занять её другому нельзя, в списке линий он на месте.
    seat = svc.line_member(SZOV_GUEST, seat=True)
    assert (seat["internal_number"], seat["inbound"]) == ('902', True)
    assert [u["sip_number"] for u in svc.department_users(RCC) if u["id"] == SZOV_GUEST] == ['902']
    back = svc.set_line_modes(RCC, 'host', user_ids=[SZOV_GUEST], changed_by=1)
    assert (back["changed"], back["station_changed"]) == (1, [SZOV_GUEST])
    assert svc.line_member(SZOV_GUEST)["internal_number"] == '902'


def test_inbound_is_only_for_those_with_a_number_on_their_own_station(station):
    svc = station.svc
    result = svc.set_line_modes(RCC, 'inbound', user_ids=[RCC_OWN, SZOV_GUEST], changed_by=1)
    assert result["changed"] == 1
    assert [(s["user_id"], s["deferred"]) for s in result["skipped"]] == [(RCC_OWN, False)]
    svc.set_line_modes(RCC, 'host', all_lines=True, changed_by=1)
    everyone = svc.set_line_modes(RCC, 'inbound', all_lines=True, changed_by=1)
    assert (everyone["changed"], everyone["skipped"]) == (1, [])
    # Сервер отдела убрали — принимать вход негде.
    station.q("UPDATE sip_department_config SET sip_server = '' WHERE department_id = %s", (SZOV,))
    assert svc.line_modes_block(RCC)["inbound"]["ready"] == {}


def test_phone_shows_the_switch_in_both_modes_and_comes_back_to_its_campaign(station):
    """Сотрудник сам: «Удалённый КЦ» в меню статуса. Уходил из обзвона «Активации» — в него и вернулся."""
    svc = station.svc
    svc.set_line_modes(RCC, 'activation', user_ids=[SZOV_GUEST], unit_id=SZOV, changed_by=1)
    assert svc.phone_settings(SZOV_GUEST, phone_version=NEW_PHONE)["switchable"] is True
    block = svc.set_phone_mode(SZOV_GUEST, 'phone', phone_version=NEW_PHONE)
    assert block == {"enabled": False, "switchable": True, "station_changed": True}
    assert svc.phone_settings(SZOV_GUEST, phone_version=NEW_PHONE) == {"enabled": False, "switchable": True}
    assert svc.line_modes_block(RCC)["inbound"]["users"] == [SZOV_GUEST]
    # Повторное нажатие ничего не ломает: обзвон, в который возвращаться, не забыт.
    svc.set_phone_mode(SZOV_GUEST, 'phone', phone_version=NEW_PHONE)
    block = svc.set_phone_mode(SZOV_GUEST, 'remote_cc', phone_version=NEW_PHONE)
    assert (block["enabled"], block["switchable"], block["station_changed"], block["goal"]) == (
        True, True, True, 'activation')
    assert svc.operator_mode(SZOV_GUEST) == (SZOV, RCC)


def test_old_phone_has_no_switch_of_its_own(station):
    """Прежний телефон между АТС не переходит: пункта в меню нет, ручка отвечает отказом."""
    svc = station.svc
    for version in (OLD_PHONE, None, 'x'):
        assert svc.phone_settings(SZOV_GUEST, phone_version=version)["switchable"] is False
    with pytest.raises(dial_service.DialListError):
        svc.set_phone_mode(SZOV_GUEST, 'phone', phone_version=OLD_PHONE)
    assert svc.line_member(SZOV_GUEST) is not None
    svc.set_line_modes(RCC, 'inbound', user_ids=[SZOV_GUEST], changed_by=1)
    assert svc.phone_settings(SZOV_GUEST, phone_version=OLD_PHONE) == {"enabled": False}


def test_busy_operator_goes_to_inbound_after_the_outcome_and_the_phone_is_told(station):
    svc = station.svc
    svc.set_line_modes(RCC, 'activation', user_ids=[SZOV_GUEST], unit_id=SZOV, changed_by=1)
    item = svc.issue_next_portion(SZOV_GUEST, phone_version=act.GUARDED)["portion"]["items"][0]
    attempt = act._talk(station, SZOV_GUEST, item["assignment_id"])
    result = svc.set_line_modes(RCC, 'inbound', user_ids=[SZOV_GUEST], changed_by=7)
    assert (result["changed"], [s["deferred"] for s in result["skipped"]], result["station_changed"]) == (0, [True], [])
    assert svc.line_modes_block(RCC)["requests"] == {str(SZOV_GUEST): 0}
    with pytest.raises(dial_service.DialListError) as refused:
        svc.set_phone_mode(SZOV_GUEST, 'phone', phone_version=NEW_PHONE)
    assert refused.value.status == 409
    outcome = str(station.one("SELECT id FROM dial_list_outcomes WHERE department_id = %s ORDER BY position LIMIT 1", (SZOV,))[0])
    svc.set_attempt_outcome(SZOV_GUEST, attempt["attempt_id"], outcome)
    assert station.moved == [(SZOV_GUEST, 7)]
    assert svc.line_modes_block(RCC)["inbound"]["users"] == [SZOV_GUEST]
    assert svc.line_modes_block(RCC)["requests"] == {}


def test_release_and_reseat_start_from_the_line(station):
    svc = station.svc
    svc.set_line_modes(RCC, 'inbound', user_ids=[SZOV_GUEST], changed_by=1)
    svc.release_line(RCC, SZOV_GUEST, changed_by=1, seat_anyone=True)
    assert svc.line_member(SZOV_GUEST, seat=True) is None
    svc._binotel_employees = lambda dep: [{"endpointData": {"internalNumber": '903', "login": 'l903', "password": 'p'}}]
    svc.assign_line(RCC, SZOV_GUEST, '903', changed_by=1, seat_anyone=True)
    assert svc.line_member(SZOV_GUEST)["internal_number"] == '903'


def test_inbound_works_without_any_campaign_on_the_lines(hosted):
    """Обзвонов на линиях нет — режим «Вход» всё равно есть кому включить."""
    svc = hosted.svc
    assert svc.line_modes_block(RCC) is None
    hosted.q("UPDATE sip_department_config SET sip_server = '10.0.0.5' WHERE department_id = %s", (SZOV,))
    hosted.q("UPDATE users SET sip_number = '955' WHERE id = %s", (SZOV_GUEST,))
    assert svc.line_modes_block(RCC)["units"] == []
    assert svc.set_line_modes(RCC, 'inbound', all_lines=True, changed_by=1)["changed"] == 1
    assert svc.set_line_modes(RCC, 'host', all_lines=True, changed_by=1)["station_changed"] == [SZOV_GUEST]
