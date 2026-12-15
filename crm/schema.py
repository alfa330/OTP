"""Схема раздела «Обращения» (CRM). Все таблицы с префиксом crm_.

Идемпотентно: CREATE TABLE / INDEX IF NOT EXISTS. Вызывается один раз при
старте из Database._init_db через init_crm_schema(cursor).

Зачем отдельные таблицы, а не расширение it_tickets. Заявка в IT — выстрел в
одну сторону: улетела в закреплённый чат и на этом жизнь записи кончилась
(в it_tickets нет ни переписки, ни статуса кроме sent/failed, ни адресата
ответа). Здесь нужна двусторонняя нить: сообщение бота в группе — ответы
сотрудников — ответы оператора обратно в ту же нить, и всё это с историей и
статусом. Это другая сущность, а не другое значение поля.

Модель (по ТЗ задач #133 и #29):

    crm_queues          куда уходит обращение — очередь = одна Telegram-группа
    crm_topics          тематики внутри очереди (каталог, редактируется в UI)
    crm_topic_routes    темы, уведённые в другой Telegram-чат (адрес поверх queue_code)
    crm_tickets         само обращение: номер, статус, автор, срок, нить в TG
    crm_ticket_messages переписка: исходящие в группу, входящие из группы, заметки
    crm_ticket_events   история действий (кто создал, кто сменил статус, когда)

Ключевые решения, которые видны в DDL:

* **Номер тикета — это id.** Отдельная человекочитаемая нумерация (CRM-2026-0042)
  завела бы вторую последовательность и вторую точку правды; сотруднику в
  Telegram достаточно «Обращение №123», и по нему запись находится однозначно.
* **Непрочитанное живёт в самом тикете** (author_unread_at/author_unread_kind),
  а не в отдельной таблице отметок. У обращения ровно один адресат уведомления —
  автор: это он ждёт ответа и это ему «мгновенное уведомление о выполнении».
  Одна колонка + частичный индекс дешевле джойна с таблицей прочтений на каждый
  запрос колокола.
* **Входящее сообщение уникально по (чат, message_id).** Telegram при сбое сети
  повторяет апдейт, и без этого один ответ сотрудника лёг бы в нить дважды.
* **Статусы в CHECK, но сразу все пять.** Расширять CHECK на живой базе больно,
  поэтому набор берётся из ТЗ #29 целиком (новое / в работе / есть ответ /
  решено / отменено), а не «по мере надобности».
"""

_NOW = "(CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')"

# Статусы обращения. Порядок = порядок жизненного цикла.
TICKET_STATUSES = ('open', 'in_progress', 'answered', 'resolved', 'cancelled')

# Приоритеты. Те же четыре, что у заявок в IT и у задач — чтобы человек не
# переучивался, переходя между разделами.
TICKET_PRIORITIES = ('low', 'normal', 'high', 'critical')

# Откуда пришло обращение. 'manual' — оператор завёл руками; остальные
# заготовлены под ТЗ #28 (из корпоративного чата) и #30 (из телефонии).
TICKET_SOURCES = ('manual', 'chat', 'call', 'api')

# Направление сообщения в нити.
MESSAGE_DIRECTIONS = ('out', 'in', 'note')

# Проверка супервайзером ДО группы (возврат задачи #297, 06.10.2026). Проходят
# её не все обращения, а только те, которым это объявила тематика
# (scenarios.needs_review), — сейчас это «Сотрудничество с Яндексом».
#
#   pending   — ждёт супервайзера: в группу обращение не уходило;
#   sent      — супервайзер отправил его в группу, дальше обычный путь;
#   resolved  — супервайзер решил сам, итог записан, в группу не уходило.
#
# NULL — обращение проверки не проходит. Слова те же, что у жалоб на Яндекс
# (complaints/catalog.REVIEW_*): это одна и та же проверка у двух видов
# обращений, и интерфейс читает оба одинаково.
REVIEW_PENDING = 'pending'
REVIEW_SENT = 'sent'
REVIEW_RESOLVED = 'resolved'

