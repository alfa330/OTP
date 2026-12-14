# -*- coding: utf-8 -*-
"""«Сбросить список» на настоящем PostgreSQL (владелец, 04.12.2026: «я подключил им декабрь, но список всё ещё
ноябрьский отображается, надо добавить возможность сбросить операторам их текущий список»).

Что проверяется: у автообзвона (Тез, «Активация») выданное до смены месяца остаётся у оператора и держит «Ещё» — сброс
возвращает водителей в общий список, и следующая пачка идёт из нового месяца; выданное до отметки файла «в работу» —
так же; не звонили — строки нет вовсе, звонили — строка закрыта без результата, а история звонков цела; строка, звонок
по которой идёт, остаётся у оператора; у удалённого КЦ сброс не трогает строк прошлых баз (телефон их и так не
показывает); «у кого сколько на руках» — то же, что сбросится; «всем» и проверка входа.

Окружение — как у test_dial_list_batch_focus_postgres.py. Запуск:

    DIAL_LIST_TEST_PORT=55493 python -m pytest tests/test_dial_list_reset_lists_postgres.py

Люди и номера выдуманы.
"""
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import test_dial_list_batch_focus_postgres as base  # noqa: E402

pytestmark = base.pytestmark
RCC, TEZ, RCC_OP, TEZ_OP, TEZ_OTHER, GUARDED = (base.RCC, base.TEZ, base.RCC_OP, base.TEZ_OP, base.TEZ_OTHER,
                                                base.GUARDED)

env = base.env


def _issue(env, operator):
    return env.svc.issue_next_portion(operator, phone_version=GUARDED)["portion"]["items"]


def _held(env, operator):
    return env.one("SELECT COUNT(*) FROM dial_list_assignments WHERE operator_id = %s AND state = 'issued'",
                   (operator,))[0]


def _hands(env, department):
    lists = env.svc.operator_lists(department)
    return {o["operator_id"]: o["in_hand"] for o in lists["operators"]}, lists["in_hand"]


def _month(value):
    return value.strftime('%Y-%m')


def test_remote_cc_list_goes_back_and_more_gives_a_fresh_one(env):
    env.upload(RCC, 'База.xlsx', ['77010000001', '77010000002', '77010000003'])
    assert len(_issue(env, RCC_OP)) == 3
    assert _hands(env, RCC) == ({RCC_OP: 3}, 3)
    assert env.refused(env.svc.issue_next_portion, RCC_OP, phone_version=GUARDED) == (
        "Сначала обработайте текущий список: осталось 3", 409)
    res = env.svc.reset_operator_lists(RCC, user_ids=[RCC_OP], changed_by=1)
    assert (res["released_rows"], res["kept_rows"]) == (3, 0)
    assert res["operators"] == [{"user_id": RCC_OP, "released": 3, "kept": 0, "name": 'Своев Сава'}]
    # Звонков не было — строк нет вовсе, будто не выдавали; пачка закрыта.
    assert env.one("SELECT COUNT(*) FROM dial_list_assignments WHERE operator_id = %s", (RCC_OP,)) == (0,)
    assert env.one("SELECT COUNT(*) FROM dial_list_portions WHERE operator_id = %s AND closed_at IS NULL",
                   (RCC_OP,)) == (0,)
    assert _hands(env, RCC) == ({}, 0)
    # «Ещё» снова работает: водители — в общем списке.
    assert env.phones_of(_issue(env, RCC_OP)) == ['77010000001', '77010000002', '77010000003']


def test_called_row_is_closed_and_a_call_in_progress_stays(env):
    phones = ['77020000001', '77020000002', '77020000003']
    env.upload(RCC, 'База.xlsx', phones)
    _issue(env, RCC_OP)
    asg = {p: str(env.one("SELECT a.id FROM dial_list_assignments a JOIN dial_list_leads l ON l.id = a.lead_id "
                          "WHERE l.phone_norm = %s", (p,))[0]) for p in phones}
    # Звонили час назад — отказ АТС, строка осталась в работе; по второй звонок идёт сейчас.
    env.q("INSERT INTO dial_list_attempts (assignment_id, operator_id, state, requested_at) "
          "VALUES (%s, %s, 'failed', now() - interval '1 hour')", (asg[phones[0]], RCC_OP))
    env.q("INSERT INTO dial_list_attempts (assignment_id, operator_id, state, requested_at) "
          "VALUES (%s, %s, 'leg_answered', now())", (asg[phones[1]], RCC_OP))
    res = env.svc.reset_operator_lists(RCC, user_ids=[RCC_OP], changed_by=1)
    assert (res["released_rows"], res["kept_rows"]) == (2, 1)
    states = dict(env.q("SELECT l.phone_norm, a.state || '/' || a.result FROM dial_list_assignments a "
                        "JOIN dial_list_leads l ON l.id = a.lead_id"))
    assert states == {phones[0]: 'done/other', phones[1]: 'issued/'}
    # История звонков цела; пачка открыта — в ней строка с идущим звонком.
    assert env.one("SELECT COUNT(*) FROM dial_list_attempts") == (2,)
    assert env.one("SELECT COUNT(*) FROM dial_list_portions WHERE closed_at IS NULL") == (1,)
    assert _hands(env, RCC) == ({RCC_OP: 1}, 1)


