"""Схема раздела «Провайдер ЭДО». Все таблицы с префиксом fleet_edm_.

Идемпотентно (CREATE TABLE/INDEX IF NOT EXISTS), вызывается один раз при старте
из Database._init_db через init_fleet_edm_schema(cursor) — как init_crm_schema и
init_oktell_guard_schema.

Модель:

    fleet_edm_jobs       карточка выгрузки: кто, когда, сколько строк, прогресс,
                         итоговая статистика, ошибка.
    fleet_edm_job_files  тела файлов (исходник и результат) — отдельной таблицей.
    fleet_edm_job_rows   контрольная точка обхода: что уже найдено по строкам.
    fleet_edm_session    сессия кабинета Fleet: куки живого логина. Одна строка.

Почему у выгрузки есть контрольная точка. Обход занимает минуты, а приложение
живёт на Render, где каждый пуш в main — перезапуск процесса: 21.08.2026 деплоев
было 61, медиана промежутка между ними 10 минут, каждый четвёртый промежуток
короче шести минут. Выгрузка на 15 тысяч строк в такой промежуток не укладывается
почти никогда, и без контрольной точки она честно начиналась бы заново после
каждого деплоя — то есть не заканчивалась бы вовсе. Поэтому найденное пишется в
базу по ходу дела, а следующий процесс подхватывает работу с того же места.

Почему файлы отдельной таблицей. Список выгрузок читается при каждом входе в
раздел, а файл нужен только когда его скачивают. Держать рядом означало бы
таскать десятки мегабайт BYTEA в каждом запросе списка — та же причина, по
которой в «Боте опозданий» разведены glb_reports и glb_report_files.

Почему файлы в базе, а не в GCS. Диск на Render эфемерный, это отпадает сразу.
GCS подошёл бы, но здесь файл читает ровно один человек ровно один раз, объёмы
единицы мегабайт, и в отличие от exe агента раздача не идёт на сотню машин.
Зато в базе есть ретеншн и права, а лишний бакет — лишняя настройка окружения.

Про куки в fleet_edm_session. Это по сути пароль от кабинета: полный доступ ко
всем 86 диспетчерским от имени сотрудника. Поэтому: значение НИКОГДА не уходит
наружу через API (ручка отдаёт только метаданные — аккаунт, дату обновления,
жива ли сессия), в логи не пишется, а обновлять её может только глобальный админ
(fleet_edm.access.can_manage_session). Шифровать в базе не стали: ключ лежал бы в
том же окружении, что и приложение, читающее эту же базу, — защита от того, кто
и так внутри, получилась бы декоративной. Настоящая граница здесь — доступ к
самой базе.

Ретеншн: тела файлов подчищаются fleet_edm_cleanup() (по умолчанию 60 дней, как
у отчётов «Бота опозданий»), карточки остаются — по ним видно историю выгрузок.
"""

FLEET_EDM_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS fleet_edm_jobs (
    id                BIGSERIAL PRIMARY KEY,
    created_by        INTEGER,
    created_by_name   TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    started_at        TIMESTAMPTZ,
    finished_at       TIMESTAMPTZ,
    status            TEXT NOT NULL DEFAULT 'running'
                      CHECK (status IN ('running', 'done', 'error')),
    source_name       TEXT,
    source_size       INTEGER,
    rows_total        INTEGER NOT NULL DEFAULT 0,
    rows_resolved     INTEGER NOT NULL DEFAULT 0,
    rows_failed       INTEGER NOT NULL DEFAULT 0,
    requests_count    INTEGER NOT NULL DEFAULT 0,
    progress_percent  INTEGER NOT NULL DEFAULT 0,
    progress_note     TEXT,
    duration_ms       INTEGER,
    error             TEXT,
    error_code        TEXT,
    stats             JSONB,
    file_name         TEXT,
    file_size         INTEGER
);
CREATE INDEX IF NOT EXISTS idx_fleet_edm_jobs_created ON fleet_edm_jobs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_fleet_edm_jobs_status ON fleet_edm_jobs(status);

-- Когда карточка последний раз подавала признаки жизни. Не то же самое, что
-- started_at: выгрузка живёт в памяти инстанса, и деплой посреди работы убивает
-- поток молча. По времени старта такую карточку не отличить от честно идущей
-- долгой выгрузки, а по «давно ничего не писала» — отличить сразу.
ALTER TABLE fleet_edm_jobs ADD COLUMN IF NOT EXISTS progress_at TIMESTAMPTZ;

