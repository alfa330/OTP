"""End-to-end проверка на локальной тестовой базе с установленной схемой OTP."""

import contextlib
import os
import time
from datetime import datetime, timedelta
from io import BytesIO

import pytest

from it_tickets import desk, desk_routes, jobs, schema


@pytest.fixture
def app_env(monkeypatch):
    if not os.getenv("ITH_TEST_PORT"):
        pytest.skip("нужна отдельная локальная база OTP и ITH_TEST_PORT")
    from functools import wraps

    import psycopg2
    from flask import Blueprint, Flask, g

    monkeypatch.setattr(
        time, "tzset", getattr(time, "tzset", lambda: None), raising=False
    )
    from db.core import CoreMixin
    from db.schedules import SchedulesMixin
    from db.tasks import TasksMixin

    conn = psycopg2.connect(
        host="127.0.0.1",
        port=int(os.environ["ITH_TEST_PORT"]),
        dbname=os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
    )
    cur = conn.cursor()

    class DB(TasksMixin, SchedulesMixin, CoreMixin):
        TASK_MAX_ASSIGNEES = 10

        def _get_cursor(self):
            return contextlib.nullcontext(cur)

    db = DB.__new__(DB)
    try:
        schema.install(cur)
        cur.execute("SELECT id FROM task_projects WHERE code='ITH'")
        project = cur.fetchone()[0]
        cur.execute("""INSERT INTO departments(code,slug,name) VALUES ('it','it','IT')
                       ON CONFLICT(code) DO UPDATE SET is_active=true RETURNING id""")
        department = cur.fetchone()[0]
        people = {}
        for name, role, access, executor in [
            ("head", "operator", "member", True),
            ("reserve", "operator", "member", True),
            ("caller", "operator", "board", False),
            ("stranger", "operator", "board", False),
            ("root", "super_admin", "board", False),
        ]:
            cur.execute(
                "INSERT INTO users(name,role,department_id) VALUES (%s,%s,%s) RETURNING id",
                ("IC4 " + name, role, department),
            )
            uid = cur.fetchone()[0]
            people[name] = uid
            cur.execute(
                "INSERT INTO task_project_members(project_id,user_id,access_level,is_executor) VALUES (%s,%s,%s,%s)",
                (project, uid, access, executor),
            )
        cur.execute(
            "UPDATE departments SET head_user_id=%s WHERE id=%s",
            (people["head"], department),
        )
        today = [datetime(2026, 12, 1, 10)]
        monkeypatch.setattr(desk, "local_now", lambda: today[0])
        active = [people["caller"]]

        def authenticate(fn):
            @wraps(fn)
            def verified(**kwargs):
                g.user_id = active[0]
                return fn(**kwargs)

            return verified

        bp = Blueprint("test_ith", __name__, url_prefix="/api")
        desk_routes.wire(bp, db, authenticate)
        app = Flask(__name__)
        app.register_blueprint(bp)
        with app.test_client() as client:
            yield cur, db, project, department, people, active, today, client
    finally:
        conn.rollback()
        conn.close()


