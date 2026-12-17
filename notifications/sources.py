# -*- coding: utf-8 -*-
"""Источники уведомлений: счётчик и последние элементы для каждого раздела.

Все функции принимают готовый курсор — центр открывает соединение один раз и
опрашивает разделы через него. Ни одна из них не коммитит и не откатывает
транзакцию сама: этим управляет collect().

Формат элемента одинаков для всех источников, потому что колокол показывает их
одним списком:

    {'source', 'id', 'title', 'body', 'at' (ISO), 'view' (раздел фронта),
     'target' (чем раздел открывает элемент: у вики — slug статьи, у остальных
     id либо None), 'tone'}

`tone` — только 'default' или 'warning'; второй для просроченного (дедлайн
ознакомления прошёл). Цвет по важности, а не по разделу: пользователю нужно
видеть, что горит, а не откуда пришло.
"""

import logging
from datetime import datetime, time as day_time, timedelta

import task_projects
from leave_requests import access as leave_access

# Порядок здесь = порядок групп в колоколе. Сначала то, что требует действия с
# дедлайном, потом то, что просто новое.
#
# «Задачи» — третья копия правил «задача ждёт вас»: первые две — SQL бейджа
# (database.py::get_task_action_needs_summary) и клиентские правила раздела
# (src/components/tasks/taskActionNeeds.js). Долго держались на двух копиях
# намеренно, но колоколу нужны сами задачи, а не только число. Дрейф копий не
# падает, а просто расходится числами на экране, поэтому все три сверяются
# тестами: tests/test_notifications.py::TasksSourceRulesTest и
# tests/test_task_backlog_board.py::ActionNeedsBadgeTests.
#
# «Вопросы операторов» — сразу за задачами: на той стороне оператор, которому
# помощник не ответил, и ответ ему нужен сейчас, а не к дедлайну.
#
# «Оплата счетов» — сразу за задачами: это те же «сделайте к сроку» (согласовать,
# оплатить, приложить чек), только из процесса закупа.
#
# «Коды 2FA» — первым: сотрудник ждёт код прямо сейчас, а запрос сгорает через 10 минут.
#
# «Почта» (#417) — сразу за «Оплатой счетов»: тоже «сделайте к сроку» (сверить входящее,
# передать курьеру, просрочка доставки).
#
# Доски «Задач» (01.12.2026) — сразу за задачами, двумя источниками: заявка
# сотрудника ждёт руководителя доски и гаснет только решением, а решение ждёт
# самого сотрудника и гасится кнопкой, как новость.
#
# «Заявки в IT» (IC-4, ТЗ §9; 03.12.2026) — сразу за задачами: новая заявка, срок SLA
# на исходе или просрочен, смена уровня, обновления по авариям. Строки гаснут сами,
# когда событие потеряло смысл (заявку взяли, срок выполнен), и кнопкой, как новость.
SOURCES = ('twofa', 'wiki_ack', 'tasks', 'it_tickets', 'task_board_requests', 'task_board_access', 'payments',
           'mail',
           'hiring', 'wiki_questions', 'checkpoints', 'shift_requests', 'leave_requests', 'crm',
           'client_cards', 'complaints', 'training_plans', 'discipline', 'secret_santa', 'lms', 'surveys', 'events',
           'honor_board', 'four_you', 'birthdays')

# В какие разделы ведут строки источника — все значения поля 'view' его
# элементов. None — строка никуда не ведёт: день рождения и свой назначенный
# тренинг читают в самом колоколе.
#
# Нужно одному правилу — личному набору разделов (sources_outside_views): у
# человека, которому портал показывает один раздел, колокол не должен звать в
# остальные. Тест сверяет карту с тем, что источники пишут в 'view' на деле.
SOURCE_VIEWS = {
    'twofa': ('twofa',),
    'wiki_ack': ('wiki',),
    'tasks': ('tasks',),
    'it_tickets': ('tasks',),
    'task_board_requests': ('tasks',),
    'task_board_access': ('tasks',),
    'payments': ('payments',),
    'mail': ('mail',),
    'hiring': ('hiring',),
    'wiki_questions': ('wiki',),
    'checkpoints': ('evaluation', 'call_evaluation'),
    'shift_requests': ('work_schedules',),
    'leave_requests': ('work_schedules',),
    'crm': ('crm_tickets',),
    'client_cards': ('client_cards',),
    'complaints': ('complaints',),
    'training_plans': ('complaints', None),
    'discipline': ('discipline',),
    'secret_santa': ('secret_santa',),
    'lms': ('lms',),
    'surveys': ('surveys',),
    'events': ('events',),
    # «Доска почёта» живёт вкладкой «Ивентов»: строка открывает её с нужным месяцем.
    'honor_board': ('events',),
    'four_you': ('four_you',),
    'birthdays': (None,),
}

# Разделы со своим кругом доступа: личный набор их в меню не прячет (гард
# «Этап 10» в App.jsx пропускает их своим предикатом раньше набора), поэтому и
# колокол о них не молчит. Кому раздел не открыт, тому источник и так отдаёт ноль.
# «Оплата счетов» открыта поимённо (payments/access.py) — её гасит не личный
# набор, а _notifications_viewer_context: тому, кто в раздел не входит.
OWN_CIRCLE_VIEWS = frozenset({'crm_tickets', 'complaints', 'payments', 'discipline', 'twofa', 'mail',
                              'client_cards', 'secret_santa', 'hiring'})


def sources_outside_views(allowed_views, own_circle=OWN_CIRCLE_VIEWS):
    """Источники, ВСЕ строки которых ведут в разделы, скрытые личным набором.

    Набор прячет раздел, если его нет в allowed_views и у раздела нет своего
    круга доступа (OWN_CIRCLE_VIEWS). Остаётся источник, который ведёт хоть в
    один нескрытый раздел, и источник, у которого есть строки без перехода: они
    никуда не зовут. Незнакомый источник тоже остаётся: забытая строка карты
    должна стоить лишнего уведомления, а не пропавшего.

    own_circle — какие разделы со своим кругом набор НЕ прячет. Набор стажёра
    строже (решение владельца 08.12.2026): прячет и их, все — ему передают
    пустой own_circle.
    """
    shown = set(allowed_views or ()) | set(own_circle or ())
    hidden = []
    for name in SOURCES:
        views = SOURCE_VIEWS.get(name)
        if not views or None in views:
            continue
        if not shown.intersection(views):
            hidden.append(name)
    return tuple(hidden)

# Сколько элементов тянем из одного источника в первой порции. Дальше клиент
# добирает следующие, когда пользователь докручивает список до низа: счётчик
# считает ВСЁ, и без догрузки бейдж «6» висел бы над пятью карточками.
ITEMS_PER_SOURCE = 5
# Потолок одной порции. Колокол — не лента: полный список пользователь смотрит
# в самом разделе, а безлимитная выдача превратила бы сводку в тяжёлый запрос.
MAX_ITEMS_PER_SOURCE = 50


def _iso(value):
    return value.isoformat() if value is not None else None


def _seconds_until(moment):
    """Сколько секунд осталось до момента, либо None.

    Клиенту уходит именно интервал, а не абсолютное время: поля вроде due_at
    хранятся НАИВНЫМИ во времени Алматы, и такую строку браузер прочитал бы как
    своё локальное время — у сотрудника в другом поясе таймер уехал бы на часы.
    Интервал же не зависит ни от пояса, ни от кривых часов на машине.
    """
    if moment is None:
        return None
    return max(0, int((moment - _almaty_now()).total_seconds()))


def _almaty_now():
    """«Сейчас» в том же виде, в каком раздел опросов хранит границы окна.

    Параметром, а не выражением в SQL: боевой процесс живёт в Asia/Almaty
    (os.environ['TZ'] + tzset() в начале bot_schedule2.py и database.py), и
    datetime.now() здесь совпадает с тем, с чем сравнивает
    Database.survey_test_status.
    """
    return datetime.now()


# ── Вики: статьи под обязательное ознакомление ───────────────────────────────
def wiki_ack(cursor, viewer, limit):
    """Назначенные, но не подтверждённые ознакомления.

    Считаем по актуальной версии: назначение привязано к версии статьи, и если
    статью переиздали, старое подтверждение не закрывает новое требование —
    ровно так работает раздел, здесь мы это только отражаем.
    """
    cursor.execute(
        """
        SELECT a.id, a.title, aa.due_at,
               aa.due_at IS NOT NULL
               AND aa.due_at < (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty') AS overdue,
               a.slug
          FROM wiki_ack_assignments aa
          JOIN wiki_articles a ON a.id = aa.article_id
         WHERE aa.user_id = %(user_id)s
           AND aa.acknowledged_at IS NULL
           AND aa.status NOT IN ('superseded', 'cancelled')
           AND a.status = 'published'
         ORDER BY overdue DESC, aa.due_at NULLS LAST, a.title
        """,
        {'user_id': viewer['user_id']},
    )
    rows = cursor.fetchall()
    items = [{
        'source': 'wiki_ack',
        'id': row[0],
        'title': row[1],
        'body': 'Просрочено' if row[3] else ('Ознакомиться до %s' % row[2].strftime('%d.%m')
                                             if row[2] else 'Требуется ознакомление'),
        'at': _iso(row[2]),
        'view': 'wiki',
        # Раздел открывает статьи по slug, а не по id — отдаём то, чем он
        # умеет пользоваться, иначе переход упрётся в корень раздела.
        'target': row[4],
        'tone': 'warning' if row[3] else 'default',
    } for row in rows[:limit]]
    return len(rows), items


# ── Обучение ─────────────────────────────────────────────────────────────────
def lms(cursor, viewer, limit):
    cursor.execute(
        """
        SELECT id, title, message, created_at,
               COUNT(*) OVER () AS total
          FROM lms_notifications
         WHERE user_id = %(user_id)s AND is_read = FALSE
         ORDER BY created_at DESC
         LIMIT %(limit)s
        """,
        {'user_id': viewer['user_id'], 'limit': limit},
    )
    rows = cursor.fetchall()
    total = int(rows[0][4]) if rows else 0
    return total, [{
        'source': 'lms',
        'id': row[0],
        'title': row[1],
        'body': row[2] or '',
        'at': _iso(row[3]),
        'view': 'lms',
        'target': None,
        'tone': 'default',
    } for row in rows]