-- Чей это поток. Процесс получает свой идентификатор при старте, и запись «идёт»
-- с ЧУЖИМ идентификатором после перезапуска означает ровно одно: тот процесс
-- мёртв, работу нужно подхватить. Без этого поля «идёт» и «мёртвая» отличались
-- только молчанием — приходилось ждать десять минут, чтобы поверить в смерть.
ALTER TABLE fleet_edm_jobs ADD COLUMN IF NOT EXISTS owner_instance TEXT;

-- Сколько раз выгрузку подхватывали. Деплои у нас идут пачками (21.08.2026 их
-- было 61 за сутки, медиана промежутка 10 минут), поэтому одну выгрузку могут
-- подхватить несколько раз — это норма. Но если попыток стало неприлично много,
-- значит дело не в деплоях, и карточку надо честно закрыть ошибкой.
ALTER TABLE fleet_edm_jobs ADD COLUMN IF NOT EXISTS attempts INTEGER NOT NULL DEFAULT 1;

-- Залипание — это попытки, умершие БЫСТРО, подряд (stalls), а не все подхваты
-- (attempts). 27.11.2026: выгрузка №65 на 244 616 строк — это ~37 тысяч карточек,
-- сутки с лишним работы одной учёткой, а 26.11 её подхватили 12 раз за 7,5 часа
-- выкладками прода, и каждая попытка честно работала до своей выкладки. Порог в
-- сорок подхватов закрыл бы такую выгрузку «слишком много перезапусков» посреди
-- работы. Попытка, прожившая дольше orphan_jobs(long_attempt_seconds), счёт
-- залипания обнуляет; attempt_started_at — начало текущей попытки.
ALTER TABLE fleet_edm_jobs ADD COLUMN IF NOT EXISTS stalls INTEGER NOT NULL DEFAULT 0;
ALTER TABLE fleet_edm_jobs ADD COLUMN IF NOT EXISTS attempt_started_at TIMESTAMPTZ;

-- Докуда дошёл обход: пройденные раунды и признак «перебор парков закончен».
-- Строки результата лежат отдельной таблицей, а здесь — только этапы.
ALTER TABLE fleet_edm_jobs ADD COLUMN IF NOT EXISTS checkpoint JSONB;

-- Найденное по строкам — чтобы продолжать, а не начинать заново.
--
-- Почему таблицей, а не одним JSONB в карточке. Обход пишет контрольную точку
-- каждые пару секунд, а на большом файле это 15 тысяч записей: переписывать
-- целиком мегабайтный JSONB сотни раз за прогон означало бы гонять по проводу
-- гигабайты. Здесь же долетают только новые строки.
--
-- payload NULL — это «парк нашли, провайдера ещё нет»: перебор диспетчерских
-- (86 запросов) обидно терять отдельно от результата.
CREATE TABLE IF NOT EXISTS fleet_edm_job_rows (
    job_id        BIGINT NOT NULL REFERENCES fleet_edm_jobs(id) ON DELETE CASCADE,
    contractor_id TEXT   NOT NULL,
    park_id       TEXT,
    payload       JSONB,
    PRIMARY KEY (job_id, contractor_id)
);

-- kind: 'source' — то, что загрузил человек, 'result' — то, что собрал робот.
-- Исходник храним, чтобы выгрузку можно было повторить, не прося файл заново.
CREATE TABLE IF NOT EXISTS fleet_edm_job_files (
    job_id    BIGINT NOT NULL REFERENCES fleet_edm_jobs(id) ON DELETE CASCADE,
    kind      TEXT   NOT NULL CHECK (kind IN ('source', 'result')),
    file_name TEXT,
    content   BYTEA  NOT NULL,
    PRIMARY KEY (job_id, kind)
);

