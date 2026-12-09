# -*- coding: utf-8 -*-
"""Проекты-доски раздела «Задачи» (задача #401).

ЗАЧЕМ. До сих пор «отдел задачи» нигде не хранился: его выводили из отдела
того, кто задачу поставил. Отделу этого мало — у IT, например, три разные
доски (Helpdesk, Backend, iCore), а задачу HR-отделу ставят люди из любого
отдела. Проект — явная доска со своим ключом на латинице: задача получает
номер внутри проекта, и по ключу HR-125 сразу видно, чья она.

КТО ЧТО ВИДИТ (владелец 01.12.2026: «если человек не является исполнителем доски,
он не должен видеть задачи, которые его не касаются, в общей доске и в общих
проектах, кроме суперадминов»; «руководитель отдела должна видеть все задачи по
своему проекту… а уже сотрудники ниже видят не все»):
  суперадмин          — все задачи раздела;
  руководитель доски  — все задачи доски (глава её отдела, см. ниже), даже вне состава;
  исполнитель доски   — все её задачи, если у него уровень member (`access_level`):
                        сотрудник маркетинга — кроме задач своего руководителя, в
                        которых сам не участвует (решение владельца 19.11.2026,
                        TASK_MANAGER_PRIVATE_DEPARTMENT_CODES в db/core.py); с уровнем
                        board («видит только свои») — как участник;
  участник доски и все остальные, админы раздела тоже, — только задачи, которые их
                        касаются: где они постановщик, поручитель, исполнитель или
                        наблюдатель (`task_watchers`).
Видеть — не значит действовать. Брать в работу, сдавать и принимать по-прежнему
решают исполнители задачи и поручитель: исполнитель и руководитель доски и
наблюдатель, если они не в задаче, читают её так же, как СВ-коллега (задача #298).
Админ раздела в том, что ему видно, действует по своей роли (_task_actor_tx).

ИСПОЛНИТЕЛИ И УЧАСТНИКИ (владелец 26.11.2026: «у каждой доски свои исполнители,
их можно выбирать, а остальные как участники»). Каждый человек в составе доски —
исполнитель (`task_project_members.is_executor`) или участник. Задачу доски
поручают только её исполнителям, и все её задачи видят тоже они; участник ставит
задачи доски и видит на ней только свои, исполнителем его не выбрать. 24.11.2026 исполнители были отдельным списком под
составом и убраны («отдельно выбирать не нужно»): теперь это не второй список, а
роль человека в самом составе. Доска совсем без людей — как раньше, любому из
получателей; доска с людьми, но без исполнителей, задачи не принимает (окно
«Проекты» такую не сохраняет). Поставить задачу можно всем исполнителям разом:
задача одна на всех, потолок в TASK_MAX_ASSIGNEES человек на них не действует
(ограничивает состав доски). Отделы здесь не сверяются: исполнителей назначил админ
раздела, и поручить им задачу вправе любой, кто ставит задачи на эту доску.
«Видит только свои» (уровень board) сужает исполнителя до участника; у участника
этот уровень ничего не меняет — он и так видит только свои.

РУКОВОДИТЕЛЬ ДОСКИ И ДОСТУП (владелец 01.12.2026: «руководителям каждого отдела
выдавать доступы своим сотрудникам, либо сотрудникам других отделов»). Руководитель
доски — глава отдела, к которому она привязана (task_projects.department_id →
departments.head_user_id, отдел активен). Он ведёт СОСТАВ своей доски: добавляет и
убирает людей любых отделов, ставит роль и видимость. Название, ключ, отдел,
разделы и архив по-прежнему настраивают только админы раздела — иначе глава мог
бы перевести чужую доску на свой отдел. На доску попадают только те, у кого раздел
«Задачи» уже открыт: доска раздел не открывает (решение владельца).

ЗАЯВКА НА УЧАСТИЕ («сотруднику отправлять запрос… стать участником доски, запрос
попадает руководителю данной доски и уже подтверждается»): человек из раздела
просит доступ к доске, где его нет (`task_project_join_requests`). Заявку решает
руководитель доски, а у доски без руководителя (нет отдела или у отдела нет
главы) — суперадмины; админ раздела решает любую. Принятая заявка ставит человека
в состав участником — на доске он видит свои задачи; все её задачи он увидит,
когда его сделают исполнителем в составе.

НАБЛЮДАТЕЛИ (владелец 01.12.2026: «вернуть добавление наблюдателей»). Наблюдатель —
любой, у кого есть раздел «Задачи», а не только человек доски: он видит эту одну
задачу, даже если в составе доски его нет, и только смотрит. Зовёт его постановщик.
До 01.12 звать можно было лишь людей доски с отметкой «видит только свои», а после
переноса 26.11 таких не осталось — кнопка пропала у всех.

ЛИЧНАЯ ДОСКА (задача IC-8, ТЗ §05 — «на данный момент» без оргструктуры, владелец
07.12.2026: «реализуем именно личные доски, адаптируй под здешний наш формат»). Своя
доска у каждого, кому открыт раздел: заводится сама при первом входе в раздел
(`board_type = 'personal'`, `owner_user_id`; ключ P448 — по id сотрудника, на экране —
«Личная доска»). Задачи туда ставит только владелец и только себе. Состава, разделов
и настроек у неё нет: в окно «Доски» она не попадает, проситься на неё нельзя. Видят её
задачи, кроме владельца, суперадмин и руководители владельца — как в ТЗ («руководитель
видит личные доски подчинённых»), в здешнем формате это глава его отдела и
«Руководитель» из его карточки (users.supervisor_id), только на просмотр. Доску без
проекта она не отменяет: кому без неё не на что ставить задачи, ставит, как раньше.
Под доской проекта — фильтр «Личные доски» (владелец 07.12.2026: «суперадмин заходит,
выбирает проект и хочет по данному проекту увидеть фильтр личные доски… по иерархии:
обычные сотрудники не могут просмотреть личные доски коллег, только руководители выше,
но никак не редактировать их»): личные задачи людей проекта — его состава и руководителя
доски, — каждому смотрящему те, что видны ему по иерархии. Чужую личную задачу никто,
кроме её участников, не меняет и не удаляет — ни руководитель, ни суперадмин.

РАЗДЕЛЫ. «Регулируемый набор разделов» из постановки — у каждой доски свои
группы задач (`task_project_sections`: «Подбор», «Адаптация» у HR). Колонки доски
при этом остаются статусами: на них держатся приёмка и уведомления. Раздел — это
«о чём задача» внутри доски, а не «на каком она шаге»; у задачи он один или его нет.

НОМЕР. Глобальный `tasks.id` остаётся: на него ссылаются Telegram, коммиты, CLI
и старые ссылки. Ключ — это `task_projects.code` + `tasks.project_number`.
Перенесённая в другой проект задача получает новый номер, а старый ключ
остаётся в `task_key_aliases` и по-прежнему открывает её по ссылке. Ключ доски
можно сменить в её настройках (06.11.2026): номера остаются, прежние ключи всех
её задач уходят туда же, а бывший чужой ключ новой доске не отдаётся.

Модуль — лист: re и ничего больше. Правила гоняет tests/test_task_projects.py,
то же правило ключа во фронте — src/components/tasks/taskProjects.js.
"""