# ── Тайный Санта ─────────────────────────────────────────────────────────────
def secret_santa(cursor, viewer, limit):
    """«Пора выбрать подопечного» — в день жеребьёвки у вступившего в игру, пока
    он не вытянул имя (владелец 02.12.2026: «когда приходит стадия выбора
    подопечного должно отправиться уведомление»). Строка — состояние: гасит её
    жеребьёвка, а не просмотр колокола (mark_seen её не знает)."""
    from secret_santa import service as santa_service
    now = _almaty_now()
    state = santa_service.bell_reminder(cursor, viewer['user_id'], today=now.date(), now=now)
    if not state:
        return 0, []
    body = 'Жеребьёвка в отделе открыта — зайдите в «Тайного Санту» и вытяните имя коллеги.'
    from secret_santa import rules as santa_rules
    if state['gift_day']:
        body += ' День подарков — %s.' % santa_rules.format_moment(state['gift_day'], state.get('gift_time'))
    if state.get('gift_limit'):
        body += ' Сумма подарка — до %s.' % santa_rules.format_money(state['gift_limit'])
    return 1, [{
        'source': 'secret_santa',
        'id': 'draw-%d' % state['season'],
        # Метка источника в колоколе уже «Тайный Санта»: повтор в заголовке съедал
        # ширину панели, и главное обрезалось («пора выбрать по…»).
        'title': 'Пора выбрать подопечного',
        'body': body,
        # Полдень дня жеребьёвки, а не полночь: колокол подписывает время округлением
        # суток (fmtWhen), и полночь уже к обеду читалась бы «вчера». С полуднем весь
        # день жеребьёвки — «сегодня», со следующего — «вчера».
        'at': _iso(datetime.combine(state['draw_from'], day_time(12, 0))),
        'view': 'secret_santa',
        'target': None,
        'tone': 'default',
    }]


# ── Опросы ───────────────────────────────────────────────────────────────────
def surveys(cursor, viewer, limit):
    """Опросы и тесты, назначенные лично зрителю и ещё не пройденные.

    Раньше это число считал фронт, выгрузив ВЕСЬ список опросов со всеми
    назначениями и статистикой ради одной цифры. Критерий здесь тот же, что был
    у оператора на клиенте (can_submit && статус ≠ completed), только выражен
    в SQL: назначение не завершено, а для теста ещё и открыто его окно —
    Database.survey_test_status считает ровно это по starts_at/ends_at.

    Архивные опросы (старше двух недель) сюда не попадают: архив и заведён,
    чтобы старое перестало числиться делом.

    Колокол — личный: он отвечает на вопрос «что ждёт меня». Управленческое
    число опросов «сколько не прошли мои люди» осталось бейджем самого раздела,
    у него другой смысл, и складывать их в одно было бы враньём.

    Про время. starts_at/ends_at хранятся НАИВНЫМИ во времени Алматы: их пишет
    _parse_survey_schedule_value без tzinfo, а сравнивает survey_test_status с
    datetime.now() — процесс живёт в Asia/Almaty. База же стоит в UTC, поэтому
    голый CURRENT_TIMESTAMP здесь давал сдвиг ровно на 5 часов: тест считался
    открытым ещё пять часов после закрытия и закрытым первые пять часов после
    открытия.
    """
    cursor.execute(
        """
        SELECT s.id, s.title, s.ends_at, s.is_test,
               COUNT(*) OVER () AS total
          FROM survey_assignments sa
          JOIN surveys s ON s.id = sa.survey_id
         WHERE sa.operator_id = %(user_id)s
           AND COALESCE(sa.status, '') <> 'completed'
           AND s.is_active
           AND s.archived_at IS NULL
           AND (NOT s.is_test
                OR ((s.starts_at IS NULL OR s.starts_at <= %(now)s)
                    AND (s.ends_at IS NULL OR s.ends_at > %(now)s)))
         ORDER BY s.ends_at NULLS LAST, s.id DESC
         LIMIT %(limit)s
        """,
        {'user_id': viewer['user_id'], 'limit': limit,
         'now': _almaty_now()},
    )
    rows = cursor.fetchall()
    total = int(rows[0][4]) if rows else 0
    return total, [{
        'source': 'surveys',
        'id': row[0],
        'title': row[1],
        'body': ('Открыт до %s' % row[2].strftime('%d.%m')) if row[2]
                else ('Нужно пройти' if not row[3] else 'Тест доступен'),
        'at': _iso(row[2]),
        'view': 'surveys',
        'target': row[0],
        'tone': 'default',
    } for row in rows]


# ── Ивенты ───────────────────────────────────────────────────────────────────
def events(cursor, viewer, limit):
    """Посты новее водяного знака зрителя, видимые ему, кроме своих.

    Условие видимости повторяет Database.count_unread_events: пустой набор
    отделов = пост для всех, иначе отдел зрителя должен быть среди получателей.
    """
    params = {'user_id': viewer['user_id'], 'dept': viewer.get('department_id'),
              'limit': limit}
    scope = '' if viewer.get('is_global') else """
           AND (
                (NOT EXISTS (SELECT 1 FROM event_departments ed WHERE ed.event_id = e.id)
                 AND (e.department_id IS NULL OR e.department_id = %(dept)s))
                OR EXISTS (SELECT 1 FROM event_departments ed
                            WHERE ed.event_id = e.id AND ed.department_id = %(dept)s)
           )"""
    cursor.execute(
        """
        SELECT e.id, e.title, e.created_at, COUNT(*) OVER () AS total
          FROM events e
         WHERE e.author_id IS DISTINCT FROM %(user_id)s
           AND e.created_at > COALESCE(
                   (SELECT last_seen_at FROM event_reads WHERE user_id = %(user_id)s),
                   '-infinity'::timestamp)
        """ + scope + """
         ORDER BY e.id DESC
         LIMIT %(limit)s
        """,
        params,
    )
    rows = cursor.fetchall()
    total = int(rows[0][3]) if rows else 0
    return total, [{
        'source': 'events',
        'id': row[0],
        'title': row[1] or 'Новый пост',
        'body': '',
        'at': _iso(row[2]),
        'view': 'events',
        'target': row[0],
        'tone': 'default',
    } for row in rows]


# ── Доска почёта ─────────────────────────────────────────────────────────────
def honor_board(cursor, viewer, limit):
    """Вышедшие доски почёта, которых зритель ещё не видел: строка на месяц.

    Доска одна для всех сотрудников (ТЗ #318: «видна всем без ограничений»),
    поэтому периметра здесь нет — только водяной знак honor_board_reads.
    Повод — первая публикация доски (first_published_at): «Опубликовать
    правки» второй раз не звонит. Направления одного месяца — одной строкой:
    тренер выкладывает ОП, СЗоВ и Фронт-офис по очереди, и три строки
    «итоги октября» подряд были бы шумом.
    """
    from honor_board import catalog as honor_catalog
    from honor_board import queries as honor_queries

    total, periods = honor_queries.unseen_periods(cursor, viewer['user_id'], limit)
    items = []
    for period, keys, published_at in periods:
        labels = [item['label'] for item in honor_catalog.DEPARTMENTS if item['key'] in keys]
        items.append({
            'source': 'honor_board',
            'id': period.year * 100 + period.month,
            'title': f'Доска почёта: итоги {honor_catalog.period_genitive(period)}',
            'body': ', '.join(labels),
            'at': _iso(published_at),
            'view': 'events',
            # Вкладку «Доска почёта», месяц и вышедшие направления открывает сам
            # раздел (EventsView): «honor:2026-10:op,szov».
            'target': f'honor:{honor_catalog.period_key(period)}:{",".join(keys)}',
            'tone': 'default',
        })
    return total, items


# ── 4 You ────────────────────────────────────────────────────────────────────
def four_you(cursor, viewer, limit):
    if not viewer.get('can_see_four_you'):
        return 0, []
    cursor.execute(
        """
        SELECT COUNT(*), MAX(created_at)
          FROM four_you_images
         WHERE uploaded_by IS DISTINCT FROM %(user_id)s
           AND created_at > COALESCE(
                   (SELECT last_seen_at FROM four_you_reads WHERE user_id = %(user_id)s),
                   '-infinity'::timestamp)
        """,
        {'user_id': viewer['user_id']},
    )
    total, last_at = cursor.fetchone()
    total = int(total or 0)
    if not total:
        return 0, []
    # Фото не имеют заголовков — показываем одной строкой, а не пятью пустыми.
    return total, [{
        'source': 'four_you',
        'id': 0,
        'title': 'Новые фото: %d' % total,
        'body': '',
        'at': _iso(last_at),
        'view': 'four_you',
        'target': None,
        'tone': 'default',
    }]


# ── Задачи ───────────────────────────────────────────────────────────────────
# Подписи причин согласованы с ACTION_NEED_META в taskActionNeeds.js.
_TASK_KIND_BODY = {
    'overdue': 'Просрочена',
    'returned': 'Вернули на доработку',
    'info': 'Исполнителю не хватает информации',
    'review': 'Ждёт вашей приёмки',
    'fresh': 'Поручена, работа не начата',
    'accepted': 'Работу приняли',
}


