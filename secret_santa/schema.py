"""Схема раздела «Тайный Санта». Идемпотентно: CREATE … IF NOT EXISTS.

Разворачивается при старте из Database._init_db через init_secret_santa_schema(cursor).

Решения, которые видны в DDL:

* **Всё живёт сезоном** (`season` — год декабря, rules.season_for). С 1 февраля
  начинается новый сезон: пустой, без отделов, пожеланий и пар. Прошлые
  сезоны не стираются — просто не читаются.

* **Отдел участвует — строка есть.** Выключили — строку удаляем: флаг
  `enabled = FALSE` хранил бы то же самое во второй форме.

* **Пара — по строке на дарящего.** PRIMARY KEY (season, giver_id): человек
  дарит один подарок за сезон. UNIQUE (season, department_id, receiver_id):
  у человека один Санта в отделе. Оба правила держит база, а не только код:
  даже два одновременных нажатия «Вытянуть имя» не дадут двух Сант одному
  человеку (жеребьёвку ещё и сериализует замок отдела, queries.draw).

* **Пожелание — по строке на человека в сезоне**, длину держит CHECK как
  последний рубеж за rules.WISH_MAX_LENGTH. Участник пишет его один раз
  (02.12.2026: «само пожелание потом не меняется»): запись — INSERT без
  перезаписи. Поменять его могут владелец портала, Руслан и Ару (07–08.12.2026) —
  тогда updated_by и updated_at: кто и когда; created_at прежний.

* **Сроки отдела — отдельной таблицей** (secret_santa_schedules), а не
  колонками участия: выключили отдел и включили обратно — даты главы на месте.
  Порядок дат держит CHECK. draw_notified_at — когда участникам ушло сообщение
  «жеребьёвка открыта» (одно на отдел: двигают день жеребьёвки — сбрасывается).

* **Соглашение — по строке на человека в сезоне** (secret_santa_agreements):
  когда принял условия и подпись пёрышком (JSON штрихов, rules.validate_signature).
  Вступил в игру = есть соглашение И пожелание: обе строки пишутся одной
  транзакцией (service.join).

* **Пара, заданная главой, — по строке на дарящего в отделе**
  (secret_santa_presets, владелец 04.12.2026): кому этот человек вытянет
  подарок. Не пара: пару пишет только жеребьёвка, когда человек тянет конверт.
  UNIQUE подопечного — одно имя не задать двоим. Порядок задания (set_at) —
  старшинство: если состав изменился и все пары разом уже не сложатся,
  уступает поздняя (rules.effective_presets).

* **Вступление после срока — по строке на человека в сезоне**
  (secret_santa_late_joins, владелец 07.12.2026: «у девочки не получилось во
  время присоединиться… сделай суперадминам возможность таким сотрудникам
  открывать доступ»): супер-админ открыл — человек может подписать условия и
  написать пожелание и после срока своего отдела. Строка привязана к отделу:
  перевели человека — разрешение старого отдела в новом не действует.

* **«Принёс подарок» — на самой паре** (gift_marked_at и gift_marked_by в
  secret_santa_pairs, владелец 07.12.2026: «руководитель сзов могла отмечать…
  принесли этот человек своему подопечному подарок»): отметка — о подарке
  именно этому подопечному. Человек вытянул другое имя (прежний подопечный
  ушёл) — строка пары новая, и отметки на ней нет.
"""

_NOW = "(CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')"