def test_reset_waits_for_a_call_being_placed_and_leaves_its_row(env):
    """Сброс — под замком оператора, как «Ещё» и «Позвонить»: пришёл, пока звонок записывается, — ждёт его и строку
    звонка оставляет оператору (без замка удалил бы строку из-под звонка)."""
    env.upload(RCC, 'База.xlsx', ['77110000001', '77110000002'])
    items = _issue(env, RCC_OP)
    inside, release = threading.Event(), threading.Event()
    original = env.svc._require_outcome_done

    def held(cur, ctx):
        original(cur, ctx)
        inside.set()
        release.wait(10)

    env.svc._require_outcome_done = held
    results = {}
    call = threading.Thread(target=lambda: results.setdefault(
        "call", env.svc.start_call(RCC_OP, items[0]["assignment_id"], operator_status='outbound')))
    reset = threading.Thread(target=lambda: results.setdefault(
        "reset", env.svc.reset_operator_lists(RCC, user_ids=[RCC_OP], changed_by=1)))
    call.start()
    try:
        assert inside.wait(10)
        env.svc._require_outcome_done = original
        reset.start()
        reset.join(1.0)
        assert reset.is_alive(), 'сброс ждёт, пока звонок записывается'
    finally:
        # Звонок отпускаем при любом исходе: иначе его транзакция держала бы соединение до конца теста.
        release.set()
        call.join(10)
        if reset.ident is not None:
            reset.join(10)
    assert results["call"]["attempt_id"]
    assert (results["reset"]["released_rows"], results["reset"]["kept_rows"]) == (1, 1)
    assert env.one("SELECT state FROM dial_list_assignments WHERE id = %s", (items[0]["assignment_id"],)) == (
        'issued',)


def test_autodial_rows_of_the_previous_month_stay_until_reset_then_the_new_month_comes(env):
    # Ровно случай 04.12.2026 («Активация водителей» на движке автообзвона): месяц сменили, а пачка прошлого месяца —
    # на экране и держит «Ещё». У Тез КЦ месяца у базы нет с 12.12.2026 (сменить нечего) — проверяем на «Активации»:
    # тот же движок, отдел с настройками автообзвона Тез, профиль — «Активация».
    env.svc.enroll_department(TEZ, changed_by=1, profile='tez')
    env.q("UPDATE dial_list_department_settings SET profile = 'activation' WHERE department_id = %s", (TEZ,))
    env.upload(TEZ, 'Ноябрь.xlsx', ['77030000001', '77030000002'])
    env.upload(TEZ, 'Декабрь.xlsx', ['77040000001', '77040000002'], period=env.next_month)
    first = _issue(env, TEZ_OP)
    assert env.phones_of(first) == ['77030000001', '77030000002']
    env.svc.save_department_settings(TEZ, {"active_period": _month(env.next_month)}, changed_by=1)
    state = env.svc.get_state(TEZ_OP, phone_version=GUARDED)
    assert env.phones_of(state["portion"]["items"]) == ['77030000001', '77030000002']
    assert env.refused(env.svc.issue_next_portion, TEZ_OP, phone_version=GUARDED)[1] == 409
    # «На руках» у автообзвона — строки всех баз: их телефон и показывает.
    assert _hands(env, TEZ) == ({TEZ_OP: 2}, 2)
    res = env.svc.reset_operator_lists(TEZ, all_operators=True, changed_by=1)
    assert (res["released_rows"], [o["user_id"] for o in res["operators"]]) == (2, [TEZ_OP])
    assert env.phones_of(_issue(env, TEZ_OP)) == ['77040000001', '77040000002']
    # Водители прошлого месяца — в своей базе, не у оператора.
    assert env.one("SELECT COUNT(*) FROM dial_list_assignments a JOIN dial_list_leads l ON l.id = a.lead_id "
                   "WHERE l.period = %s", (env.month,)) == (0,)