def tasks(cursor, viewer, limit):
    """Задачи, ждущие действия лично зрителя, — правила бейджа сайдбара.

    Категории взаимоисключающие, у задачи ровно одна причина, самая срочная:
      review   — я поручитель, исполнитель сдал работу и ждёт приёмки;
      info     — я отвечаю за постановку, исполнителю не хватает информации;
      overdue  — я исполнитель, дедлайн прошёл, задача не закрыта;
      returned — мне вернули на доработку;
      fresh    — мне поручили, к работе ещё не приступил.
    Бэклог не считается — это очередь планирования, а не работа. Просмотренные
    уведомления (task_action_reads) не считаются, пока задачу не тронут снова.

    Время сравниваем часами процесса (%(now)s), а не базы: due_at хранится
    наивным во времени Алматы, база стоит в UTC — голый CURRENT_TIMESTAMP дал
    бы сдвиг на 5 часов, ровно как это было с окнами тестов у опросов.
    """
    cursor.execute(
        """
        SELECT id, subject, due_at, updated_at, kind, COUNT(*) OVER () AS total
          FROM (
            SELECT t.id, t.subject, t.due_at, t.updated_at,
                   CASE
                       WHEN t.status = 'completed' THEN 'review'
                       -- Строго раньше проверки дедлайна: у принятой задачи он
                       -- давно позади, и она попала бы в «просрочена».
                       WHEN t.status = 'accepted' THEN 'accepted'
                       -- Раньше дедлайна и статусов: строку привёл сюда открытый
                       -- запрос информации, а не работа зрителя — он тут не
                       -- исполнитель, и «просрочена»/«не начата» про него ложь.
                       -- Причина адресована стороне постановки, но отсекать
                       -- надо не «всех исполнителей», а именно СПРАШИВАВШЕГО:
                       -- при нескольких исполнителях постановщик может сам быть
                       -- одним из них, и тогда вопрос коллеги от него прятался.
                       WHEN t.info_request_id IS NOT NULL
                            AND COALESCE((SELECT m.author_id FROM task_messages m
                                           WHERE m.id = t.info_request_id), 0)
                                <> %(user_id)s
                            AND COALESCE(t.requested_by_id, t.created_by) = %(user_id)s
                            THEN 'info'
                       WHEN t.due_at IS NOT NULL AND t.due_at < %(now)s THEN 'overdue'
                       WHEN t.status = 'returned' THEN 'returned'
                       ELSE 'fresh'
                   END AS kind
              FROM tasks t
              LEFT JOIN task_action_reads r ON r.task_id = t.id AND r.user_id = %(user_id)s
             -- Неактуальные (17.12.2026) ничьих действий не ждут — те же правила, что
             -- get_task_action_needs_summary.
             WHERE t.irrelevant_at IS NULL
               AND ((t.status = 'completed'
                    AND COALESCE(t.requested_by_id, t.created_by) = %(user_id)s
                    AND (r.task_id IS NULL OR r.kind <> 'review' OR r.seen_at < t.updated_at))
                -- Единственное уведомление «к сведению», а не «сделай»: работу
                -- приняли. Два отличия от остальных причин, оба намеренные.
                -- 1) Отметка о просмотре ВЕЧНАЯ (нет сравнения с updated_at):
                --    «тронули — посмотри заново» верно для живой задачи, а
                --    принятую правка отчёта или тега воскрешала бы снова и снова.
                -- 2) Себе не сообщаем: если исполнитель и есть принимающий,
                --    он сам нажал «Принять» — уведомлять его о своём же клике
                --    незачем (так же поступают «Ивенты» и «4 You» с автором).
                OR (t.status = 'accepted'
                    AND EXISTS (SELECT 1 FROM task_assignees ta
                                WHERE ta.task_id = t.id AND ta.user_id = %(user_id)s)
                    AND COALESCE(t.requested_by_id, t.created_by) IS DISTINCT FROM %(user_id)s
                    AND (r.task_id IS NULL OR r.kind <> 'accepted'))
                -- Исполнителю не хватает информации. Бэклог считается, в
                -- отличие от остальных причин: вопрос задали живому человеку, и
                -- «задача ещё в очереди» ответа не отменяет.
                OR (t.info_request_id IS NOT NULL
                    AND t.status IN ('assigned', 'in_progress', 'returned')
                    AND COALESCE(t.requested_by_id, t.created_by) = %(user_id)s
                    AND COALESCE((SELECT m.author_id FROM task_messages m
                                   WHERE m.id = t.info_request_id), 0)
                        <> %(user_id)s
                    AND (r.task_id IS NULL OR r.kind <> 'info' OR r.seen_at < t.updated_at))
                OR (EXISTS (SELECT 1 FROM task_assignees ta
                            WHERE ta.task_id = t.id AND ta.user_id = %(user_id)s)
                    AND t.is_backlog = FALSE
                    AND t.status IN ('assigned', 'in_progress', 'returned')
                    AND ((t.due_at IS NOT NULL AND t.due_at < %(now)s
                          AND (r.task_id IS NULL OR r.kind <> 'overdue' OR r.seen_at < t.updated_at))
                         OR (t.status = 'returned' AND (t.due_at IS NULL OR t.due_at >= %(now)s)
                             AND (r.task_id IS NULL OR r.kind <> 'returned' OR r.seen_at < t.updated_at))
                         OR (t.status = 'assigned' AND (t.due_at IS NULL OR t.due_at >= %(now)s)
                             AND (r.task_id IS NULL OR r.kind <> 'fresh' OR r.seen_at < t.updated_at)))))
          ) needs
         ORDER BY array_position(
                      ARRAY['overdue', 'returned', 'info', 'review', 'fresh', 'accepted']::text[], kind),
                  due_at NULLS LAST, id DESC
         LIMIT %(limit)s
        """,
        {'user_id': viewer['user_id'], 'limit': limit, 'now': _almaty_now()},
    )
    rows = cursor.fetchall()
    total = int(rows[0][5]) if rows else 0
    return total, [{
        'source': 'tasks',
        'id': row[0],
        'title': row[1] or 'Задача',
        'body': _TASK_KIND_BODY.get(row[4], ''),
        # У просрочки «когда» — это СРОК; у остальных — момент, когда задачу
        # поручили, вернули или сдали (updated_at).
        'at': _iso(row[2] if row[4] == 'overdue' else row[3]),
        'view': 'tasks',
        'target': row[0],
        'tone': 'warning' if row[4] == 'overdue' else 'default',
    } for row in rows]


# ── «Заявки в IT» (IC-4, ТЗ §9) ─────────────────────────────────────────────
def it_tickets(cursor, viewer, limit):
    """Уведомления по заявкам в IT — живые и непрочитанные (правила в it_tickets/notices.py).
    Строка открывает саму заявку на доске, как строка «Задач»."""
    from it_tickets import notices as it_ticket_notices

    total, rows = it_ticket_notices.bell_rows_tx(cursor, viewer['user_id'], _almaty_now(), limit)
    return total, [{
        'source': 'it_tickets',
        'id': row['id'],
        'title': row['title'],
        'body': row['body'],
        'at': _iso(row['at']),
        'view': 'tasks',
        'target': row['task_id'],
        'tone': 'warning' if row['warning'] else 'default',
    } for row in rows]


# ── Доски «Задач»: заявки на участие ────────────────────────────────────────
def _board_label(code, name):
    return f"{code} · {name}" if code and name else (code or name or 'Доска')


def task_board_requests(cursor, viewer, limit):
    """Заявки на участие в доске, ждущие решения зрителя (владелец 01.12.2026).

    Решает руководитель доски — глава её отдела (task_projects.PROJECT_LEAD_SQL,
    то же выражение, что у слоя данных); у доски без руководителя — суперадмины.
    Строка гаснет только решением (принять / отклонить), кнопкой колокола — нет.
    Архивная доска заявок не ждёт. Переход — окно «Доски» раздела на заявках
    ('boards:requests').
    """
    cursor.execute(
        f"""
        SELECT r.id, p.code, p.name, u.name, r.created_at, COUNT(*) OVER () AS total
          FROM task_project_join_requests r
          JOIN task_projects p ON p.id = r.project_id
          JOIN users u ON u.id = r.user_id
         WHERE r.status = 'pending'
           AND NOT p.is_archived
           AND COALESCE(u.status, 'working') <> 'fired'
           AND COALESCE({task_projects.PROJECT_LEAD_SQL},
                        CASE WHEN %(is_super)s THEN %(user_id)s END) = %(user_id)s
         ORDER BY r.created_at DESC, r.id DESC
         LIMIT %(limit)s
        """,
        {'user_id': viewer['user_id'], 'is_super': viewer.get('role') == 'super_admin', 'limit': limit},
    )
    rows = cursor.fetchall()
    total = int(rows[0][5]) if rows else 0
    return total, [{
        'source': 'task_board_requests',
        'id': row[0],
        'title': row[3] or 'Сотрудник',
        # Коротко: метка источника в колоколе — «Доски», название доски — в окне.
        'body': f"Просит доступ к доске {row[1] or _board_label(row[1], row[2])}",
        'at': _iso(row[4]),
        'view': 'tasks',
        'target': 'boards:requests',
        'tone': 'default',
    } for row in rows]


def task_board_access(cursor, viewer, limit):
    """Решение по своей заявке на доску, пока зритель его не увидел (01.12.2026).

    «К сведению», как новость: гасится кнопкой колокола (mark_seen) и открытием
    окна «Доски», и не старше месяца. Открытый доступ ведёт на саму доску
    ('project:<id>'), отказ — в окно «Доски» на «Попросить доступ», где можно
    попросить снова ('boards:join').
    """
    cursor.execute(
        """
        SELECT r.id, p.id, p.code, p.name, r.status, r.decided_at, COUNT(*) OVER () AS total
          FROM task_project_join_requests r
          JOIN task_projects p ON p.id = r.project_id
         WHERE r.user_id = %(user_id)s
           AND r.status IN ('approved', 'declined')
           AND r.requester_seen_at IS NULL
           AND r.decided_at >= %(since)s
         ORDER BY r.decided_at DESC, r.id DESC
         LIMIT %(limit)s
        """,
        {
            'user_id': viewer['user_id'],
            'since': _almaty_now() - timedelta(days=task_projects.JOIN_DECISION_NOTICE_DAYS),
            'limit': limit,
        },
    )
    rows = cursor.fetchall()
    total = int(rows[0][6]) if rows else 0
    items = []
    for request_id, project_id, code, name, status, decided_at, _total in rows:
        approved = status == task_projects.JOIN_APPROVED
        items.append({
            'source': 'task_board_access',
            'id': request_id,
            'title': _board_label(code, name),
            'body': 'Доступ открыт' if approved else 'Заявку отклонили',
            'at': _iso(decided_at),
            'view': 'tasks',
            'target': f"project:{project_id}" if approved else 'boards:join',
            'tone': 'default',
        })
    return total, items



