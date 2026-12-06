# -*- coding: utf-8 -*-
"""Обзвоны «Обзвона СЗоК» на настоящем PostgreSQL (владелец 05.12.2026: «должна быть возможность создавать новые
обзвоны и выбрать цель без создания нового отдела вообще… легко туда подключать операторов»; «быстро создавать новые
обзвоны с изменением деталей проверки»; цель «Провайдера» — «перешёл на Sapar»; у «Активации» — «только поездки»).

Что проверяется: «Активация» СЗоВ — первый обзвон своего отдела; новый обзвон заводится без строки в departments —
настройки, линии и итоги с вкладками и типами берёт у образца, своя база, свой список в разделе; операторы на линиях
удалённого КЦ переходят между обзвонами (водители прежнего — в общий список), «все в обзвон» из вкладки обзвона чужих
не забирает; проверка «провайдер» — цель у целевого провайдера, успешка по правилу цели только при увиденном переходе,
поездки у такого обзвона не спрашиваются; у «поездок» — провайдер не спрашивается и успешки за Sapar нет; строка
водителя в телефоне — проверка своего обзвона; проверку меняют, пока водителей нет; названия, архив.

Окружение — `hosted` из test_dial_list_activation_postgres.py (СЗоВ на линиях удалённого КЦ). Запуск:

    DIAL_LIST_TEST_PORT=55493 python -m pytest tests/test_dial_list_campaigns_postgres.py

Люди и номера выдуманы.
"""
import os
import sys
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import test_dial_list_activation_postgres as act  # noqa: E402
from dial_list import activation  # noqa: E402
from dial_list import service as dial_service  # noqa: E402

pytestmark = act.pytestmark
hosted = act.hosted
SZOV, RCC, RCC_OWN, SZOV_GUEST, GUARDED = act.SZOV, act.RCC, act.RCC_OWN, act.SZOV_GUEST, act.GUARDED
D1, D2, D3, D4 = act.D1, act.D2, act.D3, act.D4


def _provider(env, **values):
    """Обзвон «Провайдер» СЗоВ (образец — «Активация»)."""
    return env.svc.create_campaign(SZOV, values.pop("name", 'Провайдер'), check_kind='provider', created_by=1,
                                   **values)["department_id"]


def _upload(env, unit, rows, name='база.xlsx'):
    spec = activation.check_spec(env.svc.department_settings(unit))
    parsed, extras, file_counts = activation.parse_activation_file(act._xlsx(rows), '.xlsx', check=spec)
    counts = env.svc.import_leads(unit, 1, name, parsed, require_iin=False, keep_iin=True, extras=extras)
    return counts, file_counts


def _lead(env, unit, driver_id):
    return str(env.one("SELECT id FROM dial_list_leads WHERE department_id = %s AND driver_id = %s",
                       (unit, driver_id))[0])


def _units(env):
    return [(u["department_id"], u["department_name"], u["check_kind"])
            for u in env.svc.list_departments(None, profile='activation')]


def test_activation_is_the_first_campaign_and_a_new_one_lives_without_a_department(hosted):
    env = hosted
    act._enroll_szov(env)
    assert _units(env) == [(SZOV, 'Активация', 'trips')]
    env.svc.save_department_settings(SZOV, {"portion_size": 7, "retry_schedule_min": [30, 90]}, changed_by=1)
    unit = _provider(env)
    assert unit >= 1_000_000
    assert env.one("SELECT COUNT(*) FROM departments WHERE id = %s", (unit,)) == (0,)
    assert _units(env) == [(SZOV, 'Активация', 'trips'), (unit, 'Провайдер', 'provider')]
    # Настройки и итоги — как у образца; проверка — своя; режим выключен (операторов подключают режимом линии).
    own, base = env.svc.department_settings(unit), env.svc.department_settings(SZOV)
    for key in ("host_department_id", "portion_size", "retry_schedule_min", "binotel_company", "auto_dial",
                "outcome_groups", "caller_id_for_employee"):
        assert own[key] == base[key], key
    assert (own["profile"], own["check_kind"], own["target_provider"], own["enabled"]) == (
        'activation', 'provider', 'Sapar', False)
    outcomes = env.q("SELECT name, group_key, requeue, due_kind FROM dial_list_outcomes WHERE department_id = %s "
                     "ORDER BY position, name", (unit,))
    assert outcomes and outcomes == env.q("SELECT name, group_key, requeue, due_kind FROM dial_list_outcomes "
                                          "WHERE department_id = %s AND is_active ORDER BY position, name", (SZOV,))
    # Своя база: тот же водитель — отдельно в каждом обзвоне; у «провайдера» уже на Sapar по файлу — не грузится.
    counts, file_counts = _upload(env, unit, [act._row(D1, '77001110001', 34, 'Бумажный документооборот'),
                                              act._row(D3, '77001110003', 70, 'Sapar'),
                                              act._row(D4, '77001110004', 80, '')])
    assert (counts["rows_new"], file_counts["rows_goal_reached"]) == (2, 1)
    assert env.one("SELECT COUNT(*) FROM dial_list_leads WHERE driver_id = %s", (D1,)) == (2,)
    summary = env.svc.leads_summary(unit)
    assert (summary["check_kind"], summary["target_provider"], summary["total"]) == ('provider', 'Sapar', 2)
    # Зона руководителя отдела — и его обзвоны.
    assert {u["department_id"] for u in env.svc.list_departments([SZOV])} == {SZOV, unit}


