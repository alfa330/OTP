# -*- coding: utf-8 -*-
"""Правила заявки в IT по ТЗ IC-4 (it_tickets/workflow.py): приоритет, сроки SLA, поля категорий.

Модуль чистый — тесты без базы. Даты — местное время без пояса, как tasks.due_at.
"""
from datetime import datetime, timedelta

import pytest

from it_tickets import workflow as w


@pytest.mark.parametrize(
    "level,budget", [("Low", 2160), ("Medium", 720), ("High", 480), ("Disaster", 240)]
)
def test_daily_calendar(level, budget):
    # Low и Medium считаются в часы 9–21 (ТЗ §4), High и Disaster — круглосуточно.
    start = datetime(2026, 12, 4, 20, 30)
    due = w.add_minutes(start, budget, level)
    assert w.elapsed_minutes(start, due, level) == budget
    assert w.add_minutes(due, -budget, level) == start
    if level == "Medium":
        assert due == start + timedelta(days=1)
    assert w.add_minutes(start, 0, level) == start


def test_hr_deadlines_and_conditional_fields():
    now = datetime(2026, 12, 1, 23)
    hire = {"employment_date": "2026-12-02", "action": "Создать"}
    assert w.priority_for("accounts", "Только я", hire, now.date()) == "Medium"
    assert w.deadlines(now, "Medium", "accounts", hire)[2] == datetime(2026, 12, 2, 21)
    assert w.deadlines(now.replace(hour=9), "Medium", "accounts", hire)[2] == datetime(2026, 12, 2, 9)
    assert w.deadlines(now, "Low", "other", {})[0] == datetime(2026, 12, 2, 13)
    # «Кому передать почту и данные» по желанию (владелец 14.12): удаление с почтой уходит и без него.
    gone = dict(hire, action="Удалить", employee="Тест", position="IT", systems="iCore, Почта")
    assert "successor" not in w.validate_fields("accounts", gone, [])
    # Обязательное по условию — «СИП» у телефонии только при «Один оператор».
    call = {"called": "+7 700 000-00-01", "caller": "+7 700 000-00-02", "scale": "Вся линия",
            "direction": "Входящие", "fault": "Нет гудка", "first_at": "2026-12-01T10:30",
            "example": "10:30, +7 700 000-00-02", "park": "Тест"}
    assert w.validate_fields("calls", call, []) == call
    with pytest.raises(ValueError, match="СИП"):
        w.validate_fields("calls", dict(call, scale="Один оператор"), [])
    fields = {"program": "iCore", "symptom": "Ошибка", "scale": "У одного", "first_at": "2026-12-01T10:30"}
    with pytest.raises(ValueError, match="скриншот"):
        w.validate_fields("software", fields, [])
    assert w.validate_fields("software", fields, [{"content_type": "image/png"}]) == fields


def test_account_fields_follow_action_and_mail():
    # Владелец 14.12.2026: «Доступы как у» — только при «Создать» и «Изменить доступы»;
    # «Кому передать почту и данные» — при «Удалить», только если в «Системах» есть почта, и по желанию.
    base = {"employee": "Тест", "position": "IT", "employment_date": "2026-12-02"}
    gone = dict(base, action="Удалить", systems="iCore, СИП / телефония")
    # Без почты передавать нечего: присланное «Кому передать» не пишется.
    assert w.validate_fields("accounts", dict(gone, model_employee="Коллега", successor="Руководитель"), []) == gone
    # Справочник «Системы» правит IT: «Корпоративная почта» и «Gmail» — тоже почта.
    for mail in ("iCore, Почта", "Корпоративная почта", "Gmail"):
        assert w.validate_fields("accounts", dict(gone, systems=mail), []) == dict(gone, systems=mail)
        kept = w.validate_fields("accounts", dict(gone, systems=mail, successor="Руководитель"), [])
        assert kept["successor"] == "Руководитель"
    for action in ("Создать", "Изменить доступы"):
        made = dict(base, action=action, systems="iCore, Почта", model_employee="Коллега")
        assert w.validate_fields("accounts", dict(made, successor="Руководитель"), []) == made
    # Что получает форма: старая вкладка читает только when — покажет «Кому передать» при
    # каждом «Удалить», шире, чем надо.
    fields = {f["key"]: f for f in w.FIELDS["accounts"]}
    assert fields["model_employee"]["when"] == ["action", "Создать", "Изменить доступы"]
    assert fields["successor"]["when"] == ["action", "Удалить"]
    assert fields["successor"]["when_checked"] == ["systems", "почт", "mail"]
    assert fields["successor"]["required"] is False and fields["model_employee"]["required"] is False
    assert "скопирует" in fields["model_employee"]["hint"] and "почту" in fields["successor"]["hint"]


D = datetime(2026, 12, 1).date()