-- ПОДТВЕРЖДЁННЫЕ КАРТОЧКОЙ ПРОВАЙДЕРЫ — ОБЩИЕ ДЛЯ ВСЕХ ВЫГРУЗОК.
--
-- Зачем. Фильтр списка кабинета врёт про часть людей: измерено 01.09.2026, у
-- водителя 273a5c22… карточка говорит «Sapar», а фильтр находит его только под
-- «Бумажным документооборотом», и держит там с 24.08.2026 во всех девяти
-- выгрузках. Единственный источник правды — карточка, а она стоит ОДИН запрос на
-- человека, пачкой кабинет её не отдаёт. На файле в 15 738 строк это 13 220
-- запросов и до 97 минут против нынешних 1 245 запросов и пяти минут.
--
-- Почему кеш решает задачу, а не просто её прячет. Люди в файлах повторяются
-- почти полностью: за 25 выгрузок набралось 17 582 уникальных водителя, а в
-- выгрузке №32 (8 912 строк) НОВЫХ относительно предыдущих двадцати четырёх — НИ
-- ОДНОГО. Значит цену подтверждения платит первый прогон, а следующие спрашивают
-- только новых и просроченных. Без этого раздел стал бы неработоспособен: он
-- запускается по нескольку раз в день (31.08.2026 — четыре выгрузки), а
-- has_running_job блокирует остальные на всё время прогона.
--
-- checked_at — не украшение, а срок годности: провайдера меняют, и за 12 дней
-- истории список зафиксировал 1 774 перехода с «бумажного» на реального. Строку
-- старше срока спрашиваем заново.
CREATE TABLE IF NOT EXISTS fleet_edm_card_providers (
    contractor_id TEXT PRIMARY KEY,
    park_id       TEXT,
    provider_name TEXT NOT NULL,
    checked_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS fleet_edm_card_providers_checked_idx
    ON fleet_edm_card_providers (checked_at);

-- Дата смены провайдера из той же карточки (IC-371, 10.12.2026, client.CARD_PROVIDER_CHANGED_AT).
-- changed_at_read — «дату из карточки читали», и пустая дата при нём — ответ («в карточке
-- даты нет»). Записи до выкладки его не имеют: кеш такие не отдаёт, и карточку спрашивают
-- заново — иначе первая же выгрузка после выкладки подтвердила бы большую часть строк
-- вчерашним кешем, и колонка даты в файле осталась бы пустой.
ALTER TABLE fleet_edm_card_providers ADD COLUMN IF NOT EXISTS provider_changed_at DATE;
ALTER TABLE fleet_edm_card_providers
    ADD COLUMN IF NOT EXISTS changed_at_read BOOLEAN NOT NULL DEFAULT FALSE;

-- Кем водитель был до нынешнего провайдера: имя, которое стояло здесь, когда карточка назвала другое
-- (queries.save_card_providers). Нужен ручке «ЭДО водителя» (driver_edo, 15.12.2026): документы за месяцы до
-- перехода подписывают у прежнего провайдера, а карточка Fleet его не называет.
ALTER TABLE fleet_edm_card_providers ADD COLUMN IF NOT EXISTS previous_provider_name TEXT;

CREATE TABLE IF NOT EXISTS fleet_edm_session (
    id           INTEGER PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    cookies      TEXT NOT NULL,
    user_agent   TEXT,
    account      TEXT,
    parks_count  INTEGER,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_by   INTEGER,
    last_ok_at   TIMESTAMPTZ,
    last_error   TEXT
);

-- Дополнительные учётки кабинета — только ради скорости карточек (27.11.2026).
-- Лимит карточек водителя — у учётки, ~22 в минуту (28.10.2026), и выгрузка №65 на
-- 244 616 строк — это ~37 тысяч карточек, сутки с лишним одной учёткой. Каждая
-- учётка здесь — ещё свои ~22 в минуту (engine.CardPool). Ключ — логин учётки:
-- повторный вход той же учёткой заменяет куки, а не плодит строки.
CREATE TABLE IF NOT EXISTS fleet_edm_extra_sessions (
    account      TEXT PRIMARY KEY,
    cookies      TEXT NOT NULL,
    user_agent   TEXT,
    parks_count  INTEGER,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_by   INTEGER,
    last_ok_at   TIMESTAMPTZ,
    last_error   TEXT
);
"""


def init_fleet_edm_schema(cursor):
    """Создаёт таблицы раздела. Курсор приходит снаружи: инициализация схемы идёт
    одной транзакцией со всеми остальными разделами."""
    cursor.execute(FLEET_EDM_SCHEMA_SQL)