import re

# Уровни доступа к доске. Порядок — от широкого к узкому.
ACCESS_MEMBER = 'member'
ACCESS_BOARD = 'board'
ACCESS_LEVELS = (ACCESS_MEMBER, ACCESS_BOARD)

# Ключ проекта: латиница и цифры, первой — буква, от 2 до 10 знаков. Тот же
# шаблон стоит CHECK'ом на task_projects.code.
CODE_PATTERN = r'^[A-Z][A-Z0-9]{1,9}$'
CODE_MAX_LENGTH = 10
NAME_MAX_LENGTH = 120
_CODE_RE = re.compile(CODE_PATTERN)
# Ключ задачи целиком: HR-125. Регистр букв в ссылке не важен.
_TASK_KEY_RE = re.compile(r'^\s*#?([A-Za-z][A-Za-z0-9]{1,9})-(\d{1,9})\s*$')

# Наблюдателей у задачи не больше двадцати: это список «кому показать», а не
# рассылка на отдел — отдел целиком видит задачу через состав доски.
MAX_WATCHERS = 20
# Заявки на участие в доске. pending — ждёт руководителя доски; approved —
# человек поставлен в состав; declined — отказали; cancelled — сам передумал.
JOIN_PENDING = 'pending'
JOIN_APPROVED = 'approved'
JOIN_DECLINED = 'declined'
JOIN_CANCELLED = 'cancelled'
JOIN_REQUEST_STATUSES = (JOIN_PENDING, JOIN_APPROVED, JOIN_DECLINED, JOIN_CANCELLED)
JOIN_DECISIONS = {'approve': JOIN_APPROVED, 'decline': JOIN_DECLINED}
# Решение по заявке висит у заявителя в колоколе, пока он его не увидел, но не
# дольше месяца: старое «отказали» уже никому ничего не говорит.
JOIN_DECISION_NOTICE_DAYS = 30

