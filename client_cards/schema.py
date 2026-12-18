# -*- coding: utf-8 -*-
"""Схема раздела «Карточка клиента». Все таблицы с префиксом client_card.

Идемпотентно: CREATE … IF NOT EXISTS. Разворачивается при старте из Database._init_db
через init_client_cards_schema(cursor) — своим SAVEPOINT'ом, как у «Аренды авто»: не
развернулась — раздел недоступен, портал работает.

Время во всех таблицах — наивное время Алматы (rules.now_almaty), как у «Обращений».

Решения, которые видны в DDL:

* **Аккаунт — пара (вид, ID Тез).** ID водителя и ID клиента — разные счётчики Тез, и
  одно число у них значит разных людей (владелец, 12.11.2026: /admin/drivers/<id> —
  водитель, /admin/clients/<id> — клиент). Свой id — чтобы обращения и привязки
  ссылались на одну строку, а не на пару.
* **Привязка номера к аккаунту — многие ко многим.** Человек зарегистрирован на один
  номер, а звонит с другого (и не с одного); с одного номера звонят по разным аккаунтам
  (водитель и он же клиент). origin: tez — нашёл запрос по номеру, manual — оператор
  приложил ссылку.
* **Карточка хранит снимки** вида аккаунта, города и имени оператора: отчёт за прошлый
  месяц не должен меняться оттого, что водитель сменил город, а оператора перевели.
* **Причины карточки — отдельной таблицей**, а не массивом: по ним строятся отчёт и
  алерты, а причин у звонка бывает несколько.
* **Причину с обращениями нельзя удалить** (ON DELETE RESTRICT у причин) — её скрывают
  (is_active): иначе отчёт за прошлые месяцы потерял бы строки.
* **У водителей, клиентов и третьих лиц свои причины** (владелец, 13.11.2026): audience
  у причины — 'driver', 'client' или 'third'. Он записан в каждой строке дерева (подтема
  копирует его у родителя), чтобы ветку причины не приходилось выяснять подъёмом по дереву.
* **Карточка помнит, как найти запись разговора** (владелец, 13.11.2026: незаполненная
  карточка остаётся в черновиках «вместе с аудио»). operator_sip — внутренний номер
  оператора на момент звонка: номер со временем отдают другому человеку, а запись ищут
  и через неделю. record_call_id — номер звонка у АТС, найденный при первом прослушивании:
  искать его заново дорого (records.py).
* **Файл запроса лежит у нас** (file_ref = gs://…), а не только в Telegram: бот отдаёт
  обратно файлы до 20 МБ, а видео оператора бывает больше. Файл из группы — наоборот,
  file_id Telegram: его прислали туда, а не нам.
* **Непрочитанное живёт в самом запросе** (author_unread_count/_at): адресат один —
  автор, как у «Обращений».
* **Запросы между отделами (IC-370).** Адресат запроса — отдел-получатель со своими людьми
  (client_card_destination_members), сроками и типами запросов (client_card_request_types).
  Запрос хранит снимки типа, его полей и имени ответственного — как карточка хранит снимок
  аккаунта: переименованный тип не переписывает прошлые запросы. Сроки лежат готовыми
  датами (accept_due_at / resolve_due_at) — просрочка ищется по индексу, без пересчёта.
  Тем, кто разбирает запросы, уведомления идут строками client_card_request_notices (их
  может быть много на один запрос); автору — по-прежнему счётчиком в самом запросе.
* **Запросы из чата Тез (18.12.2026).** Партнёр создаёт запросы по ключу (partner.py): у
  запроса — источник, ключ, номер у партнёра и чат; автор — сотрудник iCORE, с которым связан
  аккаунт Тез (client_card_partner_links, связь подтверждается кодом с почты). Что из
  переписки уже ушло партнёру вебхуком — client_card_partner_emitted.
"""