# ── Обращения ────────────────────────────────────────────────────────────────
def crm(cursor, viewer, limit):
    """Ответы и отметки «выполнено» по обращениям, которые зритель ещё не читал.

    Адресат один — автор обращения: это он ждёт ответа из Telegram-группы.
    Супервайзеру и главе отдела раздел виден целиком, но звонить им по чужой
    переписке было бы шумом, поэтому здесь только своё.

    Гасится не колоколом, а открытием карточки (как ознакомления вики):
    «вам ответили» нельзя закрыть, просто заглянув в список — ответ нужно
    прочитать. Поэтому у источника нет ветки в mark_seen.

    Сюда же — ответ для водителя и вопрос группы по СВОИМ жалобам: автор
    работает с жалобами в «Обращениях» (решение владельца 29.09.2026), и
    бейдж, пульс и переход у них общие с обращениями.

    Единственное чужое здесь — обращение, которое ждёт проверки зрителя
    (задача #297: «Сотрудничество с Яндексом» сначала проверяет супервайзер).
    Это уже не «звонить по чужой переписке», а задача: пока он не решит,
    обращение не уйдёт никуда. Гаснет она действием — «Решено» или «в группу».

    Все части сливаются по времени и режутся одним limit; всего — сумма счётчиков.
    """
    crm_queries = _crm_queries()
    total, rows = crm_queries.unread_for_bell(cursor, viewer['user_id'], limit)
    items = [{
        'source': 'crm',
        'id': row[0],
        'title': row[1],
        'body': _CRM_UNREAD_LABELS.get(row[2], 'Обновление по обращению'),
        'at': _iso(row[3]),
        'view': 'crm_tickets',
        'target': row[0],
        # Тон предупреждения тут не нужен: ответ на обращение — это хорошая
        # новость, а не просрочка. Цветом в колоколе помечается горящее.
        'tone': 'default',
    } for row in rows]
    review_total, review_rows = crm_queries.review_for_bell(cursor, viewer['user_id'], limit)
    review_items = [{
        'source': 'crm',
        # Не голый номер: у автора строка того же обращения — «проверено»,
        # и два разных события не должны делить один ключ.
        'id': 'review:%s' % row[0],
        'title': row[1],
        'body': 'Проверьте: отправить в группу или решено',
        'at': _iso(row[2]),
        'view': 'crm_tickets',
        'target': row[0],
        'tone': 'default',
    } for row in review_rows]
    # Своя точка сохранения: жалобы — другой пакет со своей миграцией, и его
    # сбой не должен обнулять обращения (collect откатил бы весь источник).
    cursor.execute('SAVEPOINT notif_crm_complaints')
    try:
        complaint_total, complaint_items = _complaint_author_items(cursor, viewer, limit)
        cursor.execute('RELEASE SAVEPOINT notif_crm_complaints')
    except Exception:
        cursor.execute('ROLLBACK TO SAVEPOINT notif_crm_complaints')
        cursor.execute('RELEASE SAVEPOINT notif_crm_complaints')
        logging.exception('Уведомления: ответы по жалобам не посчитаны')
        complaint_total, complaint_items = 0, []
    if review_items or complaint_items:
        items = sorted(items + review_items + complaint_items,
                       key=lambda item: item['at'] or '', reverse=True)[:limit]
    return int(total or 0) + int(review_total or 0) + int(complaint_total or 0), items


# Что именно ждёт автора. Подписи короткие: в колоколе строка — не место для
# пересказа переписки, детали человек увидит в карточке.
_CRM_UNREAD_LABELS = {
    'reply': 'Пришёл ответ',
    'done': 'Обращение выполнено',
    'progress': 'Взяли в работу',
    # Супервайзер проверил обращение и закрыл его своим итогом (задача #297).
    'reviewed': 'Супервайзер проверил: решено',
}


def _crm_queries():
    """Импорт SQL-слоя раздела откладываем до вызова.

    На уровне модуля он тянул бы пакет crm в любой процесс, который трогает
    уведомления, — включая тесты, которым раздел не нужен.
    """
    from crm import queries as crm_queries
    return crm_queries


# ── Карточка клиента ─────────────────────────────────────────────────────────
def client_cards(cursor, viewer, limit):
    """Новое по запросам в другие отделы, которое человек ещё не открывал.

    Автору (задача #335): ответ отдела или ведущего доску, перенос в «Требует информацию»,
    «Решено», «Сделка провалена» — это он ждёт ответа и передаёт его водителю. Руководитель
    видит все запросы в разделе, но звонить ему по чужой переписке было бы шумом.

    Получателю (IC-370, п. 6–7): новый запрос в его отделе, его назначили ответственным,
    автор написал по запросу, который он ведёт, срок прошёл.

    Гасится открытием запроса, а не колоколом: «вам ответили» нельзя закрыть, просто
    заглянув в список. Поэтому у источника нет ветки в mark_seen.
    """
    from client_cards import queries as client_cards_queries
    from client_cards import rules as client_cards_rules

    total, rows = client_cards_queries.unread_for_bell(cursor, viewer['user_id'], limit)
    items = [{
        'source': 'client_cards',
        'id': row[0],
        # «Финансы · Выплаты → Не пришла выплата»: куда запрос и о чём он.
        'title': ' · '.join([part for part in (row[1], row[2]) if part]) or 'Запрос №%s' % row[0],
        # Где запрос сейчас на доске: «Запрос №15 · Требует информацию».
        'body': 'Запрос №%s · %s' % (row[0], client_cards_rules.stage_label(row[4])),
        'at': _iso(row[3]),
        'view': 'client_cards',
        'target': row[0],
        'tone': 'default',
    } for row in rows]
    # Получателю (IC-370): новый запрос в его отделе, его назначили, автор написал, просрочка.
    # Гаснет так же — открытием запроса. Запрос, который и свой, и в работе у самого автора,
    # стоит одной строкой — свежей.
    notice_total, notice_rows = client_cards_queries.notices_for_bell(cursor, viewer['user_id'], limit)
    seen = {item['id'] for item in items}
    for request_id, kind, at, destination, type_title, topic, _stage in notice_rows:
        if request_id in seen:
            continue
        items.append({
            'source': 'client_cards',
            'id': request_id,
            'title': ' · '.join([part for part in (destination, type_title or topic) if part])
                     or 'Запрос №%s' % request_id,
            'body': '%s · Запрос №%s' % (client_cards_rules.NOTICE_LABELS.get(kind, 'Запрос'), request_id),
            'at': _iso(at),
            'view': 'client_cards',
            'target': request_id,
            'tone': 'warning' if kind == client_cards_rules.NOTICE_OVERDUE else 'default',
        })
    items.sort(key=lambda item: item['at'] or '', reverse=True)
    return int(total or 0) + int(notice_total or 0), items[:limit]


# ── Жалобы ───────────────────────────────────────────────────────────────────
def complaints(cursor, viewer, limit):
    """Задачи раздела «Жалобы» (задача #297). Гаснут действием, а не
    просмотром: это задачи, а не новости.

      work    на сотрудника поступила жалоба — назначьте или проведите
              тренинг, запишите принятые меры (три кнопки карточки);
      review  жалоба на Яндекс ждёт проверки — в группу или «Решено».

    Ответы и вопросы по своим жалобам автор получает в источнике crm — он
    работает с ними в «Обращениях», а не здесь.
    """
    from complaints import catalog as complaint_catalog
    from complaints import queries as complaint_queries

    total, rows = complaint_queries.work_bell_items(cursor, viewer['user_id'], limit)
    items = []
    for row in rows:
        reason = complaint_catalog.reason_title(row['target'], row['reason_code'])
        if row.get('kind') == 'review':
            items.append({
                'source': 'complaints',
                'id': 'review:%s' % row['id'],
                'title': 'Жалоба на Яндекс №%s' % row['id'],
                'body': 'Проверьте: отправить в группу или решено · %s' % reason,
                'at': _iso(row['at']),
                'view': 'complaints',
                'target': row['id'],
                'tone': 'default',
            })
            continue
        planned = row.get('training_planned_at') if row.get('training_required') else None
        if planned:
            todo = 'Тренинг назначен на %s' % planned.strftime('%d.%m в %H:%M')
        elif row.get('training_required'):
            todo = 'Назначьте тренинг'
        else:
            todo = 'Назначьте тренинг или запишите принятые меры'
        items.append({
            'source': 'complaints',
            'id': 'work:%s' % row['id'],
            'title': 'Жалоба на %s' % (row['employee_name'] or 'сотрудника'),
            'body': '%s · %s' % (todo, reason),
            'at': _iso(row['at']),
            'view': 'complaints',
            'target': row['id'],
            'tone': 'default',
        })
    return total, items


# ── Назначенные тренинги ─────────────────────────────────────────────────────
def training_plans(cursor, viewer, limit):
    """Тренинг, назначенный на сегодня кнопкой «Назначить тренинг» в жалобе:
    «в этот день супервайзерам этого отдела приходит уведомление о наличии
    запланированного тренинга, оператору тоже» (владелец, 30.09.2026).

    Своим источником, а не строкой «Жалоб»: сотруднику жалоба на него не видна
    НИКОГДА (complaints/access.can_view), и подпись «Жалобы» над его строкой
    выдала бы её. Поэтому ему — только время, без номера, темы и перехода.
    Супервайзер отдела переходит в карточку жалобы.

    Строка живёт один день — день тренинга: появляется в полночь (момент
    отдаёт next_change_at) и гаснет, как только тренинг проведён или приняты
    другие меры. Погасить её просмотром нельзя: она про дело, а не новость.
    """
    from complaints import queries as complaint_queries

    total, rows = complaint_queries.training_day_bell_items(
        cursor, viewer['user_id'], _almaty_now().date(), limit)
    items = []
    for row in rows:
        at = row['training_planned_at'].strftime('%H:%M')
        if row['side'] == 'self':
            items.append({
                'source': 'training_plans',
                # Ключ строки — время тренинга, а не номер жалобы: id уходит в
                # клиент (отпечаток сводки), и номер выдал бы жалобу, которая
                # сотруднику не видна.
                'id': 'self:%s' % row['training_planned_at'].strftime('%Y%m%d%H%M'),
                'title': 'Тренинг сегодня в %s' % at,
                'body': 'Вам назначен тренинг — подойдите к супервайзеру',
                'at': None,
                # Перехода нет: вести сотрудника некуда — карточка, из которой
                # тренинг назначен, ему закрыта.
                'view': None,
                'target': None,
                'tone': 'default',
            })
        else:
            items.append({
                'source': 'training_plans',
                'id': 'team:%s' % row['id'],
                'title': row['employee_name'] or 'Сотрудник',
                'body': 'Тренинг сегодня в %s' % at,
                'at': None,
                'view': 'complaints',
                'target': row['id'],
                'tone': 'default',
            })
    return total, items


