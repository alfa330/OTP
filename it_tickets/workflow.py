"""Правила заявки в IT по ТЗ IC-4 «доработка рабочего стола IT Helpdesk».

Категория заявки (тип запроса, ТЗ §2) выбирается первой и задаёт поля формы (§6) и
приоритет по умолчанию (§3); ответ «Сколько людей не может работать?» (по желанию) —
приоритет по массовости; из приоритета — срок решения по SLA (§4). Приоритет и срок ложатся в
обычные поля задачи на доске ITH (точка срочности и срок на карточке нашей доски).

Модуль чистый (только datetime): гоняется тестами без базы. Все даты — местное время
iCORE без пояса, как tasks.due_at.
"""

from datetime import date, datetime, time, timedelta

LEVELS = ("Low", "Medium", "High", "Disaster")
IMPACT = {
    "Только я": "Low",
    "2–3 человека": "Low",
    "Больше 3 человек или узкий специалист": "Medium",
    "Весь отдел или линия": "High",
    "Весь офис": "Disaster",
}
# Реакция, восстановление и полное решение в минутах.
SLA = {
    "Low": (240, None, 2160),
    "Medium": (60, None, 720),
    "High": (15, 120, 480),
    "Disaster": (10, 60, 240),
}
TASK_PRIORITY = {
    "Low": "normal",
    "Medium": "normal",
    "High": "urgent",
    "Disaster": "critical",
}
# Приоритет ТЗ → «срочность» журнала заявок it_tickets (шкала ИИ low…critical).
LOG_PRIORITY = {
    "Low": "low",
    "Medium": "medium",
    "High": "high",
    "Disaster": "critical",
}
EQUIPMENT = [
    "ПК",
    "Ноутбук",
    "Монитор",
    "Гарнитура",
    "Телефон",
    "Принтер",
    "Роутер / сеть",
    "Другое",
]
DEFAULT_TYPES = {
    "accounts": "Создание / удаление учётных записей",
    "calls": "Ошибки телефонии",
    "routing": "Настройки телефонии",
    "hardware": "Не работает оборудование",
    "software": "Не работает программа",
    "supply": "Установка / настройка / выдача оборудования",
    "other": "Другое",
}


def field(
    key,
    label,
    kind="text",
    *,
    options=None,
    required=True,
    directory=None,
    when=None,
    when_checked=None,
    attachment=None,
    hint=None,
):
    """Поле категории. when — [поле, *значения]: показано, только если у поля одно из
    значений. when_checked — [поле со списком, *слова]: и только если там отмечен пункт,
    в названии которого есть одно из слов (без учёта регистра). Условия два, а не одно
    общее: открытая со старой формой вкладка читает только when и покажет поле шире, но
    не спрячет нужное серверу. hint — пояснение под «i» у подписи."""
    return {
        "key": key,
        "label": label,
        "type": kind,
        "required": required,
        "options": options or [],
        "directory": directory,
        "when": when,
        "when_checked": when_checked,
        "attachment": attachment,
        "hint": hint,
    }


# Справочник «Системы» правит IT: «Корпоративная почта», «Почта Gmail», «Gmail» — тоже почта.
MAIL_WORDS = ("почт", "mail")


def field_shown(f, values):
    """Поле показано в форме (и проверяется сервером) при этих ответах заявителя."""
    cond = f["when"]
    if cond and values.get(cond[0]) not in cond[1:]:
        return False
    checked = f.get("when_checked")
    if checked:
        chosen = values.get(checked[0])
        chosen = chosen.casefold() if isinstance(chosen, str) else ""
        return any(word in chosen for word in checked[1:])
    return True


