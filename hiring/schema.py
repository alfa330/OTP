# -*- coding: utf-8 -*-
"""Схема раздела «Воронка найма» (#404). Идемпотентно: CREATE … IF NOT EXISTS.

Разворачивается при старте из Database._init_db через init_hiring_schema(cursor) — своим
SAVEPOINT'ом, как у «Аренды авто»: не развернулась — раздел недоступен, портал работает.

Решения, которые видны в DDL:

* **Карточка одна на весь путь** (hiring_cards): контакт или отклик в пуле, после «Взять в
  работу» — кандидат с номером (candidate_no). Этап и подстатус — колонки карточки, а вход в
  каждый этап — строкой hiring_card_stages: дашборд считает «достиг этапа, если хоть раз был»
  (ТЗ 8.1), и из одной колонки этого не узнать.
* **Телефон — ключ дубля** (ТЗ 5.3): частичный уникальный индекс по открытым карточкам, а не
  проверка в коде — загрузка файла и опрос OLX идут параллельно, и только база ловит гонку.
* **Закрепление — колонка recruiter_id плюс история** (hiring_assignments): «Взять в работу» —
  один UPDATE с условием recruiter_id IS NULL, второй одновременный получает «Уже в работе»
  (ТЗ 7.1), а переназначения и возвраты в пул остаются в истории.
* **Причины — справочник, а в карточке снимок текста**: руководитель правит справочник,
  закрытые карточки не меняются (ТЗ 6.3).
* **Мотивация — своя строка на карточку** (hiring_motivation): статусы Ожидает → Засчитано →
  Выплачено, отмена с причиной; второй раз за кандидата не засчитывается — UNIQUE(card_id).
* **Уведомления адресные** (hiring_notifications), как у «Оплаты счетов»: строку пишет процесс
  одному человеку, колокол читает её, триггер bell будит адресата.
"""

import json
import logging

from . import rules

log = logging.getLogger(__name__)