def payments(cursor, viewer, limit):
    """«Оплата счетов»: уведомления процесса закупа и оплаты (ТЗ, п. 17).

    Строки лежат готовыми в payment_notifications — их пишет сам процесс в
    момент события (payments/flow.py), поэтому здесь нет ни правил, ни границ
    доступа: уведомление адресное. Сначала идёт то, что ждёт действия человека
    (новая задача, чек, закрывающие документы), потом сведения (согласовано,
    оплачено, срок). «Ждёт действия» просмотром не гасится — только сделанным
    делом; сведения гаснут, когда человек открыл заявку.
    """
    from payments import notices

    total, rows = notices.bell(cursor, viewer['user_id'], limit)
    return total, [{
        'source': 'payments',
        'id': row['id'],
        'title': row['title'],
        'body': row['body'] or '',
        'at': _iso(row['created_at']),
        'view': 'payments',
        'target': row['request_id'],
        'tone': 'warning' if row['tone'] == 'warning' else 'default',
    } for row in rows]


def mail(cursor, viewer, limit):
    """«Почта» (#417, ТЗ п. 8): новая входящая, «сверьте», итог сверки и расхождение, «передайте
    курьеру», срок подходит, просрочено, эскалация.

    Строки пишет сам раздел (mail/notices.py) одному человеку — правил здесь нет. «Ждёт действия»
    гаснет сделанным делом, «к сведению» — когда человек открыл карточку отправления. Тому, кому
    раздел не открыт, источник скрывает _notifications_viewer_context.
    """
    from mail import notices as mail_notices

    total, rows = mail_notices.bell(cursor, viewer['user_id'], limit)
    return total, [{
        'source': 'mail',
        'id': row['id'],
        'title': row['title'],
        'body': row['body'] or '',
        'at': _iso(row['created_at']),
        'view': 'mail',
        'target': row['shipment_id'],
        'tone': 'warning' if row['tone'] == 'warning' else 'default',
    } for row in rows]


def hiring(cursor, viewer, limit):
    """«Воронка найма» (#404): адресные строки процесса (ТЗ 8.3) — новый и повторный
    отклик, наступившая дата контакта, возврат карточки в пул, выход на линию, мотивация.

    Строки пишет сам процесс (hiring/notices.py) одному человеку, правил и границ доступа
    здесь нет. Гаснут, когда человек открыл карточку (или все разом кнопкой в разделе).
    """
    from hiring import queries as hiring_queries

    total, rows = hiring_queries.bell(cursor, viewer['user_id'], limit)
    # Строки заявок на найм (HR-процесс, вкладка «Заявки») ведут на заявку: target «request:<id>».
    return total, [{
        'source': 'hiring',
        'id': row['id'],
        'title': row['title'],
        'body': row['body'] or '',
        'at': _iso(row['created_at']),
        'view': 'hiring',
        'target': 'request:%s' % row['request_id'] if row.get('request_id') else row['card_id'],
        'tone': 'warning' if row['tone'] == 'warning' else 'default',
    } for row in rows]


def twofa(cursor, viewer, limit):
    """«Коды 2FA» (#373): запросы кода, которые ждут подтверждения.

    Строк своих у источника нет: ждущий запрос и есть уведомление. Видны тому, кто может
    подтверждать (глава маркетинга, супер-админ) и включил уведомления о запросах в разделе —
    по умолчанию тумблер выключен. Гаснет, когда кто-то решил (в Telegram или в разделе) или
    запрос сгорел через 10 минут (его закрывает будильник раздела, и триггер будит колокол).
    """
    from twofa import queries as twofa_queries

    total, rows = twofa_queries.bell(cursor, viewer['user_id'], _almaty_now(), limit)
    return total, [{
        'source': 'twofa',
        'id': row['id'],
        'title': 'Запрос кода · %s' % row['account_title'],
        'body': '%s · сгорит в %s' % (row['requester_name'] or 'Сотрудник',
                                     row['expires_at'].strftime('%H:%M')),
        'at': _iso(row['created_at']),
        'view': 'twofa',
        'target': row['id'],
        'tone': 'warning',
    } for row in rows]


def discipline(cursor, viewer, limit):
    """«Дисциплина» (#254): нарушения, объяснительные, акты, особый контроль.

    Строки лежат готовыми в discipline_notifications — их пишет сам процесс в
    момент события (discipline/service.py), уведомление адресное. Отдаём его,
    только пока у человека есть доступ: раздел открыт и запись (или контроль)
    ему видна сегодня. Гаснет, когда человек открыл запись (или принял решение
    по контролю), либо когда дело сделано — объяснительная получена, запись закрыта.
    """
    from discipline import access as discipline_access
    from discipline import queries as discipline_queries

    today = _almaty_now().date()
    ctx = discipline_queries.load_access_context(cursor, viewer['user_id'], today)
    if not ctx or not discipline_access.can_open_section(ctx):
        return 0, []
    total, rows = discipline_queries.bell(cursor, ctx, limit, today)
    return total, [{
        'source': 'discipline',
        'id': row['id'],
        'title': row['title'],
        'body': row['body'] or '',
        'at': _iso(row['created_at']),
        'view': 'discipline',
        'target': ('record:%d' % row['record_id']) if row.get('record_id')
        else ('control:%d' % row['control_id']) if row.get('control_id') else None,
        'tone': 'warning' if row['tone'] == 'warning' else 'default',
    } for row in rows]


def _complaint_author_items(cursor, viewer, limit):
    """Ответ для водителя и вопрос группы по своим жалобам — для источника crm.

    target — «complaint:<id>»: в «Обращениях» у жалоб и обращений общая лента,
    но разные номера, и голое число открыло бы обращение с тем же номером.
    """
    from complaints import catalog as complaint_catalog
    from complaints import queries as complaint_queries

    total, rows = complaint_queries.author_bell_items(cursor, viewer['user_id'], limit)
    return total, [{
        'source': 'crm',
        'id': 'complaint:%s' % row['id'],
        'title': 'Жалоба №%d · %s' % (
            row['id'], complaint_catalog.reason_title(row['target'], row['reason_code'])),
        'body': _COMPLAINT_UNREAD_LABELS.get(row['kind'], 'Обновление по жалобе'),
        'at': _iso(row['at']),
        'view': 'crm_tickets',
        'target': 'complaint:%s' % row['id'],
        # Вопрос группы ждёт оператора, пока он не свяжется с водителем, —
        # это то, что горит. Ответ — обычный тон.
        'tone': 'warning' if row['kind'] == 'question' else 'default',
    } for row in rows]


_COMPLAINT_UNREAD_LABELS = {
    'answer': 'Пришёл ответ для водителя',
    'question': 'Группа просит уточнить у водителя',
}


# ── Дни рождения ─────────────────────────────────────────────────────────────
def birthdays(cursor, viewer, limit):
    """Сегодняшние именинники — и только те, что в отделе зрителя.

    Периметр здесь у́же, чем у любого другого источника, и это правило
    владельца, а не осторожность: дата рождения — личные данные сотрудника, и
    человек из чужого отдела о ней знать не должен. Видят всех только
    глобальные админы, чей периметр и так весь портал; всем остальным, включая
    тренеров и СВ, показываем свой отдел. Тем самым источник НЕ повторяет
    границу «Ивентов»: там тренер глобален, здесь — нет.

    Свой день рождения виден всегда, даже если отдела у человека нет: иначе
    единственный, кого праздник касается лично, о нём бы и не узнал.

    Момента у события нет намеренно (`at` = None): «сегодня» — это и есть весь
    его срок, а дата, прогнанная через клиентский fmtWhen, после полудня
    превращалась бы во «вчера».

    Гасится кнопкой «отметить прочитанным», и водяной знак здесь ДАТА, а не
    момент (см. mark_seen): список именинников целиком меняется в полночь, и
    отметка «видел» обязана истечь вместе с ним.
    """
    today = _almaty_now().date()
    params = {'user_id': viewer['user_id'], 'dept': viewer.get('birthday_department_id'),
              'today': today, 'month': today.month, 'day': today.day, 'limit': limit}
    # Периметр отдела; своя строка проходит в любом случае — в том числе когда
    # отдела нет вовсе и сравнение с NULL не дало бы ни одной строки.
    scope = '' if viewer.get('birthday_is_global') else """
           AND (u.department_id = %(dept)s OR u.id = %(user_id)s)"""
    cursor.execute(
        """
        SELECT u.id, u.name, d.name, (u.id = %(user_id)s) AS is_self,
               COUNT(*) OVER () AS total
          FROM users u
          LEFT JOIN directions d ON d.id = u.direction_id
         WHERE u.birth_date IS NOT NULL
           AND EXTRACT(MONTH FROM u.birth_date) = %(month)s
           AND EXTRACT(DAY FROM u.birth_date) = %(day)s
           AND (u.status IS NULL OR u.status NOT IN ('fired', 'dismissal'))
           AND NOT EXISTS (SELECT 1 FROM birthday_reads br
                            WHERE br.user_id = %(user_id)s
                              AND br.last_seen_on = %(today)s)
        """ + scope + """
         ORDER BY is_self DESC, u.name
         LIMIT %(limit)s
        """,
        params,
    )
    rows = cursor.fetchall()
    total = int(rows[0][4]) if rows else 0
    return total, [{
        'source': 'birthdays',
        'id': row[0],
        # Заголовок — только имя: что это именно день рождения, уже сказано
        # подписью источника, и повторять её в строке значило бы шуметь.
        'title': ('%s (вы)' % row[1]) if row[3] else (row[1] or 'Сотрудник'),
        'body': row[2] or '',
        'at': None,
        # Раздела за этим нет: поздравлять человек идёт не в портал. Клик по
        # строке просто закрывает панель — onNavigate на пустой view выходит
        # сразу (см. App.jsx::stableNotificationsNavigate).
        'view': None,
        'target': None,
        # Праздник не горит: 'warning' в колоколе означает просрочку.
        'tone': 'default',
    } for row in rows]