def test_operators_move_between_campaigns_on_the_same_lines(hosted):
    env = hosted
    svc = env.svc
    act._enroll_szov(env)
    unit = _provider(env)
    _upload(env, unit, [act._row(D3, '77001110003', 5, 'Payda'), act._row(D4, '77001110004', 6, 'Payda')])
    # Из вкладки линий удалённого КЦ обзвонов два — без выбора обзвона не переключаем.
    assert env.refused(svc.set_line_modes, RCC, 'activation', user_ids=[RCC_OWN])[:2] == (
        'Выберите обзвон, в который переключить линии', 400)
    res = svc.set_line_modes(RCC, 'activation', user_ids=[RCC_OWN], unit_id=unit, changed_by=1)
    assert (res["changed"], res["unit_id"]) == (1, unit)
    assert svc.work_operator(RCC_OWN)["department_id"] == unit
    assert [u["id"] for u in svc.department_users(unit)] == [RCC_OWN]
    # «Все в «Активацию»» из её вкладки забирает тех, кто на своей линии, а оператора «Провайдера» — нет.
    res = svc.set_line_modes(SZOV, 'activation', all_lines=True, changed_by=1)
    assert res["changed"] == 1
    assert (svc.work_operator(SZOV_GUEST)["department_id"], svc.work_operator(RCC_OWN)["department_id"]) == (
        SZOV, unit)
    block = svc.line_modes_block(RCC)
    assert ([u["id"] for u in block["units"]], block["unit_modes"]) == (
        [SZOV, unit], {str(RCC_OWN): unit, str(SZOV_GUEST): SZOV})
    assert set(block["modes"]) == {str(RCC_OWN), str(SZOV_GUEST)}
    tab = svc.line_modes_block(unit)
    assert (tab["hosted"], tab["container"]["name"], tab["modes"]) == (True, 'Провайдер', {str(RCC_OWN): 'activation'})
    # В обзвоне «другая сторона» — линия и остальные обзвоны этих линий: их водителей телефон не показывает.
    with env.db._get_cursor() as cur:
        assert svc._other_mode_departments(cur, svc.operator_context(RCC_OWN)) == sorted([RCC, SZOV])
    # Переход в другой обзвон — водители прежнего, которым не звонили, снова в его общем списке. Водителей
    # «провайдера» выдают после карточки Fleet (06.12.2026).
    env.crm.counts = {D3: 5, D4: 6}
    env.q("UPDATE dial_list_leads SET fleet_park_id = %s WHERE department_id = %s", (act.PARK, unit))
    env.fleet.providers = {D3: ('Payda', True), D4: ('Payda', True)}
    svc.activation_checker.run(reason='тест')
    items = svc.issue_next_portion(RCC_OWN, phone_version=GUARDED)["portion"]["items"]
    assert len(items) == 2
    res = svc.set_line_modes(RCC, 'activation', user_ids=[RCC_OWN], unit_id=SZOV, changed_by=1)
    assert (res["changed"], res["released_rows"]) == (1, 2)
    assert env.one("SELECT COUNT(*) FROM dial_list_assignments a JOIN dial_list_leads l ON l.id = a.lead_id "
                   "WHERE l.department_id = %s AND a.state = 'issued'", (unit,)) == (0,)
    # «Все на свою линию» из вкладки «Провайдера» — только его операторы (их уже нет).
    assert svc.set_line_modes(unit, 'host', all_lines=True, changed_by=1)["changed"] == 0
    assert svc.set_line_modes(RCC, 'host', all_lines=True, changed_by=1)["changed"] == 2


