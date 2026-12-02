from datetime import datetime, timedelta

import pytest

from it_tickets import workflow as w


@pytest.mark.parametrize(
    "level,budget", [("Low", 2160), ("Medium", 720), ("High", 480), ("Disaster", 240)]
)
def test_daily_calendar(level, budget):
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
    assert w.deadlines(now.replace(hour=9), "Medium", "accounts", hire)[2] == datetime(
        2026, 12, 2, 9
    )
    assert w.deadlines(now, "Low", "other", {})[0] == datetime(2026, 12, 2, 13)
    with pytest.raises(ValueError, match="Кому передать"):
        w.validate_fields(
            "accounts",
            dict(
                hire, action="Удалить", employee="Тест", position="IT", systems="iCore"
            ),
            [],
        )
    fields = {
        "program": "iCore",
        "symptom": "Ошибка",
        "scale": "У одного",
        "first_at": "2026-12-01T10:30",
    }
    with pytest.raises(ValueError, match="скриншот"):
        w.validate_fields("software", fields, [])
    assert (
        w.validate_fields("software", fields, [{"content_type": "image/png"}]) == fields
    )


# --- Разбор IC-4 перед выкладкой бэкенда (02.12.2026) ---
D = datetime(2026, 12, 1).date()


def test_type_floors_and_pbx_scope():
    # ТЗ §3: телефония, оборудование, программа и удаление УЗ — не ниже Medium;
    # отказ АТС у всех отделов — Disaster, у одной линии — High.
    assert w.priority_for("calls", "Только я", {}, D) == "Medium"
    assert w.priority_for("accounts", "Только я", {"action": "Удалить"}, D) == "Medium"
    assert w.priority_for("calls", "Только я", {"pbx_scope": "Все отделы этой АТС"}, D) == "Disaster"
    assert w.priority_for("calls", "Только я", {"pbx_scope": "Один отдел или линия"}, D) == "High"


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
    hw = {"equipment": "Холодильник", "inventory": "1", "workplace": "РМ 1",
          "symptom": "Нет звука", "can_move": "Да"}
    with pytest.raises(ValueError, match="Что не работает"):
        w.validate_fields("hardware", hw, [])
    sw = {"program": "iCore", "symptom": "Ошибка", "scale": "У одного", "first_at": "2026-12-01T10:30"}
    with pytest.raises(ValueError, match="скриншот"):
        w.validate_fields("software", sw, [{"content_type": "application/pdf"}])


def test_calls_scale_is_not_named_like_the_form_impact():
    # В форме уже есть «Масштаб» (сколько людей не может работать) — второе поле с тем же
    # названием давало в карточке IT две строки «Масштаб» с разным смыслом.
    labels = [f["label"] for f in w.FIELDS["calls"]]
    assert "Масштаб" not in labels and "Кого касается" in labels


def test_guard_trigger_refusal_becomes_a_clear_400(monkeypatch):
    # Отказ триггера заявки IT Helpdesk — ValueError с его текстом (маршруты отдают 400),
    # чужие CHECK-нарушения и прочие ошибки проходят как были.
    import time
    from pathlib import Path
    from types import SimpleNamespace

    monkeypatch.setattr(time, "tzset", getattr(time, "tzset", lambda: None), raising=False)
    from db import core

    schema_sql = (Path(__file__).resolve().parents[1] / "it_tickets" / "schema.py").read_text(encoding="utf-8")
    for message in core.ITH_TASK_GUARD_MESSAGES:
        assert f"'{message}'" in schema_sql
    refusal = SimpleNamespace(pgcode="23514", diag=SimpleNamespace(message_primary=core.ITH_TASK_GUARD_MESSAGES[0]))
    other_check = SimpleNamespace(pgcode="23514", diag=SimpleNamespace(message_primary='new row violates check constraint "x"'))
    assert core._ith_task_guard_message(refusal) == core.ITH_TASK_GUARD_MESSAGES[0]
    assert core._ith_task_guard_message(other_check) is None
    assert core._ith_task_guard_message(ValueError("x")) is None


def test_get_cursor_turns_guard_refusal_into_value_error(monkeypatch):
    # Сам курсор базы: отказ триггера — ValueError (маршруты отдают 400 с текстом), откат
    # транзакции на месте; остальные ошибки проходят как были.
    import time
    from contextlib import contextmanager
    from types import SimpleNamespace

    monkeypatch.setattr(time, "tzset", getattr(time, "tzset", lambda: None), raising=False)
    from db import core

    log = []

    class Conn:
        def cursor(self):
            return SimpleNamespace(close=lambda: log.append("close"))

        def commit(self):
            log.append("commit")

        def rollback(self):
            log.append("rollback")

    class DB(core.CoreMixin):
        @contextmanager
        def _get_connection(self):
            yield Conn()

    class Refusal(Exception):
        pgcode = "23514"
        diag = SimpleNamespace(message_primary=core.ITH_TASK_GUARD_MESSAGES[0])

    db = DB.__new__(DB)
    with pytest.raises(ValueError, match="карточке IT Helpdesk"):
        with db._get_cursor():
            raise Refusal()
    assert log == ["rollback", "close"]
    with pytest.raises(KeyError):
        with db._get_cursor():
            raise KeyError("other")
