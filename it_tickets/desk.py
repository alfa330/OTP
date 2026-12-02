"""Хранилище рабочего стола ITH. Записи заявки и её задачи меняются одной транзакцией."""

import json
import os
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from psycopg2.extras import Json

from . import workflow as w


def local_now():
    return datetime.now(ZoneInfo("Asia/Almaty")).replace(tzinfo=None)


def rows(cursor):
    keys = [col[0] for col in cursor.description]
    return [dict(zip(keys, row)) for row in cursor.fetchall()]


def history(cursor, task, actor, kind, detail):
    cursor.execute(
        "INSERT INTO ith_history(task_id,actor_id,kind,detail) VALUES (%s,%s,%s,%s)",
        (task, actor, kind, detail),
    )


def settings(cursor):
    cursor.execute("SELECT data,revision FROM ith_settings WHERE id=1")
    return cursor.fetchone()


def access(cursor, uid):
    cursor.execute(
        """
        SELECT u.name,u.role,u.department_id,u.phone,pm.access_level,pm.is_executor,
               EXISTS(SELECT 1 FROM departments WHERE head_user_id=u.id AND lower(code)='it' AND is_active),
               EXISTS(SELECT 1 FROM departments WHERE head_user_id=u.id AND is_active)
          FROM users u LEFT JOIN task_projects p ON p.code='ITH' AND NOT p.is_archived
          LEFT JOIN task_project_members pm ON pm.project_id=p.id AND pm.user_id=u.id
         WHERE u.id=%s AND COALESCE(u.status,'working') NOT IN ('fired','dismissal')
    """,
        (uid,),
    )
    user = cursor.fetchone()
    if not user:
        raise PermissionError("Нет доступа к IT Helpdesk")
    name, role, department, phone, membership, executor, heads_it, head = user
    from db.core import normalize_role_value

    role = normalize_role_value(role)
    manager = role == "super_admin" or heads_it
    if not (manager or membership or role == "admin"):
        # Заявитель своих заявок и глава отдела, по которому заявка: ему по ТЗ идут
        # «Обновления по Disaster / High», и ссылка из них должна открываться.
        cursor.execute(
            """SELECT 1 FROM ith_cases c JOIN tasks t ON t.id=c.task_id WHERE t.created_by=%s
               UNION ALL
               SELECT 1 FROM ith_cases c JOIN departments d ON d.id=c.department_id WHERE d.head_user_id=%s
               LIMIT 1""",
            (uid, uid),
        )
        if not cursor.fetchone():
            raise PermissionError("Нет доступа к доске IT Helpdesk")
    return {
        "id": uid,
        "name": name,
        "department_id": department,
        "phone": phone or "",
        "manager": manager,
        "staff": bool(executor or manager),
        # Весь стол — как все задачи доски в «Задачах» (database.py, 01.12.2026): исполнитель
        # доски с уровнем «участник» и руководитель; остальные участники — только свои.
        "board": bool(manager or (membership == "member" and executor)),
        "shift_lead": role == "sv",
        "head": bool(head),
    }


def roster(cursor, day):
    cursor.execute(
        """
        SELECT u.id,u.name,u.phone,u.telegram_nick,EXISTS(SELECT 1 FROM work_shifts s WHERE s.operator_id=u.id AND s.shift_date=%s) AS on_shift
          FROM users u JOIN task_project_members m ON m.user_id=u.id
          JOIN task_projects p ON p.id=m.project_id AND p.code='ITH' AND NOT p.is_archived
         WHERE m.is_executor AND COALESCE(u.status,'working') NOT IN ('fired','dismissal') ORDER BY u.name
    """,
        (day,),
    )
    return rows(cursor)