def test_provider_campaign_goal_and_success_trips_campaign_without_sapar(hosted):
    env = hosted
    svc = env.svc
    act._enroll_szov(env)
    unit = _provider(env)
    _upload(env, unit, [act._row(D1, '77001110001', 34, 'Бумажный документооборот'),
                        act._row(D3, '77001110003', 12, '')])
    env.q("UPDATE dial_list_leads SET fleet_park_id = %s WHERE department_id = %s", (act.PARK, unit))
    svc.set_line_modes(RCC, 'activation', user_ids=[RCC_OWN], unit_id=unit, changed_by=1)
    # Без карточки Fleet водителя не выдают (владелец 06.12.2026: «у водителя уже нужный провайдер он все равно
    # попадает в список… Им уже не нужно звонить»): провайдер из файла бывает старым.
    assert env.refused(svc.issue_next_portion, RCC_OWN, phone_version=GUARDED)[:2] == (
        'Список пуст: водителей для обзвона сейчас нет', 404)
    assert svc.leads_summary(unit)["provider_waiting"] == 2
    # Карточка: D1 — «Бумажный», D3 — уже на Sapar (цель при первой проверке: перехода не видели, успешки нет, и
    # оператору его не выдают).
    env.fleet.providers = {D1: ('Бумажный документооборот', True), D3: ('Sapar', True)}
    first = svc.activation_checker.run(reason='тест')
    assert (first["provider_checked"], first["reached"]) == (2, 1)
    assert svc.leads_summary(unit)["provider_waiting"] == 0
    state = svc.issue_next_portion(RCC_OWN, phone_version=GUARDED)
    labels = {i["driver"]["driver_id"]: i["driver"]["label"] for i in state["portion"]["items"]}
    assert list(labels) == [D1]
    assert labels[D1].startswith('ЭДО: Бумажный · Парк: Jana (Алматы)')
    item = state["portion"]["items"][0]
    env.fleet.asked.clear()
    act._talk_with_outcome(env, RCC_OWN, item["assignment_id"], unit, 'Отказ')
    # Перед звонком карточку не спрашивали снова: она свежая.
    assert env.fleet.asked == []
    # Через 16 минут после разговора — снова карточка (очередь «говорили после проверки»): D1 перешёл.
    env.fleet.providers = {D1: ('Sapar', True)}
    later = dial_service._utcnow() + timedelta(minutes=16)
    summary = svc.activation_checker.run(reason='тест', now=later)
    assert summary["reached"] == 1
    l1, l3 = _lead(env, unit, D1), _lead(env, unit, D3)
    rows = {r[0]: r[1:] for r in env.q(
        "SELECT id::text, sign_status, signed_at IS NOT NULL, success_operator_id, signed_at <= created_at "
        "FROM dial_list_leads WHERE department_id = %s", (unit,))}
    assert rows[l1] == ('provider', True, RCC_OWN, False)
    assert rows[l3] == ('provider', True, None, True)
    # Поездок у «провайдера» не спрашивали (D3 — только в нём; D1 есть и в «Активации», её поездки спрашивают);
    # строки дошедших сняты со списка.
    assert all(D3 not in a[1] for a in env.crm.asked if a[0] == 'orders')
    assert env.one("SELECT COUNT(*) FROM dial_list_assignments a JOIN dial_list_leads l ON l.id = a.lead_id "
                   "WHERE l.department_id = %s AND a.state = 'issued'", (unit,)) == (0,)
    journal = svc.leads_journal(unit)
    assert {i["stage_label"] for i in journal["items"]} == {'Перешёл на Sapar'}
    assert journal["items"][0]["activation"]["check_kind"] == 'provider'
    # «Активация» (поездки): Fleet не спрашивают, успешки за Sapar нет, цель — поездки.
    env.fleet.asked.clear()
    env.crm.counts = {D1: 34, D2: 55}
    svc.activation_checker.run(reason='тест')
    assert env.fleet.asked == []
    assert env.one("SELECT sign_status FROM dial_list_leads WHERE department_id = %s AND driver_id = %s",
                   (SZOV, D2)) == ('trips',)
    assert env.one("SELECT COUNT(*) FROM dial_list_leads WHERE department_id = %s AND sapar_attempt_id IS NOT NULL",
                   (SZOV,)) == (0,)
    with svc.db._get_cursor() as cur:
        cur.execute("UPDATE dial_list_operator_modes SET department_id = %s WHERE user_id = %s", (SZOV, RCC_OWN))
    state = svc.issue_next_portion(RCC_OWN, phone_version=GUARDED)
    assert [i["driver"]["label"].split(' · ')[0] for i in state["portion"]["items"]] == ['34 из 50 поездок']