_STATEMENTS = [

    # Кому раздел выдан руками: руководитель рекрутинга, штатный или удалённый рекрутер.
    """
    CREATE TABLE IF NOT EXISTS hiring_people (
        user_id          INTEGER PRIMARY KEY,
        kind             VARCHAR(16) NOT NULL,
        is_active        BOOLEAN NOT NULL DEFAULT TRUE,
        granted_by       INTEGER,
        granted_at       TIMESTAMP NOT NULL,
        updated_at       TIMESTAMP NOT NULL
    )
    """,

    # Источники контактов и откликов (ТЗ 5): kind — contacts / responses; platform — откуда
    # приходит само (hh, olx, webhook) или NULL. Код устойчив, имя правит руководитель.
    """
    CREATE TABLE IF NOT EXISTS hiring_sources (
        id               SERIAL PRIMARY KEY,
        code             VARCHAR(40) NOT NULL UNIQUE,
        name             VARCHAR(120) NOT NULL,
        kind             VARCHAR(16) NOT NULL,
        platform         VARCHAR(16),
        is_active        BOOLEAN NOT NULL DEFAULT TRUE,
        position         INTEGER NOT NULL DEFAULT 0,
        created_at       TIMESTAMP NOT NULL
    )
    """,

    # Вакансия / должность: куда идёт найм (department_id — отдел, чей руководитель
    # подтверждает «Отработал 7 дней») и есть ли собеседование в офисе (ТЗ 4.2).
    """
    CREATE TABLE IF NOT EXISTS hiring_vacancies (
        id               SERIAL PRIMARY KEY,
        name             VARCHAR(160) NOT NULL,
        department_id    INTEGER,
        office_interview BOOLEAN NOT NULL DEFAULT TRUE,
        is_active        BOOLEAN NOT NULL DEFAULT TRUE,
        position         INTEGER NOT NULL DEFAULT 0,
        created_by       INTEGER,
        created_at       TIMESTAMP NOT NULL,
        updated_at       TIMESTAMP NOT NULL
    )
    """,

    # Справочник причин отказа и отсева (ТЗ 6.2, 6.3). requires_comment — «Другое».
    """
    CREATE TABLE IF NOT EXISTS hiring_reasons (
        id               SERIAL PRIMARY KEY,
        kind             VARCHAR(24) NOT NULL,
        name             VARCHAR(160) NOT NULL,
        requires_comment BOOLEAN NOT NULL DEFAULT FALSE,
        is_active        BOOLEAN NOT NULL DEFAULT TRUE,
        position         INTEGER NOT NULL DEFAULT 0,
        created_at       TIMESTAMP NOT NULL
    )
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_hiring_reasons_kind_name ON hiring_reasons (kind, name)",
    # Постоянный код причины «Не подходит» в «Базе hh» (rules.REASON_HH_BASE, 02.12.2026): оценки рекрутеров хранят код,
    # а не название — руководитель переименовывает причину, статистика и бот видят новое название у старых оценок.
    # Стартовые причины — коды hh_base.FEEDBACK_REASONS, добавленные руководителем — «r<id>».
    "ALTER TABLE hiring_reasons ADD COLUMN IF NOT EXISTS code VARCHAR(24)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_hiring_reasons_code ON hiring_reasons (kind, code) WHERE code IS NOT NULL",

    # Группа на обучение: тренер видит её кандидатов, дата старта — первый день обучения.
    """
    CREATE TABLE IF NOT EXISTS hiring_groups (
        id               SERIAL PRIMARY KEY,
        name             VARCHAR(120) NOT NULL,
        start_date       DATE NOT NULL,
        trainer_id       INTEGER,
        department_id    INTEGER,
        vacancy_id       INTEGER,
        status           VARCHAR(16) NOT NULL DEFAULT 'active',
        created_by       INTEGER,
        created_at       TIMESTAMP NOT NULL,
        updated_at       TIMESTAMP NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hiring_groups_trainer ON hiring_groups (trainer_id, status)",

    # Месячная задача на найм (ТЗ 1.2, 3): план в FTE, факт — закрытые наймы месяца.
    """
    CREATE TABLE IF NOT EXISTS hiring_plans (
        id               SERIAL PRIMARY KEY,
        month            DATE NOT NULL,
        vacancy_id       INTEGER,
        department_id    INTEGER,
        recruiter_id     INTEGER,
        plan_fte         NUMERIC(8,2) NOT NULL DEFAULT 0,
        planned_date     DATE,
        comment          TEXT,
        created_by       INTEGER,
        created_at       TIMESTAMP NOT NULL,
        updated_at       TIMESTAMP NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hiring_plans_month ON hiring_plans (month, recruiter_id)",

    # Партия загрузки базы контактов (ТЗ 5.1): кто, когда, из какого источника, сколько.
    """
    CREATE TABLE IF NOT EXISTS hiring_batches (
        id               SERIAL PRIMARY KEY,
        source_id        INTEGER NOT NULL,
        file_name        VARCHAR(255),
        loaded_by        INTEGER,
        loaded_by_name   VARCHAR(200),
        loaded_at        TIMESTAMP NOT NULL,
        total_rows       INTEGER NOT NULL DEFAULT 0,
        loaded           INTEGER NOT NULL DEFAULT 0,
        duplicates       INTEGER NOT NULL DEFAULT 0,
        errors           INTEGER NOT NULL DEFAULT 0,
        error_rows       JSONB NOT NULL DEFAULT '[]'::jsonb
    )
    """,

    # Карточка: контакт / отклик / кандидат. stage, substage — rules.STAGES, rules.SUBSTAGES.
    # vacancy_text — вакансия словами, когда площадка прислала название, а в справочнике его нет.
    """
    CREATE TABLE IF NOT EXISTS hiring_cards (
        id                    SERIAL PRIMARY KEY,
        candidate_no          INTEGER,
        kind                  VARCHAR(16) NOT NULL,
        full_name             VARCHAR(200) NOT NULL DEFAULT '',
        phone                 VARCHAR(16) NOT NULL,
        whatsapp              VARCHAR(16),
        city                  VARCHAR(120),
        vacancy_id            INTEGER,
        vacancy_text          VARCHAR(200),
        plan_id               INTEGER,
        source_id             INTEGER,
        batch_id              INTEGER,
        platform_ref          TEXT,
        campaign              VARCHAR(200),
        referred_by           VARCHAR(200),
        received_at           TIMESTAMP NOT NULL,
        stage                 VARCHAR(24) NOT NULL,
        substage              VARCHAR(24),
        recruiter_id          INTEGER,
        taken_at              TIMESTAMP,
        next_contact_at       TIMESTAMP,
        next_contact_notified TIMESTAMP,
        last_touch_at         TIMESTAMP,
        no_answer_streak      INTEGER NOT NULL DEFAULT 0,
        office_visit_at       TIMESTAMP,
        group_id              INTEGER,
        training_started_at   DATE,
        line_started_at       DATE,
        shifts_done           INTEGER NOT NULL DEFAULT 0,
        hired_at              TIMESTAMP,
        hired_by              INTEGER,
        close_initiator       VARCHAR(16),
        close_reason_id       INTEGER,
        close_reason_text     VARCHAR(160),
        close_stage           VARCHAR(16),
        close_day             INTEGER,
        close_comment         TEXT,
        is_closed             BOOLEAN NOT NULL DEFAULT FALSE,
        closed_at             TIMESTAMP,
        repeat_of_card_id     INTEGER,
        reactivations         INTEGER NOT NULL DEFAULT 0,
        comment               TEXT,
        created_by            INTEGER,
        created_at            TIMESTAMP NOT NULL,
        updated_at            TIMESTAMP NOT NULL
    )
    """,
    "CREATE SEQUENCE IF NOT EXISTS hiring_candidate_no_seq",
    # Ключ дубля — телефон открытой карточки (ТЗ 5.3).
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_hiring_cards_open_phone ON hiring_cards (phone) WHERE NOT is_closed",
    "CREATE INDEX IF NOT EXISTS idx_hiring_cards_stage ON hiring_cards (stage, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_hiring_cards_recruiter ON hiring_cards (recruiter_id, stage)",
    "CREATE INDEX IF NOT EXISTS idx_hiring_cards_taken ON hiring_cards (taken_at)",
    "CREATE INDEX IF NOT EXISTS idx_hiring_cards_next_contact ON hiring_cards (next_contact_at) WHERE next_contact_at IS NOT NULL AND NOT is_closed",
    "CREATE INDEX IF NOT EXISTS idx_hiring_cards_group ON hiring_cards (group_id)",
    "CREATE INDEX IF NOT EXISTS idx_hiring_cards_phone ON hiring_cards (phone)",

    # Вход в этап: по строке на каждый вход (повторная активация даёт второй вход в «В работе»).
    """
    CREATE TABLE IF NOT EXISTS hiring_card_stages (
        id               BIGSERIAL PRIMARY KEY,
        card_id          INTEGER NOT NULL,
        stage            VARCHAR(24) NOT NULL,
        substage         VARCHAR(24),
        entered_at       TIMESTAMP NOT NULL,
        by_user_id       INTEGER,
        by_user_name     VARCHAR(200)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hiring_card_stages_card ON hiring_card_stages (card_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_hiring_card_stages_stage ON hiring_card_stages (stage, entered_at)",

    # Касания (ТЗ 5.4, 6.1): звонок (result: dial / no_answer), WhatsApp, комментарий,
    # повторный отклик, системная запись. meta — что принесла площадка или телефония.
    """
    CREATE TABLE IF NOT EXISTS hiring_touches (
        id               BIGSERIAL PRIMARY KEY,
        card_id          INTEGER NOT NULL,
        kind             VARCHAR(24) NOT NULL,
        result           VARCHAR(24),
        body             TEXT,
        duration_sec     INTEGER,
        author_id        INTEGER,
        author_name      VARCHAR(200),
        at               TIMESTAMP NOT NULL,
        meta             JSONB NOT NULL DEFAULT '{}'::jsonb
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hiring_touches_card ON hiring_touches (card_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_hiring_touches_author_at ON hiring_touches (author_id, at)",

    # История закреплений (ТЗ 7.1): reason — take / reassign / release / auto_timeout /
    # reactivate / recruiter_off.
    """
    CREATE TABLE IF NOT EXISTS hiring_assignments (
        id               SERIAL PRIMARY KEY,
        card_id          INTEGER NOT NULL,
        recruiter_id     INTEGER,
        assigned_at      TIMESTAMP NOT NULL,
        released_at      TIMESTAMP,
        reason           VARCHAR(24) NOT NULL,
        comment          TEXT,
        by_user_id       INTEGER,
        by_user_name     VARCHAR(200)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hiring_assignments_card ON hiring_assignments (card_id, id)",

    # Отметки смен на линии (ТЗ 7.2): руководитель отдела отмечает вручную, день за днём.
    """
    CREATE TABLE IF NOT EXISTS hiring_shifts (
        id               SERIAL PRIMARY KEY,
        card_id          INTEGER NOT NULL,
        shift_date       DATE NOT NULL,
        marked_by        INTEGER,
        marked_by_name   VARCHAR(200),
        marked_at        TIMESTAMP NOT NULL,
        CONSTRAINT hiring_shifts_once UNIQUE (card_id, shift_date)
    )
    """,

    # Мотивация (ТЗ 7.2): одна строка на кандидата.
    """
    CREATE TABLE IF NOT EXISTS hiring_motivation (
        id               SERIAL PRIMARY KEY,
        card_id          INTEGER NOT NULL UNIQUE,
        recruiter_id     INTEGER,
        status           VARCHAR(16) NOT NULL,
        confirmed_at     TIMESTAMP,
        confirmed_by     INTEGER,
        paid_at          TIMESTAMP,
        paid_by          INTEGER,
        cancel_reason    TEXT,
        cancelled_at     TIMESTAMP,
        cancelled_by     INTEGER,
        created_at       TIMESTAMP NOT NULL,
        updated_at       TIMESTAMP NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hiring_motivation_recruiter ON hiring_motivation (recruiter_id, status, confirmed_at)",

    # Уведомления (ТЗ 8.3): адресные строки для колокола; read_at — погашено.
    """
    CREATE TABLE IF NOT EXISTS hiring_notifications (
        id               SERIAL PRIMARY KEY,
        user_id          INTEGER NOT NULL,
        card_id          INTEGER,
        kind             VARCHAR(32) NOT NULL,
        title            VARCHAR(200) NOT NULL,
        body             TEXT,
        tone             VARCHAR(16) NOT NULL DEFAULT 'default',
        dedupe_key       VARCHAR(120),
        read_at          TIMESTAMP,
        created_at       TIMESTAMP NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hiring_notifications_unread ON hiring_notifications (user_id, id DESC) WHERE read_at IS NULL",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_hiring_notifications_dedupe ON hiring_notifications (user_id, dedupe_key) WHERE dedupe_key IS NOT NULL",

    # Состояние интеграций (hh, olx, webhook): когда ходили, что сломалось, закладка.
    """
    CREATE TABLE IF NOT EXISTS hiring_integrations (
        code             VARCHAR(16) PRIMARY KEY,
        state            VARCHAR(24) NOT NULL DEFAULT 'not_configured',
        last_run_at      TIMESTAMP,
        last_ok_at       TIMESTAMP,
        last_error       TEXT,
        cursor           JSONB NOT NULL DEFAULT '{}'::jsonb,
        received_total   INTEGER NOT NULL DEFAULT 0,
        updated_at       TIMESTAMP NOT NULL
    )
    """,
    # Настройки интеграции руками руководителя (владелец 30.10.2026: кабинеты, подключённые к лидам
    # OLX, к рекрутерам не попадают — для найма будут отдельные аккаунты): у OLX здесь список
    # кабинетов «для найма», пустой — ничего не берём. Колонка появилась после выкладки — ALTER.
    "ALTER TABLE hiring_integrations ADD COLUMN IF NOT EXISTS settings JSONB NOT NULL DEFAULT '{}'::jsonb",

    # Звонки откликам из телефонии Binotel (владелец 30.10.2026: «фактически видны, как в удалённом
    # КЦ»): вебхук по звонкам компании и история линии рекрутера. Один звонок — одна строка по
    # generalCallID; касание в ленте карточки — touch_id. result — calls.map_result; recording —
    # calls.recording_state (ссылку на запись спрашивают у Binotel по нажатию, она живёт час).
    """
    CREATE TABLE IF NOT EXISTS hiring_calls (
        id               SERIAL PRIMARY KEY,
        general_call_id  VARCHAR(32) NOT NULL UNIQUE,
        card_id          INTEGER NOT NULL,
        recruiter_id     INTEGER,
        department_id    INTEGER,
        internal_number  VARCHAR(64) NOT NULL,
        external_phone   VARCHAR(16) NOT NULL,
        direction        VARCHAR(8) NOT NULL,
        disposition      VARCHAR(32) NOT NULL DEFAULT '',
        result           VARCHAR(16) NOT NULL DEFAULT '',
        billsec          INTEGER NOT NULL DEFAULT 0,
        waitsec          INTEGER NOT NULL DEFAULT 0,
        started_at       TIMESTAMP NOT NULL,
        recording        VARCHAR(16) NOT NULL DEFAULT 'unknown',
        source           VARCHAR(16) NOT NULL,
        touch_id         BIGINT,
        created_at       TIMESTAMP NOT NULL,
        updated_at       TIMESTAMP NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hiring_calls_card ON hiring_calls (card_id, started_at)",
    "CREATE INDEX IF NOT EXISTS idx_hiring_calls_recruiter ON hiring_calls (recruiter_id, started_at)",
    "ALTER TABLE hiring_touches ADD COLUMN IF NOT EXISTS call_id INTEGER",

    # Смены на линии — из статусов работы сотрудника (владелец 30.10.2026: руками не ведутся):
    # учётка сотрудника, в которого превратился кандидат (по телефону), часы дня по статусам и
    # источник смены (auto — статусы, manual — старые ручные отметки).
    "ALTER TABLE hiring_cards ADD COLUMN IF NOT EXISTS employee_user_id INTEGER",
    "ALTER TABLE hiring_shifts ADD COLUMN IF NOT EXISTS work_hours NUMERIC(6,2)",
    "ALTER TABLE hiring_shifts ADD COLUMN IF NOT EXISTS source VARCHAR(16) NOT NULL DEFAULT 'manual'",

    # Номер WhatsApp найма (владелец 06.11.2026): сервис на шлюзе присылает каждое сообщение
    # личных чатов номера (hiring/whatsapp.py). Чат — собеседник: ключ — казахстанский номер, как
    # у карточек, иначе цифры чужого номера или LID (скрытый идентификатор WhatsApp, номер доклеится,
    # когда станет известен). card_id — карточка, в которую лёг чат: повторные сообщения открытой
    # карточки новых откликов не плодят.
    """
    CREATE TABLE IF NOT EXISTS hiring_wa_chats (
        key              VARCHAR(48) PRIMARY KEY,
        jid              VARCHAR(96) NOT NULL,
        phone            VARCHAR(16),
        lid              VARCHAR(32),
        push_name        VARCHAR(200),
        card_id          INTEGER,
        first_at         TIMESTAMP NOT NULL,
        last_at          TIMESTAMP NOT NULL,
        last_inbound_at  TIMESTAMP,
        messages         INTEGER NOT NULL DEFAULT 0,
        created_at       TIMESTAMP NOT NULL,
        updated_at       TIMESTAMP NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hiring_wa_chats_phone ON hiring_wa_chats (phone) WHERE phone IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_hiring_wa_chats_lid ON hiring_wa_chats (lid) WHERE lid IS NOT NULL",
    # Сообщения: id WhatsApp уникален в чате; правка меняет текст, удаление у всех гасит его.
    # Медиа — описание (тип, размер, длительность), с 09.11.2026 и путь файла в бакете (wa_media.py).
    """
    CREATE TABLE IF NOT EXISTS hiring_wa_messages (
        id               BIGSERIAL PRIMARY KEY,
        chat_key         VARCHAR(48) NOT NULL,
        wa_id            VARCHAR(128) NOT NULL,
        from_me          BOOLEAN NOT NULL,
        sent_at          TIMESTAMP NOT NULL,
        kind             VARCHAR(16) NOT NULL,
        body             TEXT,
        media            JSONB,
        ad               JSONB,
        edited_at        TIMESTAMP,
        deleted_at       TIMESTAMP,
        created_at       TIMESTAMP NOT NULL,
        UNIQUE (chat_key, wa_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hiring_wa_messages_chat ON hiring_wa_messages (chat_key, sent_at)",
    # Файл сообщения от шлюза приходит по id сообщения (владелец 09.11.2026: файлы и голосовые в карточке):
    # путь в бакете, тип и расшифровка — в media; сам файл — в бакете, как фото задач.
    "CREATE INDEX IF NOT EXISTS idx_hiring_wa_messages_wa_id ON hiring_wa_messages (wa_id)",
    # Файлы, которых нет и не будет от шлюза само (владелец 10.11.2026: старые фото — «непонятно, как
    # посмотреть»): опрос шлюза раз в 10 с ищет, что попросить у телефона заново, — только среди них.
    # Условие — то же, что queries._NO_FILE.
    """
    CREATE INDEX IF NOT EXISTS idx_hiring_wa_messages_no_file ON hiring_wa_messages (sent_at)
     WHERE kind IN ('image', 'video', 'audio', 'voice', 'document') AND deleted_at IS NULL
       AND media->>'object' IS NULL AND media->>'failed' IS NULL
    """,

    # Каналы — метки откликов с цветом (владелец 09.11.2026): откуда кандидат узнал о вакансии (таргет,
    # hh, Kaspi). С 20.11.2026 слиты с источниками (_merge_channels_into_sources) и в работе не участвуют:
    # таблица и hiring_cards.channel_id остаются следом слияния — старый экземпляр во время выкладки ещё
    # читает их, а hiring_channels.source_id помнит, в какой источник ушёл каждый канал.
    """
    CREATE TABLE IF NOT EXISTS hiring_channels (
        id               SERIAL PRIMARY KEY,
        name             VARCHAR(40) NOT NULL,
        color            VARCHAR(16) NOT NULL,
        is_active        BOOLEAN NOT NULL DEFAULT TRUE,
        position         INTEGER NOT NULL DEFAULT 0,
        created_by       INTEGER,
        created_at       TIMESTAMP NOT NULL,
        updated_at       TIMESTAMP NOT NULL
    )
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_hiring_channels_name ON hiring_channels (lower(name))",
    "ALTER TABLE hiring_cards ADD COLUMN IF NOT EXISTS channel_id INTEGER",
    # Код стартового канала (target, hh, kaspi): по нему система ставит метку сама — «Таргет» откликам с
    # рекламы (владелец 09.11.2026). Имя и цвет руководитель правит, код остаётся; свои каналы — без кода.
    "ALTER TABLE hiring_channels ADD COLUMN IF NOT EXISTS code VARCHAR(24)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_hiring_channels_code ON hiring_channels (code) WHERE code IS NOT NULL",

    # Вместимость группы на обучение (владелец 18.11.2026): сколько кандидатов она вмещает. Задаёт тренер
    # или руководитель; рекрутер видит свободные места при приглашении, в полную группу не пригласить.
    # NULL — у групп, заведённых до 18.11.2026: ограничения нет, пока вместимость не укажут.
    "ALTER TABLE hiring_groups ADD COLUMN IF NOT EXISTS capacity INTEGER",

    # Переписка из портала (владелец 19.11.2026: окно «Чаты» как в «Чатах ОП», hiring/wa_chat.py). У сообщения —
    # автор (кто ответил из портала; у ответов с телефона его нет), отметка доставки наших сообщений и цитата.
    "ALTER TABLE hiring_wa_messages ADD COLUMN IF NOT EXISTS author_id INTEGER",
    "ALTER TABLE hiring_wa_messages ADD COLUMN IF NOT EXISTS author_name VARCHAR(200)",
    "ALTER TABLE hiring_wa_messages ADD COLUMN IF NOT EXISTS status VARCHAR(16)",
    "ALTER TABLE hiring_wa_messages ADD COLUMN IF NOT EXISTS quote_wa_id VARCHAR(128)",
    # «Ждут ответа» у чата — счётчик, а не подзапрос на строку списка: сколько сообщений кандидата пришло после
    # нашего последнего ответа (автоответ WhatsApp Business не в счёт) и с какого момента ждёт. «Ответ не нужен»
    # гасит счётчик (handled_*). NULL — чат до этой правки: досчитывается один раз ниже.
    "ALTER TABLE hiring_wa_chats ADD COLUMN IF NOT EXISTS waiting INTEGER",
    "ALTER TABLE hiring_wa_chats ADD COLUMN IF NOT EXISTS waiting_since TIMESTAMP",
    "ALTER TABLE hiring_wa_chats ADD COLUMN IF NOT EXISTS last_outbound_at TIMESTAMP",
    "ALTER TABLE hiring_wa_chats ADD COLUMN IF NOT EXISTS handled_at TIMESTAMP",
    "ALTER TABLE hiring_wa_chats ADD COLUMN IF NOT EXISTS handled_by INTEGER",
    """
    WITH outs AS (
        SELECT m.chat_key, MAX(m.sent_at) AS last_out FROM hiring_wa_messages m
         WHERE m.from_me AND m.deleted_at IS NULL
           AND NOT EXISTS (SELECT 1 FROM hiring_wa_messages i
                            WHERE i.chat_key = m.chat_key AND NOT i.from_me
                              AND i.sent_at <= m.sent_at AND i.sent_at > m.sent_at - interval '15 seconds')
         GROUP BY m.chat_key
    ), ins AS (
        SELECT m.chat_key, COUNT(*) AS n, MIN(m.sent_at) AS since FROM hiring_wa_messages m
          LEFT JOIN outs o ON o.chat_key = m.chat_key
         WHERE NOT m.from_me AND m.deleted_at IS NULL AND (o.last_out IS NULL OR m.sent_at > o.last_out)
         GROUP BY m.chat_key
    )
    UPDATE hiring_wa_chats w
       SET last_outbound_at = o.last_out, waiting = COALESCE(i.n, 0), waiting_since = i.since
      FROM hiring_wa_chats w2
      LEFT JOIN outs o ON o.chat_key = w2.key
      LEFT JOIN ins i ON i.chat_key = w2.key
     WHERE w.key = w2.key AND w.waiting IS NULL
    """,
    "CREATE INDEX IF NOT EXISTS idx_hiring_wa_chats_card ON hiring_wa_chats (card_id) WHERE card_id IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_hiring_wa_chats_last ON hiring_wa_chats (last_at DESC)",
    # Очередь отправки: сообщение из окна «Чаты» ждёт, пока сервис шлюза заберёт его в ответе на опрос. client_id —
    # повтор нажатия «Отправить» (обрыв сети) не даёт второго сообщения. media — файл в бакете (object, mime, имя).
    """
    CREATE TABLE IF NOT EXISTS hiring_wa_outbox (
        id               BIGSERIAL PRIMARY KEY,
        client_id        VARCHAR(64),
        chat_key         VARCHAR(48) NOT NULL,
        card_id          INTEGER,
        author_id        INTEGER NOT NULL,
        author_name      VARCHAR(200),
        kind             VARCHAR(16) NOT NULL DEFAULT 'text',
        body             TEXT,
        quote_wa_id      VARCHAR(128),
        media            JSONB,
        status           VARCHAR(16) NOT NULL,
        attempts         INTEGER NOT NULL DEFAULT 0,
        handed_at        TIMESTAMP,
        wa_id            VARCHAR(128),
        error            TEXT,
        created_at       TIMESTAMP NOT NULL,
        sent_at          TIMESTAMP,
        updated_at       TIMESTAMP NOT NULL
    )
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_hiring_wa_outbox_client ON hiring_wa_outbox (author_id, client_id) WHERE client_id IS NOT NULL",
    # Причина отказа, о котором сообщил шлюз (он этот номер закрыл: «Повторить» — новой строкой); отказы, которые
    # ставит сам портал (просрочка, «не подтверждено»), — без неё.
    "ALTER TABLE hiring_wa_outbox ADD COLUMN IF NOT EXISTS fail_reason VARCHAR(32)",
    "CREATE INDEX IF NOT EXISTS idx_hiring_wa_outbox_due ON hiring_wa_outbox (id) WHERE status IN ('queued', 'handed')",
    "CREATE INDEX IF NOT EXISTS idx_hiring_wa_outbox_chat ON hiring_wa_outbox (chat_key, id)",
    # Шаблоны ответов команды найма — общие (рекрутеры пишут одни и те же приглашения и описания вакансий).
    """
    CREATE TABLE IF NOT EXISTS hiring_wa_templates (
        id               SERIAL PRIMARY KEY,
        title            VARCHAR(80) NOT NULL,
        body             TEXT NOT NULL,
        is_active        BOOLEAN NOT NULL DEFAULT TRUE,
        created_by       INTEGER,
        created_by_name  VARCHAR(200),
        created_at       TIMESTAMP NOT NULL,
        updated_at       TIMESTAMP NOT NULL
    )
    """,

    # Каналы слиты с источниками (владелец 20.11.2026: «понятие Канал надо убрать и всё запихать в источник… выбрать
    # цвет прямо в источниках»). Цвет — у источника (rules.SOURCE_COLORS; NULL — серый), а канал помнит, в какой
    # источник ушёл: по этой связи следующий старт доносит метки, которые успел поставить старый экземпляр.
    "ALTER TABLE hiring_sources ADD COLUMN IF NOT EXISTS color VARCHAR(16)",
    "ALTER TABLE hiring_channels ADD COLUMN IF NOT EXISTS source_id INTEGER",

    # «Отработал 10 дней» (SZOV-10): когда кандидату засчитана десятая смена — категория тренера группы. Карточка при
    # этом остаётся в «Отработал 7 дней»; смены после седьмой считаются дальше, пока отметки нет.
    "ALTER TABLE hiring_cards ADD COLUMN IF NOT EXISTS hired10_at TIMESTAMP",

    # Своя дата обучения кандидата (владелец 24.11.2026, HR-6: «кандидат перенёс обучение… просто изменить дату обучения в
    # карточке»): ставит перенос, NULL — дата старта группы. Группа и место в ней остаются; новое приглашение её снимает.
    "ALTER TABLE hiring_cards ADD COLUMN IF NOT EXISTS training_date DATE",

    # Отклики hh.kz, которые принёс мост на шлюзе (hiring/hh.py): одна строка на тему hh — исход приёма и карточка.
    # Повтор той же темы (мост перезапустился, ответ портала потерялся) ничего не заводит заново: номер темы уже здесь.
    """
    CREATE TABLE IF NOT EXISTS hiring_hh_topics (
        topic_id         BIGINT PRIMARY KEY,
        hh_vacancy_id    BIGINT NOT NULL,
        responded_at     TIMESTAMP,
        outcome          VARCHAR(16) NOT NULL,
        card_id          INTEGER,
        created_at       TIMESTAMP NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hiring_hh_topics_created ON hiring_hh_topics (created_at)",
    # Резюме и сопроводительное письмо отклика (владелец 23.11.2026: «все резюме и письмо человека который обратился
    # отобразились сразу в карточке»): мост открывает новый отклик и приносит резюме без контактов. Хранятся только у
    # откликов, ставших карточкой или повторным откликом в ней, — их показывает вкладка «Резюме» карточки.
    "ALTER TABLE hiring_hh_topics ADD COLUMN IF NOT EXISTS vacancy_name VARCHAR(200)",
    "ALTER TABLE hiring_hh_topics ADD COLUMN IF NOT EXISTS resume_url TEXT",
    "ALTER TABLE hiring_hh_topics ADD COLUMN IF NOT EXISTS letter TEXT",
    "ALTER TABLE hiring_hh_topics ADD COLUMN IF NOT EXISTS resume JSONB",
    "CREATE INDEX IF NOT EXISTS idx_hiring_hh_topics_card ON hiring_hh_topics (card_id) WHERE card_id IS NOT NULL",
    # Хеш резюме отклика — отдельным полем (поиск по базе hh узнаёт по нему, что кандидат уже в воронке откликом);
    # у прежних откликов — из ссылки на резюме, один раз.
    "ALTER TABLE hiring_hh_topics ADD COLUMN IF NOT EXISTS resume_hash VARCHAR(64)",
    "CREATE INDEX IF NOT EXISTS idx_hiring_hh_topics_hash ON hiring_hh_topics (resume_hash) WHERE resume_hash IS NOT NULL",
    # Автоотклик (владелец 07.12.2026): тег hh у отклика — hh откликнулся за соискателя сам (hh.AUTO_RESPONSES). У темы,
    # ставшей карточкой или повторным откликом в ней; карточка показывает его по теме, из которой она заведена.
    "ALTER TABLE hiring_hh_topics ADD COLUMN IF NOT EXISTS auto_response VARCHAR(32)",
    """
    UPDATE hiring_hh_topics SET resume_hash = substring(resume_url from '/resume/([0-9a-f]{16,64})')
     WHERE resume_hash IS NULL AND resume_url ~ '/resume/[0-9a-f]{16,64}'
    """,

    # Поиск по базе резюме hh.kz (владелец 25.11.2026, hiring/hh_base.py). Поиск вакансии hh: портрет сотрудника, ключевые
    # слова, регион и учёт прогонов (last_run_at пуст — следующий поиск «первый»: за 30 дней по релевантности).
    """
    CREATE TABLE IF NOT EXISTS hiring_hh_searches (
        hh_vacancy_id    BIGINT PRIMARY KEY,
        vacancy_name     VARCHAR(200),
        enabled          BOOLEAN NOT NULL DEFAULT FALSE,
        portrait         TEXT,
        keywords         JSONB NOT NULL DEFAULT '[]'::jsonb,
        area_id          INTEGER,
        last_run_at      TIMESTAMP,
        last_total       INTEGER,
        last_found       INTEGER,
        last_new         INTEGER,
        last_error       TEXT,
        runs             INTEGER NOT NULL DEFAULT 0,
        requested_at     TIMESTAMP,
        updated_by       INTEGER,
        updated_by_name  VARCHAR(200),
        created_at       TIMESTAMP NOT NULL,
        updated_at       TIMESTAMP NOT NULL
    )
    """,
    # Найденные резюме — по строке на пару «вакансия hh, резюме»: балл ИИ — по портрету этой вакансии. snippet — краткая
    # карточка из выдачи поиска, resume — полное резюме (мост открыл страницу), без контактов; имя — full_name ниже. status: new —
    # ждёт рекрутера, taking — «Взять в работу» нажато, ждём контакты с hh, taken — карточка заведена (card_id),
    # rejected — «Не подходит».
    """
    CREATE TABLE IF NOT EXISTS hiring_hh_resumes (
        id               SERIAL PRIMARY KEY,
        hh_vacancy_id    BIGINT NOT NULL,
        resume_hash      VARCHAR(64) NOT NULL,
        resume_id        BIGINT,
        snippet          JSONB NOT NULL,
        resume           JSONB,
        resume_at        TIMESTAMP,
        hh_updated_at    TIMESTAMP,
        last_activity_at TIMESTAMP,
        access           VARCHAR(12),
        topic            JSONB,
        score            SMALLINT,
        score_basis      VARCHAR(8),
        score_data       JSONB,
        scored_at        TIMESTAMP,
        score_tries      SMALLINT NOT NULL DEFAULT 0,
        score_error      TEXT,
        status           VARCHAR(12) NOT NULL DEFAULT 'new',
        status_by        INTEGER,
        status_by_name   VARCHAR(200),
        status_at        TIMESTAMP,
        card_id          INTEGER,
        take_outcome     VARCHAR(16),
        contacts_note    VARCHAR(200),
        found_at         TIMESTAMP NOT NULL,
        seen_at          TIMESTAMP NOT NULL,
        UNIQUE (hh_vacancy_id, resume_hash)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hiring_hh_resumes_list ON hiring_hh_resumes (hh_vacancy_id, status, score DESC NULLS LAST, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_hiring_hh_resumes_hash ON hiring_hh_resumes (resume_hash)",
    "CREATE INDEX IF NOT EXISTS idx_hiring_hh_resumes_card ON hiring_hh_resumes (card_id) WHERE card_id IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_hiring_hh_resumes_unscored ON hiring_hh_resumes (id) WHERE score IS NULL",
    # Балл ставит один процесс: в облаке на /api отвечают несколько копий портала, и каждая после приёма резюме
    # запускает оценку. Строки, взятые на оценку (scoring_at), остальные пропускают; брошенные — через 5 минут снова.
    "ALTER TABLE hiring_hh_resumes ADD COLUMN IF NOT EXISTS scoring_at TIMESTAMP",
    # Имя кандидата — подпись карточки «Базы hh» (владелец 26.11.2026: «чтобы в карточках отображались имена кандидатов,
    # а не вакансия»). hh показывает его только у резюме с контактами без списания или уже открытыми; у закрытых — пусто.
    "ALTER TABLE hiring_hh_resumes ADD COLUMN IF NOT EXISTS full_name VARCHAR(200)",
    # Фото кандидата — превью из выдачи hh (владелец 26.11.2026: «чтобы подтянулась и аватарка»): на hh оно открывается
    # только под сессией кабинета, поэтому его приносит мост, а портал отдаёт сам (/api/hiring/hh/base/photo/<хеш>). Одно
    # на резюме, во всех вакансиях.
    """
    CREATE TABLE IF NOT EXISTS hiring_hh_photos (
        resume_hash      VARCHAR(64) PRIMARY KEY,
        content          BYTEA NOT NULL,
        content_type     VARCHAR(32) NOT NULL,
        fetched_at       TIMESTAMP NOT NULL
    )
    """,
    # Задания мосту: search — страница поиска hh по параметрам (params), resume — перечитать страницу резюме (reason: view —
    # рекрутер открыл, contacts — ждём контакты после «Взять в работу», score — полное резюме для балла). Мост забирает
    # их длинным опросом; ушедшее без ответа уходит снова через hh_base.TASK_LEASE. Открытое задание одно на резюме и на
    # поиск вакансии.
    """
    CREATE TABLE IF NOT EXISTS hiring_hh_tasks (
        id               BIGSERIAL PRIMARY KEY,
        kind             VARCHAR(12) NOT NULL,
        hh_vacancy_id    BIGINT,
        resume_hash      VARCHAR(64),
        reason           VARCHAR(12) NOT NULL,
        params           JSONB,
        priority         SMALLINT NOT NULL DEFAULT 5,
        not_before       TIMESTAMP NOT NULL,
        created_by       INTEGER,
        created_at       TIMESTAMP NOT NULL,
        dispatched_at    TIMESTAMP,
        attempts         SMALLINT NOT NULL DEFAULT 0,
        done_at          TIMESTAMP,
        outcome          VARCHAR(16),
        error            TEXT
    )
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_hiring_hh_tasks_open ON hiring_hh_tasks (kind, COALESCE(resume_hash, ''), "
    "COALESCE(hh_vacancy_id, 0)) WHERE done_at IS NULL",
    "CREATE INDEX IF NOT EXISTS idx_hiring_hh_tasks_due ON hiring_hh_tasks (priority, id) WHERE done_at IS NULL",
    "CREATE INDEX IF NOT EXISTS idx_hiring_hh_tasks_created ON hiring_hh_tasks (created_at)",

    # Оценка рекрутера (задача IC-5, 01.12.2026, hiring/hh_base.py): «Подходит» / «Не подходит» с причиной — по строке
    # «вакансия, резюме». rating: fit | unfit; reasons — коды hh_base.FEEDBACK_REASONS; rating_score/basis — балл бота
    # в момент оценки (по нему считается релевантность отбора, балл в строке потом может смениться); source —
    # hh_base.RATING_SOURCES. Решения до IC-5 («взяли», «Не подходит» без причин) — legacy, их проставляет сторож.
    "ALTER TABLE hiring_hh_resumes ADD COLUMN IF NOT EXISTS rating VARCHAR(8)",
    "ALTER TABLE hiring_hh_resumes ADD COLUMN IF NOT EXISTS rating_reasons JSONB",
    "ALTER TABLE hiring_hh_resumes ADD COLUMN IF NOT EXISTS rating_comment TEXT",
    "ALTER TABLE hiring_hh_resumes ADD COLUMN IF NOT EXISTS rating_by INTEGER",
    "ALTER TABLE hiring_hh_resumes ADD COLUMN IF NOT EXISTS rating_by_name VARCHAR(200)",
    "ALTER TABLE hiring_hh_resumes ADD COLUMN IF NOT EXISTS rating_at TIMESTAMP",
    "ALTER TABLE hiring_hh_resumes ADD COLUMN IF NOT EXISTS rating_score SMALLINT",
    "ALTER TABLE hiring_hh_resumes ADD COLUMN IF NOT EXISTS rating_basis VARCHAR(8)",
    "ALTER TABLE hiring_hh_resumes ADD COLUMN IF NOT EXISTS rating_source VARCHAR(8)",
    # Уточнения поменялись — верх «Новых» оценивается заново (hh_base.RESCORE_TOP): строка ждёт нового балла, а старый
    # пока виден — карточка не прыгает в конец списка.
    "ALTER TABLE hiring_hh_resumes ADD COLUMN IF NOT EXISTS rescore BOOLEAN NOT NULL DEFAULT FALSE",
    "CREATE INDEX IF NOT EXISTS idx_hiring_hh_resumes_rating ON hiring_hh_resumes (hh_vacancy_id, rating_at) "
    "WHERE rating IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_hiring_hh_resumes_found ON hiring_hh_resumes (hh_vacancy_id, found_at)",
    # Дообучение вакансии: уточнения к портрету от ИИ по оценкам рекрутеров (lessons — [{kind, text, support}]), их номер
    # (lessons_version — растёт при каждом обновлении и правке руководителя), когда и по скольким отметкам (lessons_meta),
    # убранные руководителем (lessons_blocked — ИИ их больше не предлагает), learning_at — вакансию учит один процесс.
    "ALTER TABLE hiring_hh_searches ADD COLUMN IF NOT EXISTS lessons JSONB NOT NULL DEFAULT '[]'::jsonb",
    "ALTER TABLE hiring_hh_searches ADD COLUMN IF NOT EXISTS lessons_version INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE hiring_hh_searches ADD COLUMN IF NOT EXISTS lessons_at TIMESTAMP",
    "ALTER TABLE hiring_hh_searches ADD COLUMN IF NOT EXISTS lessons_meta JSONB",
    "ALTER TABLE hiring_hh_searches ADD COLUMN IF NOT EXISTS lessons_blocked JSONB NOT NULL DEFAULT '[]'::jsonb",
    "ALTER TABLE hiring_hh_searches ADD COLUMN IF NOT EXISTS learning_at TIMESTAMP",
    # История уточнений: каждая версия целиком — кто и почему поменял (auto — ИИ сам, manual — «Обновить сейчас», edit —
    # руководитель убрал уточнение), чтобы было видно, после чего менялась релевантность.
    """
    CREATE TABLE IF NOT EXISTS hiring_hh_lessons_log (
        id               SERIAL PRIMARY KEY,
        hh_vacancy_id    BIGINT NOT NULL,
        version          INTEGER NOT NULL,
        kind             VARCHAR(8) NOT NULL,
        lessons          JSONB NOT NULL,
        meta             JSONB,
        created_by       INTEGER,
        created_by_name  VARCHAR(200),
        created_at       TIMESTAMP NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hiring_hh_lessons_log_vacancy ON hiring_hh_lessons_log (hh_vacancy_id, created_at)",
    # Фильтры поиска как на hh и отсев «Новых» (владелец 02.12.2026, hiring/hh_base.py): filters — фильтры руководителя
    # (коды hh, hh_base.clean_filters), auto_screen — бот сам отсеивает по порогу балла, screen_floor — порог, который
    # он вывел из оценок рекрутеров (NULL — порога нет), screen_meta — на скольких оценках; reset_at — когда поиск сбросили
    # (сменились слова, регион, фильтры): поиск, ушедший мосту раньше, «первым» уже не считается.
    "ALTER TABLE hiring_hh_searches ADD COLUMN IF NOT EXISTS filters JSONB NOT NULL DEFAULT '{}'::jsonb",
    "ALTER TABLE hiring_hh_searches ADD COLUMN IF NOT EXISTS auto_screen BOOLEAN NOT NULL DEFAULT TRUE",
    "ALTER TABLE hiring_hh_searches ADD COLUMN IF NOT EXISTS screen_floor SMALLINT",
    "ALTER TABLE hiring_hh_searches ADD COLUMN IF NOT EXISTS screen_meta JSONB",
    "ALTER TABLE hiring_hh_searches ADD COLUMN IF NOT EXISTS reset_at TIMESTAMP",
    # Карточки «из этого фильтра» (владелец 02.12.2026: «для вакансии можно было выставить конкретные фильтры из head
    # hunter а ии давала скоринг уже по карточкам которые вышли с этого фильтра»): filter_epoch вакансии растёт при каждой
    # смене фильтров, слов или региона; hit_epoch резюме — номер фильтров поиска, который его вернул. У вакансии с
    # фильтрами «Новые» и балл ИИ — только резюме с hit_epoch = filter_epoch; без фильтров — все, как раньше.
    "ALTER TABLE hiring_hh_searches ADD COLUMN IF NOT EXISTS filter_epoch INTEGER NOT NULL DEFAULT 0",
    # Свои причины «Не подходит» у вакансии (владелец 03.12.2026: «Почему в причине не подходит нельзя указать каждой
    # вакансии свои? Потому что сейчас это делается через настройки что не удобно»): reasons — [{code: v1…, label,
    # active}] (убранная остаётся — ею подписаны старые оценки), reasons_hidden — коды общих причин из «Настройки →
    # Причины», которые у этой вакансии не показываются. Правит руководитель прямо из окна «Не подходит».
    "ALTER TABLE hiring_hh_searches ADD COLUMN IF NOT EXISTS reasons JSONB NOT NULL DEFAULT '[]'::jsonb",
    "ALTER TABLE hiring_hh_searches ADD COLUMN IF NOT EXISTS reasons_hidden JSONB NOT NULL DEFAULT '[]'::jsonb",
    "ALTER TABLE hiring_hh_resumes ADD COLUMN IF NOT EXISTS hit_epoch INTEGER",
    # Фильтры, поставленные до номера фильтров (fa289a07 работала на проде 02.12.2026 до этой выкладки): номер 0 и ни
    # одной карточки «из этого фильтра» — «Новые» пустовали бы до автопоиска через 3 часа. Номер 1 и поиск снова
    # «первый»: мост сразу ищет с ними, а поиск, ушедший до выкладки (уже с этими фильтрами), даёт карточки номера 1.
    # Совпадает только у таких вакансий: с номером смена фильтров всегда его увеличивает; у остальных — ни строки.
    "UPDATE hiring_hh_searches SET filter_epoch = 1, last_run_at = NULL WHERE filters <> '{}'::jsonb AND filter_epoch = 0",
    # Отсев строки «Новых»: screened — floor (балл ниже порога бота; filter прежней версии сторож снимает), screen_note —
    # причина словами, screened_at — когда отсеял бот (снимает его только сам бот: по нему «Статистика» считает, кого
    # вернули из «Отсеяно»); screen_keep — рекрутер вернул кандидата в список (или сам что-то с ним сделал): бот его
    # больше не отсеивает.
    "ALTER TABLE hiring_hh_resumes ADD COLUMN IF NOT EXISTS screened VARCHAR(8)",
    "ALTER TABLE hiring_hh_resumes ADD COLUMN IF NOT EXISTS screen_note VARCHAR(200)",
    "ALTER TABLE hiring_hh_resumes ADD COLUMN IF NOT EXISTS screened_at TIMESTAMP",
    "ALTER TABLE hiring_hh_resumes ADD COLUMN IF NOT EXISTS screen_keep BOOLEAN NOT NULL DEFAULT FALSE",

    # Отчёт за день (HR-3, hiring/day_report.py): «Другая работа» — текст рекрутера за день о том, что не касается
    # кандидатов (владелец 23.11.2026: поле под таблицей, цифры таблицы руками не правятся). Одна запись на человека и
    # день; пустой текст — записи нет.
    """
    CREATE TABLE IF NOT EXISTS hiring_day_notes (
        user_id          INTEGER NOT NULL,
        day              DATE NOT NULL,
        body             TEXT NOT NULL,
        created_at       TIMESTAMP NOT NULL,
        updated_at       TIMESTAMP NOT NULL,
        PRIMARY KEY (user_id, day)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hiring_day_notes_day ON hiring_day_notes (day)",
    # Выборки отчёта за день — по времени события, а не по карточке: поступление, взятие в работу, касания дня,
    # собеседования дня (этапы и звонки по времени уже покрыты idx_hiring_card_stages_stage / idx_hiring_calls_recruiter).
    "CREATE INDEX IF NOT EXISTS idx_hiring_cards_received ON hiring_cards (received_at)",
    "CREATE INDEX IF NOT EXISTS idx_hiring_cards_office_visit ON hiring_cards (office_visit_at) WHERE office_visit_at IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_hiring_assignments_at ON hiring_assignments (assigned_at)",
    "CREATE INDEX IF NOT EXISTS idx_hiring_touches_at ON hiring_touches (at)",
    "CREATE INDEX IF NOT EXISTS idx_hiring_calls_started ON hiring_calls (started_at)",

    # ── HR-процесс, очередь 1 (ТЗ «HR-процесс в iCore — от найма до увольнения», пакет hr_process/) ──
    # Вакансия воронки — это и есть «Должность» справочника ТЗ (3.1): при выборе должности в заявке на найм
    # подставляются тип персонала и SLA по нему, типовой оклад и диапазон, мотивация, тип договора, ИС, портрет и
    # этапы отбора (ФТ-2). Портрет и отбор — JSON по полям hr_process/rules.py (PORTRAIT_FIELDS, SELECTION_*).
    "ALTER TABLE hiring_vacancies ADD COLUMN IF NOT EXISTS staff_type VARCHAR(16)",
    "ALTER TABLE hiring_vacancies ADD COLUMN IF NOT EXISTS salary NUMERIC(12,2)",
    "ALTER TABLE hiring_vacancies ADD COLUMN IF NOT EXISTS salary_min NUMERIC(12,2)",
    "ALTER TABLE hiring_vacancies ADD COLUMN IF NOT EXISTS salary_max NUMERIC(12,2)",
    "ALTER TABLE hiring_vacancies ADD COLUMN IF NOT EXISTS motivation TEXT",
    "ALTER TABLE hiring_vacancies ADD COLUMN IF NOT EXISTS contract_type VARCHAR(16)",
    "ALTER TABLE hiring_vacancies ADD COLUMN IF NOT EXISTS schedule VARCHAR(200)",
    "ALTER TABLE hiring_vacancies ADD COLUMN IF NOT EXISTS work_format VARCHAR(16)",
    "ALTER TABLE hiring_vacancies ADD COLUMN IF NOT EXISTS probation BOOLEAN",
    "ALTER TABLE hiring_vacancies ADD COLUMN IF NOT EXISTS probation_days INTEGER",
    "ALTER TABLE hiring_vacancies ADD COLUMN IF NOT EXISTS portrait JSONB NOT NULL DEFAULT '{}'::jsonb",
    "ALTER TABLE hiring_vacancies ADD COLUMN IF NOT EXISTS selection JSONB NOT NULL DEFAULT '{}'::jsonb",
    # План найма месяца — «Месячная задача на найм» ТЗ 3.4: статус (NULL у планов, заведённых до очереди 1, —
    # «Открыта»), причина паузы или отмены и куда перенесён остаток (ФТ-7). Строки плана из заявок — hiring_plan_items.
    "ALTER TABLE hiring_plans ADD COLUMN IF NOT EXISTS status VARCHAR(16)",
    "ALTER TABLE hiring_plans ADD COLUMN IF NOT EXISTS status_reason TEXT",
    "ALTER TABLE hiring_plans ADD COLUMN IF NOT EXISTS status_at TIMESTAMP",
    "ALTER TABLE hiring_plans ADD COLUMN IF NOT EXISTS status_by INTEGER",
    "ALTER TABLE hiring_plans ADD COLUMN IF NOT EXISTS carried_to INTEGER",
    "ALTER TABLE hiring_plans ADD COLUMN IF NOT EXISTS sla_notified_at TIMESTAMP",
    "CREATE INDEX IF NOT EXISTS idx_hiring_plans_key ON hiring_plans (month, vacancy_id, department_id)",
    # Структура плана (ТЗ 3.4): из какой заявки сколько FTE и почему — рост, замещение, перенос с прошлого месяца.
    """
    CREATE TABLE IF NOT EXISTS hiring_plan_items (
        id               SERIAL PRIMARY KEY,
        plan_id          INTEGER NOT NULL,
        request_id       INTEGER,
        kind             VARCHAR(16) NOT NULL,
        fte              NUMERIC(8,2) NOT NULL,
        from_plan_id     INTEGER,
        created_at       TIMESTAMP NOT NULL
    )
    """,
    # Заявку отменили после утверждения — её строка гаснет (cancelled_at), план уменьшается; история остаётся.
    "ALTER TABLE hiring_plan_items ADD COLUMN IF NOT EXISTS cancelled_at TIMESTAMP",
    # Срок строки (плановая дата заявки по SLA): срок задачи — самый ранний среди живых строк, отмена его пересчитывает.
    "ALTER TABLE hiring_plan_items ADD COLUMN IF NOT EXISTS due_date DATE",
    "CREATE INDEX IF NOT EXISTS idx_hiring_plan_items_plan ON hiring_plan_items (plan_id)",
    "CREATE INDEX IF NOT EXISTS idx_hiring_plan_items_request ON hiring_plan_items (request_id) WHERE request_id IS NOT NULL",
    # Колокол по заявке на найм (согласование, мониторинг ЗП, просрочка SLA) — ссылка на заявку, а не на карточку.
    "ALTER TABLE hiring_notifications ADD COLUMN IF NOT EXISTS request_id INTEGER",

    # ── Цепочка кнопок карточки (схема владельца 04.12.2026) ──
    # «Собеседование онлайн» — второй путь после дозвона: время (его можно назначить и позже приглашения) и отметка о том,
    # что рекрутеру о его начале уже напомнили.
    "ALTER TABLE hiring_cards ADD COLUMN IF NOT EXISTS online_at TIMESTAMP",
    "ALTER TABLE hiring_cards ADD COLUMN IF NOT EXISTS online_notified TIMESTAMP",
    # Встреча нынешнего этапа карточки (визит в офис с отметкой «Пришел» или собеседование онлайн): ссылка на строку
    # hiring_interviews, когда она прошла и её итог — без итога на обучение не пригласить.
    "ALTER TABLE hiring_cards ADD COLUMN IF NOT EXISTS interview_id INTEGER",
    "ALTER TABLE hiring_cards ADD COLUMN IF NOT EXISTS interview_at TIMESTAMP",
    "ALTER TABLE hiring_cards ADD COLUMN IF NOT EXISTS interview_result TEXT",
    # Состоявшиеся собеседования в офисе (kind office) и собеседования онлайн (online): по строке на встречу. По held_at и
    # recruiter_id отчёты считают «Провели собеседование» — до этого число бралось из даты назначенного визита и
    # нынешнего подстатуса карточки, и кандидат, которому после собеседования отказали, из счёта выпадал. source:
    # manual — отметка рекрутера, backfill — встречи до 04.12.2026, восстановленные из карточек (_backfill_interviews).
    """
    CREATE TABLE IF NOT EXISTS hiring_interviews (
        id               SERIAL PRIMARY KEY,
        card_id          INTEGER NOT NULL,
        kind             VARCHAR(8) NOT NULL,
        planned_at       TIMESTAMP,
        held_at          TIMESTAMP NOT NULL,
        recruiter_id     INTEGER,
        by_user_id       INTEGER,
        by_user_name     VARCHAR(200),
        result           TEXT,
        result_at        TIMESTAMP,
        result_by        INTEGER,
        source           VARCHAR(16) NOT NULL DEFAULT 'manual',
        created_at       TIMESTAMP NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hiring_interviews_card ON hiring_interviews (card_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_hiring_interviews_held ON hiring_interviews (held_at)",
    # Напоминание о начале собеседования онлайн — раз в минуту по назначенному времени открытых карточек.
    "CREATE INDEX IF NOT EXISTS idx_hiring_cards_online ON hiring_cards (online_at) WHERE online_at IS NOT NULL AND NOT is_closed",
    # Дата рождения стажёра — её спрашивает перевод на обучение вместе с ФИО (владелец 04.12.2026).
    "ALTER TABLE hiring_cards ADD COLUMN IF NOT EXISTS birth_date DATE",

    # ── Журнал группы (владелец 04.12.2026: «тренер своей группе отмечает дни обучения… и отмечает присутствие») ──
    # Дни обучения, которые тренер добавил группе сверх старта: старт группы (hiring_groups.start_date) — день
    # обучения всегда и здесь не хранится.
    """
    CREATE TABLE IF NOT EXISTS hiring_group_days (
        group_id         INTEGER NOT NULL,
        day              DATE NOT NULL,
        created_by       INTEGER,
        created_at       TIMESTAMP NOT NULL,
        PRIMARY KEY (group_id, day)
    )
    """,
    # Отметка дня у стажёра: был (present) или не был. Нет строки — день не отмечен. Группа — журнал, где отметка видна:
    # поставили её там, а с 07.12.2026 перевод стажёра в другую группу увозит туда и его отметки (queries.move_attendance).
    """
    CREATE TABLE IF NOT EXISTS hiring_attendance (
        card_id          INTEGER NOT NULL,
        day              DATE NOT NULL,
        group_id         INTEGER NOT NULL,
        present          BOOLEAN NOT NULL,
        marked_by        INTEGER,
        marked_by_name   VARCHAR(200),
        marked_at        TIMESTAMP NOT NULL,
        PRIMARY KEY (card_id, day)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hiring_attendance_group ON hiring_attendance (group_id, day)",
    # «Вышел на обучение» поставила отметка журнала «Был», а не кнопка в карточке: только такой переход журнал вправе
    # вернуть назад, когда ошибочную отметку сняли.
    "ALTER TABLE hiring_cards ADD COLUMN IF NOT EXISTS training_by_journal BOOLEAN NOT NULL DEFAULT FALSE",
    # Отметка, которую перевод стажёра в другую группу перевёз из прежней (владелец 07.12.2026: «перевести его со всеми
    # отметками»): moved_from — группа, где её поставили. Рабочий стол рекрутера такие «Не был» не считает — в прежнюю группу
    # стажёр не пришёл, потому его и перевели. Новая отметка того же дня в журнале пометку снимает.
    "ALTER TABLE hiring_attendance ADD COLUMN IF NOT EXISTS moved_from INTEGER",

    # ── «Нелинейные вакансии» (владелец 07.12.2026, hiring/nonlinear.py) ──
    # Кому HRD или суперадмин открыл вкладку («К этому разделу вообще открывает доступ HRD или Суперадмин»). Строка есть —
    # доступ есть; закрыли — строки нет.
    """
    CREATE TABLE IF NOT EXISTS hiring_nl_people (
        user_id          INTEGER PRIMARY KEY,
        granted_by       INTEGER,
        granted_at       TIMESTAMP NOT NULL
    )
    """,
    # Вакансия — строка отчёта рекрутера «Recruitment report.xlsx»: поля, которые вносят руками, описание, портрет и
    # требования. Числа отчёта (дни в работе, % сроков, сколько дошло до шага, кто принят) считаются из кандидатов, а не
    # хранятся. hh_vacancy_id — закреплённая вакансия hh.kz: её отклики идут сюда, а не в общий пул (одна вакансия hh —
    # одной нелинейной).
    """
    CREATE TABLE IF NOT EXISTS hiring_nl_vacancies (
        id                SERIAL PRIMARY KEY,
        title             VARCHAR(200) NOT NULL,
        company_id        INTEGER,
        city              VARCHAR(120),
        department_id     INTEGER,
        category          VARCHAR(16),
        kind              VARCHAR(16) NOT NULL,
        headcount         INTEGER NOT NULL DEFAULT 1,
        status            VARCHAR(16) NOT NULL,
        manager_id        INTEGER,
        recruiter_id      INTEGER,
        replaced_user_id  INTEGER,
        replaced_name     VARCHAR(200),
        leave_reason      VARCHAR(16),
        leave_note        VARCHAR(300),
        left_at           DATE,
        ceo_approved      BOOLEAN,
        opened_at         DATE NOT NULL,
        plan_days         INTEGER NOT NULL,
        probation_months  SMALLINT NOT NULL DEFAULT 3,
        description       TEXT,
        portrait          TEXT,
        requirements      TEXT,
        posting_url       TEXT,
        hh_vacancy_id     BIGINT,
        hh_vacancy_name   VARCHAR(200),
        hh_linked_at      TIMESTAMP,
        closed_at         DATE,
        close_comment     TEXT,
        created_by        INTEGER,
        created_at        TIMESTAMP NOT NULL,
        updated_at        TIMESTAMP NOT NULL
    )
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_hiring_nl_vacancies_hh ON hiring_nl_vacancies (hh_vacancy_id) WHERE hh_vacancy_id IS NOT NULL",
    # Прежние отклики закреплённой вакансии hh — только по подтверждению (владелец 07.12.2026: «выходило подтверждение с
    # кол-вом предыдущих откликов до подключения что бы можно было только после подтверждения получить предыдущие»):
    # задание мосту «посчитать» (hh_backlog_task_id) с момента hh_backlog_since → число (hh_backlog_count) или ошибка;
    # «Перенести» — hh_backfill_at (тогда портал просит мост дочитать), «Не переносить» — hh_backfill_skipped_at; мост
    # сообщил, что дочитал, — hh_backfill_done_at.
    "ALTER TABLE hiring_nl_vacancies ADD COLUMN IF NOT EXISTS hh_backlog_task_id BIGINT",
    "ALTER TABLE hiring_nl_vacancies ADD COLUMN IF NOT EXISTS hh_backlog_since TIMESTAMP",
    "ALTER TABLE hiring_nl_vacancies ADD COLUMN IF NOT EXISTS hh_backlog_count INTEGER",
    "ALTER TABLE hiring_nl_vacancies ADD COLUMN IF NOT EXISTS hh_backlog_at TIMESTAMP",
    "ALTER TABLE hiring_nl_vacancies ADD COLUMN IF NOT EXISTS hh_backlog_error TEXT",
    "ALTER TABLE hiring_nl_vacancies ADD COLUMN IF NOT EXISTS hh_backfill_at TIMESTAMP",
    "ALTER TABLE hiring_nl_vacancies ADD COLUMN IF NOT EXISTS hh_backfill_by INTEGER",
    "ALTER TABLE hiring_nl_vacancies ADD COLUMN IF NOT EXISTS hh_backfill_skipped_at TIMESTAMP",
    "ALTER TABLE hiring_nl_vacancies ADD COLUMN IF NOT EXISTS hh_backfill_done_at TIMESTAMP",
    "CREATE INDEX IF NOT EXISTS idx_hiring_nl_vacancies_status ON hiring_nl_vacancies (status, opened_at DESC)",
    # Резюме вакансии: вручную или откликом hh (hh_topic_id — тема hh, её резюме и письмо — в hiring_hh_topics). Шаг пути —
    # stage, а «дошёл до шага» — отметкой времени шага (phone_at … start_date): статистика файла считается по отметкам,
    # отказ шаг не стирает. Файл резюме — в бакете найма (file_path).
    """
    CREATE TABLE IF NOT EXISTS hiring_nl_candidates (
        id                SERIAL PRIMARY KEY,
        vacancy_id        INTEGER NOT NULL,
        full_name         VARCHAR(200) NOT NULL DEFAULT '',
        phone             VARCHAR(40),
        phone_key         VARCHAR(10),
        email             VARCHAR(200),
        city              VARCHAR(120),
        source            VARCHAR(16) NOT NULL,
        source_note       VARCHAR(120),
        resume_url        TEXT,
        file_path         TEXT,
        file_name         VARCHAR(255),
        file_type         VARCHAR(120),
        file_size         INTEGER,
        hh_topic_id       BIGINT,
        received_at       TIMESTAMP NOT NULL,
        stage             VARCHAR(16) NOT NULL,
        phone_at          TIMESTAMP,
        hr_at             TIMESTAMP,
        recommended_at    TIMESTAMP,
        offer_at          TIMESTAMP,
        offer_answer      VARCHAR(12),
        offer_answer_at   TIMESTAMP,
        start_date        DATE,
        probation_end     DATE,
        probation_result  VARCHAR(12),
        probation_at      TIMESTAMP,
        rejected_at       TIMESTAMP,
        reject_side       VARCHAR(12),
        reject_reason     VARCHAR(24),
        reject_note       TEXT,
        reject_stage      VARCHAR(16),
        comment           TEXT,
        seen_at           TIMESTAMP,
        created_by        INTEGER,
        created_at        TIMESTAMP NOT NULL,
        updated_at        TIMESTAMP NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hiring_nl_candidates_vacancy ON hiring_nl_candidates (vacancy_id, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_hiring_nl_candidates_phone ON hiring_nl_candidates (vacancy_id, phone_key) WHERE phone_key IS NOT NULL",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_hiring_nl_candidates_topic ON hiring_nl_candidates (hh_topic_id) WHERE hh_topic_id IS NOT NULL",
    # История вакансии и кандидата: кто, когда, что сделал (шаги, отказы, статус вакансии, правки).
    """
    CREATE TABLE IF NOT EXISTS hiring_nl_events (
        id                BIGSERIAL PRIMARY KEY,
        vacancy_id        INTEGER NOT NULL,
        candidate_id      INTEGER,
        kind              VARCHAR(24) NOT NULL,
        body              TEXT,
        meta              JSONB NOT NULL DEFAULT '{}'::jsonb,
        author_id         INTEGER,
        author_name       VARCHAR(200),
        at                TIMESTAMP NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hiring_nl_events_vacancy ON hiring_nl_events (vacancy_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_hiring_nl_events_candidate ON hiring_nl_events (candidate_id, id) WHERE candidate_id IS NOT NULL",
    # Тема hh, ставшая резюме нелинейной вакансии: резюме и письмо отклика хранятся у неё, как у карточки.
    "ALTER TABLE hiring_hh_topics ADD COLUMN IF NOT EXISTS nl_candidate_id INTEGER",

    # Аттестация стажёра (владелец 10.12.2026: «отметить сдал не сдал (с возможностью в дальнейшем поменять)»): отметка
    # тренера в журнале группы — rules.ATTESTATION_RESULTS, NULL — не отмечено; когда и кем поставлена нынешняя. По ней
    # отчёт «По источникам» считает «Завершили обучение» и «Прошли обучение и аттестацию».
    "ALTER TABLE hiring_cards ADD COLUMN IF NOT EXISTS attestation VARCHAR(8)",
    "ALTER TABLE hiring_cards ADD COLUMN IF NOT EXISTS attestation_at TIMESTAMP",
    "ALTER TABLE hiring_cards ADD COLUMN IF NOT EXISTS attestation_by INTEGER",
    # Анкета по QR (задача IC-373, hiring/apply.py). Ответы анкеты в карточке: возраст, языки, удобное время смен и
    # пометка «не подходит» (unfit) — {"age": 19, "languages": "both", "shifts": ["morning"], "unfit": []}. Повторная
    # анкета по открытой карточке заменяет ответы последними.
    "ALTER TABLE hiring_cards ADD COLUMN IF NOT EXISTS form_answers JSONB",
    # Журнал приёма анкет — для потолков (общий за час, адреса за 10 минут, телефона за сутки) и сложности задачи. Ни
    # номера, ни адреса: только их HMAC-отпечатки (apply.phone_key / client_key); строки старше 30 дней — ночью прочь.
    """
    CREATE TABLE IF NOT EXISTS hiring_apply_log (
        id          BIGSERIAL PRIMARY KEY,
        at          TIMESTAMP NOT NULL,
        outcome     VARCHAR(16) NOT NULL,
        phone_key   VARCHAR(32),
        client_key  VARCHAR(32),
        card_id     INTEGER
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hiring_apply_log_at ON hiring_apply_log (at)",
    "CREATE INDEX IF NOT EXISTS idx_hiring_apply_log_phone ON hiring_apply_log (phone_key, at)",
    "CREATE INDEX IF NOT EXISTS idx_hiring_apply_log_client ON hiring_apply_log (client_key, at) WHERE client_key IS NOT NULL",
    # Решённые задачи анкеты: одна задача — одна отправка. expires — unix-время конца жизни задачи, после него она и так
    # не принимается, строка уходит ночной уборкой.
    """
    CREATE TABLE IF NOT EXISTS hiring_apply_nonces (
        nonce       VARCHAR(64) PRIMARY KEY,
        expires     BIGINT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hiring_apply_nonces_expires ON hiring_apply_nonces (expires)",
    # Отбивка в Telegram о новом отклике (задача IC-373, владелец 11.12.2026: «по каждому направлению можно было включить
    # отбивку»): строка — человек включил её для источника откликов; нет строки — только колокол, как было. Кому она
    # уйдёт на самом деле, решается при отправке: работает, раздел открыт ему рекрутером, Telegram привязан
    # (queries.notify_recipients) — снятая выдача гасит отбивки без чистки этой таблицы.
    """
    CREATE TABLE IF NOT EXISTS hiring_notify_sources (
        user_id     INTEGER NOT NULL,
        source_id   INTEGER NOT NULL,
        created_at  TIMESTAMP NOT NULL,
        PRIMARY KEY (user_id, source_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hiring_notify_sources_source ON hiring_notify_sources (source_id)",
    # Резерв убранных карточек: строка таблицы до удаления, целиком. Завели её разовые уборки декабря 2026 (карточки hh не
    # по операторам, карточки уволенного рекрутера); с 17.12.2026 сюда же складывает кнопка «Убрать» у выключенной вакансии
    # hh (queries.hh_purge_cards) — ошибочно убранное можно вернуть.
    """
    CREATE TABLE IF NOT EXISTS hiring_purge_backup (
        id          BIGSERIAL PRIMARY KEY,
        purged_at   TIMESTAMP NOT NULL DEFAULT (NOW() AT TIME ZONE 'Asia/Almaty'),
        table_name  VARCHAR(40) NOT NULL,
        card_id     INTEGER,
        row_data    JSONB NOT NULL,
        reason      TEXT
    )
    """,
]


# Окно «Чаты» в реальном времени (hiring/wa_live.py, владелец 20.11.2026): изменение переписки, чата или очереди
# отправки — тычок NOTIFY hiring_wa с номером карточки чата (0 — без карточки), уходит при коммите. Пустое обновление
# (сторож пересчитал «ждут ответа» в то же число) тычка не шлёт. Повтор одного тычка в транзакции PostgreSQL сливает.
LIVE_NOTIFY = """
    CREATE OR REPLACE FUNCTION hiring_wa_live_card() RETURNS TRIGGER LANGUAGE plpgsql AS $$
    BEGIN
        PERFORM pg_notify('hiring_wa', json_build_object('c', COALESCE(NEW.card_id, 0))::text);
        RETURN NULL;
    END $$;
    CREATE OR REPLACE FUNCTION hiring_wa_live_message() RETURNS TRIGGER LANGUAGE plpgsql AS $$
    DECLARE card INTEGER;
    BEGIN
        SELECT card_id INTO card FROM hiring_wa_chats WHERE key = NEW.chat_key;
        PERFORM pg_notify('hiring_wa', json_build_object('c', COALESCE(card, 0))::text);
        RETURN NULL;
    END $$;
"""
LIVE_TRIGGERS = (
    ('hiring_wa_chats', 'hiring_wa_live_card'),
    ('hiring_wa_outbox', 'hiring_wa_live_card'),
    ('hiring_wa_messages', 'hiring_wa_live_message'),
)

# «База hh» в реальном времени (владелец 26.11.2026: «то что берут в работу и т.д другие операции были в реальном времени
# потому что пару рекрутеров могут брать в работу то что другой уже взял»): кандидата взяли, вернули, отметили «Не
# подходит», пришли балл ИИ, резюме или контакты; поиск вакансии включили, он начался или кончился — тычок NOTIFY
# hiring_hh_base с номером вакансии hh (hiring/wa_live.py). Только номер вакансии: ни имён, ни хешей резюме. Отметки
# «взят на оценку» (scoring_at), «снова в выдаче» (seen_at), «вакансию учат» (learning_at, IC-5) и сведения о пороге
# отсева (screen_meta — меняются с каждой оценкой, сторож пишет их раз в 5 минут; сам порог — шлёт) тычка не шлют; новые
# уточнения и оценка рекрутера — шлют (статистика и список перечитываются); сотня резюме одного поиска — одна транзакция,
# и одинаковые тычки PostgreSQL сливает в один. Условие — в функции (она пересоздаётся при каждом старте), триггеры
# заводятся один раз.
BASE_LIVE_NOTIFY = """
    CREATE OR REPLACE FUNCTION hiring_hh_base_live() RETURNS TRIGGER LANGUAGE plpgsql AS $$
    BEGIN
        IF TG_OP = 'UPDATE' AND (to_jsonb(OLD) - 'scoring_at' - 'seen_at' - 'learning_at' - 'screen_meta')
                                = (to_jsonb(NEW) - 'scoring_at' - 'seen_at' - 'learning_at' - 'screen_meta') THEN
            RETURN NULL;
        END IF;
        -- Вложенным IF: у других таблиц поля kind нет, и обращение к нему упало бы.
        IF TG_TABLE_NAME = 'hiring_hh_tasks' THEN
            IF NEW.kind <> 'search' THEN
                RETURN NULL;
            END IF;
        END IF;
        IF NEW.hh_vacancy_id IS NOT NULL THEN
            PERFORM pg_notify('hiring_hh_base', json_build_object('v', NEW.hh_vacancy_id::text)::text);
        END IF;
        RETURN NULL;
    END $$;
"""
BASE_LIVE_TABLES = ('hiring_hh_resumes', 'hiring_hh_searches', 'hiring_hh_tasks')


def init_hiring_schema(cursor):
    for statement in _STATEMENTS:
        cursor.execute(statement)
    _seed(cursor)
    _install_live_notify(cursor)
    _install_base_live_notify(cursor)


def _install_live_notify(cursor):
    """Триггеры тычков окна «Чаты» — своим SAVEPOINT'ом: не встали — окно живёт на опросе, раздел работает. Триггер
    заводится, только если его нет: каждый старт не берёт на таблицы переписки исключительную блокировку."""
    cursor.execute("SAVEPOINT hiring_wa_live")
    try:
        cursor.execute(LIVE_NOTIFY)
        for table, function in LIVE_TRIGGERS:
            for name, event, condition in (('hiring_wa_live_ins', 'INSERT', ''),
                                           ('hiring_wa_live_upd', 'UPDATE', 'WHEN (OLD.* IS DISTINCT FROM NEW.*) ')):
                cursor.execute("SELECT 1 FROM pg_trigger WHERE tgname = %s AND tgrelid = %s::regclass", (name, table))
                if cursor.fetchone() is None:
                    cursor.execute('CREATE TRIGGER %s AFTER %s ON %s FOR EACH ROW %sEXECUTE FUNCTION %s()'
                                   % (name, event, table, condition, function))
        cursor.execute("RELEASE SAVEPOINT hiring_wa_live")
    except Exception as exc:  # noqa: BLE001
        cursor.execute("ROLLBACK TO SAVEPOINT hiring_wa_live")
        log.warning('hiring: тычки окна «Чаты» не подключены — окно на опросе: %s', exc)


def _install_base_live_notify(cursor):
    """Тычки «Базы hh» — так же своим SAVEPOINT'ом: не встали — вкладка живёт на опросе."""
    cursor.execute("SAVEPOINT hiring_hh_base_live")
    try:
        cursor.execute(BASE_LIVE_NOTIFY)
        for table in BASE_LIVE_TABLES:
            for name, event in (('hiring_hh_base_live_ins', 'INSERT'), ('hiring_hh_base_live_upd', 'UPDATE')):
                cursor.execute("SELECT 1 FROM pg_trigger WHERE tgname = %s AND tgrelid = %s::regclass", (name, table))
                if cursor.fetchone() is None:
                    cursor.execute('CREATE TRIGGER %s AFTER %s ON %s FOR EACH ROW EXECUTE FUNCTION hiring_hh_base_live()'
                                   % (name, event, table))
        cursor.execute("RELEASE SAVEPOINT hiring_hh_base_live")
    except Exception as exc:  # noqa: BLE001
        cursor.execute("ROLLBACK TO SAVEPOINT hiring_hh_base_live")
        log.warning('hiring: тычки «Базы hh» не подключены — вкладка на опросе: %s', exc)


def _seed(cursor):
    """Источники и причины из ТЗ — один раз, в пустые справочники; интеграции — строкой каждая."""
    cursor.execute("SELECT pg_advisory_xact_lock(hashtext('hiring_seed'))")
    now = rules.now_almaty()
    cursor.execute("SELECT EXISTS (SELECT 1 FROM hiring_sources)")
    if not cursor.fetchone()[0]:
        for position, (code, name, kind, platform) in enumerate(rules.SEED_SOURCES):
            cursor.execute("""
                INSERT INTO hiring_sources (code, name, kind, platform, position, created_at, color)
                VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (code) DO NOTHING
            """, (code, name, kind, platform, position, now, rules.SEED_SOURCE_COLORS.get(code)))
    cursor.execute("SELECT EXISTS (SELECT 1 FROM hiring_reasons)")
    if not cursor.fetchone()[0]:
        for kind, names in rules.SEED_REASONS.items():
            for position, name in enumerate(names):
                cursor.execute("""
                    INSERT INTO hiring_reasons (kind, name, requires_comment, position, created_at)
                    VALUES (%s, %s, %s, %s, %s) ON CONFLICT (kind, name) DO NOTHING
                """, (kind, name, name == rules.OTHER, position, now))
    # Источники, появившиеся после выкладки раздела: в уже заполненный справочник — по коду, один раз
    # (переименование руководителем не трогаем).
    for code, name, kind, platform in rules.LATE_SOURCES:
        cursor.execute("""
            INSERT INTO hiring_sources (code, name, kind, platform, position, created_at, color)
            VALUES (%s, %s, %s, %s, (SELECT COALESCE(MAX(position), 0) + 1 FROM hiring_sources), %s, %s)
            ON CONFLICT (code) DO NOTHING
        """, (code, name, kind, platform, now, rules.LATE_SOURCE_COLORS.get(code)))
    _seed_hh_base_reasons(cursor, now)
    merged = _merge_channels_into_sources(cursor, now)
    if merged:
        log.info('hiring: каналы слиты с источниками — перенесено карточек с меткой: %d', merged)
    for code in ('hh', 'olx', 'webhook', 'whatsapp'):
        cursor.execute("""
            INSERT INTO hiring_integrations (code, updated_at) VALUES (%s, %s)
            ON CONFLICT (code) DO NOTHING
        """, (code, now))
    _seed_hh(cursor, now)
    restored = _backfill_interviews(cursor, now)
    if restored:
        log.info('hiring: собеседования до 04.12.2026 восстановлены из карточек: %d', restored)


def _backfill_interviews(cursor, now):
    """Собеседования, состоявшиеся до цепочки кнопок 04.12.2026, — строками hiring_interviews, один раз: пока в
    таблице нет ни одной восстановленной строки. До этого «Провели собеседование» считалось на лету: визит был назначен
    на день, и карточка сейчас «Пришел» либо после визита приглашена на обучение. То же правило — сюда, и сверх него
    кандидаты, которым после собеседования отказали с причиной «Не прошел собеседование в офисе»: раньше они из счёта
    выпадали (отказ затирал подстатус «Пришел»). Встреча — в назначенное время визита, засчитана закреплённому
    рекрутеру. Карточкам, которые сейчас «Приглашен в офис · Пришел», встреча ставится нынешней: итог допишут к ней.
    Возвращает, сколько встреч восстановлено."""
    cursor.execute("SELECT EXISTS (SELECT 1 FROM hiring_interviews WHERE source = 'backfill')")
    if cursor.fetchone()[0]:
        return 0
    cursor.execute("""
        INSERT INTO hiring_interviews (card_id, kind, planned_at, held_at, recruiter_id, by_user_name, source, created_at)
        SELECT c.id, %(kind)s, c.office_visit_at, c.office_visit_at, c.recruiter_id, 'Система', 'backfill', %(now)s
          FROM hiring_cards c
         WHERE c.office_visit_at IS NOT NULL
           AND NOT EXISTS (SELECT 1 FROM hiring_interviews i WHERE i.card_id = c.id)
           AND ((c.stage = 'invited_office' AND c.substage = 'came')
                OR EXISTS (SELECT 1 FROM hiring_card_stages st
                            WHERE st.card_id = c.id AND st.stage = 'invited_training'
                              AND st.entered_at >= date_trunc('day', c.office_visit_at))
                OR (c.stage = 'refused' AND c.close_reason_text = %(failed)s))
         ORDER BY c.id
    """, {'kind': rules.INTERVIEW_OFFICE, 'now': now, 'failed': rules.REASON_FAILED_INTERVIEW})
    restored = cursor.rowcount
    if restored:
        cursor.execute("""
            UPDATE hiring_cards c SET interview_id = i.id, interview_at = i.held_at
              FROM hiring_interviews i
             WHERE i.card_id = c.id AND i.source = 'backfill' AND c.stage = 'invited_office' AND c.substage = 'came'
               AND c.interview_id IS NULL AND NOT c.is_closed
        """)
    return restored


def _seed_hh_base_reasons(cursor, now):
    """Причины «Не подходит» в «Базе hh» — в справочник один раз, пока этого вида там нет (02.12.2026: до этого список
    жил в коде, оценки уже хранят его коды). Дальше список правит руководитель в «Настройки → Причины»; старт его не
    трогает. «Другое» — со своими словами (requires_comment)."""
    from . import hh_base   # лениво: hh_base не нужен схеме больше нигде
    cursor.execute("SELECT EXISTS (SELECT 1 FROM hiring_reasons WHERE kind = %s)", (rules.REASON_HH_BASE,))
    if cursor.fetchone()[0]:
        return
    for position, (code, name) in enumerate(hh_base.FEEDBACK_REASONS):
        cursor.execute("""
            INSERT INTO hiring_reasons (kind, name, requires_comment, position, created_at, code)
            VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (kind, name) DO NOTHING
        """, (rules.REASON_HH_BASE, name, code == hh_base.OTHER_REASON, position, now, code))


def _seed_hh(cursor, now):
    """Решения владельца о мосте hh.kz (23.11.2026: «только новые с этой минуты», «все, кроме маркетолога») — в
    настройки интеграции один раз: пока там нет отметки «с какого момента». Дальше их правит руководитель, старт их не
    трогает. Прежнее состояние «не заданы HH_ACCESS_TOKEN» (опрос через API) снимается тем же разом."""
    cursor.execute("SELECT settings FROM hiring_integrations WHERE code = 'hh' FOR UPDATE")
    row = cursor.fetchone()
    settings = dict((row[0] if row else None) or {})
    if 'since' in settings:
        return
    settings['since'] = rules.HH_SINCE_DEFAULT.isoformat(timespec='seconds')
    vacancies = dict(settings.get('vacancies') or {})
    for vacancy_id in rules.HH_OFF_DEFAULT:
        vacancies.setdefault(vacancy_id, {'on': False})
    settings['vacancies'] = vacancies
    cursor.execute("""
        UPDATE hiring_integrations
           SET settings = %s::jsonb, last_error = NULL, updated_at = %s,
               state = CASE WHEN last_ok_at IS NULL THEN 'not_configured' ELSE state END
         WHERE code = 'hh'
    """, (json.dumps(settings, ensure_ascii=False), now))


def _merge_channels_into_sources(cursor, now):
    """Каналы — в источники (владелец 20.11.2026: «понятие Канал надо убрать и всё запихать в источник. То есть каналы
    надо убрать/объединить с тем, что есть в источниках, и добавить возможность выбрать цвет прямо в источниках»).

    Канал уходит в источник с тем же кодом (стартовые target, hh, kaspi — те же коды, что у источников), иначе — в
    источник откликов с тем же именем без учёта регистра, иначе становится новым источником откликов (выключенный —
    выключенным). Цвет канала становится цветом источника, если у источника своего ещё нет. Карточка с меткой получает
    источником канал: WhatsApp по рекламе с меткой «Таргет» — теперь «Таргет»; метка снимается. Путь, которым отклик
    пришёл (wa:… у WhatsApp, ссылка у площадок), остаётся в platform_ref.

    Новых меток код больше не ставит, поэтому каждый следующий старт находит только то, что во время выкладки успел
    пометить старый экземпляр, и доносит это по той же связи канал → источник. updated_at карточек не трогается:
    доска не перемешивается. Возвращает, сколько карточек с меткой перенесено в источник."""
    cursor.execute("SELECT id, code, name, color, is_active FROM hiring_channels WHERE source_id IS NULL ORDER BY position, id")
    for channel_id, code, name, color, is_active in cursor.fetchall():
        row = None
        if code:
            cursor.execute("SELECT id FROM hiring_sources WHERE code = %s", (code,))
            row = cursor.fetchone()
        if row is None:
            cursor.execute("SELECT id FROM hiring_sources WHERE kind = %s AND lower(name) = lower(%s) ORDER BY id LIMIT 1",
                           (rules.SOURCE_RESPONSES, name))
            row = cursor.fetchone()
        if row is None:
            own_code = 'channel_%d' % int(channel_id)
            cursor.execute("""
                INSERT INTO hiring_sources (code, name, kind, platform, is_active, position, created_at)
                VALUES (%s, %s, %s, NULL, %s, (SELECT COALESCE(MAX(position), 0) + 1 FROM hiring_sources), %s)
                ON CONFLICT (code) DO NOTHING
            """, (own_code, name, rules.SOURCE_RESPONSES, bool(is_active), now))
            cursor.execute("SELECT id FROM hiring_sources WHERE code = %s", (own_code,))
            row = cursor.fetchone()
        source_id = int(row[0])
        if color in rules.SOURCE_COLORS:
            cursor.execute("UPDATE hiring_sources SET color = %s WHERE id = %s AND color IS NULL", (color, source_id))
        cursor.execute("UPDATE hiring_channels SET source_id = %s WHERE id = %s", (source_id, int(channel_id)))
    cursor.execute("""
        UPDATE hiring_cards c SET source_id = ch.source_id, channel_id = NULL
          FROM hiring_channels ch
         WHERE c.channel_id = ch.id AND ch.source_id IS NOT NULL
    """)
    return cursor.rowcount