def test_type_floors_and_pbx_scope():
    # ТЗ §3: телефония, оборудование, программа и удаление УЗ — не ниже Medium;
    # отказ АТС у всех отделов — Disaster, у одной линии — High.
    assert w.priority_for("calls", "Только я", {}, D) == "Medium"
    assert w.priority_for("hardware", "Только я", {}, D) == "Medium"
    assert w.priority_for("other", "Только я", {}, D) == "Low"
    assert w.priority_for("accounts", "Только я", {"action": "Удалить"}, D) == "Medium"
    assert w.priority_for("calls", "Только я", {"pbx_scope": "Все отделы этой АТС"}, D) == "Disaster"
    assert w.priority_for("calls", "Только я", {"pbx_scope": "Один отдел или линия"}, D) == "High"
    assert w.priority_for("calls", "Только я", {"scale": "Вся линия"}, D) == "High"
    assert w.priority_for("other", "Весь офис", {}, D) == "Disaster"
    # «Масштаб» по желанию (владелец 11.12): без ответа — только пол категории, как «Только я».
    for empty in ("", None, "  "):
        assert w.priority_for("other", empty, {}, D) == "Low"
        assert w.priority_for("hardware", empty, {}, D) == "Medium"
        assert w.priority_for("accounts", empty, {"action": "Удалить"}, D) == "Medium"
        assert w.priority_for("calls", empty, {"pbx_scope": "Все отделы этой АТС"}, D) == "Disaster"
    for unknown in ("Половина", ["Весь офис"]):
        with pytest.raises(ValueError, match="Масштаб"):
            w.priority_for("other", unknown, {}, D)


@pytest.mark.parametrize(
    "day,level",
    [
        ("2026-11-28", "Medium"),  # уже вышел — учёток всё ещё нет
        ("2026-12-01", "Medium"),  # выходит сегодня
        ("2026-12-02", "Medium"),  # завтра (ТЗ §3)
        ("2026-12-03", "Low"),
    ],
)
def test_account_for_imminent_hire_is_medium(day, level):
    values = {"action": "Создать", "employment_date": day}
    assert w.priority_for("accounts", "Только я", values, D) == level


def test_dismissal_deadline_is_end_of_day_and_never_in_the_past():
    now = datetime(2026, 12, 1, 10)
    future = {"action": "Удалить", "employment_date": "2026-12-05"}
    assert w.deadlines(now, "Medium", "accounts", future)[2] == datetime(2026, 12, 5, 21)
    today = {"action": "Удалить", "employment_date": "2026-12-01"}
    assert w.deadlines(now, "Medium", "accounts", today)[2] == datetime(2026, 12, 1, 21)
    # Увольнение внесли задним числом: заявка не рождается просроченной.
    past = {"action": "Удалить", "employment_date": "2026-11-20"}
    assert w.deadlines(now, "Medium", "accounts", past)[2] == w.deadlines(now, "Medium", "other", {})[2]


def test_field_options_and_attachment_kind():
    hw = {"equipment": "Холодильник", "inventory": "1", "workplace": "РМ 1", "symptom": "Нет звука", "can_move": "Да"}
    with pytest.raises(ValueError, match="Что не работает"):
        w.validate_fields("hardware", hw, [])
    sw = {"program": "iCore", "symptom": "Ошибка", "scale": "У одного", "first_at": "2026-12-01T10:30"}
    with pytest.raises(ValueError, match="скриншот"):
        w.validate_fields("software", sw, [{"content_type": "application/pdf"}])


def test_typed_fields_are_checked():
    supply = {"equipment": "ПК", "quantity": "0", "employee": "Тест", "workplace": "РМ 1",
              "wanted_date": "2026-12-10", "reason": "Расширение"}
    with pytest.raises(ValueError, match="Количество"):
        w.validate_fields("supply", supply, [])
    with pytest.raises(ValueError, match="К какой дате"):
        w.validate_fields("supply", dict(supply, quantity="2", wanted_date="10.12.2026"), [])
    assert w.validate_fields("supply", dict(supply, quantity="2"), [])["quantity"] == "2"


def test_calls_scale_is_not_named_like_the_form_impact():
    # В форме уже есть «Масштаб» (сколько людей не может работать) — второе поле с тем же
    # названием давало в карточке IT две строки «Масштаб» с разным смыслом.
    labels = [f["label"] for f in w.FIELDS["calls"]]
    assert "Масштаб" not in labels and "Кого касается" in labels


def test_every_template_has_a_label_and_impact_covers_all_levels():
    assert set(w.TEMPLATE_LABELS) == set(w.FIELDS) == set(w.DEFAULT_TYPES)
    assert set(w.IMPACT.values()) == set(w.LEVELS)
    assert set(w.TASK_PRIORITY) == set(w.LOG_PRIORITY) == set(w.LEVELS) == set(w.SLA)