WORKPLACE = field("workplace", "Рабочее место / кабинет", "workplace")
FIELDS = {
    "accounts": [
        field(
            "action",
            "Действие",
            "select",
            options=["Создать", "Удалить", "Изменить доступы"],
        ),
        field("employee", "ФИО"),
        field("position", "Должность", directory="positions"),
        field("employment_date", "Дата выхода или увольнения", "date"),
        field("systems", "Системы", "multi", directory="systems"),
        # Владелец 14.12.2026: при «Удалить» копировать доступы некуда — поле было лишним;
        # «Кому передать» — только если у уволенного есть почта, и по желанию.
        field(
            "model_employee",
            "Доступы как у",
            directory="people",
            required=False,
            when=["action", "Создать", "Изменить доступы"],
            hint="Сотрудник, у которого уже есть нужные доступы: IT скопирует его права — "
            "перечислять папки, группы и программы не нужно.",
        ),
        field(
            "successor",
            "Кому передать почту и данные",
            directory="people",
            required=False,
            when=["action", "Удалить"],
            when_checked=["systems", *MAIL_WORDS],
            hint="Кому IT перешлёт почту уволенного и отдаст его файлы — письма не потеряются, "
            "данные не удалятся вместе с учётной записью. Поле появляется, когда в «Системах» "
            "отмечена почта.",
        ),
    ],
    "calls": [
        field("called", "Номер, на который звонили", "tel"),
        field("caller", "Номер, с которого звонили", "tel"),
        # Не «Масштаб»: так называется общее поле формы (сколько людей не может работать),
        # и в карточке IT стояли бы две строки «Масштаб» с разным смыслом.
        field(
            "scale",
            "Кого касается",
            "select",
            options=["Один оператор", "Несколько операторов", "Вся линия"],
        ),
        field("sip", "Внутренний номер / СИП", when=["scale", "Один оператор"]),
        field(
            "direction",
            "Направление",
            "select",
            options=["Входящие", "Исходящие", "Оба"],
        ),
        field(
            "fault",
            "Характер поломки",
            "select",
            options=[
                "Нет гудка",
                "Автоответчик провайдера",
                "Зависает в очереди",
                "Ошибка IVR",
                "Обрыв звонка",
                "Односторонняя слышимость",
                "Эхо / плохое качество",
                "Нет регистрации",
                "Другое",
            ],
        ),
        field("first_at", "Время первого случая", "datetime-local"),
        field("example", "Пример звонка (время и номер)"),
        field("park", "Парк", directory="parks"),
        field(
            "pbx_scope",
            "Отказ АТС",
            "select",
            options=["Один отдел или линия", "Все отделы этой АТС"],
            required=False,
        ),
    ],
    "routing": [
        field(
            "change",
            "Что изменить",
            "select",
            options=[
                "IVR",
                "Очередь",
                "Маршрутизация",
                "Новый номер / СИП",
                "Переадресация",
                "Расписание работы линии",
                "Запись разговоров",
            ],
        ),
        field("line", "Линия / номер", directory="lines"),
        field("wanted_date", "Желаемая дата", "date"),
        field(
            "ivr",
            "Текст или аудио для IVR",
            "textarea",
            when=["change", "IVR"],
            attachment="audio",
        ),
        field(
            "approval",
            "Согласование руководителя отдела",
            when=["change", "IVR", "Маршрутизация"],
        ),
    ],
    "hardware": [
        field("equipment", "Что не работает", "select", options=EQUIPMENT),
        field("inventory", "Инвентарный номер"),
        WORKPLACE,
        field(
            "symptom",
            "Что происходит",
            "select",
            options=[
                "Не включается",
                "Нет изображения",
                "Нет звука",
                "Нет сети",
                "Шумит или греется",
                "Другое",
            ],
        ),
        field(
            "can_move",
            "Можно пересесть на другое место?",
            "select",
            options=["Да", "Нет"],
        ),
    ],
    "software": [
        field("program", "Программа", directory="programs"),
        field(
            "symptom",
            "Что происходит",
            "select",
            options=[
                "Не запускается",
                "Ошибка",
                "Зависает",
                "Нет доступа / пароль",
                "Не работает функция",
            ],
        ),
        field("error", "Текст ошибки или скриншот", "textarea", attachment="image"),
        field(
            "scale",
            "У кого проявляется?",
            "select",
            options=["У одного", "У нескольких", "У всех"],
        ),
        field("first_at", "Когда началось", "datetime-local"),
    ],
    "supply": [
        field("equipment", "Что нужно", "select", options=EQUIPMENT),
        field("quantity", "Количество", "number"),
        field("employee", "Для кого", directory="people"),
        WORKPLACE,
        field("wanted_date", "К какой дате", "date"),
        field(
            "reason",
            "Причина",
            "select",
            options=["Новый сотрудник", "Замена сломанного", "Расширение"],
        ),
    ],
    "other": [],
}