# ── Контроль: контрольные точки по сотруднику ────────────────────────────────
def checkpoints(cursor, viewer, limit):
    """Назначенные повторные проверки — с двух сторон одного события.

    Клик по строке открывает «Журнал оценок» → вкладку «Контроль».

    РУКОВОДИТЕЛЮ (супервайзер, глава отдела, админ) точка показывается только
    когда СРОК НАСТУПИЛ: `due_date <= сегодня`. Пока проверка впереди, в
    колоколе тихо — иначе назначенная на месяц вперёд точка висела бы там все
    тридцать дней и приучила бы не смотреть на колокол вовсе. Просроченная
    горит (`tone` = warning): «не потерять срок контроля» — это ровно та
    задача, ради которой раздел и сделан.

    СОТРУДНИКУ та же точка показывается СРАЗУ, с момента постановки: ему нужно
    знать, что исправить к проверке, а не узнать об этом в день Х. И показывается
    ему СОВСЕМ ДРУГОЙ ТЕКСТ — без вида контроля (в том числе без слов
    «испытательный срок»), без причины постановки и без внутреннего комментария
    супервайзера. Это требование постановки задачи #86, и держится оно тем, что
    служебные колонки в этой ветке просто не выбираются из базы.

    Точку нельзя «погасить» просмотром (её нет в mark_seen) — по той же причине,
    что ознакомление и опрос: она снимается ДЕЙСТВИЕМ, когда проверку провели.
    Иначе счётчик контроля обнулялся бы фактом открытия колокола, то есть врал.
    """
    is_manager = bool((viewer.get('checkpoints') or {}).get('is_manager'))
    today = _almaty_now().date()
    params = {'user_id': viewer['user_id'], 'limit': limit, 'today': today}

    if not is_manager:
        cursor.execute(
            """
            SELECT c.id, c.due_date, c.focus, COUNT(*) OVER () AS total
              FROM operator_checkpoints c
             WHERE c.status = 'open'
               AND c.notify_operator
               AND c.operator_id = %(user_id)s
             ORDER BY c.due_date, c.id
             LIMIT %(limit)s
            """,
            params,
        )
        rows = cursor.fetchall()
        total = int(rows[0][3]) if rows else 0
        return total, [{
            'source': 'checkpoints',
            'id': row[0],
            # Заголовок нейтральный и одинаковый для всех видов контроля:
            # «испытательный срок» сотруднику не показывается.
            'title': 'Повторная проверка качества',
            'body': ('до %s · %s' % (row[1].strftime('%d.%m'), row[2] or '')).strip(' ·'),
            'at': None,
            # Ведём в его собственные оценки: там та же проверка показана
            # карточкой у оценки, из-за которой её назначили.
            'view': 'evaluation',
            'target': None,
            'tone': 'default',
        } for row in rows]

    # Локальный импорт: раздел разворачивается под своим SAVEPOINT и может не
    # примениться — падать импортом на старте всего колокола из-за этого нельзя.
    from trainings.checkpoints import scope_clause
    from trainings.schema import CHECKPOINT_KIND_LABELS
    scope_sql = scope_clause(viewer.get('checkpoints') or {}, params)
    cursor.execute(
        """
        SELECT c.id, op.name, c.kind, c.due_date, COUNT(*) OVER () AS total
          FROM operator_checkpoints c
          JOIN users op ON op.id = c.operator_id
         WHERE c.status = 'open'
           AND c.due_date <= %(today)s
        """ + scope_sql + """
         ORDER BY c.due_date, c.id
         LIMIT %(limit)s
        """,
        params,
    )
    rows = cursor.fetchall()
    total = int(rows[0][4]) if rows else 0
    items = []
    for row in rows:
        overdue_days = (today - row[3]).days
        if overdue_days > 0:
            body = 'просрочена на %d дн. · %s' % (overdue_days, CHECKPOINT_KIND_LABELS.get(row[2], ''))
        else:
            body = 'проверка сегодня · %s' % CHECKPOINT_KIND_LABELS.get(row[2], '')
        items.append({
            'source': 'checkpoints',
            'id': row[0],
            'title': row[1] or 'Сотрудник',
            'body': body.strip(' ·'),
            'at': None,
            # Вкладка «Контроль» живёт в «Журнале оценок», а не в «Тренингах»:
            # контроль ставят там же, где разбирают звонок.
            'view': 'call_evaluation',
            'target': row[0],
            'tone': 'warning' if overdue_days > 0 else 'default',
        })
    return total, items


# ── Заявки на изменение смены ────────────────────────────────────────────────

# Подписи вида заявки. Короткие: в колоколе строка — не место для пересказа
# интервалов, точные времена человек увидит в самой заявке.
_SHIFT_REQUEST_KIND_LABELS = {
    'shorten': 'сокращение смены',
    'extra': 'дополнительная часть смены',
    'change': 'изменение смены',
    'day_off': 'выходной',
}

_SHIFT_REQUEST_DECISION_LABELS = {
    'approved': 'Заявка по смене одобрена',
    'rejected': 'Заявка по смене отклонена',
}


def _shift_request_scope_clause(descriptor, params):
    """SQL-условие «о чьих заявках будить этого руководителя» + параметры в params.

    Описание границы приходит из bot_schedule2._shift_change_scope_for_requester.
    Здесь только перевод в SQL — правило живёт в одном месте.

    Условий два, и они складываются через OR: свои люди (я их прямой СВ) и
    отдел, который я возглавляю. Второе включается либо подпиской, либо тем,
    что у оператора вообще нет СВ, — иначе такая заявка осталась бы без адресата.
    """
    descriptor = descriptor or {}
    if str(descriptor.get('scope') or 'none') != 'targets':
        return ' AND FALSE'

    parts = []
    supervisor_id = descriptor.get('supervisor_id')
    if supervisor_id is not None:
        params['scr_supervisor'] = int(supervisor_id)
        parts.append('r.supervisor_id = %(scr_supervisor)s')

    ids = [int(value) for value in (descriptor.get('department_ids') or [])]
    if ids:
        params['scr_departments'] = ids
        head_condition = (
            '' if descriptor.get('head_all') else ' AND r.supervisor_id IS NULL'
        )
        # Склейка, а не %-форматирование: в строке живут плейсхолдеры psycopg2
        # вида %(scr_departments)s, и оператор % принял бы их за свои.
        parts.append('(op.department_id = ANY(%(scr_departments)s)' + head_condition + ')')

    if not parts:
        return ' AND FALSE'
    return ' AND (' + ' OR '.join(parts) + ')'


def shift_requests(cursor, viewer, limit):
    """Заявки на изменение смены — с двух сторон одного события (задача #17).

    РУКОВОДИТЕЛЮ (супервайзер, глава отдела, админ) показываются ОЖИДАЮЩИЕ
    заявки его периметра: это очередь, которую он разбирает кнопкой «Запросы»
    в «Графиках работы». Разобранная заявка из колокола уходит сама — гасить
    её просмотром нельзя, она снимается ДЕЙСТВИЕМ, как ознакомление и опрос.
    Иначе очередь согласования обнулялась бы взглядом на колокол, то есть врала.

    ОПЕРАТОРУ показывается РЕШЕНИЕ по его собственной заявке — и только пока он
    его не видел (operator_seen_at). Ожидающую свою заявку ему не показываем:
    он сам её только что отправил, напоминать об этом нечем.

    Отклонённая заявка идёт нейтральным тоном, а не warning: warning в колоколе
    зарезервирован под просрочку — под то, что горит. Отказ — это ответ, а не
    горящий срок.
    """
    scope = viewer.get('shift_requests') or {}
    params = {'user_id': viewer['user_id'], 'limit': limit}

    # Сторону выбираем по РОЛИ, а не по описанию границы: заявку подаёт только
    # оператор, значит «своё решение» показывается ему, а очередь — всем
    # остальным. Раньше это выводилось из формы дескриптора, и стоило границе
    # руководителя стать пустой, как он молча проваливался на операторскую
    # ветку и переставал видеть заявки вовсе.
    if str(viewer.get('role') or '') == 'operator':
        cursor.execute(
            """
            SELECT r.id, r.status, r.request_kind, r.shift_date, r.reviewed_at,
                   COUNT(*) OVER () AS total
              FROM work_shift_change_requests r
             WHERE r.operator_id = %(user_id)s
               AND r.status IN ('approved', 'rejected')
               AND r.operator_seen_at IS NULL
             ORDER BY r.reviewed_at DESC NULLS LAST, r.id DESC
             LIMIT %(limit)s
            """,
            params,
        )
        rows = cursor.fetchall()
        total = int(rows[0][5]) if rows else 0
        return total, [{
            'source': 'shift_requests',
            'id': row[0],
            'title': _SHIFT_REQUEST_DECISION_LABELS.get(row[1], 'Решение по заявке'),
            'body': ('%s · %s' % (
                row[3].strftime('%d.%m'),
                _SHIFT_REQUEST_KIND_LABELS.get(row[2], ''),
            )).strip(' ·'),
            'at': _iso(row[4]),
            'view': 'work_schedules',
            'target': row[0],
            'tone': 'default',
        } for row in rows]

    scope_sql = _shift_request_scope_clause(scope, params)
    cursor.execute(
        """
        SELECT r.id, op.name, r.request_kind, r.shift_date, r.created_at,
               COUNT(*) OVER () AS total
          FROM work_shift_change_requests r
          JOIN users op ON op.id = r.operator_id
         WHERE r.status = 'pending'
           AND r.operator_id <> %(user_id)s
        """ + scope_sql + """
         ORDER BY r.shift_date, r.id
         LIMIT %(limit)s
        """,
        params,
    )
    rows = cursor.fetchall()
    total = int(rows[0][5]) if rows else 0
    return total, [{
        'source': 'shift_requests',
        'id': row[0],
        'title': row[1] or 'Сотрудник',
        'body': ('%s · %s' % (
            row[3].strftime('%d.%m'),
            _SHIFT_REQUEST_KIND_LABELS.get(row[2], ''),
        )).strip(' ·'),
        'at': _iso(row[4]),
        'view': 'work_schedules',
        'target': row[0],
        'tone': 'default',
    } for row in rows]


