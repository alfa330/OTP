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
