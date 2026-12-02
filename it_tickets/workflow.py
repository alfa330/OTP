"""Правила IT Helpdesk. Все даты SLA — местное время iCORE."""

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
STATUSES = {
    "new": "Новая",
    "active": "В работе",
    "waiting": "Ожидание",
    "resolved": "Решено",
    "returned": "Возвращено",
    "closed": "Закрыто",
}
WAIT_REASONS = ("Ждём пользователя", "Ждём поставщика", "Ждём согласования")
CONTACT_RESULTS = ("Основной", "Резервный", "Руководитель IT", "Не дозвонился")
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
    attachment=None,
):
    return {
        "key": key,
        "label": label,
        "type": kind,
        "required": required,
        "options": options or [],
        "directory": directory,
        "when": when,
        "attachment": attachment,
    }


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
        field("model_employee", "Доступы как у", directory="people", required=False),
        field(
            "successor",
            "Кому передать почту и данные",
            directory="people",
            when=["action", "Удалить"],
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
    if impact not in IMPACT:
        raise ValueError("Укажите, сколько людей не может работать")
    # ТЗ §3: «УЗ для сотрудника, который выходит завтра» — Medium; выход сегодня (или уже
    # вышел) ещё срочнее. Даты ISO сравниваются строкой.
    imminent_hire = values.get("action") == "Создать" and bool(
        values.get("employment_date")
    ) and values["employment_date"] <= (today + timedelta(days=1)).isoformat()
    floor = template in ("calls", "hardware", "software") or (
        template == "accounts" and (values.get("action") == "Удалить" or imminent_hire)
    )
    rank = max(int(floor), LEVELS.index(IMPACT[impact]))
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
        key, cond = f["key"], f["when"]
        if cond and values.get(cond[0]) not in cond[1:]:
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