# ── Заявки на отпуск, Б/С и больничный ───────────────────────────────────────

_LEAVE_KIND_LABELS = {'annual_leave': 'Отпуск', 'bs': 'Б/С', 'sick_leave': 'Больничный'}

_LEAVE_OPERATOR_TITLES = {
    'proposal': 'Предложены другие даты',
    'approved': 'Заявка утверждена',
    'rejected': 'Заявка отклонена',
}


def _leave_period(start, end):
    if start == end:
        return start.strftime('%d.%m')
    return '%s — %s' % (start.strftime('%d.%m'), end.strftime('%d.%m'))


def leave_requests(cursor, viewer, limit):
    """Заявки на отпуск, Б/С и больничный (задачи #358, #346) — у каждой стороны свой ход.

    ОПЕРАТОРУ — предложенные супервайзером даты (ждут его ответа) и решение
    по заявке, пока он не открыл «Запросы». Предложение гаснет только ответом:
    просмотром его не закрыть, иначе вопрос СВ остался бы без ответа.

    СУПЕРВАЙЗЕРУ — заявки его людей на шаге СВ (supervisor_id — снимок СВ
    группы на момент подачи). ГЛАВЕ — заявки его отдела на шаге руководителя
    и осиротевшие на шаге СВ (СВ удалён). Разобранная уходит сама: колокол
    считает заявки по состоянию, а не по отметкам прочтения.
    """
    # Пилот (leave_requests/access.py): колокол — только тем, кому заявки открыты.
    if not leave_access.allowed_ids(cursor, [viewer['user_id']]):
        return 0, []
    params = {'user_id': viewer['user_id'], 'limit': limit}
    if str(viewer.get('role') or '') == 'operator':
        cursor.execute(
            """
            SELECT r.id, r.status, r.kind, r.start_date, r.end_date,
                   r.proposed_start_date, r.proposed_end_date, r.updated_at,
                   COUNT(*) OVER () AS total
              FROM leave_requests r
             WHERE r.operator_id = %(user_id)s
               AND (r.status = 'proposal'
                    OR (r.status IN ('approved', 'rejected') AND r.operator_seen_at IS NULL))
             ORDER BY r.updated_at DESC, r.id DESC
             LIMIT %(limit)s
            """,
            params,
        )
        rows = cursor.fetchall()
        total = int(rows[0][8]) if rows else 0
        items = []
        for row in rows:
            start, end = (row[5], row[6]) if row[1] == 'proposal' and row[5] else (row[3], row[4])
            items.append({
                'source': 'leave_requests',
                'id': row[0],
                'title': _LEAVE_OPERATOR_TITLES.get(row[1], 'Заявка на отпуск'),
                'body': '%s · %s' % (_LEAVE_KIND_LABELS.get(row[2], ''), _leave_period(start, end)),
                'at': _iso(row[7]),
                'view': 'work_schedules',
                'target': 'leave:%d' % row[0],
                'tone': 'default',
            })
        return total, items

    cursor.execute(
        """
        WITH headed AS (
            SELECT d.id FROM departments d WHERE d.head_user_id = %(user_id)s
        )
        SELECT r.id, op.name, r.kind, r.start_date, r.end_date, r.created_at,
               COUNT(*) OVER () AS total
          FROM leave_requests r
          JOIN users op ON op.id = r.operator_id
         WHERE r.operator_id <> %(user_id)s
           AND (
                (r.status = 'supervisor' AND r.supervisor_id = %(user_id)s)
             OR (r.status = 'head' AND r.department_id IN (SELECT id FROM headed))
             OR (r.status = 'supervisor' AND r.supervisor_id IS NULL
                 AND r.department_id IN (SELECT id FROM headed))
           )
         ORDER BY r.start_date, r.id
         LIMIT %(limit)s
        """,
        params,
    )
    rows = cursor.fetchall()
    total = int(rows[0][6]) if rows else 0
    return total, [{
        'source': 'leave_requests',
        'id': row[0],
        'title': row[1] or 'Сотрудник',
        'body': '%s · %s' % (_LEAVE_KIND_LABELS.get(row[2], ''), _leave_period(row[3], row[4])),
        'at': _iso(row[5]),
        'view': 'work_schedules',
        'target': 'leave:%d' % row[0],
        'tone': 'default',
    } for row in rows]


# ── Вопросы операторов ───────────────────────────────────────────────────────
def wiki_questions(cursor, viewer, limit):
    """Вопросы, на которые помощник не ответил (задача #321, wiki/questions.py).

    Источник двусторонний, и обе стороны гаснут ДЕЙСТВИЕМ, а не взглядом на
    колокол:
      * супервайзеру — открытые вопросы его отдела; снимает их ответ или
        «закрыть без ответа». Главе отдела — только когда супервайзеров в отделе
        нет, иначе вопрос не увидел бы никто. Правило то же, что у триггера
        (database.py: bell_notify_change), и тест сверяет обе копии;
      * оператору — ответы, которых он ещё не открыл; снимает их открытие
        разговора (questions.mark_answers_seen).
    """
    cursor.execute(
        """
        SELECT q.id, q.question, q.created_at, COALESCE(asker.name, q.source_label), 'open',
               NULL::bigint
          FROM wiki_operator_questions q
          JOIN users me ON me.id = %(user_id)s
          LEFT JOIN users asker ON asker.id = q.asker_id
         WHERE q.status = 'open'
           AND (
                (me.department_id = q.department_id
                 AND lower(me.role) IN ('sv', 'supervisor'))
             OR (EXISTS (SELECT 1 FROM departments d
                          WHERE d.id = q.department_id AND d.head_user_id = me.id)
                 AND NOT EXISTS (SELECT 1 FROM users s
                                  WHERE s.department_id = q.department_id
                                    AND s.status = 'working'
                                    AND lower(s.role) IN ('sv', 'supervisor')))
           )
        UNION ALL
        SELECT q.id, q.question, q.resolved_at, NULL, 'answered', q.chat_id
          FROM wiki_operator_questions q
         WHERE q.asker_id = %(user_id)s
           AND q.status = 'answered' AND q.asker_seen_at IS NULL
        """,
        {'user_id': viewer['user_id']},
    )
    # Ответы — первыми: их ждут, а очередь отдела старыми вопросами вверх.
    rows = sorted(cursor.fetchall(), key=lambda row: (row[4] != 'answered', row[2] or datetime.min))
    items = []
    for question_id, text, at, asker_name, kind, chat_id in rows[:limit]:
        body = ' '.join(str(text or '').split())[:160]
        if kind == 'answered':
            items.append({
                'source': 'wiki_questions', 'id': question_id,
                'title': 'Супервайзер ответил на ваш вопрос', 'body': body,
                'at': _iso(at), 'view': 'wiki',
                # Ответ лежит в разговоре помощника — туда и ведём.
                'target': 'assistant:%d' % chat_id if chat_id else None,
                'tone': 'default',
            })
        else:
            items.append({
                'source': 'wiki_questions', 'id': question_id,
                'title': asker_name or 'Вопрос оператора', 'body': body,
                'at': _iso(at), 'view': 'wiki',
                'target': 'questions:%d' % question_id,
                'tone': 'default',
            })
    return len(rows), items


_HANDLERS = {
    'twofa': twofa,
    'wiki_ack': wiki_ack,
    'tasks': tasks,
    'it_tickets': it_tickets,
    'task_board_requests': task_board_requests,
    'task_board_access': task_board_access,
    'payments': payments,
    'mail': mail,
    'hiring': hiring,
    'wiki_questions': wiki_questions,
    'checkpoints': checkpoints,
    'shift_requests': shift_requests,
    'leave_requests': leave_requests,
    'crm': crm,
    'client_cards': client_cards,
    'complaints': complaints,
    'training_plans': training_plans,
    'discipline': discipline,
    'secret_santa': secret_santa,
    'lms': lms,
    'surveys': surveys,
    'events': events,
    'honor_board': honor_board,
    'four_you': four_you,
    'birthdays': birthdays,
}


def collect(cursor, viewer, only=None, limit=ITEMS_PER_SOURCE):
    """(счётчики, элементы, есть ли ещё) по всем доступным зрителю источникам.

    Каждый источник считается под SAVEPOINT: раздел может быть ещё не
    развёрнут (нет таблицы) или сломан своей миграцией, и это не повод отдать
    500 на весь колокол — такой источник даёт ноль и строку в логе.

    `has_more` — сигнал клиенту «докрути список, там ещё есть»: счётчики всегда
    считают ВСЁ, а элементов отдаётся не больше limit на источник, и без этого
    флага бейдж «6» висел бы над пятью карточками без всякой возможности
    добраться до шестой.
    """
    # Любая бессмыслица (ноль, отрицательное, не число) — это «клиент не указал
    # порцию», а не «отдай одну строку»: берём дефолт, а не крайность.
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = ITEMS_PER_SOURCE
    if limit < 1:
        limit = ITEMS_PER_SOURCE
    limit = min(limit, MAX_ITEMS_PER_SOURCE)
    wanted = [s for s in SOURCES if s in _HANDLERS and (not only or s in only)]
    counts, items = {}, []
    has_more = False

    for name in wanted:
        if name in viewer.get('hidden_sources', ()):  # раздел закрыт для роли
            counts[name] = 0
            continue
        cursor.execute('SAVEPOINT notif_source')
        try:
            count, source_items = _HANDLERS[name](cursor, viewer, limit)
            cursor.execute('RELEASE SAVEPOINT notif_source')
        except Exception:
            cursor.execute('ROLLBACK TO SAVEPOINT notif_source')
            cursor.execute('RELEASE SAVEPOINT notif_source')
            logging.exception('Уведомления: источник %s не посчитан', name)
            count, source_items = 0, []
        counts[name] = int(count or 0)
        # Оба условия обязательны. Одного «счётчик больше показанного» мало:
        # «4 You» сворачивает любое число фото в ОДНУ строку «Новые фото: 12»,
        # и по нему клиент до бесконечности просил бы порцию за порцией, ничего
        # нового не получая. Упёрлись в limit — значит следующая порция есть.
        if int(count or 0) > len(source_items) and len(source_items) >= limit:
            has_more = True
        items.extend(source_items)

    # Общий порядок уже верен: источники идут в порядке SOURCES, а внутри
    # каждого — в порядке его собственного ORDER BY. Сортировать весь список
    # по дате было бы ошибкой: у ознакомлений и опросов `at` — это СРОК, и
    # «свежее сверху» подняло бы наверх самый дальний дедлайн вместо ближнего.
    #
    # Поэтому одна устойчивая сортировка: просроченное наверх, всё остальное
    # сохраняет свой порядок.
    items.sort(key=lambda item: item['tone'] != 'warning')
    counts['total'] = sum(counts.get(s, 0) for s in wanted)

    # Момент следующего перехода по часам — под тем же SAVEPOINT: он заменяет
    # фоновую сверку, но сам по себе не настолько важен, чтобы из-за него
    # разваливалась вся сводка.
    cursor.execute('SAVEPOINT notif_next_change')
    try:
        upcoming = next_change_at(cursor, viewer)
        cursor.execute('RELEASE SAVEPOINT notif_next_change')
    except Exception:
        cursor.execute('ROLLBACK TO SAVEPOINT notif_next_change')
        cursor.execute('RELEASE SAVEPOINT notif_next_change')
        logging.exception('Уведомления: не удалось вычислить следующий переход')
        upcoming = None

    meta = {'has_more': has_more, 'next_change_in': _seconds_until(upcoming)}
    return counts, items, meta