def test_ticket_lifecycle_and_integrations(app_env, monkeypatch):
    cur, db, project, dep, users, active, clock, client = app_env
    url = "/api/it_tickets/desk"

    def as_user(name):
        active[0] = users[name]

    def create(kind="other", details=None, impact="Весь отдел или линия"):
        return db.create_task(
            "Проверка IC-4",
            "Описание",
            "task",
            users["head"],
            users["caller"],
            project_id=project,
            helpdesk_form={
                "kind": kind,
                "details": details or {},
                "impact": impact,
                "department_id": dep,
                "problem": "Описание",
            },
        )["id"]

    def change(task, action, **extra):
        path = f"{url}/{task}"
        card = client.get(path).get_json()["item"]
        return client.post(
            path, json=dict(revision=card["revision"], action=action, **extra)
        )

    assert client.get(url + "/settings").status_code == 403
    assert len(client.get(url + "/form").get_json()["types"]) == 7
    as_user("root")
    assert client.get(url + "/settings").status_code == 200
    as_user("head")
    cfg = client.get(url + "/settings").get_json()
    cur.execute(
        "INSERT INTO it_ticket_channels(chat_id,title,chat_type,is_active) VALUES (-123,'QA','supergroup',true) RETURNING id"
    )
    cfg["group_ids"] = [cur.fetchone()[0]]
    cfg["types"][-1]["name"] = "Прочее"
    assert client.put(url + "/settings", json=cfg).status_code == 200
    assert client.put(url + "/settings", json=cfg).status_code == 400
    assert (
        client.put(
            url + "/duty",
            json={
                "day": "2026-12-01",
                "primary": users["head"],
                "reserve": users["reserve"],
                "days": 4,
            },
        ).status_code
        == 200
    )
    cur.execute("SELECT primary_id FROM ith_duty ORDER BY night")
    assert [r[0] for r in cur.fetchall()] == [users["head"]] * 2 + [
        users["reserve"]
    ] * 2
    task = create()
    as_user("stranger")
    assert client.get(f"{url}/{task}").status_code == 403
    as_user("caller")
    card = client.get(f"{url}/{task}").get_json()["item"]
    assert (card["priority"], card["kind_name"], card["remaining"]) == (
        "High",
        "Прочее",
        15,
    )
    assert change(task, "active").status_code == 403
    as_user("head")
    clock[0] += timedelta(minutes=12)
    jobs.schedule(cur, clock[0])
    assert change(task, "active").status_code == 200
    assert change(task, "waiting", comment="Ждём пользователя").status_code == 200
    clock[0] += timedelta(hours=2)
    assert change(task, "active").status_code == 200
    assert change(task, "resolved").status_code == 400
    solved = change(task, "resolved", comment="Связь восстановлена").get_json()["item"]
    assert solved["solution_minutes"] == 12
    as_user("caller")
    assert change(task, "returned", comment="Повторилось").status_code == 200
    as_user("reserve")
    assert change(task, "active").status_code == 200
    assert (
        change(task, "priority", priority="Medium", comment="Обходной путь").status_code
        == 200
    )
    assert change(task, "resolved", comment="Исправлено").status_code == 200
    jobs.schedule(cur, clock[0] + timedelta(days=1))
    assert client.get(f"{url}/{task}").get_json()["item"]["state"] == "closed"
    routing = create(
        "routing", {"change": "Очередь", "line": "QA", "wanted_date": "2026-12-02"}
    )
    assert change(routing, "active").status_code == 200
    assert change(routing, "resolved", comment="Готово").status_code == 400
    audio = client.post(
        url + "/audio",
        data={
            "task": routing,
            "department_id": dep,
            "line": "QA",
            "audio": (BytesIO(b"RIFF-test"), "QA.wav"),
        },
    )
    assert audio.status_code == 200
    version = audio.get_json()["id"]
    assert (
        change(
            routing,
            "routing",
            route={
                "department_id": dep,
                "line": "QA",
                "pbx": "Тест",
                "ivr_audio_id": version,
            },
        ).status_code
        == 200
    )
    assert change(routing, "resolved", comment="Очередь изменена").status_code == 200
    assert client.get(f"{url}/audio/{version}?task={routing}").data == b"RIFF-test"
    supply = create(
        "supply",
        {
            "equipment": "ПК",
            "quantity": "2",
            "employee": "Тест",
            "workplace": "РМ 1",
            "wanted_date": "2026-12-02",
            "reason": "Расширение",
        },
    )
    from payments import access

    monkeypatch.setattr(access, "SECTION_ALLOWED_USER_IDS", {users["reserve"]})
    purchase = change(supply, "purchase")
    assert purchase.status_code == 200, purchase.get_json()
    cur.execute(
        "SELECT notes FROM payment_requests WHERE id=%s",
        (purchase.get_json()["item"]["purchase_id"],),
    )
    assert "task=ITH-" in cur.fetchone()[0]
    assert change(supply, "purchase").status_code == 400
    cur.execute(
        "INSERT INTO users(name,role,department_id,hire_date) VALUES ('ITH QA HR','operator',%s,%s) RETURNING id",
        (dep, clock[0].date()),
    )
    employee = cur.fetchone()[0]
    jobs.process_hr(db, cur, clock[0])
    cur.execute("UPDATE users SET status='fired' WHERE id=%s", (employee,))
    jobs.process_hr(db, cur, clock[0])
    jobs.process_hr(db, cur, clock[0])
    cur.execute(
        "SELECT count(*) FROM ith_cases c JOIN ith_hr_events e ON e.id=c.hr_event_id WHERE e.employee_id=%s",
        (employee,),
    )
    assert cur.fetchone() == (2,)
    jobs.schedule(cur, clock[0].replace(hour=21))
    jobs.schedule(cur, clock[0].replace(hour=21))
    cur.execute("SELECT count(*) FROM ith_notice WHERE pin AND chat_id=-123")
    assert cur.fetchone() == (1,)
    cur.execute(
        "UPDATE users SET telegram_id=10000+id WHERE id=ANY(%s)",
        (list(users.values()),),
    )
    deliveries = []

    def telegram(url, json, timeout):
        deliveries.append((url.rsplit("/", 1)[-1], json))

        class Reply:
            def json(self):
                return {"ok": True, "result": {"message_id": 91}}

        return Reply()

    monkeypatch.setattr(jobs.requests, "post", telegram)
    jobs.dispatch(db, "offline-test", "https://example.test")
    assert any(
        method == "pinChatMessage" and args["chat_id"] == -123
        for method, args in deliveries
    )
    buttons = [
        b
        for method, args in deliveries
        for row in args.get("reply_markup", {}).get("inline_keyboard", [])
        for b in row
    ]
    assert any(b["url"].endswith("ith_action=returned") for b in buttons)
    assert any(b["url"].endswith("ith_action=closed") for b in buttons)


