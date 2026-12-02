from datetime import date, timedelta
from functools import wraps
from io import BytesIO
from pathlib import Path

from flask import Response, g, jsonify, request, send_file

from . import desk
from . import workflow as w


def wire(bp, db, require_api_key):
    def route(path, methods=("GET",)):
        def register(fn):
            @bp.route("/it_tickets/desk" + path, methods=methods)
            @require_api_key
            @wraps(fn)
            def handler(**params):
                uid = getattr(g, "user_id", None)
                if not uid:
                    return jsonify(error="Требуется вход"), 401
                try:
                    if (
                        request.is_json
                        and request.method in ("PUT", "POST")
                        and not isinstance(request.get_json(silent=True), dict)
                    ):
                        raise ValueError("Проверьте данные запроса")
                    with db._get_cursor() as cursor:
                        actor = desk.access(cursor, int(uid))
                        result = fn(cursor, actor, **params)
                    return result if isinstance(result, Response) else jsonify(result)
                except PermissionError as exc:
                    return jsonify(error=str(exc)), 403
                except (KeyError, TypeError, ValueError) as exc:
                    return jsonify(
                        error=str(exc)
                        if isinstance(exc, ValueError)
                        else "Проверьте данные"
                    ), 400

            return handler

        return register

    @route("/form")
    def desk_form(cursor, actor):
        config, _ = desk.settings(cursor)
        cursor.execute("SELECT id,name FROM departments WHERE is_active ORDER BY name")
        departments = desk.rows(cursor)
        cursor.execute(
            """SELECT DISTINCT job_title FROM users WHERE COALESCE(job_title,'')<>'' ORDER BY job_title"""
        )
        positions = [r[0] for r in cursor.fetchall()]
        cursor.execute(
            "SELECT DISTINCT name FROM users WHERE COALESCE(status,'working') NOT IN ('fired','dismissal') ORDER BY name"
        )
        people = [r[0] for r in cursor.fetchall()]
        routes = [
            {k: r[k] for k in ("department_id", "park", "line", "pbx")}
            for r in config["routes"]
        ]
        return {
            "types": config["types"],
            "fields": w.FIELDS,
            "impact": list(w.IMPACT),
            "actor": actor,
            "departments": departments,
            "routes": routes,
            "directories": {
                "programs": config["programs"],
                "systems": config["systems"],
                "positions": positions,
                "people": people,
            },
        }

    def audio_scope(cursor, actor, department, line, write):
        if actor["manager"]:
            return
        task = int(request.values.get("task") or 0)
        case = desk.visible(cursor, actor, task)[0]
        if (
            case["department_id"] != department
            or case["fields"].get("line") != line
            or (
                write
                and not (
                    actor["staff"]
                    and case["template"] == "routing"
                    and case["state"] in ("new", "active", "waiting", "returned")
                )
            )
        ):
            raise PermissionError("Запись IVR недоступна")

    @route("/audio", ("GET", "POST"))
    def desk_audio(cursor, actor):
        department, line = (
            int(request.values.get("department_id") or 0),
            (request.values.get("line") or "").strip(),
        )
        if not department or not line or len(line) > 2000:
            raise ValueError("Сначала выберите отдел и линию")
        audio_scope(cursor, actor, department, line, request.method == "POST")
        if request.method == "POST":
            upload = request.files.get("audio")
            mime_by_suffix = {
                ".mp3": "audio/mpeg",
                ".wav": "audio/wav",
                ".ogg": "audio/ogg",
                ".m4a": "audio/mp4",
            }
            mime = (
                mime_by_suffix.get(Path(upload.filename or "").suffix.lower())
                if upload
                else None
            )
            if not mime:
                raise ValueError("Выберите аудиозапись MP3, WAV, OGG или M4A")
            content = upload.stream.read(10 * 1024 * 1024 + 1)
            if not 0 < len(content) <= 10 * 1024 * 1024:
                raise ValueError("Размер аудиозаписи должен быть до 10 МБ")
            cursor.execute(
                """INSERT INTO ith_ivr_audio(department_id,line,file_name,mime,audio,actor_id)
                              VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
                (
                    department,
                    line,
                    Path(upload.filename).name[:255],
                    mime,
                    content,
                    actor["id"],
                ),
            )
            return {"id": cursor.fetchone()[0]}
        cursor.execute(
            """SELECT id,file_name,uploaded_at FROM ith_ivr_audio WHERE department_id=%s AND line=%s
                          ORDER BY id DESC""",
            (department, line),
        )
        return {"versions": desk.rows(cursor)}

    @route("/audio/<int:version>")
    def desk_audio_file(cursor, actor, version):
        cursor.execute(
            "SELECT department_id,line,file_name,mime FROM ith_ivr_audio WHERE id=%s",
            (version,),
        )
        meta = cursor.fetchone()
        if not meta:
            raise ValueError("Запись не найдена")
        audio_scope(cursor, actor, meta[0], meta[1], False)
        cursor.execute("SELECT audio FROM ith_ivr_audio WHERE id=%s", (version,))
        return send_file(
            BytesIO(bytes(cursor.fetchone()[0])),
            mimetype=meta[3],
            as_attachment=True,
            download_name=meta[2],
        )

    @route("/settings", ("GET", "PUT"))
    def desk_settings(cursor, actor):
        if not actor["manager"]:
            raise PermissionError(
                "Настройки доступны руководителю IT и суперадминистраторам"
            )
        if request.method == "PUT":
            desk.save_settings(cursor, actor, request.get_json() or {})
        config, revision = desk.settings(cursor)
        cursor.execute(
            "SELECT id,title FROM it_ticket_channels WHERE is_active AND chat_type IN ('group','supergroup') ORDER BY title"
        )
        groups = desk.rows(cursor)
        cursor.execute("SELECT id,name FROM departments WHERE is_active ORDER BY name")
        departments = desk.rows(cursor)
        cursor.execute("""SELECT h.at,h.kind,h.detail,u.name FROM ith_history h LEFT JOIN users u ON u.id=h.actor_id
                          WHERE task_id IS NULL ORDER BY h.id DESC LIMIT 100""")
        return dict(
            **config,
            revision=revision,
            groups=groups,
            templates=w.DEFAULT_TYPES,
            departments=departments,
            history=desk.rows(cursor),
        )

    @route("/duty", ("GET", "PUT"))
    def desk_duty(cursor, actor):
        today = desk.local_now().date()
        if request.method == "PUT":
            data = request.get_json() or {}
            desk.save_duty(
                cursor,
                actor,
                date.fromisoformat(data["day"]),
                int(data["primary"]),
                int(data["reserve"]),
                int(data.get("days", 1)),
            )
        start = (
            date.fromisoformat(request.args["start"])
            if request.args.get("start")
            else today
        )
        cursor.execute(
            "SELECT * FROM ith_duty WHERE night BETWEEN %s AND %s ORDER BY night",
            (start, start + timedelta(days=91)),
        )
        return {
            "dates": [
                {**r, "night": r["night"].isoformat()} for r in desk.rows(cursor)
            ],
            "team": desk.roster(cursor, start),
        }

    @route("")
    def desk_board(cursor, actor):
        now = desk.local_now()
        start, end = request.args.get("from"), request.args.get("to")
        since = date.fromisoformat(start) if start else None
        until = date.fromisoformat(end) + timedelta(days=1) if end else None
        if bool(since) != bool(until) or since and not 0 < (until - since).days <= 366:
            raise ValueError("Выберите период от 1 до 366 дней")
        items = [
            desk.decorate(c, now)
            for c in desk.visible(cursor, actor, since=since, until=until)
        ]
        for item in items:
            item["fields"] = {"park": item["fields"].get("park")}
            for key in ("problem", "description", "phone"):
                item.pop(key, None)
        team = desk.roster(cursor, now.date())
        ids = [r["task_id"] for r in items]
        cursor.execute(
            """SELECT task_id,kind,detail FROM ith_history WHERE task_id=ANY(%s)
                          AND kind IN ('returned','priority','contact') ORDER BY id""",
            (ids,),
        )
        events = desk.rows(cursor)
        cursor.execute(
            """SELECT id,task_id,message FROM ith_notice WHERE user_id=%s AND read_at IS NULL
                          AND task_id=ANY(%s) ORDER BY id DESC LIMIT 50""",
            (actor["id"], ids),
        )
        notices = desk.rows(cursor)
        return {
            "items": items,
            "events": events,
            "actor": actor,
            "team": team,
            "contacts": desk.shift_contacts(cursor, now, team),
            "today": now.date().isoformat(),
            "notices": notices,
        }

    @route("/<int:task>", ("GET", "POST"))
    def desk_card(cursor, actor, task):
        if request.method == "POST":
            desk.change_case(cursor, actor, task, request.get_json() or {})
        case = desk.decorate(desk.visible(cursor, actor, task)[0], desk.local_now())
        cursor.execute(
            "UPDATE ith_notice SET read_at=now() WHERE user_id=%s AND task_id=%s AND read_at IS NULL",
            (actor["id"], task),
        )
        cursor.execute(
            """SELECT h.kind,h.detail,h.at,u.name FROM ith_history h LEFT JOIN users u ON u.id=h.actor_id
                          WHERE task_id=%s ORDER BY h.id DESC""",
            (task,),
        )
        events = desk.rows(cursor)
        cursor.execute(
            "SELECT id,file_name FROM task_attachments WHERE task_id=%s ORDER BY id",
            (task,),
        )
        files = desk.rows(cursor)
        config, route_revision = desk.settings(cursor)
        lines = [
            r
            for r in config["routes"]
            if r["department_id"] == case["department_id"]
            and (
                r["line"] == case["fields"].get("line")
                or r["park"] == case["fields"].get("park")
            )
        ]
        # «Нет на складе · создать закуп» — только тем, кого пускает «Оплата счетов»
        # (payments.access): иначе кнопка отвечала бы 403.
        can_purchase = False
        if case["template"] == "supply" and not case["purchase_id"] and actor["staff"]:
            from payments import access as payment_access

            can_purchase = bool(payment_access.can_create_request({"user_id": actor["id"]}))
        return {
            "item": case,
            "events": events,
            "files": files,
            "routes": lines,
            "route_revision": route_revision,
            "labels": {f["key"]: f["label"] for f in w.FIELDS[case["template"]]},
            "contacts": desk.shift_contacts(cursor, desk.local_now()),
            "team": desk.roster(cursor, desk.local_now().date()),
            "actor": dict(actor, can_purchase=can_purchase),
        }