# Руководитель доски одним SQL-выражением: глава отдела, к которому привязана
# доска, если отдел активен и глава не уволен; иначе NULL — руководителя нет, и
# заявки решают суперадмины. task_projects в выборке присоединена как p.
# Одно место на слой данных (db/tasks.py) и колокол (notifications/sources.py);
# триггер колокола (db/schema.py, bell_notify_change) повторяет его на PL/pgSQL —
# совпадение сторожит tests/test_task_board_access.py.
PROJECT_LEAD_SQL = (
    "(SELECT task_lead_d.head_user_id FROM departments task_lead_d"
    " JOIN users task_lead_u ON task_lead_u.id = task_lead_d.head_user_id"
    " WHERE task_lead_d.id = p.department_id AND task_lead_d.is_active"
    " AND COALESCE(task_lead_u.status, 'working') <> 'fired')"
)
# Вид доски (task_projects.board_type): обычная доска-проект или личная доска
# сотрудника (IC-8). Тот же список — CHECK у колонки (db/schema.py).
BOARD_PROJECT = 'project'
BOARD_PERSONAL = 'personal'
BOARD_TYPES = (BOARD_PROJECT, BOARD_PERSONAL)
# Название личной доски в базе — для выгрузки и CLI; экран пишет «Личная доска»
# своему владельцу и «Личная доска · Имя» остальным.
PERSONAL_BOARD_NAME = 'Личная доска'


def personal_board_code(user_id):
    """Ключ личной доски — P и id сотрудника (P448): латиница и цифры, как у любой доски."""
    return 'P%d' % int(user_id)


def personal_board_name(user_name):
    """«Личная доска · Имя» — в пределах длины названия."""
    name = ' '.join(str(user_name or '').split())
    return ('%s · %s' % (PERSONAL_BOARD_NAME, name) if name else PERSONAL_BOARD_NAME)[:NAME_MAX_LENGTH]


# Состав одной доски. Потолок — страховка от вставки «всех сотрудников разом».
MAX_MEMBERS = 300
# Разделы доски: дольше тридцати список перестаёт быть навигацией.
MAX_SECTIONS = 30
SECTION_NAME_MAX_LENGTH = 80

# Проекты из постановки #401. Заводятся один раз, на пустой таблице (см.
# database.py): дальше список ведут в разделе, и переименованный или
# отправленный в архив проект при следующем старте приложения не меняется.
# Третье поле — код отдела, к которому проект привязан. Привязка нужна только
# чтобы подставить доску по умолчанию; отдела с таким кодом может и не быть —
# тогда проект просто без отдела.
SEED_PROJECTS = (
    ('HR', 'HR отдел', 'hr'),
    ('FIN', 'Фин отдел (аналитики)', 'analytik'),
    ('ACC', 'Бухгалтерия', 'accounting'),
    ('ITH', 'IT Helpdesk', 'it'),
    ('BE', 'IT разработка — Backend', 'it'),
    ('IC', 'IT разработка — iCore', 'it'),
    ('SZOV', 'СЗоВ — служба заботы о водителях', 'szov'),
    ('SALES', 'ОП — отдел продаж', 'op'),
    ('MKT', 'Отдел маркетинга', 'marketing'),
)

# Доска заявок в IT (владелец 27.11.2026: заявки в IT из «Тех причин» перенесены
# в «Задачи»: выбрали в форме задачи эту доску — форма становится заявкой с ИИ,
# заявка ложится задачей на доску). Тот же ключ — HELPDESK_PROJECT_CODE в
# src/components/tasks/helpdeskTicket.js (tests/helpdesk_ticket.test.mjs сверяет).
# Люди доски пользуются ИИ заявок (/api/it_tickets/*), а заявка с этой доски
# пишется ещё и в журнал it_tickets. Сменят ключ доски в «Проектах» — сменить и тут.
HELPDESK_PROJECT_CODE = 'ITH'