_STATEMENTS = [

    # Настройки отдела. Строки нет — раздел у отдела выключен.
    # group_ids — кому телефон открывает карточку; пусто — всем операторам отдела.
    """
    CREATE TABLE IF NOT EXISTS client_card_settings (
        department_id     INTEGER PRIMARY KEY REFERENCES departments(id) ON DELETE CASCADE,
        enabled           BOOLEAN NOT NULL DEFAULT FALSE,
        group_ids         INTEGER[] NOT NULL DEFAULT '{}',
        wrapup_sec        INTEGER NOT NULL DEFAULT 60,
        alerts            JSONB NOT NULL DEFAULT '{}'::jsonb,
        alert_head        BOOLEAN NOT NULL DEFAULT TRUE,
        alert_chat_id     BIGINT,
        alert_chat_title  VARCHAR(255),
        destination_required BOOLEAN NOT NULL DEFAULT FALSE,
        default_destination_id INTEGER,
        see_all_roles     TEXT[] NOT NULL DEFAULT '{head,sv}',
        stage_labels      JSONB NOT NULL DEFAULT '{}'::jsonb,
        stages_hidden     TEXT[] NOT NULL DEFAULT '{developers,analysts,two_gis}',
        updated_by        INTEGER,
        updated_by_name   VARCHAR(255),
        updated_at        TIMESTAMP
    )
    """,

    # Причины обращения — дерево любой глубины: parent_id IS NULL — основная причина,
    # иначе подтема причины parent_id (потолок глубины — rules.CATEGORY_MAX_DEPTH).
    # audience — чья это причина: водителя, клиента или третьего лица (rules.AUDIENCES).
    """
    CREATE TABLE IF NOT EXISTS client_card_categories (
        id             SERIAL PRIMARY KEY,
        department_id  INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        parent_id      INTEGER REFERENCES client_card_categories(id) ON DELETE CASCADE,
        title          VARCHAR(160) NOT NULL,
        audience       VARCHAR(16) NOT NULL DEFAULT 'driver',
        position       INTEGER NOT NULL DEFAULT 0,
        is_active      BOOLEAN NOT NULL DEFAULT TRUE,
        created_by     INTEGER,
        created_at     TIMESTAMP NOT NULL,
        updated_at     TIMESTAMP NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_categories_tree
        ON client_card_categories (department_id, parent_id, position, id)
    """,

    # fetched_at — когда Тез последний раз отдал профиль; NULL — ещё ни разу (аккаунт
    # известен только по ссылке оператора).
    """
    CREATE TABLE IF NOT EXISTS client_card_accounts (
        id             SERIAL PRIMARY KEY,
        kind           VARCHAR(16) NOT NULL,
        tez_id         BIGINT NOT NULL,
        full_name      VARCHAR(255),
        phone          VARCHAR(20),
        city           VARCHAR(120),
        city_from_tez  BOOLEAN NOT NULL DEFAULT FALSE,
        status         VARCHAR(64),
        status_text    VARCHAR(120),
        registered_at  TIMESTAMP,
        last_order_at  TIMESTAMP,
        deleted_at     TIMESTAMP,
        details        JSONB NOT NULL DEFAULT '{}'::jsonb,
        fetched_at     TIMESTAMP,
        created_by     INTEGER,
        created_at     TIMESTAMP NOT NULL,
        CONSTRAINT client_card_accounts_tez UNIQUE (kind, tez_id)
    )
    """,

    """
    CREATE TABLE IF NOT EXISTS client_card_phone_links (
        id               SERIAL PRIMARY KEY,
        phone            VARCHAR(20) NOT NULL,
        account_id       INTEGER NOT NULL REFERENCES client_card_accounts(id) ON DELETE CASCADE,
        origin           VARCHAR(16) NOT NULL,
        created_by       INTEGER,
        created_by_name  VARCHAR(255),
        created_at       TIMESTAMP NOT NULL,
        CONSTRAINT client_card_phone_links_pair UNIQUE (phone, account_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_client_card_phone_links_account ON client_card_phone_links (account_id)",

    # call_key — идентификатор звонка от телефона (SIP Call-ID): повтор запроса того же
    # звонка возвращает ту же карточку, а не заводит вторую.
    # parent_id — «продолжение обращения»: человек перезвонил по тому же вопросу.
    """
    CREATE TABLE IF NOT EXISTS client_cards (
        id             SERIAL PRIMARY KEY,
        department_id  INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        operator_id    INTEGER NOT NULL,
        operator_name  VARCHAR(255),
        phone          VARCHAR(20) NOT NULL,
        direction      VARCHAR(8) NOT NULL,
        call_key       VARCHAR(160),
        status         VARCHAR(16) NOT NULL DEFAULT 'open',
        account_id     INTEGER REFERENCES client_card_accounts(id) ON DELETE SET NULL,
        account_kind   VARCHAR(16),
        city           VARCHAR(120),
        comment        TEXT,
        parent_id      INTEGER REFERENCES client_cards(id) ON DELETE SET NULL,
        wrapup_sec     INTEGER NOT NULL DEFAULT 0,
        operator_sip   VARCHAR(32),
        record_call_id VARCHAR(64),
        account_status      VARCHAR(64),
        account_status_text VARCHAR(120),
        account_deleted_at  TIMESTAMP,
        source         VARCHAR(16) NOT NULL DEFAULT 'card',
        partner_key_id INTEGER,
        external_id    VARCHAR(128),
        source_ref     JSONB,
        created_at     TIMESTAMP NOT NULL,
        answered_at    TIMESTAMP,
        ended_at       TIMESTAMP,
        completed_at   TIMESTAMP,
        updated_at     TIMESTAMP NOT NULL
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_client_cards_call
        ON client_cards (operator_id, call_key) WHERE call_key IS NOT NULL
    """,
    # Обращение из чата Тез через API партнёра (18.12.2026): одно на номер обращения у партнёра —
    # повтор PUT того же external_id правит его, а не заводит второе.
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_client_cards_external
        ON client_cards (partner_key_id, external_id)
     WHERE partner_key_id IS NOT NULL AND external_id IS NOT NULL
    """,
    # Журнал и отчёт отдела за период; история водителя; история номера; «мои незаполненные».
    "CREATE INDEX IF NOT EXISTS idx_client_cards_department ON client_cards (department_id, created_at DESC, id DESC)",
    """
    CREATE INDEX IF NOT EXISTS idx_client_cards_account
        ON client_cards (account_id, created_at DESC) WHERE account_id IS NOT NULL
    """,
    "CREATE INDEX IF NOT EXISTS idx_client_cards_phone ON client_cards (phone, created_at DESC)",
    """
    CREATE INDEX IF NOT EXISTS idx_client_cards_operator_open
        ON client_cards (operator_id, created_at DESC) WHERE status = 'open'
    """,

    """
    CREATE TABLE IF NOT EXISTS client_card_topics (
        id              SERIAL PRIMARY KEY,
        card_id         INTEGER NOT NULL REFERENCES client_cards(id) ON DELETE CASCADE,
        category_id     INTEGER NOT NULL REFERENCES client_card_categories(id) ON DELETE RESTRICT,
        subcategory_id  INTEGER REFERENCES client_card_categories(id) ON DELETE RESTRICT,
        position        SMALLINT NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_client_card_topics
        ON client_card_topics (card_id, category_id, COALESCE(subcategory_id, 0))
    """,
    "CREATE INDEX IF NOT EXISTS idx_client_card_topics_category ON client_card_topics (category_id)",
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_topics_subcategory
        ON client_card_topics (subcategory_id) WHERE subcategory_id IS NOT NULL
    """,

    # Адресаты запросов — «отделы»: название и Telegram-группа, куда бот относит запрос.
    # chat_id допускает NULL: адресата заводят до того, как бота добавили в группу, и до
    # привязки он оператору не предлагается.
    """
    CREATE TABLE IF NOT EXISTS client_card_destinations (
        id                 SERIAL PRIMARY KEY,
        department_id      INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        title              VARCHAR(160) NOT NULL,
        chat_id            BIGINT,
        chat_title         VARCHAR(255),
        mention_usernames  TEXT,
        accept_min         INTEGER,
        resolve_min        INTEGER,
        pause_on_info      BOOLEAN NOT NULL DEFAULT TRUE,
        category_ids       INTEGER[] NOT NULL DEFAULT '{}',
        position           INTEGER NOT NULL DEFAULT 0,
        is_active          BOOLEAN NOT NULL DEFAULT TRUE,
        created_by         INTEGER,
        created_at         TIMESTAMP NOT NULL,
        updated_at         TIMESTAMP NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_destinations
        ON client_card_destinations (department_id, position, id)
    """,

    # ── Запросы между отделами (IC-370, 17.12.2026) ──────────────────────────────────
    # Адресат запроса стал отделом-получателем: у него свои люди (кто разбирает запросы в
    # портале), сроки и типы запросов. Telegram-группа у адресата осталась — по желанию.

    # Люди отдела-получателя. role: executor — берёт запросы в работу, lead — видит все
    # запросы отдела, переназначает и получает уведомления о просрочке (rules.MEMBER_ROLES).
    # Отдел портала здесь не при чём: в «Финансы» может входить и бухгалтер, и СВ региона.
    """
    CREATE TABLE IF NOT EXISTS client_card_destination_members (
        destination_id  INTEGER NOT NULL REFERENCES client_card_destinations(id) ON DELETE CASCADE,
        user_id         INTEGER NOT NULL,
        role            VARCHAR(16) NOT NULL DEFAULT 'executor',
        added_by        INTEGER,
        added_at        TIMESTAMP NOT NULL,
        PRIMARY KEY (destination_id, user_id)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_destination_members_user
        ON client_card_destination_members (user_id)
    """,

    # Типы запросов отдела-получателя: свои обязательные поля (fields — rules.normalize_type_fields)
    # и свой срок вместо срока отдела (accept_min / resolve_min; пусто — как у отдела).
    """
    CREATE TABLE IF NOT EXISTS client_card_request_types (
        id              SERIAL PRIMARY KEY,
        destination_id  INTEGER NOT NULL REFERENCES client_card_destinations(id) ON DELETE CASCADE,
        title           VARCHAR(160) NOT NULL,
        fields          JSONB NOT NULL DEFAULT '[]'::jsonb,
        order_required  BOOLEAN NOT NULL DEFAULT FALSE,
        files_required  BOOLEAN NOT NULL DEFAULT FALSE,
        accept_min      INTEGER,
        resolve_min     INTEGER,
        category_ids    INTEGER[] NOT NULL DEFAULT '{}',
        position        INTEGER NOT NULL DEFAULT 0,
        is_active       BOOLEAN NOT NULL DEFAULT TRUE,
        created_by      INTEGER,
        created_at      TIMESTAMP NOT NULL,
        updated_at      TIMESTAMP NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_request_types
        ON client_card_request_types (destination_id, position, id)
    """,

    # delivery_status отделён от status, как у «Обращений»: статус — про суть, доставка —
    # про Telegram. Не ушло — запрос остаётся и отправляется повторно кнопкой.
    # stage — колонка доски «Запросы» (rules.REQUEST_STAGES), главное состояние запроса;
    # stage_changed_* — кто и когда перенёс его последним (карточка доски показывает это).
    # destination_id пуст — запрос только на доске: Telegram-группу оператор не выбирал
    # (delivery_status = 'none').
    """
    CREATE TABLE IF NOT EXISTS client_card_requests (
        id                   SERIAL PRIMARY KEY,
        department_id        INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        card_id              INTEGER REFERENCES client_cards(id) ON DELETE SET NULL,
        destination_id       INTEGER REFERENCES client_card_destinations(id) ON DELETE RESTRICT,
        destination_title    VARCHAR(160),
        body                 TEXT NOT NULL,
        status               VARCHAR(16) NOT NULL DEFAULT 'open',
        stage                VARCHAR(16) NOT NULL DEFAULT 'new',
        stage_changed_at     TIMESTAMP,
        stage_changed_by     INTEGER,
        stage_changed_by_name VARCHAR(255),
        account_id           INTEGER REFERENCES client_card_accounts(id) ON DELETE SET NULL,
        phone                VARCHAR(20),
        topic_title          VARCHAR(400),
        created_by           INTEGER,
        created_by_name      VARCHAR(255),
        tg_chat_id           BIGINT,
        tg_chat_title        VARCHAR(255),
        tg_message_id        BIGINT,
        delivery_status      VARCHAR(16) NOT NULL DEFAULT 'pending',
        delivery_error       TEXT,
        first_reply_at       TIMESTAMP,
        last_message_at      TIMESTAMP NOT NULL,
        last_inbound_at      TIMESTAMP,
        author_unread_count  INTEGER NOT NULL DEFAULT 0,
        author_unread_at     TIMESTAMP,
        resolved_at          TIMESTAMP,
        resolved_by          INTEGER,
        resolved_by_name     VARCHAR(255),
        type_id              INTEGER REFERENCES client_card_request_types(id) ON DELETE SET NULL,
        type_title           VARCHAR(160),
        fields               JSONB NOT NULL DEFAULT '[]'::jsonb,
        order_number         VARCHAR(64),
        city                 VARCHAR(120),
        assignee_id          INTEGER,
        assignee_name        VARCHAR(255),
        assigned_at          TIMESTAMP,
        accepted_at          TIMESTAMP,
        accept_due_at        TIMESTAMP,
        resolve_due_at       TIMESTAMP,
        paused_at            TIMESTAMP,
        resolution           TEXT,
        reopen_count         INTEGER NOT NULL DEFAULT 0,
        accept_overdue_at    TIMESTAMP,
        resolve_overdue_at   TIMESTAMP,
        source               VARCHAR(16) NOT NULL DEFAULT 'card',
        partner_key_id       INTEGER,
        external_id          VARCHAR(128),
        source_ref           JSONB,
        created_at           TIMESTAMP NOT NULL,
        updated_at           TIMESTAMP NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_requests_author
        ON client_card_requests (created_by, last_message_at DESC, id DESC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_requests_department
        ON client_card_requests (department_id, last_message_at DESC, id DESC)
    """,
    "CREATE INDEX IF NOT EXISTS idx_client_card_requests_card ON client_card_requests (card_id)",
    # Колонка доски: первые карточки стадии по свежести и счётчик — по отделу и стадии.
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_requests_stage
        ON client_card_requests (department_id, stage, last_message_at DESC, id DESC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_requests_unread
        ON client_card_requests (created_by, author_unread_at DESC) WHERE author_unread_count > 0
    """,
    # IC-370: запросы отдела-получателя, запросы ответственного и открытые запросы со сроком —
    # их раз в минуту обходит проверка просрочки (ClientCardsService.watch).
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_requests_destination
        ON client_card_requests (destination_id, id DESC) WHERE destination_id IS NOT NULL
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_requests_assignee
        ON client_card_requests (assignee_id, id DESC) WHERE assignee_id IS NOT NULL
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_requests_due
        ON client_card_requests (id)
     WHERE stage NOT IN ('resolved', 'failed')
       AND (accept_due_at IS NOT NULL OR resolve_due_at IS NOT NULL)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_requests_type
        ON client_card_requests (type_id) WHERE type_id IS NOT NULL
    """,

    # direction: out — из портала в группу, in — из группы. Корневое сообщение бота лежит
    # здесь же строкой out: ответ в группе находит свой запрос одним поиском по (чат, номер).
    # У запроса без группы: out — пишет автор, in — те, кто ведёт доску. stage — перенос по
    # доске (body — код стадии, автор — кто перенёс): история запроса видна в его переписке.
    # event — событие обработки (IC-370): body — код (rules.EVENTS), note — подробность
    # (кому назначен, из какого отдела в какой передан); у stage в note — итог или причина отмены.
    """
    CREATE TABLE IF NOT EXISTS client_card_request_messages (
        id                      SERIAL PRIMARY KEY,
        request_id              INTEGER NOT NULL REFERENCES client_card_requests(id) ON DELETE CASCADE,
        direction               VARCHAR(8) NOT NULL,
        body                    TEXT,
        author_user_id          INTEGER,
        author_name             VARCHAR(255),
        tg_chat_id              BIGINT,
        tg_message_id           BIGINT,
        tg_from_id              BIGINT,
        tg_username             VARCHAR(255),
        reply_to_tg_message_id  BIGINT,
        file_ref                TEXT,
        file_name               VARCHAR(255),
        file_mime               VARCHAR(128),
        file_size               BIGINT,
        file_kind               VARCHAR(16),
        note                    TEXT,
        via                     VARCHAR(16),
        file_width              INTEGER,
        file_height             INTEGER,
        created_at              TIMESTAMP NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_request_messages
        ON client_card_request_messages (request_id, created_at, id)
    """,
    # Защита от повторного апдейта Telegram и рабочий индекс поиска запроса по сообщению.
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_client_card_request_messages_tg
        ON client_card_request_messages (tg_chat_id, tg_message_id) WHERE tg_message_id IS NOT NULL
    """,

    # Уведомления тем, кто разбирает запросы: новый запрос в отделе, назначили ответственным,
    # автор написал, просрочка (rules.NOTICE_KINDS). Строка гаснет, когда человек открыл
    # запрос (seen_at). Непрочитанное автора живёт по-прежнему в самом запросе.
    # tg_state — копия в Telegram тем, кто её включил: pending — ждёт отправки, sent/failed —
    # отправлена или нет; NULL — в Telegram не идёт.
    """
    CREATE TABLE IF NOT EXISTS client_card_request_notices (
        id          SERIAL PRIMARY KEY,
        request_id  INTEGER NOT NULL REFERENCES client_card_requests(id) ON DELETE CASCADE,
        user_id     INTEGER NOT NULL,
        kind        VARCHAR(16) NOT NULL,
        created_at  TIMESTAMP NOT NULL,
        seen_at     TIMESTAMP,
        tg_state    VARCHAR(8)
    )
    """,
    # Одно непросмотренное уведомление одного вида на запрос: второй ответ автора не плодит строк.
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_client_card_request_notices_open
        ON client_card_request_notices (request_id, user_id, kind) WHERE seen_at IS NULL
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_request_notices_user
        ON client_card_request_notices (user_id, created_at DESC) WHERE seen_at IS NULL
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_request_notices_tg
        ON client_card_request_notices (id) WHERE tg_state = 'pending'
    """,

    # Какие уведомления человек получает ещё и в Telegram (rules.TELEGRAM_KINDS). Строки нет —
    # только колокол портала: Telegram каждый включает себе сам.
    """
    CREATE TABLE IF NOT EXISTS client_card_notify_prefs (
        user_id        INTEGER PRIMARY KEY,
        kinds          TEXT[] NOT NULL DEFAULT '{}',
        sound_enabled  BOOLEAN NOT NULL DEFAULT TRUE,
        sound_name     VARCHAR(16) NOT NULL DEFAULT 'chime',
        updated_at     TIMESTAMP
    )
    """,

    # Участники запроса (владелец, 17.12.2026: «присоединиться к запросу»): кто сам подписался
    # следить за чужим запросом — видит его, пишет в общую переписку и получает уведомления.
    """
    CREATE TABLE IF NOT EXISTS client_card_request_participants (
        request_id  INTEGER NOT NULL REFERENCES client_card_requests(id) ON DELETE CASCADE,
        user_id     INTEGER NOT NULL,
        joined_at   TIMESTAMP NOT NULL,
        PRIMARY KEY (request_id, user_id)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_request_participants_user
        ON client_card_request_participants (user_id)
    """,

    # Исправления категории запроса (владелец, 17.12.2026): ООЗ меняет причину, которую выбрал
    # оператор, — строка сюда. По ним отчёт «Ошибки в категориях»: Анель проводит тренинг.
    # Снимки названий — как у запроса: переименованная причина не переписывает прошлые ошибки.
    """
    CREATE TABLE IF NOT EXISTS client_card_category_corrections (
        id                   SERIAL PRIMARY KEY,
        request_id           INTEGER NOT NULL REFERENCES client_card_requests(id) ON DELETE CASCADE,
        card_id              INTEGER,
        department_id        INTEGER NOT NULL,
        operator_id          INTEGER,
        operator_name        VARCHAR(255),
        from_category_id     INTEGER,
        from_subcategory_id  INTEGER,
        from_title           VARCHAR(500),
        to_category_id       INTEGER NOT NULL,
        to_subcategory_id    INTEGER,
        to_title             VARCHAR(500) NOT NULL,
        corrected_by         INTEGER,
        corrected_by_name    VARCHAR(255),
        corrected_at         TIMESTAMP NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_category_corrections
        ON client_card_category_corrections (department_id, corrected_at DESC)
    """,

    # ── Запросы из чата Тез через API партнёра (18.12.2026) ─────────────────────────
    # Запрос партнёра помнит ключ, которым создан (partner_key_id — без внешнего ключа: схема
    # ключей разворачивается своим ходом), его номер у партнёра (external_id — повтор того же
    # POST возвращает тот же запрос) и чат, из которого пришёл (source_ref).
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_client_card_requests_external
        ON client_card_requests (partner_key_id, external_id)
     WHERE partner_key_id IS NOT NULL AND external_id IS NOT NULL
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_requests_partner
        ON client_card_requests (partner_key_id, updated_at DESC, id DESC)
     WHERE partner_key_id IS NOT NULL
    """,

    # Связь аккаунта Тез с учёткой iCORE (владелец: «связи операторских наших аккаунтов с их
    # аккаунтами безопасно через email»). Тез просит связь для своего пользователя и называет его
    # почту; iCORE находит по ней сотрудника и шлёт ему код — на почту и в раздел; сотрудник
    # вводит код в Тез. Хранится только хеш кода. Строка не удаляется: снятая или истёкшая связь
    # остаётся историей — кто, когда и от чьего имени создавал запросы.
    """
    CREATE TABLE IF NOT EXISTS client_card_partner_links (
        id                SERIAL PRIMARY KEY,
        key_id            INTEGER NOT NULL,
        department_id     INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        external_user_id  VARCHAR(128) NOT NULL,
        external_name     VARCHAR(255),
        email             VARCHAR(254) NOT NULL,
        user_id           INTEGER NOT NULL,
        user_name         VARCHAR(255),
        status            VARCHAR(16) NOT NULL DEFAULT 'pending',
        code_hash         CHAR(64),
        code_expires_at   TIMESTAMP,
        attempts          SMALLINT NOT NULL DEFAULT 0,
        email_sent_at     TIMESTAMP,
        email_error       VARCHAR(300),
        created_at        TIMESTAMP NOT NULL,
        confirmed_at      TIMESTAMP,
        confirmed_via     VARCHAR(16),
        closed_at         TIMESTAMP,
        closed_by         INTEGER,
        closed_by_name    VARCHAR(255),
        close_reason      VARCHAR(32)
    )
    """,
    # Действующая связь у аккаунта Тез одна: вторая не даёт понять, от чьего имени запрос.
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_client_card_partner_links_active
        ON client_card_partner_links (key_id, external_user_id) WHERE status = 'active'
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_partner_links_external
        ON client_card_partner_links (key_id, external_user_id, created_at DESC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_partner_links_user
        ON client_card_partner_links (user_id, created_at DESC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_partner_links_department
        ON client_card_partner_links (department_id, status)
    """,

    # Какие строки переписки запросов партнёра уже ушли ему событием вебхука. Строка ставится в
    # одной транзакции с событием в очереди доставки — событие не теряется и не дублируется,
    # даже если две записи в запрос зафиксировались не в порядке своих номеров.
    """
    CREATE TABLE IF NOT EXISTS client_card_partner_emitted (
        message_id  INTEGER PRIMARY KEY,
        request_id  INTEGER NOT NULL,
        emitted_at  TIMESTAMP NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_partner_emitted_at
        ON client_card_partner_emitted (emitted_at)
    """,

    # Сообщения партнёра в переписку по его номеру (external_id): повтор того же POST после
    # таймаута не пишет в переписку и в группу отдела второй раз. Номер занимается ДО отправки —
    # два одновременных повтора не уйдут оба.
    """
    CREATE TABLE IF NOT EXISTS client_card_partner_posts (
        key_id       INTEGER NOT NULL,
        external_id  VARCHAR(128) NOT NULL,
        request_id   INTEGER NOT NULL,
        created_at   TIMESTAMP NOT NULL,
        PRIMARY KEY (key_id, external_id)
    )
    """,

    # Журнал алертов. По нему же гасятся повторы: «когда и с каким числом писали в
    # прошлый раз» (rules.alert_decision). category_id — причина любого уровня дерева.
    """
    CREATE TABLE IF NOT EXISTS client_card_alerts (
        id             SERIAL PRIMARY KEY,
        department_id  INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        category_id    INTEGER NOT NULL REFERENCES client_card_categories(id) ON DELETE CASCADE,
        kind           VARCHAR(16) NOT NULL,
        count          INTEGER NOT NULL,
        baseline       NUMERIC(8, 2) NOT NULL DEFAULT 0,
        threshold      INTEGER NOT NULL,
        window_min     INTEGER NOT NULL,
        details        JSONB NOT NULL DEFAULT '{}'::jsonb,
        delivered      BOOLEAN NOT NULL DEFAULT FALSE,
        sent_at        TIMESTAMP NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_client_card_alerts
        ON client_card_alerts (department_id, category_id, sent_at DESC)
    """,
]


# Отделы, которым раздел выдан с выкладки: Тез КЦ — заказчик задачи #335 («карточка
# клиента для ТП»). Строка заводится ВЫКЛЮЧЕННОЙ: руководитель сначала заводит причины и
# адресатов и сам включает карточку операторам. Остальным отделам раздел выдаёт
# администратор компании из самого раздела.
_SEED_DEPARTMENT_CODES = ('tez',)


# Столбцы, появившиеся после первой выкладки раздела: (таблица, столбец, определение).
# В CREATE TABLE выше они тоже есть — это для базы, где таблица уже создана без них.
_ADDED_COLUMNS = [
    ('client_card_categories', 'audience', "VARCHAR(16) NOT NULL DEFAULT 'driver'"),
    ('client_cards', 'operator_sip', 'VARCHAR(32)'),
    ('client_cards', 'record_call_id', 'VARCHAR(64)'),
    # 17.11.2026, ответ TEZ APP accounts/lookup: подпись статуса «как в админке» и дата удаления.
    ('client_card_accounts', 'status_text', 'VARCHAR(120)'),
    ('client_card_accounts', 'deleted_at', 'TIMESTAMP'),
    # 18.11.2026: город из Тез или от оператора — свой оператор правит, город Тез нет.
    ('client_card_accounts', 'city_from_tez', 'BOOLEAN NOT NULL DEFAULT FALSE'),
    # Статус аккаунта на момент сохранения карточки — окно обращения показывает его, а не нынешний.
    ('client_cards', 'account_status', 'VARCHAR(64)'),
    ('client_cards', 'account_status_text', 'VARCHAR(120)'),
    ('client_cards', 'account_deleted_at', 'TIMESTAMP'),
    # 19.11.2026: доска «Запросы» — стадия запроса и кто перенёс его последним.
    ('client_card_requests', 'stage', "VARCHAR(16) NOT NULL DEFAULT 'new'"),
    ('client_card_requests', 'stage_changed_at', 'TIMESTAMP'),
    ('client_card_requests', 'stage_changed_by', 'INTEGER'),
    ('client_card_requests', 'stage_changed_by_name', 'VARCHAR(255)'),
    # 17.12.2026, IC-370 «Запросы между отделами»: отдел-получатель со сроками, типы запросов,
    # ответственный, сроки и итог запроса, пояснение к строке истории.
    ('client_card_settings', 'destination_required', 'BOOLEAN NOT NULL DEFAULT FALSE'),
    # Отдел, уже выбранный в окне запроса карточки звонка (владелец, 17.12.2026: «запросы в L2
    # сразу составлялись там же и отправлялись»). Без внешнего ключа: отдел скрывают, а не удаляют.
    ('client_card_settings', 'default_destination_id', 'INTEGER'),
    ('client_card_settings', 'see_all_roles', "TEXT[] NOT NULL DEFAULT '{head,sv}'"),
    ('client_card_settings', 'stage_labels', "JSONB NOT NULL DEFAULT '{}'::jsonb"),
    # Основные статусы — пять из ТЗ (п. 5): промежуточные стадии доски у отдела скрыты, пока
    # руководитель не вернёт их в «Настройках» (столбец новый — у строк до него тоже скрыты).
    ('client_card_settings', 'stages_hidden', "TEXT[] NOT NULL DEFAULT '{developers,analysts,two_gis}'"),
    ('client_card_destinations', 'accept_min', 'INTEGER'),
    ('client_card_destinations', 'resolve_min', 'INTEGER'),
    ('client_card_destinations', 'pause_on_info', 'BOOLEAN NOT NULL DEFAULT TRUE'),
    # 17.12.2026: ветки причин, по которым окно запроса само подставляет отдел и тип
    # (владелец: «сделай выбор категорий более удобным»).
    ('client_card_destinations', 'category_ids', "INTEGER[] NOT NULL DEFAULT '{}'"),
    ('client_card_request_types', 'category_ids', "INTEGER[] NOT NULL DEFAULT '{}'"),
    ('client_card_requests', 'type_id', 'INTEGER REFERENCES client_card_request_types(id) ON DELETE SET NULL'),
    ('client_card_requests', 'type_title', 'VARCHAR(160)'),
    ('client_card_requests', 'fields', "JSONB NOT NULL DEFAULT '[]'::jsonb"),
    ('client_card_requests', 'order_number', 'VARCHAR(64)'),
    ('client_card_requests', 'city', 'VARCHAR(120)'),
    ('client_card_requests', 'assignee_id', 'INTEGER'),
    ('client_card_requests', 'assignee_name', 'VARCHAR(255)'),
    ('client_card_requests', 'assigned_at', 'TIMESTAMP'),
    ('client_card_requests', 'accepted_at', 'TIMESTAMP'),
    ('client_card_requests', 'accept_due_at', 'TIMESTAMP'),
    ('client_card_requests', 'resolve_due_at', 'TIMESTAMP'),
    ('client_card_requests', 'paused_at', 'TIMESTAMP'),
    ('client_card_requests', 'resolution', 'TEXT'),
    ('client_card_requests', 'reopen_count', 'INTEGER NOT NULL DEFAULT 0'),
    ('client_card_requests', 'accept_overdue_at', 'TIMESTAMP'),
    ('client_card_requests', 'resolve_overdue_at', 'TIMESTAMP'),
    ('client_card_request_messages', 'note', 'TEXT'),
    # 17.12.2026: у запроса своя причина — запрос на каждую причину карточки (владелец: «отдельный
    # запрос на каждую причину»); по ним исправление категории, отчёт по тематике и ошибкам.
    ('client_card_requests', 'topic_category_id', 'INTEGER'),
    ('client_card_requests', 'topic_subcategory_id', 'INTEGER'),
    # Звук уведомлений и мелодия — каждому свои (владелец: «выбор нескольких мелодий»).
    ('client_card_notify_prefs', 'sound_enabled', 'BOOLEAN NOT NULL DEFAULT TRUE'),
    ('client_card_notify_prefs', 'sound_name', "VARCHAR(16) NOT NULL DEFAULT 'chime'"),
    # 18.12.2026, запросы из чата Тез: источник запроса, ключ партнёра, его номер запроса и чат;
    # строка переписки, пришедшая через API партнёра (её партнёру не возвращаем).
    ('client_card_requests', 'source', "VARCHAR(16) NOT NULL DEFAULT 'card'"),
    ('client_card_requests', 'partner_key_id', 'INTEGER'),
    ('client_card_requests', 'external_id', 'VARCHAR(128)'),
    ('client_card_requests', 'source_ref', 'JSONB'),
    # 18.12.2026: размеры фото переписки (фото хранятся в WebP, files.to_webp) — место под фото до загрузки.
    ('client_card_request_messages', 'file_width', 'INTEGER'),
    ('client_card_request_messages', 'file_height', 'INTEGER'),
    ('client_card_request_messages', 'via', 'VARCHAR(16)'),
    # Обращение из чата Тез без звонка (карточка-переписка, direction 'chat'): тот же источник,
    # ключ, номер у партнёра и чат, что у запроса.
    ('client_cards', 'source', "VARCHAR(16) NOT NULL DEFAULT 'card'"),
    ('client_cards', 'partner_key_id', 'INTEGER'),
    ('client_cards', 'external_id', 'VARCHAR(128)'),
    ('client_cards', 'source_ref', 'JSONB'),
    # 18.12.2026: исходящее направление отдельно от входящего — у причин своё дерево, у запроса —
    # направление звонка его карточки (списки, «Аналитика» и отчёты по нему).
    ('client_card_categories', 'direction', "VARCHAR(8) NOT NULL DEFAULT 'in'"),
    ('client_card_requests', 'direction', "VARCHAR(8) NOT NULL DEFAULT 'in'"),
]

# Чем заполнить только что добавленный столбец у строк, живших до него: запросы, закрытые
# до доски, должны встать в «Решено» и «Сделка провалена», а не в «Новое обращение».
_BACKFILL = {
    ('client_card_requests', 'stage'): """
        UPDATE client_card_requests
           SET stage = CASE status WHEN 'resolved' THEN 'resolved' WHEN 'cancelled' THEN 'failed'
                                   WHEN 'answered' THEN 'in_work' ELSE 'new' END,
               stage_changed_at = COALESCE(resolved_at, updated_at),
               stage_changed_by = resolved_by, stage_changed_by_name = resolved_by_name
    """,
    # Запросы, созданные до 18.12.2026, — с направлением звонка своей карточки.
    ('client_card_requests', 'direction'): """
        UPDATE client_card_requests r
           SET direction = c.direction
          FROM client_cards c
         WHERE c.id = r.card_id AND c.direction <> r.direction
    """,
}

# Столбцы, с которых снят NOT NULL после первой выкладки: (таблица, столбец).
# 19.11.2026: запрос без Telegram-группы — только на доске.
_NULLABLE_COLUMNS = [
    ('client_card_requests', 'destination_id'),
]


def _is_table(statement):
    return 'CREATE TABLE' in statement.upper()


def _add_missing_columns(cursor):
    """Добавляет столбцы из _ADDED_COLUMNS, которых в базе ещё нет, и снимает NOT NULL со
    столбцов _NULLABLE_COLUMNS.

    ALTER TABLE берёт на таблицу исключительный замок до конца транзакции старта, поэтому
    зовётся, только когда столбца правда нет (и NOT NULL правда стоит): на развёрнутой базе
    каждый следующий старт читает один каталог и ничего не запирает. Столбец с постоянным
    DEFAULT добавляется без перезаписи таблицы; заполнение прежних строк (_BACKFILL) идёт
    один раз — когда столбец только что добавлен, и после всех добавлений: заполнение
    читает и соседние новые столбцы.
    """
    added = set()
    for table, column, definition in _ADDED_COLUMNS:
        cursor.execute("""
            SELECT 1 FROM information_schema.columns
             WHERE table_schema = current_schema() AND table_name = %s AND column_name = %s
        """, (table, column))
        if not cursor.fetchone():
            cursor.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, column, definition))
            added.add((table, column))
    for key, statement in _BACKFILL.items():
        if key in added:
            cursor.execute(statement)
    for table, column in _NULLABLE_COLUMNS:
        cursor.execute("""
            SELECT 1 FROM information_schema.columns
             WHERE table_schema = current_schema() AND table_name = %s AND column_name = %s
               AND is_nullable = 'NO'
        """, (table, column))
        if cursor.fetchone():
            cursor.execute('ALTER TABLE %s ALTER COLUMN %s DROP NOT NULL' % (table, column))


def init_client_cards_schema(cursor):
    """Разворачивает схему. Курсор приходит из _init_db, транзакцией управляет вызывающий.

    Сначала таблицы, потом индексы — порядок, на котором «Обращения» однажды уронили
    прод (crm/schema.py): на развёрнутой базе индекс по новому столбцу не должен
    опережать сам столбец.
    """
    for statement in _STATEMENTS:
        if _is_table(statement):
            cursor.execute(statement)
    _add_missing_columns(cursor)
    for statement in _STATEMENTS:
        if not _is_table(statement):
            cursor.execute(statement)
    cursor.execute("""
        INSERT INTO client_card_settings (department_id)
        SELECT d.id FROM departments d WHERE lower(d.code) = ANY(%s)
        ON CONFLICT (department_id) DO NOTHING
    """, (list(_SEED_DEPARTMENT_CODES),))


def schema_is_ready(cursor):
    """Развёрнута ли схема. Отличает «раздел ещё не поднялся» от «раздел пуст»."""
    cursor.execute("SELECT to_regclass('client_card_requests') IS NOT NULL")
    row = cursor.fetchone()
    return bool(row and row[0])