_STATEMENTS = [

    """
    CREATE TABLE IF NOT EXISTS secret_santa_departments (
        season         SMALLINT NOT NULL,
        department_id  INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        enabled_by     INTEGER REFERENCES users(id) ON DELETE SET NULL,
        enabled_at     TIMESTAMP NOT NULL DEFAULT %s,
        PRIMARY KEY (season, department_id)
    )
    """ % _NOW,

    """
    CREATE TABLE IF NOT EXISTS secret_santa_wishes (
        season      SMALLINT NOT NULL,
        user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        wish        TEXT NOT NULL CHECK (char_length(wish) BETWEEN 1 AND 600),
        created_at  TIMESTAMP NOT NULL DEFAULT %s,
        updated_at  TIMESTAMP NOT NULL DEFAULT %s,
        updated_by  INTEGER,
        PRIMARY KEY (season, user_id)
    )
    """ % (_NOW, _NOW),

    """
    CREATE TABLE IF NOT EXISTS secret_santa_pairs (
        season         SMALLINT NOT NULL,
        department_id  INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        giver_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        receiver_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        drawn_at       TIMESTAMP NOT NULL DEFAULT %s,
        PRIMARY KEY (season, giver_id),
        CONSTRAINT secret_santa_pairs_one_santa UNIQUE (season, department_id, receiver_id),
        CONSTRAINT secret_santa_pairs_not_self CHECK (giver_id <> receiver_id)
    )
    """ % _NOW,

    """
    CREATE TABLE IF NOT EXISTS secret_santa_schedules (
        season            SMALLINT NOT NULL,
        department_id     INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        wish_deadline     DATE NOT NULL,
        draw_from         DATE NOT NULL,
        gift_day          DATE NOT NULL,
        gift_limit        INTEGER,
        draw_time         TIME,
        gift_time         TIME,
        set_by            INTEGER REFERENCES users(id) ON DELETE SET NULL,
        set_at            TIMESTAMP NOT NULL DEFAULT %s,
        draw_notified_at  TIMESTAMP,
        PRIMARY KEY (season, department_id),
        CONSTRAINT secret_santa_schedules_order
            CHECK (wish_deadline <= draw_from AND draw_from <= gift_day),
        CONSTRAINT secret_santa_schedules_gift_limit
            CHECK (gift_limit IS NULL OR gift_limit BETWEEN 100 AND 10000000)
    )
    """ % _NOW,

    """
    CREATE TABLE IF NOT EXISTS secret_santa_agreements (
        season         SMALLINT NOT NULL,
        user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        department_id  INTEGER REFERENCES departments(id) ON DELETE SET NULL,
        accepted_at    TIMESTAMP NOT NULL DEFAULT %s,
        signature      TEXT NOT NULL CHECK (char_length(signature) BETWEEN 2 AND 60000),
        PRIMARY KEY (season, user_id)
    )
    """ % _NOW,

    """
    CREATE TABLE IF NOT EXISTS secret_santa_presets (
        season         SMALLINT NOT NULL,
        department_id  INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        giver_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        receiver_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        set_by         INTEGER REFERENCES users(id) ON DELETE SET NULL,
        set_at         TIMESTAMP NOT NULL DEFAULT %s,
        PRIMARY KEY (season, department_id, giver_id),
        CONSTRAINT secret_santa_presets_one_santa UNIQUE (season, department_id, receiver_id),
        CONSTRAINT secret_santa_presets_not_self CHECK (giver_id <> receiver_id)
    )
    """ % _NOW,

    """
    CREATE TABLE IF NOT EXISTS secret_santa_late_joins (
        season         SMALLINT NOT NULL,
        user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        department_id  INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        opened_by      INTEGER REFERENCES users(id) ON DELETE SET NULL,
        opened_at      TIMESTAMP NOT NULL DEFAULT %s,
        PRIMARY KEY (season, user_id)
    )
    """ % _NOW,

    "CREATE INDEX IF NOT EXISTS idx_secret_santa_pairs_department "
    "ON secret_santa_pairs(season, department_id)",
    "CREATE INDEX IF NOT EXISTS idx_secret_santa_pairs_receiver "
    "ON secret_santa_pairs(season, receiver_id)",

    # Колокол: строка «пора выбрать подопечного» — состояние, а не запись
    # (service.bell_item). Чтобы она гасла сразу, как человек вытянул имя, а не
    # при следующем фокусе окна, запись пары будит колокол дарящего; правка
    # сроков — сотрудников отдела (день жеребьёвки мог стать сегодняшним).
    # Тот же канал bell_events и тот же формат тычка, что у общих триггеров
    # колокола (db/schema.py::_init_bell_notify_schema_tx), но свой — раздел
    # разворачивается своим SAVEPOINT'ом и в общую функцию не лезет.
    """
    CREATE OR REPLACE FUNCTION secret_santa_bell_notify()
    RETURNS TRIGGER
    LANGUAGE plpgsql
    AS $$
    DECLARE
        targets INTEGER[] := ARRAY[]::INTEGER[];
    BEGIN
        IF TG_TABLE_NAME = 'secret_santa_pairs' THEN
            IF TG_OP = 'DELETE' THEN
                targets := ARRAY[OLD.giver_id];
            ELSE
                targets := ARRAY[NEW.giver_id];
            END IF;
        ELSIF TG_TABLE_NAME = 'secret_santa_schedules' THEN
            -- Состав игры отдела с запасом (точный — queries.roster_sql): глава,
            -- все, у кого отдел в карточке, и операторы его СВ. Лишний тычок
            -- колоколу безвреден — он лишь перечитает сводку.
            targets := ARRAY(
                SELECT u.id FROM users u WHERE u.department_id = NEW.department_id
                UNION
                SELECT d.head_user_id FROM departments d WHERE d.id = NEW.department_id
                UNION
                SELECT op.id FROM users op JOIN users sv ON sv.id = op.supervisor_id
                 WHERE sv.department_id = NEW.department_id
                   AND lower(sv.role) IN ('sv', 'supervisor'));
        END IF;
        targets := ARRAY(SELECT DISTINCT t FROM unnest(targets) AS t WHERE t IS NOT NULL);
        IF array_length(targets, 1) IS NOT NULL THEN
            PERFORM pg_notify('bell_events', json_build_object('u', targets)::text);
        END IF;
        RETURN NULL;
    EXCEPTION WHEN OTHERS THEN
        -- Тычок никогда не важнее записи: сломанный — это задержка колокола до
        -- обновления по фокусу, а упавший триггер откатил бы саму жеребьёвку.
        RETURN NULL;
    END;
    $$
    """,

    """
    DO $$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_trigger
                        WHERE tgname = 'trg_secret_santa_bell_pairs'
                          AND tgrelid = 'secret_santa_pairs'::regclass) THEN
            CREATE TRIGGER trg_secret_santa_bell_pairs
                AFTER INSERT OR DELETE ON secret_santa_pairs
                FOR EACH ROW EXECUTE FUNCTION secret_santa_bell_notify();
        END IF;
        -- Триггер до 08.12.2026 не следил за временем жеребьёвки и подарков —
        -- пересобирается один раз, когда в его колонках нет draw_time.
        IF EXISTS (SELECT 1 FROM pg_trigger t
                    WHERE t.tgname = 'trg_secret_santa_bell_schedules'
                      AND t.tgrelid = 'secret_santa_schedules'::regclass
                      AND NOT EXISTS (SELECT 1 FROM pg_attribute a
                                       WHERE a.attrelid = t.tgrelid AND a.attname = 'draw_time'
                                         AND a.attnum = ANY (t.tgattr::int2[]))) THEN
            DROP TRIGGER trg_secret_santa_bell_schedules ON secret_santa_schedules;
        END IF;
        IF NOT EXISTS (SELECT 1 FROM pg_trigger
                        WHERE tgname = 'trg_secret_santa_bell_schedules'
                          AND tgrelid = 'secret_santa_schedules'::regclass) THEN
            CREATE TRIGGER trg_secret_santa_bell_schedules
                AFTER INSERT OR UPDATE OF wish_deadline, draw_from, draw_time, gift_day, gift_time
                ON secret_santa_schedules
                FOR EACH ROW EXECUTE FUNCTION secret_santa_bell_notify();
        END IF;
    END
    $$
    """,
]