def is_helpdesk_code(code):
    """Ключ проекта — доска заявок в IT (без учёта регистра и пробелов)."""
    return str(code or '').strip().upper() == HELPDESK_PROJECT_CODE


# Разовый перенос на доску разработки (владелец 01.12.2026: «на данный момент» все
# задачи, которые на нём и на втором разработчике, — «сделать префикс IC и
# пронумеровать»). Это задачи, где в составе исполнителей есть кто-то из
# DEV_BOARD_MOVE_PEOPLE_IDS (оба — исполнители доски IC): и открытые, и принятые, и без
# доски, и с досок отделов — кроме заявок IT Helpdesk (решения владельца в тот же
# день). Номера — по дате создания, следом за теми, что уже стоят на IC; прежний
# ключ задачи с доски отдела (SZOV-16) остаётся в task_key_aliases и открывает её.
# «На данный момент» — задачи до DEV_BOARD_MOVE_LAST_TASK_ID: заведённые позже живут
# по обычным правилам. Выполняется один раз при старте (app_one_time_jobs, db/schema.py,
# Database._move_tasks_to_board_tx).
DEV_BOARD_CODE = 'IC'
DEV_BOARD_MOVE_JOB_KEY = 'tasks_dev_people_to_ic_0112'
DEV_BOARD_MOVE_PEOPLE_IDS = (2, 448)
DEV_BOARD_MOVE_LAST_TASK_ID = 506
DEV_BOARD_MOVE_KEEP_CODES = (HELPDESK_PROJECT_CODE,)

# Второй разовый перенос (09.12.2026). Владелец: «проверь, почему некоторые задачи, в
# которых мы исполнители, не имеют префикса IC-111» → «потом проблему про задачи».
# Четыре задачи разработчикам 08.12 поставил человек, которого не было в составе ни
# одной доски: форма и сервер дают такому только «Без проекта», а у задачи без проекта
# ключа нет. В тот же день его добавили в состав IC — следующие его задачи встают на
# доску сами. Переносятся ровно эти номера, по тому же правилу, что и 01.12: задача всё
# ещё у разработчиков и не на IC (постановщик мог перенести её сам) — иначе не трогаем.
DEV_BOARD_LATE_MOVE_JOB_KEY = 'tasks_dev_people_to_ic_0912'
DEV_BOARD_LATE_MOVE_TASK_IDS = (541, 542, 543, 544)