def next_change_at(cursor, viewer):
    """Ближайший момент, когда сводка изменится САМА, без чьего-либо действия.

    Почти всё в колоколе меняется от записи в БД, и об этом мгновенно сообщает
    триггер. Но три вещи наступают просто по часам, не оставляя следа в базе:
    открывается окно теста, закрывается окно теста, наступает дедлайн (задача
    становится просроченной, ознакомление — горящим).

    Раньше это закрывала сверка раз в минуту — то есть обычный фоновый опрос,
    ради которого весь механизм триггеров и затевался, чтобы его не было.
    Вместо него сервер отдаёт МОМЕНТ следующего перехода, и клиент просыпается
    ровно к нему: холостых запросов не остаётся вовсе.

    Возвращает naive datetime во времени Алматы (как хранятся сами поля) либо
    None, если впереди ничего не намечено.
    """
    hidden = viewer.get('hidden_sources', ()) or ()
    now = _almaty_now()
    params = {'user_id': viewer['user_id'], 'now': now}
    parts = []

    if 'surveys' not in hidden:
        # Окно теста: и открытие, и закрытие меняют состав сводки.
        parts.append("""
            SELECT MIN(moment) FROM (
                SELECT s.starts_at AS moment
                  FROM survey_assignments sa JOIN surveys s ON s.id = sa.survey_id
                 WHERE sa.operator_id = %(user_id)s AND COALESCE(sa.status, '') <> 'completed'
                   AND s.is_active AND s.is_test AND s.archived_at IS NULL
                   AND s.starts_at > %(now)s
                UNION ALL
                SELECT s.ends_at
                  FROM survey_assignments sa JOIN surveys s ON s.id = sa.survey_id
                 WHERE sa.operator_id = %(user_id)s AND COALESCE(sa.status, '') <> 'completed'
                   AND s.is_active AND s.is_test AND s.archived_at IS NULL
                   AND s.ends_at > %(now)s
            ) w""")

    if 'tasks' not in hidden:
        # Дедлайн задачи: наступив, он меняет причину на «просрочена» и может
        # вернуть в счётчик задачу, чьё прежнее уведомление уже просмотрели.
        parts.append("""
            SELECT MIN(t.due_at)
              FROM tasks t
             WHERE EXISTS (SELECT 1 FROM task_assignees ta
                            WHERE ta.task_id = t.id AND ta.user_id = %(user_id)s)
               AND t.is_backlog = FALSE
               AND t.irrelevant_at IS NULL
               AND t.status IN ('assigned', 'in_progress', 'returned')
               AND t.due_at > %(now)s""")

    if 'checkpoints' not in hidden and (viewer.get('checkpoints') or {}).get('is_manager'):
        # Контрольная точка появляется у руководителя не от записи в базу, а от
        # календаря: в полночь дня проверки. Триггеру тут взяться неоткуда —
        # ровно тот же случай, что у именинников ниже.
        from trainings.checkpoints import scope_clause
        parts.append("""
            SELECT MIN(c.due_date::timestamp)
              FROM operator_checkpoints c
              JOIN users op ON op.id = c.operator_id
             WHERE c.status = 'open'
               AND c.due_date::timestamp > %(now)s"""
            + scope_clause(viewer.get('checkpoints') or {}, params))

    if 'training_plans' not in hidden:
        # Назначенный тренинг виден ровно в свой день: строка появляется в
        # полночь дня тренинга и уходит в следующую полночь. Записи в базе в
        # эти моменты нет — триггер не разбудит, нужен таймер.
        from complaints import queries as complaint_queries
        parts.append(complaint_queries.training_day_changes_sql('user_id', 'now'))

    if 'secret_santa' not in hidden:
        # «Тайный Санта»: строка «пора выбрать подопечного» появляется в полночь
        # дня жеребьёвки — по календарю, без записи в базе (как контрольные
        # точки). Только при развёрнутой схеме раздела: без её таблиц общий
        # запрос упал бы и погасил будильник колокола целиком.
        from secret_santa import queries as santa_queries, rules as santa_rules, schema as santa_schema
        if santa_schema.installed():
            params['santa_season'] = santa_rules.season_for(now.date())
            parts.append(santa_queries.next_draw_day_sql())

    if 'wiki_ack' not in hidden:
        # Срок ознакомления: счётчик не меняет, но документ становится горящим
        # и поднимается наверх списка — это видимое изменение.
        parts.append("""
            SELECT MIN(aa.due_at)
              FROM wiki_ack_assignments aa JOIN wiki_articles a ON a.id = aa.article_id
             WHERE aa.user_id = %(user_id)s AND aa.acknowledged_at IS NULL
               AND aa.status NOT IN ('superseded', 'cancelled') AND a.status = 'published'
               AND aa.due_at > %(now)s""")

    # Полночь. Единственный переход, за которым не стоит вообще никакой записи
    # в базе: с календарным днём меняется весь список именинников и истекает
    # отметка «видел». Триггеру тут взяться неоткуда, поэтому без этого момента
    # ночная смена, у которой портал открыт с вечера, узнала бы о сегодняшнем
    # празднике только по возврату фокуса.
    #
    # Границы честные: клиент просыпается по таймеру, только пока вкладка
    # видима (NotificationsBell::scheduleNextChange выходит на hidden), — у
    # свёрнутого окна переход всё равно ловится обновлением по фокусу.
    midnight = None
    if 'birthdays' not in hidden:
        midnight = datetime.combine(now.date() + timedelta(days=1), day_time.min)

    if not parts:
        return midnight

    cursor.execute('SELECT MIN(moment) FROM (%s) AS all_moments(moment)'
                   % ' UNION ALL '.join(parts), params)
    row = cursor.fetchone()
    moment = row[0] if row else None
    if moment is None:
        return midnight
    return moment if midnight is None else min(moment, midnight)


def mark_seen(cursor, user_id, source):
    """Погасить источник. Возвращает True, если источник это поддерживает.

    Ознакомления и опросы гасить нельзя: они снимаются действием (подтвердил /
    прошёл), а не фактом того, что пользователь их увидел. Иначе счётчик
    обязательных документов обнулялся бы просмотром колокола — то есть врал.
    """
    if source == 'it_tickets':
        # «К сведению», как новости: живая строка и так гаснет сама, когда событие
        # потеряло смысл (заявку взяли, срок выполнен) — кнопка снимает остальное.
        from it_tickets import notices as it_ticket_notices

        it_ticket_notices.mark_seen_tx(cursor, user_id, _almaty_now())
        return True
    if source == 'task_board_access':
        # Решения по своим заявкам на доски — «к сведению». Ждущие заявки у
        # руководителя доски (task_board_requests) снимаются решением, а не взглядом.
        cursor.execute(
            """
            UPDATE task_project_join_requests
               SET requester_seen_at = (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')
             WHERE user_id = %s
               AND status IN ('approved', 'declined')
               AND requester_seen_at IS NULL
            """,
            (user_id,),
        )
        return True
    if source == 'events':
        cursor.execute(
            """
            INSERT INTO event_reads (user_id, last_seen_at)
            VALUES (%s, (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty'))
            ON CONFLICT (user_id) DO UPDATE
                SET last_seen_at = (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')
            """,
            (user_id,),
        )
        return True
    if source == 'honor_board':
        from honor_board import queries as honor_queries
        honor_queries.mark_seen(cursor, user_id)
        return True
    if source == 'four_you':
        cursor.execute(
            """
            INSERT INTO four_you_reads (user_id, last_seen_at)
            VALUES (%s, CURRENT_TIMESTAMP)
            ON CONFLICT (user_id) DO UPDATE SET last_seen_at = CURRENT_TIMESTAMP
            """,
            (user_id,),
        )
        return True
    if source == 'lms':
        cursor.execute(
            """
            UPDATE lms_notifications
               SET is_read = TRUE,
                   read_at = (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')
             WHERE user_id = %s AND is_read = FALSE
            """,
            (user_id,),
        )
        return True
    if source == 'birthdays':
        # Знак ДАТЫ, а не момента: список именинников целиком меняется в
        # полночь, и отметка «видел» обязана истечь вместе с ним. С момента
        # (last_seen_at) вчерашнее «прочитано» пришлось бы каждый раз
        # сравнивать с началом суток — то же самое, только окольно.
        #
        # Дата берётся из процесса, а не из базы: та живёт в UTC, и с 00:00 до
        # 05:00 по Алматы CURRENT_DATE указывал бы на вчера — человек гасил бы
        # уже прошедший день, а сегодняшние именинники оставались бы в колоколе.
        cursor.execute(
            """
            INSERT INTO birthday_reads (user_id, last_seen_on)
            VALUES (%s, %s)
            ON CONFLICT (user_id) DO UPDATE SET last_seen_on = EXCLUDED.last_seen_on
            """,
            (user_id, _almaty_now().date()),
        )
        return True
    return False