def test_check_changes_only_without_drivers_names_and_archive(hosted):
    env = hosted
    svc = env.svc
    act._enroll_szov(env)
    unit = _provider(env)
    # Пустой обзвон — проверку можно поменять; с водителями — нет.
    svc.save_department_settings(unit, {"target_provider": ' payda '}, changed_by=1)
    assert svc.department_settings(unit)["target_provider"] == 'payda'
    svc.save_department_settings(unit, {"target_provider": 'sapar'}, changed_by=1)
    assert svc.department_settings(unit)["target_provider"] == 'Sapar'
    _upload(env, unit, [act._row(D1, '77001110001', 34, 'Бумажный документооборот')])
    assert env.refused(svc.save_department_settings, unit, {"check_kind": 'trips'}, changed_by=1)[1] == 409
    assert env.refused(svc.save_department_settings, unit, {"target_provider": 'Payda'}, changed_by=1)[1] == 409
    # Цель по поездкам и прочее — меняются как раньше; та же проверка — не изменение.
    svc.save_department_settings(unit, {"portion_size": 9, "check_kind": 'provider', "target_provider": 'SAPAR'},
                                 changed_by=1)
    assert env.refused(svc.save_department_settings, unit, {"check_kind": 'nope'}, changed_by=1)[1] == 400
    # Названия — уникальны в отделе; неверная проверка и цель — отказ; отдел без обзвонов — отказ.
    assert env.refused(svc.create_campaign, SZOV, ' провайдер ', check_kind='provider')[1] == 409
    assert env.refused(svc.create_campaign, SZOV, 'X', check_kind='calls')[1] == 400
    assert env.refused(svc.create_campaign, SZOV, 'X', check_kind='trips', trips_goal=0)[1] == 400
    assert env.refused(svc.create_campaign, SZOV, '   ')[1] == 400
    assert env.refused(svc.create_campaign, RCC, 'X')[1] == 409
    trips = svc.create_campaign(SZOV, 'Активация 30', check_kind='trips', trips_goal=30, template_id=SZOV)
    assert (trips["check_kind"], trips["trips_goal"]) == ('trips', 30)
    svc.update_campaign(unit, name='Перевод на Sapar', changed_by=1)
    assert [n for _i, n, _k in _units(env)] == ['Активация', 'Перевод на Sapar', 'Активация 30']
    # В архив — только без операторов; архивный не в разделе и не в линиях; вернуть можно.
    svc.set_line_modes(RCC, 'activation', user_ids=[RCC_OWN], unit_id=unit, changed_by=1)
    assert env.refused(svc.update_campaign, unit, archived=True)[1] == 409
    svc.set_line_modes(RCC, 'host', user_ids=[RCC_OWN], changed_by=1)
    svc.update_campaign(unit, archived=True, changed_by=1)
    assert unit not in [i for i, _n, _k in _units(env)]
    assert unit not in [u["id"] for u in svc.line_modes_block(RCC)["units"]]
    svc.update_campaign(unit, archived=False, changed_by=1)
    assert unit in [i for i, _n, _k in _units(env)]


def test_manager_button_refreshes_only_the_check_of_the_campaign(hosted):
    env = hosted
    svc = env.svc
    act._enroll_szov(env)
    unit = _provider(env)
    _upload(env, unit, [act._row(D1, '77001110001', 34, 'Бумажный документооборот')])
    lead = _lead(env, unit, D1)
    assert env.refused(svc.check_lead_activation, lead, 'trips')[1] == 409
    env.q("UPDATE dial_list_leads SET fleet_park_id = %s WHERE id = %s", (act.PARK, lead))
    env.fleet.providers = {D1: ('Payda', True)}
    card = svc.check_lead_activation(lead, '')
    assert (card["activation"]["provider"], card["activation"]["on_target"]) == ('Payda', False)
    assert not [a for a in env.crm.asked if a[0] in ('orders', 'driver')]
    trips_lead = _lead(env, SZOV, D1)
    assert env.refused(svc.check_lead_activation, trips_lead, 'provider')[1] == 409
    env.crm.cards = {D1: {"park_id": act.PARK, "total": 40}}
    svc.check_lead_activation(trips_lead, '')
    assert env.fleet.asked == [(act.PARK, D1)]


def test_detection_time_is_the_goal_moment_only_after_a_seen_switch(hosted):
    """Цель «провайдера» при первой проверке, застающей целевого провайдера, ставится на момент загрузки: разговор после
    загрузки и до проверки успешкой не становится — переход не видели."""
    env = hosted
    svc = env.svc
    act._enroll_szov(env)
    unit = _provider(env)
    _upload(env, unit, [act._row(D3, '77001110003', 12, '')])
    lead = _lead(env, unit, D3)
    env.q("UPDATE dial_list_leads SET created_at = now() - interval '2 hours', fleet_park_id = %s WHERE id = %s",
          (act.PARK, lead))
    env.fleet.providers = {D3: ('Sapar', True)}
    svc.activation_checker.run(reason='тест')
    signed, created = env.one("SELECT signed_at, created_at FROM dial_list_leads WHERE id = %s", (lead,))
    assert signed == created and signed < dial_service._utcnow() - timedelta(hours=1)