def test_night_alerts_and_resolution_reply(app_env):
    from notifications import sources

    cur, db, project, dep, users, active, clock, client = app_env
    clock[0] = clock[0].replace(hour=23)
    path = "/api/it_tickets/desk"
    active[0] = users["head"]
    assert (
        client.put(
            path + "/duty",
            json={
                "day": "2026-12-01",
                "primary": users["reserve"],
                "reserve": users["head"],
            },
        ).status_code
        == 200
    )
    form = {"kind": "other", "details": {}, "impact": "Весь офис", "department_id": dep}
    with pytest.raises(ValueError, match="Ночью"):
        desk.prepare(cur, form, desk.access(cur, users["caller"]), clock[0], [])
    ticket = db.create_task(
        "Тест дежурства",
        "Авария",
        "task",
        users["reserve"],
        users["head"],
        project_id=project,
        helpdesk_form=form,
    )
    task = ticket["id"]
    assert ticket["helpdesk_priority"] == "Disaster"
    cur.execute("SELECT user_id FROM ith_notice WHERE task_id=%s AND telegram", (task,))
    assert cur.fetchall() == [(users["reserve"],)]
    for minutes in (8, 8, 11, 11):
        jobs.schedule(cur, clock[0] + timedelta(minutes=minutes))
    cur.execute(
        "SELECT user_id,message FROM ith_notice WHERE task_id=%s AND event_key LIKE '%%response_due%%' ",
        (task,),
    )
    notices = cur.fetchall()
    assert len(notices) == 3
    assert {uid for uid, msg in notices if "Просрочен" in msg} == {
        users["reserve"],
        users["head"],
    }
    active[0] = users["reserve"]
    case_path = f"{path}/{task}"
    assert (
        client.post(case_path, json={"revision": 1, "action": "active"}).status_code
        == 200
    )
    assert (
        client.post(
            case_path, json={"revision": 1, "action": "resolved", "comment": "Готово"}
        ).status_code
        == 400
    )
    assert (
        client.post(
            case_path, json={"revision": 2, "action": "resolved", "comment": "Готово"}
        ).status_code
        == 200
    )
    _, bell = sources.ith(cur, {"user_id": users["head"]}, 20)
    assert any(n["reply_key"] == ticket["key"] for n in bell)
    active[0] = users["head"]
    assert (
        client.post(case_path, json={"revision": 3, "action": "closed"}).status_code
        == 200
    )
    assert sources.ith(cur, {"user_id": users["head"]}, 20) == (0, [])
