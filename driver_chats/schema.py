"""Схема раздела «Чаты водителей». Таблицы dch_events, dch_message_cache,
dch_search_grants и dch_syntony_notes.

Идемпотентно: CREATE TABLE / INDEX IF NOT EXISTS. Разворачивается один раз при
старте из Database._init_db через init_driver_chats_schema(cursor).

Ключевые решения, которые видны в DDL:

* **Журнал — одна таблица с видом события, а не три.** Постановка просит видеть
  «кто берёт скрины и кто нажимает «Передан» и в какой чат он был направлен».
  Это одна лента действий одного человека по одному водителю: искал -> открыл
  -> передал. Разложенная по трём таблицам, она собиралась бы обратно
  UNION-ом на каждом открытии журнала и на каждой выгрузке.

* **Данные пользователя — снимок.** Рядом с `user_id` лежат `user_name`,
  `user_role`, `department_id`. Журнал отвечает на вопрос «кто это сделал
  ТОГДА»: человек меняет отдел, увольняется, роль ему заменяют назначением
  главой. Тот же приём, что у `wiki_article_views_log` со снимком отдела и
  должности.

* **Адрес чата — `client_id` + `channel_id`**, рядом справочно лежат
  `dialog_id` и `request_id`. Постановка требует знать, «в какой чат он был
  направлен», а у Chat2Desk это разные ключи: клиент (водитель), канал
  (таксопарк), диалог (переписка) и заявка (обращение внутри переписки). После
  склейки «один чат = один парк» (04.09.2026) адресом стал именно канал:
  у события «открыл переписку» одного обращения больше нет, их внутри
  несколько, поэтому `request_id` там остаётся пустым. У «передал» он есть, но
  приходит от вендора — это обращение, куда реально легла заметка, и по нему
  запись сходится с метриками чат-менеджера в c2d_requests.

* **CHECK на вид события намеренно НЕ ставим.** Новый вид (скажем, «скопировал
  текст») не должен требовать миграции живой базы; неизвестный вид журнал
  показывает нейтральной строкой. То же решение, что у parcels.EVENT_KINDS.

* **Кеш переписки — своя таблица, а не c2d_chat_snapshots.** У той UNIQUE по
  request_id и upsert, ПЕРЕЗАПИСЫВАЮЩИЙ messages (database.py: ON CONFLICT
  (request_id) DO UPDATE SET messages = EXCLUDED.messages). На тех сообщениях
  держатся цитаты супервайзера в уже выставленных оценках: открытие чата
  оператором затёрло бы снимок, по которому оценивали чат-менеджера, и
  подсветка цитат поехала бы. Раздел не имеет права трогать чужие данные ради
  своего кеша.

* **Индекс по хвосту телефона стоит на ЧУЖОЙ таблице `c2d_requests`.** Раздел
  ищет водителя по последним девяти цифрам номера — иначе иностранный номер,
  названный без кода страны, не находится ничем. Индекс лежит здесь, рядом с
  тем единственным запросом, ради которого нужен, а не в общем блоке монолита.

* **Телефон хранится нормализованным.** В c2d_requests он лежит как пришёл от
  вендора (11, 12, 14, 15 и даже 31 знак), и поиск по нему без приведения молча
  ничего не находит у части водителей. Нормализуем на входе — и в журнале, и в
  кеше лежит один формат, по которому потом строится выгрузка.
"""

_NOW = "(CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')"

# Виды событий журнала. Порядок = порядок жизни: искал -> открыл -> передал.
# Последний — действие «СВ и выше» во вкладке «Настройки» (27.10.2026): кто кому
# и сколько поисков добавил сверх лимита. Без него в журнале было бы «43 поиска
# при лимите 40» без объяснения, а строка добавки за день хранит только
# последнего, кто её менял.
EVENT_KINDS = ('search', 'open', 'handoff', 'extra_searches')