def priority_for(template, impact, values, today):
    # «Масштаб» (сколько людей не может работать) — по желанию (владелец 11.12.2026):
    # без ответа приоритет — по одной категории, как при «Только я».
    impact = str(impact or "").strip()
    if impact and impact not in IMPACT:
        raise ValueError("В «Масштабе» нет такого варианта — выберите заново")
    # ТЗ §3: «УЗ для сотрудника, который выходит завтра» — Medium; выход сегодня (или уже
    # вышел) ещё срочнее. Даты ISO сравниваются строкой.
    imminent_hire = values.get("action") == "Создать" and bool(
        values.get("employment_date")
    ) and values["employment_date"] <= (today + timedelta(days=1)).isoformat()
    floor = template in ("calls", "hardware", "software") or (
        template == "accounts" and (values.get("action") == "Удалить" or imminent_hire)
    )
    rank = max(int(floor), LEVELS.index(IMPACT[impact]) if impact else 0)
    if template == "calls" and (
        values.get("scale") == "Вся линия" or values.get("pbx_scope")
    ):
        rank = max(rank, 3 if values.get("pbx_scope") == "Все отделы этой АТС" else 2)
    return LEVELS[rank]


def in_shift(moment):
    return 9 <= moment.hour < 21


def add_minutes(start, minutes, level):
    if minutes is None:
        return None
    if level in ("Disaster", "High"):
        return start + timedelta(minutes=minutes)
    if minutes == 0:
        return start
    left = timedelta(minutes=abs(minutes))
    while True:
        morning = start.replace(hour=9, minute=0, second=0, microsecond=0)
        evening = morning + timedelta(hours=12)
        if minutes < 0:
            start = min(start, evening)
            available = max(timedelta(), start - morning)
            if left <= available:
                return start - left
            left -= available
            start = evening - timedelta(days=1)
            continue
        start = max(start, morning)
        available = max(timedelta(), evening - start)
        if available and left <= available:
            return start + left
        left -= available
        start = morning + timedelta(days=1)


def elapsed_minutes(start, end, level):
    if end < start:
        return -elapsed_minutes(end, start, level)
    if level in ("Disaster", "High"):
        return (end - start).total_seconds() / 60
    days = (end.date() - start.date()).days

    def position(moment):
        opening = moment.replace(hour=9, minute=0, second=0, microsecond=0)
        return min(720, max(0, (moment - opening).total_seconds() / 60))

    return days * 720 + position(end) - position(start)


def deadlines(now, level, template, values):
    response, restore, resolution = (
        add_minutes(now, minutes, level) for minutes in SLA[level]
    )
    if template == "accounts" and values.get("employment_date"):
        day = date.fromisoformat(values["employment_date"])
        target = datetime.combine(day, time(9), tzinfo=now.tzinfo)
        if values.get("action") == "Удалить":
            # В день увольнения до конца смены; увольнение, внесённое задним числом, не
            # рождает заявку уже просроченной — тогда обычный срок от «сейчас».
            if target.replace(hour=21) >= now:
                resolution = target.replace(hour=21)
        elif (
            values.get("action") == "Создать"
            and elapsed_minutes(now, target, "Low") >= 720
        ):
            resolution = target
    return response, restore, resolution


def validate_fields(template, values, attachments):
    result = {}
    for f in FIELDS[template]:
        key = f["key"]
        if not field_shown(f, values):
            continue
        value = values.get(key)
        if not isinstance(value, str):
            value = ""
        value = value.strip()
        if not value:
            if f["required"] and not (
                f["attachment"]
                and any(
                    (a.get("content_type") or "").startswith(f["attachment"] + "/")
                    for a in attachments
                )
            ):
                raise ValueError("Заполните поле «{}»".format(f["label"]))
            continue
        if len(value) > 2000 or (f["options"] and value not in f["options"]):
            raise ValueError("Проверьте поле «{}»".format(f["label"]))
        try:
            if f["type"] == "number" and not (value.isdecimal() and int(value) > 0):
                raise ValueError()
            if f["type"] == "date":
                date.fromisoformat(value)
            if f["type"] == "datetime-local":
                datetime.fromisoformat(value)
        except ValueError:
            raise ValueError("Проверьте поле «{}»".format(f["label"])) from None
        result[key] = value
    if values.get("workplace") and "workplace" not in result:
        result["workplace"] = str(values["workplace"])[:2000]
    return result