# Коды ошибок слоя данных → текст для человека. Форма раздела проверяет всё
# сама, поэтому эти тексты видит только тот, кто прошёл мимо неё.
ERROR_MESSAGES = {
    'PROJECT_NOT_FOUND': 'Проект не найден',
    'PROJECT_ARCHIVED': 'Проект в архиве — задачи в него больше не ставят',
    'PROJECT_FORBIDDEN': 'У вас нет доступа к этому проекту',
    # Владелец 30.11.2026: у кого есть доска, тот без проекта задачу не ставит —
    # ни из формы, ни из старой вкладки, ни через CLI (форма проверяет то же).
    'PROJECT_REQUIRED': 'Выберите проект — задача попадёт на его доску',
    'PROJECT_MANAGE_FORBIDDEN': 'Проекты настраивают только администраторы',
    # Глава отдела ведёт состав своей доски, но не её название, ключ и отдел.
    'PROJECT_SETTINGS_ADMIN_ONLY': 'Название, ключ, отдел, разделы и архив доски меняют администраторы. Вам доступен состав доски',
    'PROJECT_MEMBERS_FORBIDDEN': 'Состав доски меняет её руководитель — глава отдела доски',
    'MEMBER_NO_TASKS_ACCESS': 'На доску добавляют только тех, у кого открыт раздел «Задачи»',
    'JOIN_REQUEST_NOT_FOUND': 'Заявка не найдена',
    'JOIN_REQUEST_DECIDED': 'По этой заявке уже решили',
    'JOIN_REQUEST_FORBIDDEN': 'Заявку решает руководитель доски — глава её отдела',
    'JOIN_ALREADY_MEMBER': 'Вы уже в составе этой доски',
    'JOIN_NOT_NEEDED': 'Администратору раздела заявка не нужна — он видит все доски',
    'JOIN_LEAD_SELF': 'Вы руководитель этой доски — добавьте себя в её состав',
    'INVALID_JOIN_DECISION': 'Решение — «принять» или «отклонить»',
    'INVALID_PROJECT': 'Неверный проект',
    'INVALID_PROJECT_CODE': 'Ключ проекта — от 2 до 10 латинских букв и цифр, первой буквой',
    'PROJECT_CODE_TAKEN': 'Проект с таким ключом уже есть',
    'PROJECT_CODE_USED_BEFORE': 'Этим ключом раньше назывались задачи другой доски — старые ссылки ведут к ним. Возьмите другой ключ',
    'PROJECT_NAME_REQUIRED': 'Укажите название проекта',
    'INVALID_PROJECT_MEMBERS': 'Неверный состав проекта',
    'TOO_MANY_PROJECT_MEMBERS': 'В проекте не больше %d человек' % MAX_MEMBERS,
    'INVALID_WATCHERS': 'Неверный список наблюдателей',
    'TOO_MANY_WATCHERS': 'Наблюдателей у задачи не больше %d' % MAX_WATCHERS,
    'WATCHER_NO_TASKS_ACCESS': 'Наблюдателем можно добавить только того, у кого открыт раздел «Задачи»',
    'ASSIGNEE_NOT_PROJECT_EXECUTOR': 'Поручить задачу этой доски можно только её исполнителям',
    # Личная доска (IC-8): задачи на ней — только самому владельцу.
    'PERSONAL_BOARD_SELF_ONLY': 'На личной доске исполнитель — только её владелец',
    'PERSONAL_BOARD_LOCKED': 'Личная доска своя у каждого сотрудника: состава и настроек у неё нет',
    'PERSONAL_TASK_READ_ONLY': 'Чужую личную задачу можно только посмотреть',
    'INVALID_DEPARTMENT': 'Неверный отдел',
    'INVALID_PROJECT_SECTIONS': 'Неверный список разделов',
    'TOO_MANY_PROJECT_SECTIONS': 'Разделов у доски не больше %d' % MAX_SECTIONS,
    'PROJECT_SECTION_NAME_REQUIRED': 'У раздела должно быть название',
    'PROJECT_SECTION_DUPLICATE': 'Два раздела с одним названием',
    'INVALID_SECTION': 'Неверный раздел',
    'SECTION_NOT_IN_PROJECT': 'Этот раздел — с другой доски',
}


def error_message(code):
    """Текст ошибки для человека или None, если код не про проекты."""
    return ERROR_MESSAGES.get(str(code or ''))


def normalize_code(value):
    """Ключ проекта в каноническом виде (заглавные) или ValueError."""
    code = str(value or '').strip().upper()
    if not _CODE_RE.match(code):
        raise ValueError('INVALID_PROJECT_CODE')
    return code


def normalize_name(value):
    name = ' '.join(str(value or '').split())
    if not name:
        raise ValueError('PROJECT_NAME_REQUIRED')
    return name[:NAME_MAX_LENGTH]


def normalize_access_level(value):
    level = str(value or ACCESS_MEMBER).strip().lower() or ACCESS_MEMBER
    if level not in ACCESS_LEVELS:
        raise ValueError('INVALID_PROJECT_MEMBERS')
    return level


def normalize_join_decision(value):
    """'approve' / 'decline' → статус заявки (approved / declined) или ValueError."""
    status = JOIN_DECISIONS.get(str(value or '').strip().lower())
    if status is None:
        raise ValueError('INVALID_JOIN_DECISION')
    return status


def format_task_key(code, number):
    """HR-125 или None, если задача не в проекте."""
    if not code or number is None:
        return None
    try:
        number = int(number)
    except (TypeError, ValueError):
        return None
    return '%s-%d' % (str(code).upper(), number) if number > 0 else None


def parse_task_key(value):
    """('HR', 125) из «HR-125» / «hr-125» / «#HR-125», иначе None."""
    match = _TASK_KEY_RE.match(str(value or ''))
    if not match:
        return None
    number = int(match.group(2))
    if number <= 0:
        return None
    return match.group(1).upper(), number