_STATEMENTS = [

    # ──────────────────────────────────────────────────────────────────────
    # ОЧЕРЕДИ — «куда уходит обращение»
    #
    # Одна очередь = одна Telegram-группа (iTaxi, Sapar, «Вопросы-ответы с
    # регионами», согласование термокоробов). chat_id допускает NULL
    # намеренно: очередь заводят до того, как бота добавили в группу, и до
    # привязки она просто не предлагается оператору (см. is_ready в queries).
    # ──────────────────────────────────────────────────────────────────────
    """
    CREATE TABLE IF NOT EXISTS crm_queues (
        id             SERIAL PRIMARY KEY,
        -- Код, по которому сценарий находит свою очередь (crm/scenarios.py).
        -- Название очереди админ может переименовать хоть завтра, а привязка
        -- сценария к адресу переживать переименования обязана.
        code           VARCHAR(64),
        title          VARCHAR(160) NOT NULL,
        description    TEXT,
        chat_id        BIGINT,
        chat_title     VARCHAR(255),
        department_id  INTEGER REFERENCES departments(id) ON DELETE SET NULL,
        sla_minutes    INTEGER CHECK (sla_minutes IS NULL OR sla_minutes > 0),
        sort_order     INTEGER NOT NULL DEFAULT 100,
        is_active      BOOLEAN NOT NULL DEFAULT TRUE,
        created_by     INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_at     TIMESTAMP NOT NULL DEFAULT %(now)s,
        updated_at     TIMESTAMP NOT NULL DEFAULT %(now)s
    )
    """ % {'now': _NOW},

    # Одна группа — одна очередь: иначе ответ в группе невозможно отнести к
    # очереди, а оператор увидел бы два одинаковых адреса в выпадающем списке.
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_crm_queues_chat
        ON crm_queues(chat_id) WHERE chat_id IS NOT NULL
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_crm_queues_code
        ON crm_queues(code) WHERE code IS NOT NULL
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_crm_queues_active
        ON crm_queues(is_active, sort_order, id)
    """,

    # ──────────────────────────────────────────────────────────────────────
    # ТЕМАТИКИ — каталог внутри очереди
    #
    # Отдельной таблицей, а не JSONB-каталогом как у заявок в IT: на тематику
    # ссылается тикет, и по ней потом строится отчёт «разбивка по тематикам»
    # (ТЗ #29). Переименованная строка в JSONB осиротила бы всю историю.
    # ──────────────────────────────────────────────────────────────────────
    """
    CREATE TABLE IF NOT EXISTS crm_topics (
        id          SERIAL PRIMARY KEY,
        queue_id    INTEGER NOT NULL REFERENCES crm_queues(id) ON DELETE CASCADE,
        title       VARCHAR(160) NOT NULL,
        sort_order  INTEGER NOT NULL DEFAULT 100,
        is_active   BOOLEAN NOT NULL DEFAULT TRUE,
        created_at  TIMESTAMP NOT NULL DEFAULT %(now)s
    )
    """ % {'now': _NOW},
    """
    CREATE INDEX IF NOT EXISTS idx_crm_topics_queue
        ON crm_topics(queue_id, is_active, sort_order, id)
    """,

    # ──────────────────────────────────────────────────────────────────────
    # МАРШРУТЫ ТЕМ — «эта тема уходит в другой Telegram-чат»
    #
    # Тема (сценарий в crm/scenarios.py) по умолчанию уходит в чат своей
    # тематики — очереди с кодом queue_code. Маршрут перебивает адрес у ОДНОЙ
    # темы, не трогая остальные: «Отображается оплата» можно увести в чат
    # «Sapar/Kaspi — отмена», оставив всё остальное в чате iTaxi Sapar.
    #
    # **Адрес — chat_id, а не очередь.** Это главное решение таблицы. Через
    # очередь адресом могли быть только СОСЕДНИЕ тематики, и чтобы отправить
    # тему в произвольный рабочий чат, пришлось бы сначала заводить на этот чат
    # тематику — то есть выдумывать сущность ради адреса. Бот и так знает все
    # чаты, где состоит (it_ticket_channels), и выбирают ровно из них.
    #
    # FK на it_ticket_channels нет НАМЕРЕННО: тот реестр наполняет обработчик
    # my_chat_member, и строка оттуда может уехать (бота выгнали из чата). Тема
    # при этом не должна ни падать, ни молча менять адрес — она становится
    # недоступной, и настройщик видит почему. Проверка живости чата — в
    # queries.resolve_route, а не в базе.
    #
    # Почему отдельная таблица, а не колонка в crm_topics. crm_topics — это
    # свободный список названий, который никогда не был связан со сценариями
    # (на проде он пуст, а topic_id у всех обращений NULL). Тема же существует
    # в коде, у неё есть ключ, и адресовать надо именно её.
    #
    # Почему ключ, а не id. Темы объявлены данными в Python и id у них нет;
    # scenario_key — то же самое, чем тема помечена в самом обращении
    # (crm_tickets.scenario_key), и по нему строится отчёт по тематикам.
    #
    # PRIMARY KEY на ключе = у темы ровно один адрес. Второй маршрут той же
    # темы означал бы двух получателей одного обращения, а ответ возвращается
    # в одну нить — второй нити нет. Обратное не запрещено: РАЗНЫЕ темы в один
    # чат уводят сколько угодно, поэтому уникальности по chat_id тут нет.
    #
    # chat_title — снимок названия на момент настройки. Живое название берётся
    # из реестра чатов; снимок нужен, чтобы объяснить адрес, когда чата в
    # реестре уже нет («бот больше не в этой группе»).
    # ──────────────────────────────────────────────────────────────────────
    """
    CREATE TABLE IF NOT EXISTS crm_topic_routes (
        scenario_key    VARCHAR(64) PRIMARY KEY,
        chat_id         BIGINT NOT NULL,
        chat_title      VARCHAR(255),
        updated_by      INTEGER REFERENCES users(id) ON DELETE SET NULL,
        updated_by_name VARCHAR(255),
        updated_at      TIMESTAMP NOT NULL DEFAULT %(now)s
    )
    """ % {'now': _NOW},

    # ──────────────────────────────────────────────────────────────────────
    # ОБРАЩЕНИЯ
    #
    # delivery_status отделён от status намеренно. Статус — это про суть
    # («ответили», «решено»), доставка — про транспорт. Если Telegram лежал,
    # обращение не должно пропасть: оно остаётся с delivery_status='failed'
    # и отправляется повторно кнопкой, а не создаётся заново.
    # ──────────────────────────────────────────────────────────────────────
    """
    CREATE TABLE IF NOT EXISTS crm_tickets (
        id                 SERIAL PRIMARY KEY,
        queue_id           INTEGER NOT NULL REFERENCES crm_queues(id) ON DELETE RESTRICT,
        topic_id           INTEGER REFERENCES crm_topics(id) ON DELETE SET NULL,
        subject            VARCHAR(300) NOT NULL,
        body               TEXT NOT NULL,
        priority           VARCHAR(16) NOT NULL DEFAULT 'normal'
                           CHECK (priority IN ('low', 'normal', 'high', 'critical')),
        status             VARCHAR(16) NOT NULL DEFAULT 'open'
                           CHECK (status IN ('open', 'in_progress', 'answered', 'resolved', 'cancelled')),
        source             VARCHAR(16) NOT NULL DEFAULT 'manual',

        -- Пройденный сценарий и ответы на его вопросы. Хранятся не «на всякий
        -- случай»: по ним строится разбивка обращений по тематикам (ТЗ #29), а
        -- в карточке видно, что именно оператор проверил, — специалист в группе
        -- получил ту же выжимку, но в чате её через месяц уже не найти.
        scenario_key       VARCHAR(64),
        answers            JSONB NOT NULL DEFAULT '{}'::jsonb,
        -- Метки вроде «Возможный массовый сбой»: не блокируют отправку, но
        -- видны и в группе, и в списке.
        flags              JSONB NOT NULL DEFAULT '[]'::jsonb,

        client_name        VARCHAR(255),
        client_phone       VARCHAR(64),

        created_by         INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_by_name    VARCHAR(255),
        department_id      INTEGER REFERENCES departments(id) ON DELETE SET NULL,

        tg_chat_id         BIGINT,
        tg_message_id      BIGINT,
        delivery_status    VARCHAR(16) NOT NULL DEFAULT 'pending'
                           CHECK (delivery_status IN ('pending', 'sent', 'failed')),
        delivery_error     TEXT,

        due_at             TIMESTAMP,
        first_reply_at     TIMESTAMP,
        -- NOT NULL не для порядка ради порядка: по этому столбцу идёт ORDER BY
        -- каждого списка, и NULL заставил бы обернуть его в COALESCE — а
        -- выражение в сортировке отменяет чтение по индексу. Значение
        -- ставится при вставке и дальше только двигается вперёд.
        last_message_at    TIMESTAMP NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty'),
        last_inbound_at    TIMESTAMP,

        -- Непрочитанное автором: что именно произошло и когда. NULL = автор
        -- всё видел. Гасится открытием карточки, а не просмотром колокола:
        -- «мне ответили» нельзя закрыть, просто заглянув в список.
        author_unread_at   TIMESTAMP,
        author_unread_kind VARCHAR(16),

        resolved_at        TIMESTAMP,
        resolved_by        INTEGER REFERENCES users(id) ON DELETE SET NULL,
        resolved_by_name   VARCHAR(255),

        created_at         TIMESTAMP NOT NULL DEFAULT %(now)s,
        updated_at         TIMESTAMP NOT NULL DEFAULT %(now)s
    )
    """ % {'now': _NOW},

    # ── Индексы под ФАКТИЧЕСКИЕ запросы раздела ───────────────────────────
    # Порядок столбцов везде: сначала то, по чему фильтруем (периметр), потом
    # то, по чему сортируем. Иначе индекс отдаёт строки, но база всё равно их
    # сортирует — а сортировка и есть то, что дорожает с ростом таблицы.

    # Список «мои обращения» — самый частый запрос раздела: фильтр по автору,
    # порядок по свежести переписки. Покрывает и оператора, и сегмент «Мои».
    # Разбивка обращений по тематикам — отчёт из ТЗ #29.
    """
    CREATE INDEX IF NOT EXISTS idx_crm_tickets_scenario
        ON crm_tickets(scenario_key, created_at DESC)
        WHERE scenario_key IS NOT NULL
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_crm_tickets_author_recent
        ON crm_tickets(created_by, last_message_at DESC, id DESC)
    """,
    # Список «все» у админа и глава/СВ после отбора периметра: тот же порядок,
    # но без ведущего автора.
    """
    CREATE INDEX IF NOT EXISTS idx_crm_tickets_recent
        ON crm_tickets(last_message_at DESC, id DESC)
    """,
    # Фильтр по очереди («Все группы» → конкретная группа).
    """
    CREATE INDEX IF NOT EXISTS idx_crm_tickets_queue_recent
        ON crm_tickets(queue_id, last_message_at DESC, id DESC)
    """,
    # Периметр главы отдела.
    """
    CREATE INDEX IF NOT EXISTS idx_crm_tickets_department_recent
        ON crm_tickets(department_id, last_message_at DESC, id DESC)
    """,
    # Колокол спрашивает ровно это: «что у меня непрочитано». Частичный индекс —
    # непрочитанных единицы, а обращений со временем десятки тысяч, и полный
    # индекс по столбцу, который почти весь NULL, был бы платой ни за что.
    """
    CREATE INDEX IF NOT EXISTS idx_crm_tickets_unread
        ON crm_tickets(created_by, author_unread_at DESC)
        WHERE author_unread_at IS NOT NULL
    """,
    # «Непрочитанное — наверху» в списке СВОИХ обращений (просьба владельца
    # 20.08.2026). Выражение в ORDER BY по умолчанию отменяет чтение по индексу
    # и заставляет базу отсортировать весь отобранный набор — поэтому индекс
    # повторяет порядок сортировки ДОСЛОВНО, вместе с самим выражением. Тогда
    # база читает первые сорок строк и останавливается.
    #
    # Ведущий created_by не для периметра, а потому что «непрочитано» —
    # свойство автора (см. queries._ticket_row): порядок с этим выражением
    # запрашивается только там, где выборка сужена до одного автора.
    """
    CREATE INDEX IF NOT EXISTS idx_crm_tickets_author_attention
        ON crm_tickets(created_by, (author_unread_at IS NULL),
                       last_message_at DESC, id DESC)
    """,
    # Очередь проверки у супервайзера — единицы строк среди всех обращений.
    # Счётчик раздела, колокол и фильтр «На проверку» спрашивают ровно это, а
    # условие «автор из моей группы» (queries.reviewer_sql) идёт от автора.
    """
    CREATE INDEX IF NOT EXISTS idx_crm_tickets_review_pending
        ON crm_tickets(created_by, created_at DESC)
        WHERE review_state = 'pending'
    """,

    # Поиск по тексту (ТЗ #29: «поиск по тексту»). ILIKE '%%слово%%' обычным
    # индексом не ускоряется вообще — нужен триграммный GIN. В боевой базе
    # расширение pg_trgm уже стоит (его использует вики), поэтому индекс
    # создаётся; если расширения нет, оператор молча пропускается, и поиск
    # остаётся рабочим, просто последовательным.
    """
    DO $$
    BEGIN
        IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm') THEN
            -- Один индекс на три столбца сразу: база собирает по нему BitmapOr,
            -- когда условие поиска перечисляет их через ИЛИ. Отдельные индексы
            -- дали бы то же самое, но втрое больше места на запись.
            CREATE INDEX IF NOT EXISTS idx_crm_tickets_search_trgm
                ON crm_tickets USING gin (
                    subject gin_trgm_ops,
                    body gin_trgm_ops,
                    client_name gin_trgm_ops
                );
            -- Телефон ищут по фрагменту («последние четыре цифры»), поэтому
            -- ему тоже нужен триграммный, а не обычный индекс.
            CREATE INDEX IF NOT EXISTS idx_crm_tickets_phone_trgm
                ON crm_tickets USING gin (client_phone gin_trgm_ops);
            -- ИИН водителя: по нему находят ВСЕ обращения одного человека,
            -- чтобы не заводить второе такое же. Индекс по тому же выражению,
            -- что стоит в условии поиска, — по столбцу он бы не подошёл.
            CREATE INDEX IF NOT EXISTS idx_crm_tickets_iin_trgm
                ON crm_tickets USING gin ((answers ->> 'iin') gin_trgm_ops);
        END IF;
    END $$
    """,

    # ──────────────────────────────────────────────────────────────────────
    # ПЕРЕПИСКА
    #
    # Корневое сообщение бота тоже лежит здесь строкой direction='out'. Так
    # ответ из Telegram ищется ОДНИМ запросом по (чат, message_id), на что бы
    # сотрудник ни ответил: на исходную заявку, на уточнение оператора или на
    # реплику коллеги, уже попавшую в нить.
    # ──────────────────────────────────────────────────────────────────────
    """
    CREATE TABLE IF NOT EXISTS crm_ticket_messages (
        id                SERIAL PRIMARY KEY,
        ticket_id         INTEGER NOT NULL REFERENCES crm_tickets(id) ON DELETE CASCADE,
        direction         VARCHAR(8) NOT NULL CHECK (direction IN ('out', 'in', 'note')),
        body              TEXT,

        author_user_id    INTEGER REFERENCES users(id) ON DELETE SET NULL,
        author_name       VARCHAR(255),

        tg_chat_id        BIGINT,
        tg_message_id     BIGINT,
        tg_from_id        BIGINT,
        tg_from_name      VARCHAR(255),
        tg_username       VARCHAR(255),
        -- На какое сообщение это ответ. Храним ИМЕННО telegram-номер, а не наш
        -- id строки: реплай приходит из Telegram с чужим номером, и нашей
        -- строки для него может ещё не быть (или не быть вовсе — ответили на
        -- сообщение, которое мы не сохраняли). Нить связывается по (чат, номер).
        reply_to_tg_message_id BIGINT,

        attachment_kind   VARCHAR(16),
        attachment_file_id TEXT,
        attachment_name   VARCHAR(255),
        attachment_mime   VARCHAR(128),
        attachment_size   BIGINT,

        created_at        TIMESTAMP NOT NULL DEFAULT %(now)s
    )
    """ % {'now': _NOW},

    """
    CREATE INDEX IF NOT EXISTS idx_crm_messages_ticket
        ON crm_ticket_messages(ticket_id, created_at, id)
    """,
    # Защита от двойной записи одного апдейта Telegram + рабочий индекс поиска
    # тикета по сообщению, на которое ответили.
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_crm_messages_tg
        ON crm_ticket_messages(tg_chat_id, tg_message_id)
        WHERE tg_message_id IS NOT NULL
    """,

    # ──────────────────────────────────────────────────────────────────────
    # ИСТОРИЯ ДЕЙСТВИЙ (ТЗ #29: «кто создал, кто изменил, изменения статусов»)
    #
    # kind без CHECK: список видов событий будет расти вместе с разделом, а
    # менять CHECK на живой таблице ради нового вида события — плохая сделка.
    # ──────────────────────────────────────────────────────────────────────
    """
    CREATE TABLE IF NOT EXISTS crm_ticket_events (
        id             SERIAL PRIMARY KEY,
        ticket_id      INTEGER NOT NULL REFERENCES crm_tickets(id) ON DELETE CASCADE,
        kind           VARCHAR(24) NOT NULL,
        actor_user_id  INTEGER REFERENCES users(id) ON DELETE SET NULL,
        actor_name     VARCHAR(255),
        payload        JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at     TIMESTAMP NOT NULL DEFAULT %(now)s
    )
    """ % {'now': _NOW},
    """
    CREATE INDEX IF NOT EXISTS idx_crm_events_ticket
        ON crm_ticket_events(ticket_id, created_at DESC, id DESC)
    """,
]


# Столбцы, появившиеся после первого выката. CREATE TABLE IF NOT EXISTS на
# существующей таблице ничего не добавляет, поэтому догоняем их отдельно.
_MIGRATIONS = [
    "ALTER TABLE crm_queues  ADD COLUMN IF NOT EXISTS code VARCHAR(64)",
    "ALTER TABLE crm_tickets ADD COLUMN IF NOT EXISTS scenario_key VARCHAR(64)",
    "ALTER TABLE crm_tickets ADD COLUMN IF NOT EXISTS answers JSONB NOT NULL DEFAULT '{}'::jsonb",
    "ALTER TABLE crm_tickets ADD COLUMN IF NOT EXISTS flags JSONB NOT NULL DEFAULT '[]'::jsonb",
    "ALTER TABLE crm_ticket_messages ADD COLUMN IF NOT EXISTS reply_to_tg_message_id BIGINT",
    # Сколько непрочитанного накопилось у автора. СЧЁТЧИК, а не подсчёт по
    # переписке: список обращений — самый частый запрос раздела, и подзапрос
    # COUNT(*) по crm_ticket_messages на КАЖДУЮ строку списка означал бы проход
    # по нити на каждую строку. Инкремент при входящем и обнуление при открытии
    # карточки укладываются в те UPDATE, которые и так уже делаются.
    #
    # Считаем именно уведомления автору, а не входящие сообщения: «группа
    # закрыла обращение» — тоже непрочитанное событие, хотя сообщения в нити
    # за ним нет.
    "ALTER TABLE crm_tickets ADD COLUMN IF NOT EXISTS author_unread_count INTEGER NOT NULL DEFAULT 0",

    # Куда обращение ушло НА САМОМ ДЕЛЕ. Раньше адрес однозначно вычислялся из
    # очереди, теперь у темы может быть свой чат — и в списке нужно показывать
    # тот, куда сообщение легло. Снимок, а не вычисление на лету: маршрут
    # завтра поменяют, а нить старого обращения останется в прежнем чате.
    "ALTER TABLE crm_tickets ADD COLUMN IF NOT EXISTS tg_chat_title VARCHAR(255)",

    # Первая версия маршрутов адресовала ОЧЕРЕДЬ (crm_topic_routes.queue_id).
    # Это оказалось не тем: адресом могли быть только соседние тематики. Ниже —
    # перевод на chat_id. Порядок важен: сначала колонки, потом перенос, потом
    # снятие старой. На проде строк не было ни одной, но база разработчика или
    # стенд могли успеть их завести — поэтому перенос, а не DROP TABLE.
    "ALTER TABLE crm_topic_routes ADD COLUMN IF NOT EXISTS chat_id BIGINT",
    "ALTER TABLE crm_topic_routes ADD COLUMN IF NOT EXISTS chat_title VARCHAR(255)",
    """
    DO $$
    BEGIN
        IF EXISTS (SELECT 1 FROM information_schema.columns
                    WHERE table_name = 'crm_topic_routes' AND column_name = 'queue_id') THEN
            EXECUTE 'ALTER TABLE crm_topic_routes ALTER COLUMN queue_id DROP NOT NULL';
            EXECUTE 'UPDATE crm_topic_routes r
                        SET chat_id = q.chat_id, chat_title = q.chat_title
                       FROM crm_queues q
                      WHERE q.id = r.queue_id AND r.chat_id IS NULL';
            EXECUTE 'ALTER TABLE crm_topic_routes DROP COLUMN queue_id';
        END IF;
    END $$
    """,
    # Маршрут без адреса — это не маршрут: очередь могла стоять без чата.
    "DELETE FROM crm_topic_routes WHERE chat_id IS NULL",
    "ALTER TABLE crm_topic_routes ALTER COLUMN chat_id SET NOT NULL",

    # Кого бот отмечает в группе при каждом обращении этой тематики (ТЗ #297:
    # «при поступлении обращения в Telegram необходимо автоматически тегать
    # ответственное лицо»). Ники хранятся строкой через пробел — тем же видом,
    # что у офисов в вики (wiki_offices.telegram_usernames), и разбираются тем же
    # кодом. На ОЧЕРЕДИ, а не у тематики: ответственный — это человек на той
    # стороне, в группе, и он один на всю группу, сколько бы тем туда ни уходило.
    "ALTER TABLE crm_queues ADD COLUMN IF NOT EXISTS mention_usernames TEXT",

    # Проверка супервайзером до группы (REVIEW_*). Кто и когда решил — для
    # карточки и выгрузки; review_note — итог, с которым он закрыл обращение
    # («Решено»). Без CHECK: набор значений держит код, как у жалоб.
    """
    ALTER TABLE crm_tickets
        ADD COLUMN IF NOT EXISTS review_state   VARCHAR(16),
        ADD COLUMN IF NOT EXISTS review_by      INTEGER REFERENCES users(id) ON DELETE SET NULL,
        ADD COLUMN IF NOT EXISTS review_by_name VARCHAR(255),
        ADD COLUMN IF NOT EXISTS review_at      TIMESTAMP,
        ADD COLUMN IF NOT EXISTS review_note    TEXT
    """,
]

# Очереди, которые нужны сценариям. Заводятся сами и БЕЗ Telegram-группы:
# админу остаётся только привязать чат. Так убирается целый класс ошибок
# «завёл очередь с другим названием — сценарий её не нашёл».
_SEED_QUEUES = [
    ('itaxi_sapar', 'iTaxi Sapar', 'Вопросы по закрывающим документам Sapar: '
                                   'документы, подписание, оплата, статусы, ошибки сервиса.', 10),
    # Третья рабочая группа (просьба СЗоВ 18.08.2026). Заводится заранее и
    # пустой: привязать Telegram-группу Яндекс Доставки можно уже сейчас, а
    # тематики появятся, когда придёт их состав вопросов. Пустая очередь
    # оператору не видна — в выборе тематик показывать нечего.
    ('yandex_delivery', 'Яндекс Доставка',
     'Подтверждение термокоробов и вопросы к представителям Яндекс Доставки.', 30),
    # Четвёртая группа ТЗ #133 — «iTaxi Вопросы-ответы с регионами». Принимающая
    # сторона тут не служба, а офис-менеджеры по городам, и вопросов к ним по
    # ТЗ #201 два: посылка, оставленная курьером в офисе, и статус работы офиса.
    ('regions', 'Регионы',
     'Вопросы офис-менеджерам городов: посылка, оставленная в офисе, '
     'и статус работы офиса.', 40),
    # Пятая группа — «Сотрудничество» (ТЗ задачи #297): предложения от
    # менеджеров по партнёрам Яндекса и от таксопарков. Заводится без чата, как
    # и остальные: бота добавят в группу, и привязать её останется одним выбором.
    ('cooperation', 'Сотрудничество',
     'Предложения о сотрудничестве: менеджеры по партнёрам Яндекса и таксопарки.', 50),
    # Шестая — регистрация водителей в тарифах (владелец, 15.12.2026): первым
    # пришёл «Шаттл», междугородние предзаказы на минивэнах. Очередь названа по
    # тарифам, а не по «Шаттлу»: следующий тариф с регистрацией встанет сюда же
    # тематикой, не заводя ещё одну группу.
    ('tariffs', 'Тарифы',
     'Регистрация водителей в тарифах: «Шаттл» — междугородние предзаказы на минивэнах.', 60),
]


def _is_table(statement):
    return 'CREATE TABLE' in statement.upper()


def init_crm_schema(cursor):
    """Разворачивает схему раздела. Курсор приходит из _init_db, транзакцией
    управляет вызывающий.

    Порядок — таблицы, потом ALTER'ы, и только потом индексы. Он не для
    красоты: на пустой базе всё равно, а на уже развёрнутой индекс по новому
    столбцу создаётся раньше, чем этот столбец появляется, — и падает. Падение
    внутри SAVEPOINT отката ждать не заставляет: откатывается ВЕСЬ разворот
    схемы, включая миграции, и раздел молча остаётся на старой структуре.
    Именно так и случилось при выкате сценариев 17.08.2026: индекс
    uq_crm_queues_code выполнился до ALTER TABLE ADD COLUMN code, и прод отдавал
    500 «column q.code does not exist».

    Разбор по типу оператора, а не двумя отдельными списками, сознательно:
    список один, добавить в него оператор можно куда угодно, и порядок всё
    равно останется правильным.
    """
    for statement in _STATEMENTS:
        if _is_table(statement):
            cursor.execute(statement)
    for statement in _MIGRATIONS:
        cursor.execute(statement)
    for statement in _STATEMENTS:
        if not _is_table(statement):
            cursor.execute(statement)
    for code, title, description, sort_order in _SEED_QUEUES:
        cursor.execute(
            """
            INSERT INTO crm_queues (code, title, description, sort_order)
            SELECT %s, %s, %s, %s
             WHERE NOT EXISTS (SELECT 1 FROM crm_queues WHERE code = %s)
            """,
            (code, title, description, sort_order, code),
        )


def schema_is_ready(cursor):
    """Развёрнута ли схема. Отличает «раздел ещё не поднялся» от «раздел пуст»."""
    cursor.execute("SELECT to_regclass('public.crm_tickets') IS NOT NULL")
    row = cursor.fetchone()
    return bool(row and row[0])