def contacts(cursor, moment):
    night = moment.date() - timedelta(days=int(moment.hour < 9))
    cursor.execute(
        """
        SELECT r.label,u.id,u.name,u.phone,u.telegram_nick
        FROM (SELECT 'Основной' AS label, primary_id AS uid,1 AS ord FROM ith_duty WHERE night=%s
              UNION ALL SELECT 'Резервный',reserve_id,2 FROM ith_duty WHERE night=%s
              UNION ALL SELECT 'Руководитель IT',head_user_id,3 FROM departments WHERE lower(code)='it' AND is_active) r
        JOIN users u ON u.id=r.uid AND COALESCE(u.status,'working') NOT IN ('fired','dismissal') ORDER BY r.ord
    """,
        (night, night),
    )
    return rows(cursor)


def shift_contacts(cursor, moment, team=None):
    night = contacts(cursor, moment)
    if not w.in_shift(moment):
        return night
    people = team if team is not None else roster(cursor, moment.date())
    return [dict(p, label="На смене") for p in people if p["on_shift"]] + night


def notify(cursor, task, key, ids, message, telegram):
    for uid in set(ids) - {None}:
        cursor.execute(
            """INSERT INTO ith_notice(task_id,event_key,user_id,message,telegram)
                          VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (task, f"{task}/{key}", uid, message, telegram),
        )


def prepare(cursor, raw, actor, now, attachments):
    data = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(data, dict):
        raise ValueError("Выберите категорию заявки")
    config, _ = settings(cursor)
    kind = next((t for t in config["types"] if t["id"] == data.get("kind")), None)
    if not kind:
        raise ValueError("Выберите действующую категорию заявки")
    if not isinstance(data.get("details"), dict):
        raise ValueError("Проверьте детали заявки")
    values = w.validate_fields(kind["template"], data["details"], attachments)
    impact = data.get("impact")
    level = w.priority_for(kind["template"], impact, values, now.date())
    try:
        dep = int(data.get("department_id") or 0)
    except (TypeError, ValueError):
        dep = 0
    cursor.execute(
        "SELECT head_user_id FROM departments WHERE id=%s AND is_active", (dep,)
    )
    department = cursor.fetchone()
    if not department:
        raise ValueError("Выберите отдел")
    # ТЗ §5: ночью Disaster оформляет старший смены, руководитель линии — или дежурный
    # IT сам, по звонку (staff — исполнители доски, руководитель IT и суперадмин).
    if (
        level == "Disaster"
        and not w.in_shift(now)
        and not (actor["shift_lead"] or actor["staff"] or department[0] == actor["id"])
    ):
        raise ValueError(
            "Ночью Disaster оформляет старший смены, руководитель линии или дежурный IT"
        )
    route = next(
        (
            r
            for r in config["routes"]
            if r["department_id"] == dep
            and (r["park"] == values.get("park") or r["line"] == values.get("line"))
        ),
        None,
    )
    if route and kind["template"] in ("calls", "routing"):
        values["line"], values["pbx"] = route["line"], route["pbx"]
    return {
        "kind": kind,
        "level": level,
        "impact": impact,
        "department": dep,
        "phone": str(data.get("phone") or "")[:80],
        "problem": str(data.get("problem") or "").strip()[:20000],
        "values": values,
        "deadlines": w.deadlines(now, level, kind["template"], values),
    }


def day_targets(team):
    """Кому днём идут уведомления стола: кто на смене по графику, а если смен IT в
    графике нет вовсе — всем исполнителям доски (иначе о новой заявке не узнал бы никто)."""
    return [p["id"] for p in team if p["on_shift"]] or [p["id"] for p in team]


def insert_case(cursor, task, number, info, uid, now, hr_event=None):
    kind, level = info["kind"], info["level"]
    team = roster(cursor, now.date())
    # «Кому направлять» у категории (ТЗ §2: от типа зависит автоназначение) — исполнитель
    # заявки на столе сразу; «Взять» по-прежнему засчитывает реакцию тому, кто взял.
    owner = kind.get("executor_id")
    if owner not in {p["id"] for p in team}:
        owner = None
    cursor.execute(
        """INSERT INTO ith_cases(task_id,kind,kind_name,template,department_id,phone,impact,fields,
                       priority,state,owner_id,opened_at,response_due,restore_due,solve_due,last_update,
                       hr_event_id,problem)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'new',%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            task,
            kind["id"],
            kind["name"],
            kind["template"],
            info["department"],
            info["phone"],
            info["impact"],
            Json(info["values"]),
            level,
            owner,
            now,
            *info["deadlines"],
            now,
            hr_event,
            info.get("problem"),
        ),
    )
    urgent = level in ("High", "Disaster")
    duty = contacts(cursor, now) if urgent else []
    targets = day_targets(team) + [owner]
    if urgent:
        if w.in_shift(now):
            targets += [p["id"] for p in duty if p["label"] == "Руководитель IT"]
        else:
            targets = [p["id"] for p in duty if p["label"] == "Основной"]
    notify(
        cursor,
        task,
        "new",
        targets,
        f"Новая заявка ITH-{number} · {level} · {kind['name']}",
        urgent,
    )
    return duty


