"""End-to-end проверка на локальной тестовой базе с установленной схемой OTP."""

import contextlib
import os
import time
from datetime import datetime, timedelta
from io import BytesIO

import psycopg2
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
    # Дата приёма — сегодняшняя по базе: триггер кадровых событий смотрит на настоящую
    # дату (давние даты приёма заявок не создают), а не на часы теста.
    cur.execute(
        "INSERT INTO users(name,role,department_id,hire_date) VALUES ('ITH QA HR','operator',%s,"
        "(now() AT TIME ZONE 'Asia/Almaty')::date) RETURNING id",
        (dep,),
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


# --- Разбор IC-4 перед выкладкой бэкенда (02.12.2026) ---
DESK = "/api/it_tickets/desk"


def _ticket(db, project, users, dep, impact="Весь отдел или линия", creator="caller"):
    return db.create_task(
        "Разбор IC-4", "Описание", "task", users["head"], users[creator], project_id=project,
        helpdesk_form={"kind": "other", "details": {}, "impact": impact,
                       "department_id": dep, "problem": "Описание"},
    )["id"]


def _change(client, task, action, **extra):
    card = client.get(f"{DESK}/{task}").get_json()["item"]
    return client.post(f"{DESK}/{task}", json=dict(revision=card["revision"], action=action, **extra))


def _user(cur, name, dep, role="operator"):
    cur.execute("INSERT INTO users(name,role,department_id) VALUES (%s,%s,%s) RETURNING id", (name, role, dep))
    return cur.fetchone()[0]


def test_member_without_executor_role_sees_only_own_tickets(app_env):
    # Как все задачи доски в «Задачах» (database.py): участник «member» без отметки
    # исполнителя видел на столе чужие заявки с телефонами и описаниями и комментировал их.
    cur, db, project, dep, users, active, clock, client = app_env
    task = _ticket(db, project, users, dep)
    member = _user(cur, "IC4 member", dep)
    cur.execute("INSERT INTO task_project_members(project_id,user_id,access_level,is_executor) "
                "VALUES (%s,%s,'member',false)", (project, member))
    active[0] = member
    board = client.get(DESK).get_json()
    assert board["actor"]["board"] is False
    assert board["items"] == []
    assert client.get(f"{DESK}/{task}").status_code == 403
    assert client.post(f"{DESK}/{task}", json={"revision": 1, "action": "comment",
                                                "comment": "чужое"}).status_code == 403
    active[0] = users["reserve"]
    board = client.get(DESK).get_json()
    assert board["actor"]["board"] is True and task in [c["task_id"] for c in board["items"]]


def test_department_head_opens_ticket_of_own_department(app_env):
    # ТЗ §9: «Обновления по Disaster / High» идут главе затронутого отдела — открыть
    # заявку из них он должен, даже не будучи в составе доски.
    cur, db, project, dep, users, active, clock, client = app_env
    cur.execute("INSERT INTO departments(code,slug,name) VALUES ('ic4op','ic4op','IC4 ОП') RETURNING id")
    op = cur.fetchone()[0]
    op_head = _user(cur, "IC4 op head", op)
    cur.execute("UPDATE departments SET head_user_id=%s WHERE id=%s", (op_head, op))
    mine = _ticket(db, project, users, op)
    other = _ticket(db, project, users, dep)
    active[0] = op_head
    assert client.get(f"{DESK}/{mine}").status_code == 200
    assert client.get(f"{DESK}/{other}").status_code == 403
    assert [c["task_id"] for c in client.get(DESK).get_json()["items"]] == [mine]
    active[0] = _user(cur, "IC4 op line", op)
    assert client.get(f"{DESK}/{mine}").status_code == 403


def test_night_disaster_by_it_duty(app_env):
    # ТЗ §5: ночью дежурный IT оформляет Disaster сам, по звонку.
    cur, db, project, dep, users, active, clock, client = app_env
    night = clock[0].replace(hour=23)
    form = {"kind": "other", "details": {}, "impact": "Весь офис", "department_id": dep}
    assert desk.prepare(cur, form, desk.access(cur, users["reserve"]), night, [])["level"] == "Disaster"
    with pytest.raises(ValueError, match="Ночью"):
        desk.prepare(cur, form, desk.access(cur, users["caller"]), night, [])


def test_category_executor_owns_the_ticket_and_everyone_hears_without_shifts(app_env):
    cur, db, project, dep, users, active, clock, client = app_env
    active[0] = users["head"]
    cfg = client.get(DESK + "/settings").get_json()
    for kind in cfg["types"]:
        if kind["id"] == "other":
            kind["executor_id"] = users["reserve"]
    assert client.put(DESK + "/settings", json=cfg).status_code == 200
    task = _ticket(db, project, users, dep, impact="Только я")
    cur.execute("SELECT owner_id,state,taken_at FROM ith_cases WHERE task_id=%s", (task,))
    assert cur.fetchone() == (users["reserve"], "new", None)
    # Смен IT в графике нет — о новой заявке днём узнают все исполнители доски.
    cur.execute("SELECT user_id FROM ith_notice WHERE event_key=%s", (f"{task}/new",))
    assert {r[0] for r in cur.fetchall()} == {users["head"], users["reserve"]}
    active[0] = users["reserve"]
    board = client.get(DESK).get_json()
    assert [c["owner_id"] for c in board["items"] if c["task_id"] == task] == [users["reserve"]]


def test_priority_change_keeps_what_already_happened(app_env):
    # «Реакция в срок» в отчёте не меняется задним числом от смены приоритета.
    cur, db, project, dep, users, active, clock, client = app_env
    task = _ticket(db, project, users, dep, impact="Только я")  # Low
    active[0] = users["head"]
    clock[0] += timedelta(minutes=30)
    assert _change(client, task, "active").status_code == 200
    before = client.get(f"{DESK}/{task}").get_json()["item"]
    assert _change(client, task, "priority", priority="High", comment="Весь отдел").status_code == 200
    after = client.get(f"{DESK}/{task}").get_json()["item"]
    assert after["priority"] == "High"
    assert after["response_due"] == before["response_due"] and after["response_late"] is False
    assert after["solve_due"] != before["solve_due"]


def test_comment_ignores_stale_revision_but_actions_do_not(app_env):
    cur, db, project, dep, users, active, clock, client = app_env
    task = _ticket(db, project, users, dep)
    active[0] = users["head"]
    assert client.post(f"{DESK}/{task}", json={"revision": 0, "action": "comment",
                                                "comment": "Смотрю"}).status_code == 200
    stale = client.post(f"{DESK}/{task}", json={"revision": 0, "action": "active"})
    assert stale.status_code == 400 and "обновлена" in stale.get_json()["error"]


def test_duty_errors_are_specific_and_history_names_people(app_env):
    cur, db, project, dep, users, active, clock, client = app_env
    active[0] = users["head"]
    same = {"day": "2026-12-01", "primary": users["head"], "reserve": users["head"]}
    assert "разные" in client.put(DESK + "/duty", json=same).get_json()["error"]
    many = {"day": "2026-12-01", "primary": users["head"], "reserve": users["reserve"], "days": 120}
    assert "92" in client.put(DESK + "/duty", json=many).get_json()["error"]
    stranger = {"day": "2026-12-01", "primary": users["head"], "reserve": users["caller"]}
    assert "исполнителей" in client.put(DESK + "/duty", json=stranger).get_json()["error"]
    ok = {"day": "2026-12-01", "primary": users["head"], "reserve": users["reserve"]}
    assert client.put(DESK + "/duty", json=ok).status_code == 200
    cur.execute("SELECT detail FROM ith_history WHERE kind='duty' ORDER BY id DESC LIMIT 1")
    assert cur.fetchone()[0] == "01.12.2026: основной IC4 head, резерв IC4 reserve"


def test_backdated_hire_date_creates_no_account_ticket(app_env):
    cur, db, project, dep, users, active, clock, client = app_env
    veteran = _user(cur, "IC4 veteran", dep)
    cur.execute("UPDATE users SET hire_date=(now() AT TIME ZONE 'Asia/Almaty')::date - 400 WHERE id=%s", (veteran,))
    cur.execute("INSERT INTO users(name,role,department_id,hire_date) VALUES "
                "('IC4 newcomer','operator',%s,(now() AT TIME ZONE 'Asia/Almaty')::date + 3) RETURNING id", (dep,))
    newcomer = cur.fetchone()[0]
    cur.execute("SELECT employee_id,action FROM ith_hr_events WHERE employee_id=ANY(%s)", ([veteran, newcomer],))
    assert cur.fetchall() == [(newcomer, "Создать")]


def _old_task(cur, project, number, status, priority, creator, assignee, days_ago=10, regulation=False):
    cur.execute(
        """INSERT INTO tasks(subject,description,priority,status,created_by,assigned_to,project_id,project_number,
                             is_regulation,recurrence_type,recurrence_interval,created_at,updated_at)
           VALUES (%s,'старая',%s,%s,%s,%s,%s,%s,%s,%s,%s,
                   (now() AT TIME ZONE 'Asia/Almaty') - make_interval(days => %s),
                   (now() AT TIME ZONE 'Asia/Almaty') - make_interval(days => %s)) RETURNING id""",
        (f"старая {status} {priority}", priority, status, creator, assignee, project, number, regulation,
         "daily" if regulation else None, 1 if regulation else None, days_ago, days_ago),
    )
    return cur.fetchone()[0]


def test_import_of_old_tasks_does_not_close_or_spam(app_env):
    # Первый старт бэкенда переносит старые задачи ITH на стол. Прежде первая же минута
    # закрывала все «На проверке» («24 часа без ответа»), а старые critical/urgent слали
    # заявителю и главе отдела Telegram каждые 30–60 минут бессрочно.
    cur, db, project, dep, users, active, clock, client = app_env
    it = users["head"]
    checking = _old_task(cur, project, 9001, "completed", "normal", users["caller"], it)
    burning = _old_task(cur, project, 9002, "assigned", "critical", users["caller"], it)
    orphan = _old_task(cur, project, 9003, "in_progress", "normal", None, it)
    template = _old_task(cur, project, 9004, "assigned", "normal", users["caller"], it, regulation=True)
    schema.install(cur)
    cur.execute("SELECT task_id,state,priority,imported_at FROM ith_cases WHERE task_id=ANY(%s)",
                ([checking, burning, orphan, template],))
    cases = {r[0]: r for r in cur.fetchall()}
    assert set(cases) == {checking, burning, orphan}  # без постановщика — тоже; шаблон регламента — нет
    assert cases[checking][1] == "resolved" and cases[burning][1:3] == ("new", "Disaster")
    imported = cases[checking][3]

    def updates():
        cur.execute("SELECT count(*) FROM ith_notice WHERE task_id=%s AND event_key LIKE %s",
                    (burning, f"{burning}/update/%"))
        return cur.fetchone()[0]

    jobs.schedule(cur, imported + timedelta(minutes=1))
    jobs.schedule(cur, imported + timedelta(hours=5))
    cur.execute("SELECT state FROM ith_cases WHERE task_id=%s", (checking,))
    assert cur.fetchone() == ("resolved",)
    assert updates() == 0
    jobs.schedule(cur, imported + timedelta(hours=25))
    cur.execute("SELECT state FROM ith_cases WHERE task_id=%s", (checking,))
    assert cur.fetchone() == ("closed",)
    # Заявку тронули на столе — дальше обновления по ТЗ.
    clock[0] = imported + timedelta(hours=26)
    active[0] = users["head"]
    assert _change(client, burning, "comment", comment="Смотрим").status_code == 200
    jobs.schedule(cur, imported + timedelta(hours=27))
    assert updates() == 2  # заявителю и главе отдела


def test_telegram_gives_up_on_dead_chats(app_env, monkeypatch):
    cur, db, project, dep, users, active, clock, client = app_env
    task = _ticket(db, project, users, dep)
    cur.execute("UPDATE users SET telegram_id=777000+id WHERE id=%s", (users["caller"],))
    cur.execute("DELETE FROM ith_notice WHERE task_id=%s", (task,))
    cur.execute("INSERT INTO ith_notice(task_id,event_key,user_id,message,telegram) "
                "VALUES (%s,'dead',%s,'x',true) RETURNING id", (task, users["caller"]))
    dead = cur.fetchone()[0]
    answers = [{"ok": False, "error_code": 403, "description": "bot was blocked by the user"}]

    class Reply:
        def __init__(self, body):
            self.body = body

        def json(self):
            return self.body

    monkeypatch.setattr(jobs.requests, "post", lambda url, json, timeout: Reply(answers.pop(0)))
    jobs.dispatch(db, "offline-test", "https://example.test")
    cur.execute("SELECT telegram,sent_at FROM ith_notice WHERE id=%s", (dead,))
    assert cur.fetchone() == (False, None)  # больше не пытаемся, в колоколе строка осталась
    cur.execute("INSERT INTO ith_notice(task_id,event_key,user_id,message,telegram) "
                "VALUES (%s,'busy',%s,'x',true) RETURNING id", (task, users["caller"]))
    busy = cur.fetchone()[0]
    answers.append({"ok": False, "error_code": 429, "parameters": {"retry_after": 30}})
    jobs.dispatch(db, "offline-test", "https://example.test")
    cur.execute("SELECT telegram, retry_at > now() + interval '20 seconds', "
                "retry_at < now() + interval '40 seconds' FROM ith_notice WHERE id=%s", (busy,))
    assert cur.fetchone() == (True, True, True)


def test_rules_of_change_case(app_env):
    # Выжившие мутации разбора: подтверждает только заявитель, из «Решено» в работу — только
    # через «Не решено», пауза сдвигает срок, смена категории — с комментарием, 24 ч до закрытия.
    cur, db, project, dep, users, active, clock, client = app_env
    task = _ticket(db, project, users, dep)  # High, 10:00
    active[0] = users["head"]
    clock[0] += timedelta(minutes=10)
    assert client.get(f"{DESK}/{task}").get_json()["item"]["warning"] is False
    assert _change(client, task, "priority", priority="Medium").status_code == 400
    assert _change(client, task, "active").status_code == 200
    before = client.get(f"{DESK}/{task}").get_json()["item"]["solve_due"]
    assert _change(client, task, "waiting", comment="Ждём поставщика").status_code == 200
    clock[0] += timedelta(hours=2)
    assert _change(client, task, "active").status_code == 200
    after = client.get(f"{DESK}/{task}").get_json()["item"]["solve_due"]
    from email.utils import parsedate_to_datetime
    assert parsedate_to_datetime(after) - parsedate_to_datetime(before) == timedelta(hours=2)
    assert _change(client, task, "resolved", comment="Готово").status_code == 200
    assert _change(client, task, "closed").status_code == 403
    assert _change(client, task, "active").status_code == 400
    jobs.schedule(cur, clock[0] + timedelta(hours=23))
    active[0] = users["caller"]
    assert client.get(f"{DESK}/{task}").get_json()["item"]["state"] == "resolved"


def test_admin_is_not_desk_manager(app_env):
    cur, db, project, dep, users, active, clock, client = app_env
    active[0] = _user(cur, "IC4 admin", dep, role="admin")
    assert client.get(DESK + "/settings").status_code == 403


def test_task_row_guard(app_env):
    # Статус и исполнитель задачи-заявки меняются только из карточки стола.
    cur, db, project, dep, users, active, clock, client = app_env
    task = _ticket(db, project, users, dep)
    for sql in ("UPDATE tasks SET status='completed' WHERE id=%s",
                "UPDATE tasks SET assigned_to=%s WHERE id=%%s" % users["reserve"],
                "UPDATE tasks SET is_backlog=true WHERE id=%s"):
        cur.execute("SAVEPOINT guard")
        with pytest.raises(psycopg2.errors.CheckViolation, match="карточке IT Helpdesk"):
            cur.execute(sql, (task,))
        cur.execute("ROLLBACK TO SAVEPOINT guard")


def test_warning_at_75_percent_not_earlier(app_env):
    cur, db, project, dep, users, active, clock, client = app_env
    cur.execute("INSERT INTO work_shifts(operator_id,shift_date,start_time,end_time) VALUES (%s,%s,'09:00','21:00')",
                (users["reserve"], clock[0].date()))
    task = _ticket(db, project, users, dep, impact="Весь офис")  # Disaster днём, реакция 10 мин

    def warned():
        cur.execute("SELECT count(*) FROM ith_notice WHERE task_id=%s AND message LIKE %s", (task, "%25%"))
        return cur.fetchone()[0]

    jobs.schedule(cur, clock[0] + timedelta(minutes=6))
    assert warned() == 0
    jobs.schedule(cur, clock[0] + timedelta(minutes=8))
    assert warned() >= 1