# Миграции по живой базе — после таблиц и перед индексами (порядок держит
# init_secret_santa_schema; у «Обращений» обратный порядок уронил прод 17.08.2026).
_MIGRATIONS = [
    # Сумма подарка (03.12.2026): у сроков, поставленных раньше, её нет — NULL,
    # и следующее сохранение сроков её потребует (rules.validate_schedule).
    "ALTER TABLE secret_santa_schedules ADD COLUMN IF NOT EXISTS gift_limit INTEGER",
    """
    DO $$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_constraint
                        WHERE conname = 'secret_santa_schedules_gift_limit'
                          AND conrelid = 'secret_santa_schedules'::regclass) THEN
            ALTER TABLE secret_santa_schedules ADD CONSTRAINT secret_santa_schedules_gift_limit
                CHECK (gift_limit IS NULL OR gift_limit BETWEEN 100 AND 10000000);
        END IF;
    END
    $$
    """,
    # Кто поменял пожелание участника (владелец портала, Руслан, Ару). NULL —
    # пожелание такое, как его написал сам участник. Без внешнего ключа на users:
    # колонка появляется на живой базе, а ключ взял бы на старте блокировку таблицы
    # пользователей — ту, на которой проверка входа на каждом запросе.
    "ALTER TABLE secret_santa_wishes ADD COLUMN IF NOT EXISTS updated_by INTEGER",
    # «Принёс подарок» (07.12.2026: руководитель СЗоВ отмечает в учёте): когда и кто
    # отметил; NULL — не отмечено. Без внешнего ключа на users — по той же причине,
    # что updated_by у пожеланий.
    "ALTER TABLE secret_santa_pairs ADD COLUMN IF NOT EXISTS gift_marked_at TIMESTAMP",
    "ALTER TABLE secret_santa_pairs ADD COLUMN IF NOT EXISTS gift_marked_by INTEGER",
    # Точное время начала жеребьёвки и вручения подарков (владелец 08.12.2026: «дату и
    # точное время нужно задавать, могут менять суперадмины»). NULL — с начала дня, как было.
    "ALTER TABLE secret_santa_schedules ADD COLUMN IF NOT EXISTS draw_time TIME",
    "ALTER TABLE secret_santa_schedules ADD COLUMN IF NOT EXISTS gift_time TIME",
    # Жеребьёвка в последний день приёма писем — с точным временем (08.12.2026): порядок
    # дат допускает тот же день. Прежнее строгое «<» пересобирается один раз.
    """
    DO $$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_constraint
                        WHERE conname = 'secret_santa_schedules_order'
                          AND conrelid = 'secret_santa_schedules'::regclass
                          AND pg_get_constraintdef(oid) LIKE '%wish_deadline <= draw_from%') THEN
            ALTER TABLE secret_santa_schedules DROP CONSTRAINT IF EXISTS secret_santa_schedules_order;
            ALTER TABLE secret_santa_schedules ADD CONSTRAINT secret_santa_schedules_order
                CHECK (wish_deadline <= draw_from AND draw_from <= gift_day);
        END IF;
    END
    $$
    """,
]