CASE_SELECT = """
    SELECT c.*,t.project_number,t.subject,t.description,t.created_by,u.name AS requester,
           h.name AS owner,d.name AS department
      FROM ith_cases c JOIN tasks t ON t.id=c.task_id
      JOIN task_projects p ON p.id=t.project_id AND p.code='ITH' AND NOT p.is_archived
      LEFT JOIN users u ON u.id=t.created_by LEFT JOIN users h ON h.id=c.owner_id
      LEFT JOIN departments d ON d.id=c.department_id
     WHERE (%s OR EXISTS (SELECT 1 FROM task_project_members task_pm_me
               WHERE task_pm_me.project_id=p.id AND task_pm_me.user_id=%s AND task_pm_me.access_level='member'
               AND task_pm_me.is_executor AND NOT ({private})) OR t.created_by=%s OR c.owner_id=%s
            OR EXISTS (SELECT 1 FROM task_assignees a WHERE a.task_id=t.id AND a.user_id=%s)
            OR EXISTS (SELECT 1 FROM task_watchers v WHERE v.task_id=t.id AND v.user_id=%s)
            OR c.department_id IN (SELECT id FROM departments WHERE head_user_id=%s))
"""


def visible(cursor, actor, task=None, lock=False, since=None, until=None):
    from db.core import _TASK_MANAGER_PRIVATE_SQL

    uid = actor["id"]
    args = [actor["manager"], uid, uid, uid, uid, uid, uid]
    sql = CASE_SELECT.format(private=_TASK_MANAGER_PRIVATE_SQL)
    if task is not None:
        sql += " AND c.task_id=%s"
        args.append(task)
    if since and until:
        sql += " AND c.opened_at >= %s AND c.opened_at < %s"
        args.extend([since, until])
    elif task is None:
        sql += " AND (c.state NOT IN ('closed','resolved') OR c.resolved_at >= %s)"
        args.append(local_now() - timedelta(days=1))
    cursor.execute(sql + (" FOR UPDATE OF c,t" if lock else ""), args)
    found = rows(cursor)
    if task is not None and not found:
        raise PermissionError("Заявка недоступна")
    return found