# Сколько держим журнал. Год: вопрос «кто вынес переписку» задают постфактум и
# редко, а объём копеечный (строка на действие).
EVENTS_RETENTION_DAYS = 365

# Сколько живёт кеш переписки. Двое суток — ровно окно, которое показывает
# раздел: держать дольше незачем, а короче — значит ходить в API повторно за
# тем же самым.
CACHE_RETENTION_DAYS = 2


DDL = (
    # ── Журнал действий ──────────────────────────────────────────────────────
    """
    CREATE TABLE IF NOT EXISTS dch_events (
        id              BIGSERIAL PRIMARY KEY,
        kind            TEXT NOT NULL,
        user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        user_name       TEXT,
        user_role       TEXT,
        department_id   INTEGER,
        phone           TEXT,
        client_id       BIGINT,
        dialog_id       BIGINT,
        request_id      BIGINT,
        channel_name    TEXT,
        comment_text    TEXT,
        c2d_message_id  BIGINT,
        messages_count  INTEGER,
        ip_address      TEXT,
        user_agent      TEXT,
        created_at      TIMESTAMP NOT NULL DEFAULT {now}
    )
    """.format(now=_NOW),
    # Журнал читают двумя способами: лентой за период (главный экран и выгрузка)
    # и «что делал этот человек». Второй индекс нужен, потому что супервайзер
    # приходит в журнал с конкретным вопросом про конкретного оператора.
    "CREATE INDEX IF NOT EXISTS idx_dch_events_created ON dch_events (created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_dch_events_user ON dch_events (user_id, created_at DESC)",
    # Третий разрез — «кто трогал чаты этого водителя». Спрашивают, когда
    # водитель жалуется на утечку переписки.
    "CREATE INDEX IF NOT EXISTS idx_dch_events_phone ON dch_events (phone, created_at DESC)",
    # Канал (таксопарк) добавлен 04.09.2026 вместе со склейкой чатов «один чат =
    # один парк»: именно он стал настоящим адресом чата, а `request_id` у
    # события «открыл переписку» смысл потерял — обращений внутри чата
    # несколько. Отдельным ALTER, а не колонкой в CREATE TABLE: таблица уже
    # живёт на проде, и `CREATE TABLE IF NOT EXISTS` её не тронет.
    "ALTER TABLE dch_events ADD COLUMN IF NOT EXISTS channel_id BIGINT",
    # Источник переписки (25.11.2026): чаты СЗоВ переехали из Chat2Desk в Syntony, а у Syntony
    # канал и диалог — GUID строкой, в BIGINT-колонки Chat2Desk они не ложатся. Пусто в source —
    # строка эпохи Chat2Desk. По этим полям отметка «Передан» и встаёт в ленту своего чата:
    # в сам Syntony она не уходит (driver_chats/syntony.py).
    "ALTER TABLE dch_events ADD COLUMN IF NOT EXISTS source TEXT",
    "ALTER TABLE dch_events ADD COLUMN IF NOT EXISTS syntony_channel_id TEXT",
    "ALTER TABLE dch_events ADD COLUMN IF NOT EXISTS syntony_conversation_id TEXT",

    # ── «Передан» в сам чат Syntony (09.12.2026) ─────────────────────────────
    #
    # С 09.12.2026 отметка «Передан» на Syntony уходит и в чат — внутренним комментарием
    # (метод Syntony POST /v1/notes, driver_chats/syntony_notes.py). Строка на отметку журнала —
    # и очередь отправки, и её итог. Своя таблица, а не колонки журнала: отправка есть только у
    # «Передан», а журнал — лента всех действий; поток доставки спрашивает ждущие частичным
    # индексом, не читая журнал. Текст, автор и адрес чата — в строке журнала, здесь не дублируются.
    #
    # idempotency_key — ключ повтора у Syntony: повтор той же отправки вернёт тот же комментарий,
    # второго не будет. Случайный, а не номер строки журнала: у стенда своя база с теми же
    # номерами, и его «dch-41» Syntony вернула бы комментарием прода как дубль.
    # state: pending (ждёт отправки) | delivered | failed; result — код последней попытки.
    """
    CREATE TABLE IF NOT EXISTS dch_syntony_notes (
        event_id         BIGINT PRIMARY KEY REFERENCES dch_events(id) ON DELETE CASCADE,
        idempotency_key  TEXT NOT NULL,
        state            TEXT NOT NULL DEFAULT 'pending',
        result           TEXT,
        note_id          TEXT,
        attempts         INTEGER NOT NULL DEFAULT 0,
        next_attempt_at  TIMESTAMPTZ,
        settled_at       TIMESTAMPTZ,
        created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_dch_syntony_notes_pending "
    "ON dch_syntony_notes (next_attempt_at) WHERE state = 'pending'",

    # ── Кеш переписки ────────────────────────────────────────────────────────
    #
    # Ключ — клиент Chat2Desk, а не телефон: телефон у водителя может смениться,
    # а переписка остаётся у того же клиента. Одна строка на клиента: окно всегда
    # одно и то же (последние двое суток), держать несколько срезов незачем.
    """
    CREATE TABLE IF NOT EXISTS dch_message_cache (
        client_id       BIGINT PRIMARY KEY,
        phone           TEXT,
        messages        JSONB NOT NULL,
        messages_count  INTEGER NOT NULL DEFAULT 0,
        window_from     DATE,
        window_to       DATE,
        fetched_at      TIMESTAMP NOT NULL DEFAULT {now}
    )
    """.format(now=_NOW),
    "CREATE INDEX IF NOT EXISTS idx_dch_cache_fetched ON dch_message_cache (fetched_at)",
    # Второй разрез — «какой клиент за этим номером». Ключ таблицы — клиент, а
    # спрашивают её телефоном: раздел начинается с номера, и без этого индекса
    # поиск клиента уходил к вендору перебирать записи номера (до трёх вызовов)
    # для всякого, кто написал впервые сегодня, — ночной синк c2d_requests его
    # ещё не видел.
    "CREATE INDEX IF NOT EXISTS idx_dch_cache_phone ON dch_message_cache (phone)",

    # ── Поиски сверх лимита на сегодня ───────────────────────────────────────
    #
    # «СВ и выше» добавляют оператору до пяти поисков сверх суточного лимита —
    # только на сегодня (владелец 27.10.2026). Строка — человек × сутки по
    # Алматы, поэтому завтра лимит снова обычный сам собой: ни ночной джобы,
    # которая обнуляла бы вчерашнее, ни «забыли снять» здесь не бывает.
    #
    # Число в строке — сколько добавлено ВСЕГО на этот день, а не прибавка
    # одного нажатия: степпер шлёт итог, и повтор того же запроса ничего не
    # удваивает. Кто менял последним — снимком имени, как в журнале: вопрос
    # «кто добавил» задают про тот день, а не про сегодняшний состав отдела.
    #
    # CHECK на потолок не ставим — та же причина, что у вида события в журнале:
    # «пять» назвал владелец, и поднять число не должно стоить миграции живой
    # базы. Потолок держит сервер (routes.MAX_EXTRA_SEARCHES).
    """
    CREATE TABLE IF NOT EXISTS dch_search_grants (
        user_id          INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        day              DATE NOT NULL,
        extra            INTEGER NOT NULL DEFAULT 0,
        granted_by       INTEGER REFERENCES users(id) ON DELETE SET NULL,
        granted_by_name  TEXT,
        updated_at       TIMESTAMP NOT NULL DEFAULT {now},
        PRIMARY KEY (user_id, day)
    )
    """.format(now=_NOW),
    # Ключ начинается с человека — под вопрос «сколько добавлено ему сегодня»
    # на каждом поиске. «Настройки» и ночная чистка спрашивают по дню.
    "CREATE INDEX IF NOT EXISTS idx_dch_search_grants_day ON dch_search_grants (day)",

    # ── Хвост номера в чужой таблице ─────────────────────────────────────────
    #
    # Индекс по ВЫРАЖЕНИЮ на c2d_requests — единственная строка схемы раздела,
    # которая трогает не свою таблицу. Так сделано осознанно: нужен он ровно
    # одному запросу — поиску водителя по последним девяти цифрам номера
    # (queries.local_client_by_tail), без которого иностранный номер, названный
    # без кода страны, не находится вовсе. Держать его здесь, рядом с этим
    # запросом, честнее, чем прятать в общий блок c2d_requests монолита, где
    # никто не свяжет его с разделом.
    #
    # Выражение обязано СЛОВО В СЛОВО совпадать с тем, что в запросе, иначе
    # планировщик индекс не возьмёт. Обе функции IMMUTABLE, поэтому индекс по
    # ним строится.
    #
    # Цена: 86 тыс. строк, один b-tree; выигрыш — 0,2 с полного прохода на
    # каждом поиске, который не нашёлся точным совпадением. Синк метрик пишет в
    # таблицу раз в сутки, так что замедление вставки здесь роли не играет.
    r"""
    CREATE INDEX IF NOT EXISTS idx_c2d_requests_phone_tail
    ON c2d_requests (right(regexp_replace(client_phone, '\D', '', 'g'), 9))
    """,

    # Тот же хвост по assigned_phone — номеру водителя, который пришёл в WhatsApp
    # идентификатором вместо номера (с 02.09.2026, каждое шестое обращение
    # «Ноль такси»). Запрос по хвосту ищет в обеих колонках, и без второго
    # индекса его половина по assigned_phone шла бы полным проходом. Колонку
    # добавляет блок c2d_requests в database.py — он выполняется раньше схемы
    # раздела в том же _init_db.
    r"""
    CREATE INDEX IF NOT EXISTS idx_c2d_requests_assigned_phone_tail
    ON c2d_requests (right(regexp_replace(assigned_phone, '\D', '', 'g'), 9))
    """,
)


def init_driver_chats_schema(cursor):
    """Разворачивает схему раздела. Вызывается из Database._init_db."""
    for statement in DDL:
        cursor.execute(statement)


CLEANUP_SQL = (
    f"DELETE FROM dch_events "
    f"WHERE created_at < {_NOW} - make_interval(days => %(days)s)",
    f"DELETE FROM dch_message_cache "
    f"WHERE fetched_at < {_NOW} - make_interval(days => %(days)s)",
    # Добавленные поиски живут столько же, сколько журнал: «почему у него
    # сорок три поиска при лимите сорок» спрашивают по журналу, и ответ должен
    # лежать рядом с ним.
    f"DELETE FROM dch_search_grants "
    f"WHERE day < ({_NOW})::date - %(days)s",
)


def cleanup(cursor, events_days=EVENTS_RETENTION_DAYS, cache_days=CACHE_RETENTION_DAYS):
    """Ежедневная чистка журнала, кеша и добавленных поисков. Зовётся из
    database.py.

    Возвращает, сколько строк удалено — чтобы джоба писала это в лог, а не
    молчала (по молчанию ретеншна не отличить «нечего чистить» от «джоба не
    запускалась»).
    """
    cursor.execute(CLEANUP_SQL[0], {'days': int(events_days)})
    removed_events = cursor.rowcount or 0
    cursor.execute(CLEANUP_SQL[1], {'days': int(cache_days)})
    removed_cache = cursor.rowcount or 0
    cursor.execute(CLEANUP_SQL[2], {'days': int(events_days)})
    removed_grants = cursor.rowcount or 0
    return {'events': removed_events, 'cache': removed_cache, 'grants': removed_grants}