def _is_table(statement):
    return 'CREATE TABLE' in statement.upper()


# Развернулась ли схема в этом процессе. Нужна колоколу: его общий запрос
# «когда сводка изменится сама» берёт часть про день жеребьёвки только при
# развёрнутой схеме — иначе одна ненайденная таблица гасила бы будильник
# колокола у всех (без отдельного запроса к базе на каждый показ колокола).
_INSTALLED = False


def installed():
    return _INSTALLED


def init_secret_santa_schema(cursor):
    """Разворачивает схему. Курсор из _init_db, транзакцией правит вызывающий."""
    global _INSTALLED
    for statement in _STATEMENTS:
        if _is_table(statement):
            cursor.execute(statement)
    for statement in _MIGRATIONS:
        cursor.execute(statement)
    for statement in _STATEMENTS:
        if not _is_table(statement):
            cursor.execute(statement)
    _INSTALLED = True


def schema_is_ready(cursor):
    """Развёрнута ли схема: отличает «раздел ещё не поднялся» от «пусто».

    Спрашивает последнюю по порядку таблицу: разворот идёт одним SAVEPOINT,
    так что есть она — есть и остальные. Имя без схемы — по search_path: в
    бою это public, а тест на настоящем Postgres живёт в своей схеме.
    """
    cursor.execute("SELECT to_regclass('secret_santa_late_joins') IS NOT NULL")
    row = cursor.fetchone()
    return bool(row and row[0])