def decorate(item, now):
    anchor = item["paused_at"] or item["resolved_at"] or now
    item["response_late"] = (item["taken_at"] or anchor) > item["response_due"]
    item["solution_late"] = anchor > item["solve_due"]
    pending = [("Решение", item["solve_due"], 2)]
    if not item["resolved_at"]:
        if not item["taken_at"]:
            pending.append(("Реакция", item["response_due"], 0))
        if item["restore_due"] and not item["restored_at"]:
            pending.append(("Восстановление", item["restore_due"], 1))
    item["sla_stage"], due, index = min(pending, key=lambda stage: stage[1])
    item["remaining"] = round(w.elapsed_minutes(anchor, due, item["priority"]), 1)
    item["warning"] = item["remaining"] <= w.SLA[item["priority"]][index] / 4
    item["age_minutes"] = (now - item["opened_at"]).total_seconds() / 60
    item["night_call"] = not w.in_shift(item["opened_at"]) and item["priority"] in (
        "High",
        "Disaster",
    )
    for key, time_key in (
        ("reaction_minutes", "taken_at"),
        ("solution_minutes", "resolved_at"),
    ):
        item[key] = (
            w.elapsed_minutes(item["opened_at"], item[time_key], item["priority"])
            if item[time_key]
            else None
        )
    if item["solution_minutes"] is not None:
        item["solution_minutes"] = max(
            0, item["solution_minutes"] - item["paused_minutes"]
        )
    return item


PBX_TYPES = ("Внутренняя в офисе", "Внешняя на сервере", "Внешняя облачная")
ROUTE_FIELDS = (
    "park",
    "line",
    "pbx",
    "pbx_type",
    "location",
    "provider",
    "incoming",
    "ivr",
    "queues",
    "sip",
    "outgoing",
    "reserve",
    "responsible",
)


def clean_route(raw):
    if not isinstance(raw, dict):
        raise ValueError("Проверьте схему маршрутизации")
    result = {key: str(raw.get(key) or "").strip()[:2000] for key in ROUTE_FIELDS}
    result["department_id"] = int(raw.get("department_id") or 0)
    if not result["department_id"] or not result["line"] or not result["pbx"]:
        raise ValueError("Для схемы нужны отдел, линия и АТС")
    if result["pbx_type"] and result["pbx_type"] not in PBX_TYPES:
        raise ValueError("Выберите тип АТС")
    result["ivr_audio_id"] = (
        int(raw["ivr_audio_id"]) if raw.get("ivr_audio_id") else None
    )
    return result


def validate_route(cursor, route):
    cursor.execute(
        "SELECT 1 FROM departments WHERE id=%s AND is_active", (route["department_id"],)
    )
    if not cursor.fetchone():
        raise ValueError("Выберите действующий отдел")
    if route["ivr_audio_id"]:
        cursor.execute(
            "SELECT 1 FROM ith_ivr_audio WHERE id=%s AND department_id=%s AND line=%s",
            (route["ivr_audio_id"], route["department_id"], route["line"]),
        )
        if not cursor.fetchone():
            raise ValueError("Запись IVR не принадлежит этой линии")


def save_settings(cursor, actor, data):
    if not actor["manager"]:
        raise PermissionError("Настройки меняют руководитель IT и суперадминистраторы")
    old, _ = settings(cursor)
    config = dict(old)
    types = data.get("types")
    if not isinstance(types, list) or not 1 <= len(types) <= 100:
        raise ValueError("В справочнике должно быть от 1 до 100 категорий")
    config["types"] = []
    for t in types:
        if (
            not isinstance(t, dict)
            or not re.fullmatch(r"[\w-]{1,64}", str(t.get("id", "")))
            or t.get("template") not in w.FIELDS
        ):
            raise ValueError("Проверьте тип заявки")
        name = str(t.get("name") or "").strip()
        if (
            not name
            or len(name) > 160
            or any(
                x["name"].casefold() == name.casefold() or x["id"] == t["id"]
                for x in config["types"]
            )
        ):
            raise ValueError("У каждой категории должно быть уникальное название")
        entry = {"id": t["id"], "name": name, "template": t["template"]}
        if t.get("executor_id"):
            executor = int(t["executor_id"])
            if executor not in {p["id"] for p in roster(cursor, local_now().date())}:
                raise ValueError("Выберите действующего исполнителя доски")
            entry["executor_id"] = executor
        config["types"].append(entry)
    for key in ("systems", "programs"):
        if not isinstance(data.get(key), list) or len(data[key]) > 200:
            raise ValueError("Проверьте справочник программ")
        config[key] = list(
            dict.fromkeys(str(x).strip()[:150] for x in data[key] if str(x).strip())
        )
    config["routes"] = [clean_route(r) for r in data.get("routes", [])]
    if len(
        {(r["department_id"], r["line"].casefold()) for r in config["routes"]}
    ) != len(config["routes"]):
        raise ValueError("Линия должна быть уникальна в пределах отдела")
    for r in config["routes"]:
        validate_route(cursor, r)
    ids = sorted({int(i) for i in data.get("group_ids", [])})
    cursor.execute(
        "SELECT id FROM it_ticket_channels WHERE id=ANY(%s) AND chat_type IN ('group','supergroup') AND is_active",
        (ids,),
    )
    if set(ids) != {r[0] for r in cursor.fetchall()}:
        raise ValueError("Выберите активную группу, в которую добавлен бот")
    config["group_ids"] = ids
    cursor.execute(
        "UPDATE ith_settings SET data=%s,revision=revision+1 WHERE id=1 AND revision=%s",
        (Json(config), data.get("revision")),
    )
    if not cursor.rowcount:
        raise ValueError("Настройки уже изменились. Откройте их заново")
    if old["routes"] != config["routes"]:
        history(
            cursor,
            None,
            actor["id"],
            "routing",
            json.dumps(
                {"before": old["routes"], "after": config["routes"]}, ensure_ascii=False
            ),
        )