def test_list_issued_before_the_file_mark_goes_back_and_the_marked_file_comes(env):
    # Второй случай 04.12.2026: файл «в работу» отметили, а у операторов — водители другого файла.
    env.svc.save_department_settings(RCC, {"portion_size": 2}, changed_by=1)
    env.upload(RCC, 'Первый.xlsx', ['77050000001', '77050000002'])
    second = env.upload(RCC, 'Второй.xlsx', ['77060000001', '77060000002'])
    assert env.phones_of(_issue(env, RCC_OP)) == ['77050000001', '77050000002']
    env.svc.set_batch_focus(RCC, [second], requester_id=1)
    assert env.refused(env.svc.issue_next_portion, RCC_OP, phone_version=GUARDED)[1] == 409
    env.svc.reset_operator_lists(RCC, user_ids=[RCC_OP], changed_by=1)
    assert env.phones_of(_issue(env, RCC_OP)) == ['77060000001', '77060000002']


def test_remote_cc_reset_leaves_rows_of_previous_bases_alone(env):
    # Удалённый КЦ: строки прошлой базы телефон не показывает (10.11.2026) — сброс их не трогает, «на руках» их нет.
    env.upload(RCC, 'Ноябрь.xlsx', ['77070000001', '77070000002'])
    _issue(env, RCC_OP)
    env.svc.save_department_settings(RCC, {"active_period": _month(env.next_month)}, changed_by=1)
    env.upload(RCC, 'Декабрь.xlsx', ['77080000001'], period=env.next_month)
    assert env.phones_of(_issue(env, RCC_OP)) == ['77080000001']
    assert _held(env, RCC_OP) == 3
    assert _hands(env, RCC) == ({RCC_OP: 1}, 1)
    res = env.svc.reset_operator_lists(RCC, all_operators=True, changed_by=1)
    assert (res["released_rows"], res["kept_rows"]) == (1, 0)
    assert env.q("SELECT l.phone_norm FROM dial_list_assignments a JOIN dial_list_leads l ON l.id = a.lead_id "
                 "WHERE a.state = 'issued' ORDER BY 1") == [('77070000001',), ('77070000002',)]


def test_all_operators_only_this_department_and_input_is_checked(env):
    env.svc.enroll_department(TEZ, changed_by=1, profile='tez')
    env.svc.save_department_settings(TEZ, {"portion_size": 2}, changed_by=1)
    env.upload(TEZ, 'База.xlsx', ['77090000001', '77090000002', '77090000003', '77090000004', '77090000005'])
    env.upload(RCC, 'База.xlsx', ['77100000001'])
    _issue(env, TEZ_OP)
    _issue(env, TEZ_OTHER)
    _issue(env, RCC_OP)
    assert _hands(env, TEZ) == ({TEZ_OP: 2, TEZ_OTHER: 2}, 4)
    res = env.svc.reset_operator_lists(TEZ, all_operators=True, changed_by=1)
    assert res["released_rows"] == 4
    assert sorted((o["user_id"], o["name"], o["released"]) for o in res["operators"]) == [
        (TEZ_OP, 'Ашимова Айгерим', 2), (TEZ_OTHER, 'Серикова Сауле', 2)]
    # Список оператора другого отдела — не трогается.
    assert _held(env, RCC_OP) == 1
    # Сбрасывать нечего — не ошибка; чужой отделу человек — тоже ноль.
    again = env.svc.reset_operator_lists(TEZ, user_ids=[TEZ_OP, RCC_OP, str(TEZ_OP)], changed_by=1)
    assert [(o["user_id"], o["released"], o["kept"]) for o in again["operators"]] == [(TEZ_OP, 0, 0), (RCC_OP, 0, 0)]
    assert _held(env, RCC_OP) == 1
    assert env.svc.reset_operator_lists(TEZ, all_operators=True, changed_by=1)["operators"] == []
    for bad in ([], None, ['x'], [True], [None]):
        assert env.refused(env.svc.reset_operator_lists, TEZ, user_ids=bad, changed_by=1)[1] == 400, bad