def normalize_user_ids(values, limit, error_code, too_many_code):
    """Список id людей из того, что прислал клиент: порядок сохраняем, повторы сворачиваем.

    Понимает список и строку «12,15,7» (так он приезжает в multipart-форме
    создания задачи). Пустой список — законное значение «никого».
    """
    if values is None:
        return []
    items = values
    if isinstance(items, bytes):
        items = items.decode('utf-8', 'ignore')
    if isinstance(items, str):
        items = items.split(',')
    elif isinstance(items, (int, float)):
        items = [items]
    elif not isinstance(items, (list, tuple, set, frozenset)):
        raise ValueError(error_code)
    ordered = []
    seen = set()
    for item in items:
        if item is None or (isinstance(item, str) and not item.strip()):
            continue
        try:
            person_id = int(str(item).strip() if isinstance(item, str) else item)
        except (TypeError, ValueError):
            raise ValueError(error_code)
        if person_id <= 0:
            raise ValueError(error_code)
        if person_id in seen:
            continue
        seen.add(person_id)
        ordered.append(person_id)
    if len(ordered) > limit:
        raise ValueError(too_many_code)
    return ordered


def normalize_members(values):
    """Состав доски: [{'user_id', 'access_level', 'is_executor'?}] → [(user_id, level, is_executor)].

    Один человек — одна строка: прислали дважды, побеждает последняя (так ведёт
    себя список в окне настройки, где роль и уровень переключают на месте).
    is_executor — True/False, а None — поле не прислали: роль у человека, который
    уже в составе, тогда не меняется (вкладка со старой версией окна не снимает
    исполнителей), а новый в составе становится участником. Не bool — ошибка:
    строка 'false' иначе молча сделала бы человека исполнителем.
    """
    if values is None:
        return []
    if not isinstance(values, (list, tuple)):
        raise ValueError('INVALID_PROJECT_MEMBERS')
    rows = {}
    order = []
    for item in values:
        is_executor = None
        if isinstance(item, dict):
            raw_id = item.get('user_id', item.get('id'))
            level = normalize_access_level(item.get('access_level'))
            if item.get('is_executor') is not None:
                if not isinstance(item.get('is_executor'), bool):
                    raise ValueError('INVALID_PROJECT_MEMBERS')
                is_executor = item['is_executor']
        else:
            raw_id = item
            level = ACCESS_MEMBER
        if isinstance(raw_id, bool):
            raise ValueError('INVALID_PROJECT_MEMBERS')
        try:
            person_id = int(raw_id)
        except (TypeError, ValueError):
            raise ValueError('INVALID_PROJECT_MEMBERS')
        if person_id <= 0:
            raise ValueError('INVALID_PROJECT_MEMBERS')
        if person_id not in rows:
            order.append(person_id)
        rows[person_id] = (level, is_executor)
    if len(order) > MAX_MEMBERS:
        raise ValueError('TOO_MANY_PROJECT_MEMBERS')
    return [(person_id,) + rows[person_id] for person_id in order]



def normalize_sections(values):
    """Разделы доски по порядку: [{'id'?, 'name'}] → [(id|None, name)].

    id — у раздела, который уже есть (переименование и порядок), None — у нового.
    Названия без повторов без учёта регистра: «Подбор» и «подбор» на одной доске
    различить нельзя.
    """
    if values is None:
        return []
    if not isinstance(values, (list, tuple)):
        raise ValueError('INVALID_PROJECT_SECTIONS')
    if len(values) > MAX_SECTIONS:
        raise ValueError('TOO_MANY_PROJECT_SECTIONS')
    ordered = []
    seen_names = set()
    seen_ids = set()
    for item in values:
        if isinstance(item, dict):
            raw_id = item.get('id')
            raw_name = item.get('name')
        else:
            raw_id, raw_name = None, item
        name = ' '.join(str(raw_name or '').split())[:SECTION_NAME_MAX_LENGTH]
        if not name:
            raise ValueError('PROJECT_SECTION_NAME_REQUIRED')
        key = name.casefold()
        if key in seen_names:
            raise ValueError('PROJECT_SECTION_DUPLICATE')
        seen_names.add(key)
        section_id = None
        if raw_id not in (None, ''):
            try:
                section_id = int(raw_id)
            except (TypeError, ValueError):
                raise ValueError('INVALID_PROJECT_SECTIONS')
            if section_id <= 0 or section_id in seen_ids:
                raise ValueError('INVALID_PROJECT_SECTIONS')
            seen_ids.add(section_id)
        ordered.append((section_id, name))
    return ordered