def save_duty(cursor, actor, day, primary, reserve, repeat=1):
    if not actor["manager"]:
        raise PermissionError(
            "Менять дежурство может руководитель IT или суперадминистратор"
        )
    eligible = {p["id"]: p["name"] for p in roster(cursor, day)}
    if not 1 <= repeat <= 92:
        raise ValueError("Можно записать от 1 до 92 ночей подряд")
    if primary == reserve:
        raise ValueError("Основной и резервный дежурные — разные люди")
    if not {primary, reserve} <= set(eligible):
        raise ValueError("Выберите исполнителей доски IT Helpdesk")
    for index in range(repeat):
        pair = (primary, reserve) if index % 4 < 2 else (reserve, primary)
        night = day + timedelta(days=index)
        cursor.execute(
            """INSERT INTO ith_duty VALUES (%s,%s,%s) ON CONFLICT(night) DO UPDATE
                          SET primary_id=excluded.primary_id,reserve_id=excluded.reserve_id""",
            (night, *pair),
        )
        history(
            cursor,
            None,
            actor["id"],
            "duty",
            f"{night:%d.%m.%Y}: основной {eligible[pair[0]]}, резерв {eligible[pair[1]]}",
        )


def change_case(cursor, actor, task, data):
    case = visible(cursor, actor, task, lock=True)[0]
    action, old, uid = data.get("action"), case["state"], actor["id"]
    # Комментарий заявку не меняет — чужое действие в другой вкладке ему не помеха.
    if action != "comment" and data.get("revision") != case["revision"]:
        raise ValueError("Заявку только что изменили — карточка обновлена. Проверьте и повторите")
    now = local_now()
    note = str(data.get("comment") or "").strip()[:4000]
    creator = case["created_by"] == uid
    if action in ("closed", "returned", "contact"):
        if not creator:
            raise PermissionError("Это действие доступно заявителю")
    elif action != "comment" and not actor["staff"]:
        raise PermissionError("Для этого действия нужны права IT")
    if old == "closed":
        raise ValueError("Заявка закрыта")
    changes = {}
    transitions = {
        "active": ("new", "returned", "waiting"),
        "waiting": ("active",),
        "resolved": ("active",),
        "closed": ("resolved",),
        "returned": ("resolved",),
    }
    if action in transitions:
        if old not in transitions[action]:
            raise ValueError("Переход из этого статуса недоступен")
        if action in ("resolved", "returned") and not note:
            raise ValueError("Добавьте комментарий")
        changes["state"] = action
        if action == "active":
            if old == "waiting":
                elapsed = w.elapsed_minutes(case["paused_at"], now, case["priority"])
                for key in ("restore_due", "solve_due"):
                    if case[key]:
                        changes[key] = w.add_minutes(
                            case[key], elapsed, case["priority"]
                        )
                changes.update(
                    paused_at=None,
                    wait_reason=None,
                    paused_minutes=case["paused_minutes"] + elapsed,
                )
            changes.update(owner_id=uid, taken_at=case["taken_at"] or now)
        elif action == "waiting":
            if note not in w.WAIT_REASONS:
                raise ValueError("Выберите причину ожидания")
            changes.update(paused_at=now, wait_reason=note)
        elif action == "returned":
            changes.update(
                resolved_at=None,
                solve_due=w.add_minutes(
                    now, w.SLA[case["priority"]][2], case["priority"]
                ),
            )
        elif action == "resolved":
            if case["template"] == "routing" and not case["route_updated"]:
                raise ValueError("Сначала внесите изменения в схему маршрутизации")
            changes.update(resolved_at=now)
            if case["restore_due"] and not case["restored_at"]:
                changes["restored_at"] = now
        note = " · ".join(filter(None, [w.STATUSES[action], note]))
    elif action == "priority":
        level = data.get("priority")
        if not note or level not in w.SLA or level == case["priority"]:
            raise ValueError("Выберите новую категорию приоритета и укажите причину")
        # Уже израсходованное время учитываем по прежнему календарю.
        anchor = case["paused_at"] or now
        for index, key in enumerate(("response_due", "restore_due", "solve_due")):
            # Наступившее не пересчитываем: иначе смена приоритета задним числом
            # меняла бы «реакцию в срок» в отчёте (и «отмывала» опоздание понижением).
            if (key == "response_due" and case["taken_at"]) or (
                key == "restore_due" and case["restored_at"]
            ):
                continue
            old_budget, new_budget = w.SLA[case["priority"]][index], w.SLA[level][index]
            if new_budget is None:
                changes[key] = None
            elif old_budget is not None and case[key]:
                used = old_budget - w.elapsed_minutes(
                    anchor, case[key], case["priority"]
                )
                remaining = new_budget - used
                changes[key] = w.add_minutes(anchor, remaining, level)
            else:
                changes[key] = w.add_minutes(case["opened_at"], new_budget, level)
        changes["priority"] = level
        note = f"{case['priority']} → {level}. {note}"
    elif action == "assign":
        owner = int(data.get("owner_id") or 0)
        team = {p["id"]: p["name"] for p in roster(cursor, now.date())}
        if owner not in team or old == "new":
            raise ValueError("Сначала возьмите заявку и выберите исполнителя доски")
        changes["owner_id"] = owner
        note = f"Исполнитель · {team[owner]}"
    elif (
        action == "restore"
        and old == "active"
        and case["restore_due"]
        and not case["restored_at"]
    ):
        changes["restored_at"] = now
        note = "Работа восстановлена. " + note
    elif action == "contact" and data.get("result") in w.CONTACT_RESULTS:
        changes["contact_result"] = data["result"]
        note = "Вызов дежурного · " + data["result"]
    elif action == "routing" and case["template"] == "routing":
        route = clean_route(data.get("route"))
        validate_route(cursor, route)
        if route["department_id"] != case["department_id"] or route["line"] != case[
            "fields"
        ].get("line"):
            raise ValueError("Схема должна соответствовать отделу и линии заявки")
        cursor.execute("SELECT data,revision FROM ith_settings WHERE id=1 FOR UPDATE")
        config, revision = cursor.fetchone()
        if data.get("route_revision", revision) != revision:
            raise ValueError(
                "Схема или справочник изменились. Откройте форму изменения схемы заново"
            )
        previous = next(
            (
                r
                for r in config["routes"]
                if (r["department_id"], r["line"])
                == (route["department_id"], route["line"])
            ),
            None,
        )
        if route == previous:
            raise ValueError("Внесите изменение в схему")
        config["routes"] = [r for r in config["routes"] if r != previous] + [route]
        cursor.execute(
            "UPDATE ith_settings SET data=%s,revision=revision+1 WHERE id=1",
            (Json(config),),
        )
        changes["route_updated"] = True
        note = json.dumps({"before": previous, "after": route}, ensure_ascii=False)
    elif (
        action == "purchase"
        and case["template"] == "supply"
        and not case["purchase_id"]
    ):
        from payments import access as payment_access
        from payments import queries

        if not payment_access.can_create_request({"user_id": uid}):
            raise PermissionError("Нет доступа к заявкам на закуп")
        name = case["fields"]["equipment"]
        base = (os.getenv("TASK_WEB_APP_BASE_URL") or "https://icorehub.kz").rstrip("/")
        fields = {
            "expense_name": name,
            "request_kind": "purchase",
            "object_type": "goods",
            "department_id": case["department_id"],
            "department_name": case["department"],
            "due_on": case["fields"]["wanted_date"],
            "justification": f"Нет на складе. ITH-{case['project_number']}",
            "notes": f"{base}/?view=tasks&task=ITH-{case['project_number']}",
        }
        purchase = queries.create_request(
            cursor,
            fields=fields,
            items=[{"name": name, "quantity": int(case["fields"]["quantity"])}],
            actor=actor,
            initiator=actor,
            system_comment=fields["justification"],
        )
        note = f"Создана заявка на закуп №{purchase}"
        changes["purchase_id"] = purchase
    elif action != "comment" or not note:
        raise ValueError("Проверьте действие и заполните комментарий")
    changes.update(revision=case["revision"] + 1, last_update=now)
    assignments = ", ".join(key + "=%s" for key in changes)
    cursor.execute(
        "UPDATE ith_cases SET " + assignments + " WHERE task_id=%s",
        (*changes.values(), task),
    )
    history(cursor, task, uid, action, note)
    if "owner_id" in changes:
        owner = changes["owner_id"]
        cursor.execute("UPDATE tasks SET assigned_to=%s WHERE id=%s", (owner, task))
        cursor.execute("DELETE FROM task_assignees WHERE task_id=%s", (task,))
        cursor.execute(
            "INSERT INTO task_assignees(task_id,user_id,added_by) VALUES (%s,%s,%s)",
            (task, owner, uid),
        )
    if "state" in changes:
        state = {
            "active": "in_progress",
            "waiting": "in_progress",
            "resolved": "completed",
            "closed": "accepted",
            "returned": "returned",
        }[action]
        cursor.execute(
            """UPDATE tasks SET status=%s,updated_at=%s,started_at=COALESCE(started_at,%s),
                       completed_at=CASE WHEN %s='completed' THEN %s ELSE completed_at END,
                       completion_summary=CASE WHEN %s='completed' THEN %s ELSE completion_summary END WHERE id=%s""",
            (state, now, changes.get("taken_at"), state, now, state, note, task),
        )
        cursor.execute(
            "INSERT INTO task_status_history(task_id,status_code,changed_by,comment) VALUES (%s,%s,%s,%s)",
            (task, state, uid, note),
        )
    if "solve_due" in changes:
        cursor.execute(
            "UPDATE tasks SET due_at=%s,priority=%s WHERE id=%s",
            (
                changes["solve_due"],
                w.TASK_PRIORITY[changes.get("priority", case["priority"])],
                task,
            ),
        )
    if action in ("active", "waiting", "resolved", "priority", "returned"):
        target = case["owner_id"] if action == "returned" else case["created_by"]
        notice = "Решено, подтвердите. " + note if action == "resolved" else note
        notify(
            cursor,
            task,
            f"{action}/{changes['revision']}",
            [target],
            f"ITH-{case['project_number']} · {notice}",
            action in ("waiting", "resolved", "returned"),
        )
