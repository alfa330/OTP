# -*- coding: utf-8 -*-
"""Режим линий: переключение «после итога» и строка из вкладки другого обзвона на настоящем PostgreSQL.

Владелец 09.12.2026: «Надо всех операторов перевести в режим удаленного кц а то у некоторых в обзвоне СЗоК включен
режим активации водителей и не переводиться на другие режимы». Что было на проде: из вкладки «Провайдер ЭДО» строка
оператора «Активации» на «Удаленный КЦ» не переключалась — сервер молча пропускал оператора чужого обзвона, а сайт
писал «Уже в режиме» (пять таких нажатий подряд); оператора, ушедшего 06.12 без итога разговора, не переключало ничто —
каждый раз «занят». Теперь строку переключают из любой вкладки, а занятого — сам сервер, как только тот освободится.

Окружение — `hosted` из test_dial_list_activation_postgres.py (СЗоВ на линиях удалённого КЦ). Запуск:

    DIAL_LIST_TEST_PORT=55493 python -m pytest tests/test_dial_list_mode_requests_postgres.py

Люди и номера выдуманы.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import test_dial_list_activation_postgres as act  # noqa: E402

pytestmark = act.pytestmark
hosted = act.hosted
SZOV, RCC, RCC_OWN, SZOV_GUEST, GUARDED = act.SZOV, act.RCC, act.RCC_OWN, act.SZOV_GUEST, act.GUARDED
D1, D2 = act.D1, act.D2


def _provider(env):
    """Второй обзвон на тех же линиях — «Провайдер ЭДО» (образец — «Активация»)."""
    return env.svc.create_campaign(SZOV, 'Провайдер ЭДО', check_kind='provider', created_by=1)["department_id"]


def _requests(env):
    return {int(r[0]): (int(r[1]) if r[1] is not None else None)
            for r in env.q("SELECT user_id, department_id FROM dial_list_operator_mode_requests")}


def _outcome(env, department_id, name=None):
    sql = "SELECT id FROM dial_list_outcomes WHERE department_id = %s AND is_active"
    params = [department_id]
    if name:
        sql += " AND name = %s"
        params.append(name)
    return str(env.one(sql + " ORDER BY position LIMIT 1", params)[0])


def _rcc_talk_without_outcome(env):
    """Оператор удалённого КЦ поговорил с водителем 30 с и итога не поставил."""
    act._rcc_driver(env)
    item = env.svc.issue_next_portion(RCC_OWN, phone_version=GUARDED)["portion"]["items"][0]
    return act._talk(env, RCC_OWN, item["assignment_id"])


def test_line_of_another_campaign_goes_home_from_any_tab_and_all_keeps_others(hosted):
    """Прод 09.12: строка оператора «Активации» во вкладке «Провайдера» → «Удаленный КЦ» — раньше ничего, теперь
    переключается; «Всем» вкладки обзвона по-прежнему трогает только своих, а сколько осталось в других — в ответе."""
    env, svc = hosted, hosted.svc
    act._enroll_szov(env)
    unit = _provider(env)
    svc.set_line_modes(RCC, 'activation', user_ids=[RCC_OWN, SZOV_GUEST], unit_id=SZOV, changed_by=1)
    assert svc.line_modes_block(RCC)["unit_modes"] == {str(RCC_OWN): SZOV, str(SZOV_GUEST): SZOV}
    # «Всем на свои линии» из вкладки «Провайдера»: его операторов нет, двое в «Активации» остались — и это видно.
    res = svc.set_line_modes(unit, 'host', all_lines=True, changed_by=1)
    assert (res["changed"], res["skipped"], res["others_kept"]) == (0, [], 2)
    # Строка оператора «Активации» из той же вкладки — переключается.
    res = svc.set_line_modes(unit, 'host', user_ids=[RCC_OWN], changed_by=1)
    assert (res["changed"], res["others_kept"]) == (1, 0)
    assert svc.operator_mode(RCC_OWN) is None
    assert svc.work_operator(RCC_OWN)["department_id"] == RCC
    assert svc.line_modes_block(unit)["unit_modes"] == {str(SZOV_GUEST): SZOV}
    # «Всем в этот обзвон» из вкладки «Провайдера»: тот, кто на своей линии, — да, оператор «Активации» — нет.
    res = svc.set_line_modes(unit, 'activation', all_lines=True, changed_by=1)
    assert (res["changed"], res["others_kept"]) == (1, 1)
    assert svc.line_modes_block(RCC)["unit_modes"] == {str(RCC_OWN): unit, str(SZOV_GUEST): SZOV}
    # Из вкладки удалённого КЦ «Всем» — все, где бы ни были.
    res = svc.set_line_modes(RCC, 'host', all_lines=True, changed_by=1)
    assert (res["changed"], res["others_kept"]) == (2, 0)
    assert svc.line_modes_block(RCC)["unit_modes"] == {}


def test_busy_operator_switches_by_himself_right_after_the_outcome(hosted):
    """Разговор без итога: просьба руководителя ждёт; итог из справочника своего обзвона — и режим тут же новый."""
    env, svc = hosted, hosted.svc
    act._enroll_szov(env)
    attempt = _rcc_talk_without_outcome(env)
    res = svc.set_line_modes(RCC, 'activation', user_ids=[RCC_OWN], changed_by=1)
    assert res["changed"] == 0
    assert res["skipped"] == [{"user_id": RCC_OWN, "name": 'Оператор Удалённого',
                               "reason": svc.MODE_BUSY, "deferred": True}]
    assert res["line_modes"]["requests"] == {str(RCC_OWN): SZOV}
    assert _requests(env) == {RCC_OWN: SZOV}
    # Пока итога нет — телефон в прежнем режиме и итог ему нужен из справочника удалённого КЦ.
    state = svc.get_state(RCC_OWN, phone_version=GUARDED)
    assert (state["profile"], state["pending_outcome"]["attempt_id"]) == ('remote_cc', attempt["attempt_id"])
    assert svc.operator_mode(RCC_OWN) is None
    svc.set_attempt_outcome(RCC_OWN, attempt["attempt_id"], _outcome(env, RCC, 'Отказ РКЦ'))
    assert svc.operator_mode(RCC_OWN) == (SZOV, RCC)
    assert _requests(env) == {}
    assert env.one("SELECT name FROM dial_list_outcomes o JOIN dial_list_attempts t ON t.outcome_id = o.id "
                   "WHERE t.id = %s", (attempt["attempt_id"],)) == ('Отказ РКЦ',)
    env.crm.counts = {D1: 34, D2: 12}
    assert svc.get_state(RCC_OWN, phone_version=GUARDED)["profile"] == 'tez'


def test_operator_who_left_without_outcome_goes_home_when_he_is_back(hosted):
    """Случай 06.12: оператор обзвона поговорил, итог не поставил и вышел. «Всем: Удаленный КЦ» — просьба ждёт его;
    вернулся, поставил итог «Активации» — он на своей линии, его невызванные водители обзвона — в общем списке."""
    env, svc = hosted, hosted.svc
    act._enroll_szov(env)
    svc.set_line_modes(RCC, 'activation', user_ids=[SZOV_GUEST], changed_by=1)
    env.crm.counts = {D1: 34, D2: 12}
    items = svc.issue_next_portion(SZOV_GUEST, phone_version=GUARDED)["portion"]["items"]
    assert len(items) == 2
    attempt = act._talk(env, SZOV_GUEST, items[0]["assignment_id"])
    res = svc.set_line_modes(RCC, 'host', all_lines=True, changed_by=1)
    assert (res["changed"], [s["user_id"] for s in res["skipped"]]) == (0, [SZOV_GUEST])
    assert res["skipped"][0]["deferred"] is True
    assert _requests(env) == {SZOV_GUEST: None}
    # Повторное «Всем» просьбу не плодит и не теряет.
    svc.set_line_modes(RCC, 'host', all_lines=True, changed_by=1)
    assert _requests(env) == {SZOV_GUEST: None}
    # Состояние без итога ничего не меняет; итог «Активации» — переключение и возврат невызванного водителя.
    assert svc.get_state(SZOV_GUEST, phone_version=GUARDED)["profile"] == 'tez'
    assert svc.operator_mode(SZOV_GUEST) == (SZOV, RCC)
    svc.set_attempt_outcome(SZOV_GUEST, attempt["attempt_id"], _outcome(env, SZOV, 'Работает в другом парке'))
    assert svc.operator_mode(SZOV_GUEST) is None
    assert _requests(env) == {}
    assert env.one("SELECT COUNT(*) FROM dial_list_assignments a JOIN dial_list_leads l ON l.id = a.lead_id "
                   "WHERE l.department_id = %s AND a.state = 'issued'", (SZOV,)) == (0,)
    assert svc.get_state(SZOV_GUEST, phone_version=GUARDED)["profile"] == 'remote_cc'


def test_call_without_outcome_switches_on_the_next_phone_request(hosted):
    """Звонок идёт — просьба ждёт; водитель не ответил (итог не нужен) — переключение со следующим запросом телефона."""
    env, svc = hosted, hosted.svc
    act._enroll_szov(env)
    act._rcc_driver(env)
    item = svc.issue_next_portion(RCC_OWN, phone_version=GUARDED)["portion"]["items"][0]
    call = svc.start_call(RCC_OWN, item["assignment_id"], operator_status='outbound')
    svc.phone_event(RCC_OWN, call["attempt_id"], 'ringing', phone_version=GUARDED)
    assert svc.set_line_modes(RCC, 'activation', user_ids=[RCC_OWN], changed_by=1)["changed"] == 0
    assert _requests(env) == {RCC_OWN: SZOV}
    svc.phone_event(RCC_OWN, call["attempt_id"], 'answered', phone_version=GUARDED)
    svc.phone_event(RCC_OWN, call["attempt_id"], 'ended', by_operator=False, leg_sec=25, talk_detected=False,
                    phone_version=GUARDED)
    env.binotel.live[call["general_call_id"]] = {"disposition": 'NOANSWER', "billsec": 0, "waitsec": 25}
    env.poll_now()
    state = svc.get_state(RCC_OWN, phone_version=GUARDED)
    # Финал пришёл этим же опросом: в нём ещё прежний режим, следующий запрос — уже новый.
    assert env.one("SELECT state FROM dial_list_attempts WHERE id = %s", (call["attempt_id"],)) == ('finished',)
    if state["profile"] == 'remote_cc':
        state = svc.get_state(RCC_OWN, phone_version=GUARDED)
    assert state["profile"] == 'tez'
    assert svc.operator_mode(RCC_OWN) == (SZOV, RCC)
    assert _requests(env) == {}


def test_new_decision_replaces_or_drops_the_waiting_request(hosted):
    """Просьба одна на оператора: новое решение руководителя её заменяет («уже там» — снимает); обзвон в архиве,
    посадка на линию и «все на свои линии» из вкладки обзвона снимают просьбы в него."""
    env, svc = hosted, hosted.svc
    act._enroll_szov(env)
    unit = _provider(env)
    attempt = _rcc_talk_without_outcome(env)
    svc.set_line_modes(RCC, 'activation', user_ids=[RCC_OWN], unit_id=unit, changed_by=1)
    assert _requests(env) == {RCC_OWN: unit}
    svc.set_line_modes(RCC, 'activation', user_ids=[RCC_OWN], unit_id=SZOV, changed_by=7)
    assert _requests(env) == {RCC_OWN: SZOV}
    assert env.one("SELECT set_by FROM dial_list_operator_mode_requests WHERE user_id = %s", (RCC_OWN,)) == (7,)
    # «Оставить на своей линии» — он и так там: просьба снята, итог ничего не переключает.
    res = svc.set_line_modes(RCC, 'host', user_ids=[RCC_OWN], changed_by=1)
    assert (res["changed"], res["skipped"]) == (0, [])
    assert _requests(env) == {}
    # «Все на свои линии» из вкладки «Провайдера» снимает просьбы В него.
    svc.set_line_modes(RCC, 'activation', user_ids=[RCC_OWN], unit_id=unit, changed_by=1)
    assert _requests(env) == {RCC_OWN: unit}
    svc.set_line_modes(unit, 'host', all_lines=True, changed_by=1)
    assert _requests(env) == {}
    # Обзвон, куда просили, ушёл в архив до итога — просьба снимается, оператор остаётся на своей линии.
    svc.set_line_modes(RCC, 'activation', user_ids=[RCC_OWN], unit_id=unit, changed_by=1)
    svc.update_campaign(unit, archived=True, changed_by=1)
    svc.set_attempt_outcome(RCC_OWN, attempt["attempt_id"], _outcome(env, RCC, 'Отказ РКЦ'))
    assert svc.operator_mode(RCC_OWN) is None
    assert _requests(env) == {}


def test_reseat_keeps_the_request_of_a_busy_operator_and_drops_a_free_ones(hosted):
    """Посадка и снятие режим снимают (как было), а у того, кто должен итог, не трогают ни режим, ни просьбу «после
    итога» — итог её исполнит; у свободного снимают и просьбу."""
    env, svc = hosted, hosted.svc
    act._enroll_szov(env)
    svc.set_line_modes(RCC, 'activation', user_ids=[SZOV_GUEST], changed_by=1)
    env.crm.counts = {D1: 34, D2: 12}
    item = svc.issue_next_portion(SZOV_GUEST, phone_version=GUARDED)["portion"]["items"][0]
    attempt = act._talk(env, SZOV_GUEST, item["assignment_id"])
    svc.set_line_modes(RCC, 'host', user_ids=[SZOV_GUEST], changed_by=1)
    svc.release_line(RCC, SZOV_GUEST, changed_by=1, seat_anyone=True)
    svc._binotel_employees = lambda dep: [{"endpointData": {"internalNumber": '903', "login": 'l903',
                                                            "password": 'p'}}]
    svc.assign_line(RCC, SZOV_GUEST, '903', changed_by=1, seat_anyone=True)
    assert (svc.operator_mode(SZOV_GUEST), _requests(env)) == ((SZOV, RCC), {SZOV_GUEST: None})
    svc.set_attempt_outcome(SZOV_GUEST, attempt["attempt_id"], _outcome(env, SZOV, 'Работает в другом парке'))
    assert (svc.operator_mode(SZOV_GUEST), _requests(env)) == (None, {})
    # Свободный в обзвоне с просьбой (как от прежней линии): снятие убирает и режим, и просьбу.
    svc.set_line_modes(RCC, 'activation', user_ids=[SZOV_GUEST], changed_by=1)
    env.q("INSERT INTO dial_list_operator_mode_requests (user_id, department_id, host_department_id) "
          "VALUES (%s, NULL, %s)", (SZOV_GUEST, RCC))
    svc.release_line(RCC, SZOV_GUEST, changed_by=1, seat_anyone=True)
    assert (svc.operator_mode(SZOV_GUEST), _requests(env)) == (None, {})


def test_lines_tab_shows_where_the_busy_operator_will_go(hosted):
    """Вкладка «Линии»: у строки занятого — mode_request {unit_id} (обзвон или None — своя линия)."""
    env, svc = hosted, hosted.svc
    act._enroll_szov(env)
    _rcc_talk_without_outcome(env)
    svc.set_line_modes(RCC, 'activation', user_ids=[RCC_OWN], changed_by=1)
    block = svc.line_modes_block(RCC)
    assert block["requests"] == {str(RCC_OWN): SZOV}
    assert svc.line_modes_block(SZOV)["requests"] == {str(RCC_OWN): SZOV}
    routes = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'dial_list', 'routes.py'),
                  encoding='utf-8').read()
    assert 'line["mode_request"] = ({"unit_id": requests[str(holder["id"])]}' in routes
