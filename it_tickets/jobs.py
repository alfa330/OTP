"""Дежурства, напоминания и кадровые события."""

import logging
import os
from datetime import timedelta

import requests

from . import desk
from . import workflow as w


def process_hr(db, cursor, now):
    cursor.execute("""SELECT id,employee_id,action,day,department_id,name,position FROM ith_hr_events
                      WHERE NOT processed ORDER BY id LIMIT 25 FOR UPDATE SKIP LOCKED""")
    events = desk.rows(cursor)
    if not events:
        return
    config, _ = desk.settings(cursor)
    kind = next(
        (k for k in config["types"] if k["template"] == "accounts"),
        {"id": "accounts", "name": w.DEFAULT_TYPES["accounts"], "template": "accounts"},
    )
    cursor.execute("SELECT id FROM task_projects WHERE code='ITH' AND NOT is_archived")
    row = cursor.fetchone()
    if not row:
        return
    project = row[0]
    team = sorted(db._task_project_assignable_ids_tx(cursor, project) or ())
    if not team:
        return
    for e in events:
        cursor.execute(
            "SELECT head_user_id FROM departments WHERE id=%s", (e["department_id"],)
        )
        head = cursor.fetchone()
        requester = head[0] if head and head[0] else team[0]
        number, _ = db._take_task_project_number_tx(cursor, project)
        fields = {
            "action": e["action"],
            "employee": e["name"],
            "position": e["position"],
            "employment_date": e["day"].isoformat(),
        }
        level = w.priority_for("accounts", "Только я", fields, now.date())
        deadlines = w.deadlines(now, level, "accounts", fields)
        subject = f"{e['action']} учётные записи · {e['name']}"
        body = f"{kind['name']}\n{subject}\n{e['position']} · {e['day']}"
        recipients = [kind["executor_id"]] if kind.get("executor_id") in team else team
        cursor.execute(
            """INSERT INTO tasks(subject,description,priority,assigned_to,created_by,project_id,project_number,due_at,created_at,updated_at)
                          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (
                subject[:255],
                body,
                w.TASK_PRIORITY[level],
                recipients[0],
                requester,
                project,
                number,
                deadlines[2],
                now,
                now,
            ),
        )
        task = cursor.fetchone()[0]
        db._sync_task_assignees_tx(cursor, task, recipients, added_by=requester)
        cursor.execute(
            "INSERT INTO task_status_history(task_id,status_code,changed_by) VALUES (%s,'assigned',%s)",
            (task, requester),
        )
        desk.insert_case(
            cursor,
            task,
            number,
            {
                "kind": kind,
                "level": level,
                "impact": "",
                "department": e["department_id"],
                "phone": "",
                "values": fields,
                "deadlines": deadlines,
            },
            requester,
            now,
            e["id"],
        )
        desk.history(cursor, task, None, "hr", "Заявка создана при кадровом оформлении")
        cursor.execute(
            "UPDATE ith_hr_events SET processed=true WHERE id=%s", (e["id"],)
        )


def schedule(cursor, now):
    cursor.execute("""SELECT c.*,t.project_number,t.created_by,d.head_user_id FROM ith_cases c
                      JOIN tasks t ON t.id=c.task_id LEFT JOIN departments d ON d.id=c.department_id
                      WHERE c.state <> 'closed' FOR UPDATE OF c SKIP LOCKED""")
    cases = desk.rows(cursor)
    duty = desk.contacts(cursor, now)
    heads = [p["id"] for p in duty if p["label"] == "Руководитель IT"]
    day_team = [p for p in desk.roster(cursor, now.date()) if p["on_shift"]]
    on_shift = [p["id"] for p in day_team]
    for c in cases:
        task, number, level = c["task_id"], c["project_number"], c["priority"]
        if c["state"] == "resolved":
            if c["resolved_at"] and now >= c["resolved_at"] + timedelta(hours=24):
                cursor.execute(
                    "UPDATE ith_cases SET state='closed',revision=revision+1,last_update=%s WHERE task_id=%s",
                    (now, task),
                )
                cursor.execute(
                    "UPDATE tasks SET status='accepted',updated_at=%s WHERE id=%s",
                    (now, task),
                )
                cursor.execute(
                    "INSERT INTO task_status_history(task_id,status_code,comment) VALUES (%s,'accepted','24 часа без ответа')",
                    (task,),
                )
                desk.history(
                    cursor,
                    task,
                    None,
                    "closed",
                    "Закрыто через 24 часа без ответа заявителя",
                )
            continue
        recipients = (
            [c["owner_id"]]
            if c["owner_id"]
            else (
                on_shift
                if w.in_shift(now)
                else [p["id"] for p in duty if p["label"] == "Основной"]
            )
        )
        for idx, (label, key, completed) in enumerate(
            [
                ("реакции", "response_due", c["taken_at"]),
                ("восстановления", "restore_due", c["restored_at"]),
                ("решения", "solve_due", None),
            ]
        ):
            due = c[key]
            if not due or completed or c["state"] == "waiting":
                continue
            if c["imported_at"] and due <= c["imported_at"]:
                continue
            left = w.elapsed_minutes(now, due, level)
            if left <= w.SLA[level][idx] * 0.25:
                overdue = now >= due
                text = ("Просрочен срок " if overdue else "Осталось 25% срока ") + label
                desk.notify(
                    cursor,
                    task,
                    f"{key}/{due}/{overdue}",
                    recipients + (heads if overdue else []),
                    f"ITH-{number} · {text}",
                    True,
                )
        if level in ("High", "Disaster"):
            interval = 30 if level == "Disaster" else 60
            last_update = max(c["last_update"], c["imported_at"] or c["last_update"])
            elapsed = int((now - last_update).total_seconds() // (interval * 60))
            if elapsed > 0:
                desk.notify(
                    cursor,
                    task,
                    f"update/{c['last_update']}/{elapsed}",
                    [c["created_by"], c["head_user_id"]],
                    f"ITH-{number} · {level} · {w.STATUSES[c['state']]}",
                    True,
                )
    if now.hour in (9, 21):
        config, _ = desk.settings(cursor)
        cursor.execute(
            """SELECT chat_id FROM it_ticket_channels WHERE id=ANY(%s) AND is_active
                          AND chat_type IN ('group','supergroup')""",
            (config["group_ids"],),
        )
        chats = cursor.fetchall()
        if now.hour == 9:
            duty = [dict(p, label="На смене") for p in day_team] + duty
        if chats and duty:
            message = (
                "Дежурство IT · "
                + now.strftime("%d.%m, %H:00")
                + "\n"
                + "\n".join(
                    " · ".join(
                        filter(
                            None,
                            [p["label"], p["name"], p["phone"], p["telegram_nick"]],
                        )
                    )
                    for p in duty
                )
            )
            for (chat,) in chats:
                cursor.execute(
                    """INSERT INTO ith_notice(event_key,chat_id,message,telegram,pin) VALUES (%s,%s,%s,true,true)
                                  ON CONFLICT DO NOTHING""",
                    (f"duty/{now.date()}/{now.hour}", chat, message),
                )


def dispatch(db, token, base_url):
    for _ in range(40):
        with db._get_cursor() as cursor:
            cursor.execute("""SELECT n.id,n.message,n.pin,n.message_id,COALESCE(n.chat_id,u.telegram_id),t.project_number,n.event_key
                FROM ith_notice n LEFT JOIN users u ON u.id=n.user_id LEFT JOIN tasks t ON t.id=n.task_id
                WHERE n.telegram AND n.sent_at IS NULL AND (n.retry_at IS NULL OR n.retry_at<=now())
                AND COALESCE(n.chat_id,u.telegram_id) IS NOT NULL
                AND (n.chat_id IS NULL OR EXISTS (SELECT 1 FROM ith_settings cfg JOIN it_ticket_channels ch
                    ON cfg.data->'group_ids' @> jsonb_build_array(ch.id) WHERE ch.chat_id=n.chat_id AND ch.is_active))
                ORDER BY n.id LIMIT 1 FOR UPDATE OF n SKIP LOCKED""")
            row = cursor.fetchone()
            if not row:
                return
            key, message, pin, message_id, chat, number, event = row
            method = "pinChatMessage" if pin and message_id else "sendMessage"
            args = {"chat_id": chat}
            if method == "sendMessage":
                args["text"] = message
                if number:
                    link = f"{base_url}/?view=tasks&task=ITH-{number}"
                    buttons = [{"text": "Открыть заявку", "url": link}]
                    if "/resolved/" in event:
                        buttons = [
                            {"text": "Подтверждаю", "url": link + "&ith_action=closed"},
                            {"text": "Не решено", "url": link + "&ith_action=returned"},
                        ]
                    args["reply_markup"] = {"inline_keyboard": [buttons]}
            else:
                args.update(message_id=message_id, disable_notification=True)
            try:
                answer = requests.post(
                    f"https://api.telegram.org/bot{token}/{method}",
                    json=args,
                    timeout=8,
                ).json()
            except (requests.RequestException, ValueError):
                cursor.execute(
                    "UPDATE ith_notice SET retry_at=now()+interval '1 minute' WHERE id=%s",
                    (key,),
                )
                return
            if not answer.get("ok"):
                logging.warning(
                    "ITH Telegram delivery failed for notice %s (code %s)",
                    key,
                    answer.get("error_code"),
                )
                cursor.execute(
                    "UPDATE ith_notice SET retry_at=now()+interval '10 minutes' WHERE id=%s",
                    (key,),
                )
                continue
            if pin and not message_id:
                cursor.execute(
                    "UPDATE ith_notice SET message_id=%s WHERE id=%s",
                    (answer["result"]["message_id"], key),
                )
            else:
                cursor.execute(
                    "UPDATE ith_notice SET sent_at=now() WHERE id=%s", (key,)
                )


def tick(db, base_url):
    now = desk.local_now()
    with db._get_cursor() as cursor:
        process_hr(db, cursor, now)
    with db._get_cursor() as cursor:
        schedule(cursor, now)
    token = os.getenv("BOT_TOKEN")
    if token:
        dispatch(db, token, base_url.rstrip("/"))