# ─── Справочник категорий (ТЗ §2: «Справочник редактирует администратор IT») ───
# Владелец 01.12: «эти категории мог корректировать руководитель айти и суперадмины».
DEFAULT_SYSTEMS = ("iCore", "Почта", "СИП / телефония")
TEMPLATE_LABELS = {
    "accounts": "Учётные записи",
    "calls": "Ошибки телефонии",
    "routing": "Настройки телефонии",
    "hardware": "Оборудование",
    "software": "Программа",
    "supply": "Выдача оборудования",
    "other": "Только общие поля",
}
MAX_TYPES = 100
MAX_DIRECTORY = 200


def default_types():
    return [{"id": key, "name": name, "template": key} for key, name in DEFAULT_TYPES.items()]


def _directory(raw, default):
    if not isinstance(raw, list):
        return list(default)
    items = (str(x).strip()[:150] for x in raw)
    return list(dict.fromkeys(x for x in items if x))[:MAX_DIRECTORY]


def request_settings(data):
    """Действующие категории и справочники «Системы» / «Программа» — для чтения.

    Сохранённое берём, битые строки пропускаем; ни одной годной категории — категории ТЗ.
    """
    src = data if isinstance(data, dict) else {}
    types, seen = [], set()
    for raw in src.get("types") if isinstance(src.get("types"), list) else []:
        if not isinstance(raw, dict):
            continue
        type_id = str(raw.get("id") or "").strip()
        name = " ".join(str(raw.get("name") or "").split())[:160]
        if not type_id or not name or raw.get("template") not in FIELDS or type_id in seen:
            continue
        seen.add(type_id)
        entry = {"id": type_id, "name": name, "template": raw["template"]}
        executor = raw.get("executor_id")
        if isinstance(executor, int) and not isinstance(executor, bool) and executor > 0:
            entry["executor_id"] = raw["executor_id"]
        types.append(entry)
    return {
        "types": types or default_types(),
        "systems": _directory(src.get("systems"), DEFAULT_SYSTEMS),
        "programs": _directory(src.get("programs"), ()),
    }


def clean_request_settings(payload, executors=()):
    """Проверка сохранения справочника: понятный ValueError вместо молчаливой правки.

    executors — id исполнителей доски ITH: «Кому направлять» у категории только из них.
    """
    src = payload if isinstance(payload, dict) else {}
    raw_types = src.get("types")
    if not isinstance(raw_types, list) or not 1 <= len(raw_types) <= MAX_TYPES:
        raise ValueError("Нужна хотя бы одна категория (не больше 100)")
    types, ids, names = [], set(), set()
    allowed = set(executors)
    for index, raw in enumerate(raw_types, 1):
        if not isinstance(raw, dict):
            raise ValueError("Проверьте категории")
        name = " ".join(str(raw.get("name") or "").split())
        if not name:
            raise ValueError(f"Укажите название категории №{index}")
        if len(name) > 160:
            raise ValueError(f"Название категории «{name[:40]}…» длиннее 160 символов")
        if name.casefold() in names:
            raise ValueError(f"Категория «{name}» уже есть")
        template = raw.get("template")
        if template not in FIELDS:
            raise ValueError(f"Выберите набор полей для категории «{name}»")
        type_id = str(raw.get("id") or "").strip()
        if not type_id or type_id in ids or len(type_id) > 64:
            type_id = f"{template}-{index}"
            while type_id in ids:
                type_id += "x"
        entry = {"id": type_id, "name": name, "template": template}
        executor = raw.get("executor_id")
        if executor not in (None, "", 0):
            try:
                executor = int(executor)
            except (TypeError, ValueError):
                raise ValueError(f"Проверьте исполнителя категории «{name}»") from None
            if executor not in allowed:
                raise ValueError(f"У категории «{name}» исполнитель не из исполнителей доски IT Helpdesk")
            entry["executor_id"] = executor
        ids.add(type_id)
        names.add(name.casefold())
        types.append(entry)
    return {
        "types": types,
        "systems": _directory(src.get("systems"), DEFAULT_SYSTEMS),
        "programs": _directory(src.get("programs"), ()),
    }
