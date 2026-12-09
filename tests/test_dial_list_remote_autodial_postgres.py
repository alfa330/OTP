# -*- coding: utf-8 -*-
"""Автообзвон удалённого КЦ на настоящем PostgreSQL (владелец 09.12.2026: «для режима Удаленный КЦ по обзвону
подписания тоже нужно добавить автообзвон»; «переключатель сделай и включи всем сам»).

Что проверяется: «Автообзвон» в настройках удалённого КЦ (auto_dial) включает автоцикл только телефону 3.22.78+ —
sip_settings (auto, «Активный» в наборе) и состояние (блок auto с паузой и постобработкой), профиль остаётся remote_cc;
старому телефону всё как было. Автоцикл берёт водителей его пачки и новую пачку «Ещё» удалённого КЦ; звонок пишет,
что его начал автоцикл, и статус оператора, звонок не в рабочем статусе — отказ; выключили — отказ автоциклу, ручной
звонок прежний.

Окружение — `hosted` из test_dial_list_activation_postgres.py (удалённый КЦ 1954 и его оператор на линии 901). Запуск:

    DIAL_LIST_TEST_PORT=55493 python -m pytest tests/test_dial_list_remote_autodial_postgres.py

Люди и номера выдуманы (учебный блок номеров).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import test_dial_list_activation_postgres as act  # noqa: E402
from dial_list import service as dial_service  # noqa: E402

pytestmark = act.pytestmark
hosted = act.hosted
RCC, RCC_OWN = act.RCC, act.RCC_OWN
NEW, OLD = '3.22.78', '3.22.77'


def _drivers(env, count=3):
    """Водители базы удалённого КЦ и итог «Отказ РКЦ»."""
    env.q("INSERT INTO dial_list_outcomes (department_id, name, position) VALUES (%s, 'Отказ РКЦ', 1)", (RCC,))
    rows = [(i + 2, f'Водитель {i + 1}', f'7700555{i:04d}', f'7700555{i:04d}', '') for i in range(count)]
    env.svc.import_leads(RCC, 1, 'rcc.xlsx', rows, require_iin=False)


def _auto_on(env, **values):
    env.svc.save_department_settings(RCC, dict({"auto_dial": True, "call_interval_sec": 15, "wrapup_sec": 90},
                                               **values), changed_by=1)


def test_switch_gives_the_loop_only_to_a_new_phone(hosted, monkeypatch):
    env, svc = hosted, hosted.svc
    monkeypatch.delenv(dial_service.NO_ACTIVE_ENV, raising=False)
    _drivers(env)
    before = svc.phone_settings(RCC_OWN, member=None, phone_version=NEW)
    assert (before["profile"], before["auto"], before["no_active"]) == ('remote_cc', False, True)
    assert "auto" not in svc.get_state(RCC_OWN, phone_version=NEW)
    _auto_on(env)
    new = svc.phone_settings(RCC_OWN, member=None, phone_version=NEW)
    assert (new["profile"], new["auto"], new["no_active"], new["enabled"]) == ('remote_cc', True, False, True)
    # Простой «Исхода» удалённого КЦ остаётся и с автообзвоном.
    assert new["idle_offline_sec"] == before["idle_offline_sec"] > 0
    for version in (OLD, None, 'мусор'):
        old = svc.phone_settings(RCC_OWN, member=None, phone_version=version)
        assert (old["profile"], old["auto"], old["no_active"]) == ('remote_cc', False, True), version
        assert "auto" not in svc.get_state(RCC_OWN, phone_version=version), version
    state = svc.get_state(RCC_OWN, phone_version=NEW)
    assert state["profile"] == 'remote_cc'
    assert state["auto"] == {"enabled": True, "interval_sec": 15, "wrapup_sec": 90}
    # Удалённый КЦ — не движок Тез: у итогов нет дат, офферов и WhatsApp нет.
    assert "offers" not in state and "whatsapp" not in state
    assert all("due_kind" not in o for o in state["outcomes"])


def test_loop_takes_its_portion_then_a_new_one_and_marks_the_calls(hosted):
    env, svc = hosted, hosted.svc
    _drivers(env, count=2)
    # Выключен — автоциклу отказ, как у Тез без автообзвона.
    refusal = env.refused(svc.auto_next, RCC_OWN, status='active', phone_version=NEW)
    assert refusal[:2] == (dial_service.AUTO_NOT_ENABLED, 409)
    _auto_on(env)
    first = svc.auto_next(RCC_OWN, status='active', phone_version=NEW)
    assert first["next"]["kind"] == 'queue' and first["profile"] == 'remote_cc'
    assert first["portion"] and len(first["portion"]["items"]) == 2
    assert first["auto"]["enabled"] is True
    attempt = svc.start_call(RCC_OWN, first["next"]["assignment_id"], auto=True, operator_status='active')
    assert env.one("SELECT auto, operator_status FROM dial_list_attempts WHERE id = %s",
                   (attempt["attempt_id"],)) == (True, 'active')
    # Звонок идёт — следующего автоцикл не даёт.
    assert env.refused(svc.auto_next, RCC_OWN, status='active', phone_version=NEW)[1] == 409
    # Недозвон: строка закрыта финалом Binotel — следующий водитель той же пачки.
    svc.phone_event(RCC_OWN, attempt["attempt_id"], 'ringing', phone_version=act.GUARDED)
    svc.phone_event(RCC_OWN, attempt["attempt_id"], 'answered', phone_version=act.GUARDED)
    svc.phone_event(RCC_OWN, attempt["attempt_id"], 'ended', by_operator=False, leg_sec=25, talk_detected=False,
                    phone_version=act.GUARDED)
    env.binotel.live[attempt["general_call_id"]] = {"disposition": 'NOANSWER', "billsec": 0, "waitsec": 25}
    env.poll_now()
    svc.get_state(RCC_OWN, phone_version=NEW)
    second = svc.auto_next(RCC_OWN, status='active', phone_version=NEW)
    assert second["next"] and second["next"]["assignment_id"] != first["next"]["assignment_id"]
    # Звонок не в рабочем статусе — отказ; ручной звонок из «Исхода» — со своим статусом, не автоцикл.
    refused = env.refused(svc.start_call, RCC_OWN, second["next"]["assignment_id"], auto=False,
                          operator_status='other')
    assert refused[:2] == (dial_service.CALL_STATUS_REFUSED, 409)
    manual = svc.start_call(RCC_OWN, second["next"]["assignment_id"], auto=False, operator_status='outbound')
    assert env.one("SELECT auto, operator_status FROM dial_list_attempts WHERE id = %s",
                   (manual["attempt_id"],)) == (False, 'outbound')


def test_manual_remote_cc_is_unchanged(hosted):
    """Автообзвон выключен: тело звонка телефон не шлёт, попытка — без автоцикла и статуса, как было."""
    env, svc = hosted, hosted.svc
    _drivers(env, count=1)
    assert dial_service.is_remote_autodial(svc.department_settings(RCC)) is False
    item = svc.issue_next_portion(RCC_OWN, phone_version=NEW)["portion"]["items"][0]
    # Даже если тело с auto и статусом пришло — ручному удалённому КЦ оно не мешает и не пишется.
    attempt = svc.start_call(RCC_OWN, item["assignment_id"], auto=True, operator_status='other')
    assert env.one("SELECT auto, operator_status FROM dial_list_attempts WHERE id = %s",
                   (attempt["attempt_id"],)) == (False, '')


def test_helpers():
    assert dial_service.phone_runs_remote_autodial('3.22.78') is True
    assert dial_service.phone_runs_remote_autodial('3.22.78.1') is True
    assert dial_service.phone_runs_remote_autodial('3.23') is True
    assert dial_service.phone_runs_remote_autodial('3.22.77') is False
    assert dial_service.phone_runs_remote_autodial(None) is False
    assert dial_service.is_remote_autodial({"profile": 'remote_cc', "auto_dial": True}) is True
    assert dial_service.is_remote_autodial({"auto_dial": True}) is True
    assert dial_service.is_remote_autodial({"profile": 'tez', "auto_dial": True}) is False
    assert dial_service.is_remote_autodial({"profile": 'activation', "auto_dial": True}) is False
    assert dial_service.is_remote_autodial({"profile": 'remote_cc', "auto_dial": False}) is False
