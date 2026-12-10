"""Схема HR-процесса (очередь 1 ТЗ). Идемпотентна: применяется на старте своим SAVEPOINT'ом после
«Воронки найма» (db/schema.py: _init_hr_process_schema_tx) — столбцы вакансий и плана найма, на которые
опирается процесс, заводит hiring/schema.py.

Таблицы:
    hrp_requests         заявка на найм (ТЗ 3.3): рост — руководитель, замещение — система (очередь 3)
    hrp_request_events   журнал заявки (ТЗ 8.2): кто, когда, что сделал, «было → стало»
    hrp_fte              штатные единицы (ТЗ 3.2): появляются из утверждённой заявки
    hrp_routes           маршрут согласования роста: отдел → согласующий (ТЗ 5.1)
    hrp_settings         настройки процесса: SLA по типу персонала, сроки, согласующие по умолчанию
    hrp_files            файлы заявок: итоговый файл мониторинга ЗП (ФТ-41)
    hrp_internal_closures  FTE, закрытые внутренним ресурсом или бывшим сотрудником (ФТ-47)
    hrp_plan_subtasks    подзадачи месячной задачи: поиск, собеседования, оффер (ФТ-8)

Решения, которые видны в DDL:

* **Журнал не правится и не удаляется** (ТЗ 8.2 «неизменяемый журнал») — триггер базы, как у
  «Основных средств»: UPDATE, DELETE и TRUNCATE по hrp_request_events падают. Имя действующего —
  снимком рядом с id.
* **Внешних ключей на users нет** — как во всей «Воронке найма»: схема применяется на каждом старте
  пода, а REFERENCES users при первом создании берёт блокировку users (разбор «Кадров», 26.11.2026).
* **Сущности не удаляются** (ТЗ 8.2): заявка уходит в «Отменена» или «Закрыта», ручки удаления нет.
* **Согласующие — данные, не код** (ТЗ 2: «права хранятся в настройках ролей»): маршрут и согласующие
  по умолчанию правит HR в «Настройках» воронки. Начальные значения ТЗ (Сауле — учредитель, директор по
  развитию — IT и маркетинг) засеваются один раз, если такие учётки есть; дальше их не трогаем.
"""

import json
import logging

from . import rules

log = logging.getLogger(__name__)

_NOW = "(CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')"

# Начальные согласующие из ТЗ 5.1 (id учёток портала — как в payments/access.py: 214 — учредитель,
# 242 — директор по развитию). Засеваются только при первом старте и только если учётка работает.
SEED_FOUNDER_ID = 214
SEED_DEVELOPMENT_DIRECTOR_ID = 242
# «Коммерческий, IT, маркетинг — директор по развитию»: IT и маркетинг названы в ТЗ прямо; какие отделы
# портала входят в «коммерческий департамент», решает HR в настройках.
SEED_DEVELOPMENT_DEPARTMENTS = ('it', 'marketing')

_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS hrp_requests (
        id                     SERIAL PRIMARY KEY,
        reason                 VARCHAR(16) NOT NULL,
        status                 VARCHAR(16) NOT NULL,
        approval_step          VARCHAR(16),
        staff_type             VARCHAR(16),
        company_id             INTEGER,
        department_id          INTEGER,
        vacancy_id             INTEGER,
        city                   VARCHAR(80),
        subdivision            VARCHAR(200),
        manager_id             INTEGER,
        fte_count              INTEGER,
        desired_start          DATE,
        contract_type          VARCHAR(16),
        salary                 NUMERIC(12,2),
        salary_min             NUMERIC(12,2),
        salary_max             NUMERIC(12,2),
        variable_part          TEXT,
        motivation             TEXT,
        schedule               VARCHAR(200),
        work_format            VARCHAR(16),
        work_address           TEXT,
        probation              BOOLEAN,
        probation_days         INTEGER,
        probation_terms        TEXT,
        benefits               TEXT,
        individual_conditions  BOOLEAN NOT NULL DEFAULT FALSE,
        portrait               JSONB NOT NULL DEFAULT '{}'::jsonb,
        selection              JSONB NOT NULL DEFAULT '{}'::jsonb,
        observer_ids           INTEGER[] NOT NULL DEFAULT '{}',
        replaced_user_id       INTEGER,
        replaced_until         DATE,
        search_before_leave    BOOLEAN,
        same_conditions        BOOLEAN,
        source_kind            VARCHAR(16),
        source_id              INTEGER,
        monitoring_hr_id       INTEGER,
        monitoring_due         DATE,
        monitoring_min         NUMERIC(12,2),
        monitoring_max         NUMERIC(12,2),
        monitoring_comment     TEXT,
        monitoring_file_id     INTEGER,
        monitoring_done_at     TIMESTAMP,
        step_approvers         JSONB NOT NULL DEFAULT '{}'::jsonb,
        sla_days               INTEGER,
        plan_date              DATE,
        plan_month             DATE,
        plan_id                INTEGER,
        created_by             INTEGER NOT NULL,
        created_at             TIMESTAMP NOT NULL DEFAULT %(now)s,
        updated_at             TIMESTAMP NOT NULL DEFAULT %(now)s,
        submitted_at           TIMESTAMP,
        approved_at            TIMESTAMP,
        in_work_at             TIMESTAMP,
        closed_at              TIMESTAMP,
        cancelled_at           TIMESTAMP,
        cancelled_by           INTEGER,
        cancel_reason          TEXT,
        cancelled_from         VARCHAR(16)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hrp_requests_status ON hrp_requests (status, approval_step)",
    "CREATE INDEX IF NOT EXISTS idx_hrp_requests_department ON hrp_requests (department_id)",
    "CREATE INDEX IF NOT EXISTS idx_hrp_requests_created_by ON hrp_requests (created_by)",
    "CREATE INDEX IF NOT EXISTS idx_hrp_requests_plan ON hrp_requests (plan_id) WHERE plan_id IS NOT NULL",

    """
    CREATE TABLE IF NOT EXISTS hrp_request_events (
        id            SERIAL PRIMARY KEY,
        request_id    INTEGER NOT NULL,
        kind          VARCHAR(32) NOT NULL,
        actor_id      INTEGER,
        actor_name    VARCHAR(200),
        comment       TEXT,
        payload       JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at    TIMESTAMP NOT NULL DEFAULT %(now)s
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hrp_request_events_request ON hrp_request_events (request_id, id)",

    """
    CREATE TABLE IF NOT EXISTS hrp_fte (
        id                SERIAL PRIMARY KEY,
        request_id        INTEGER,
        vacancy_id        INTEGER,
        department_id     INTEGER,
        company_id        INTEGER,
        city              VARCHAR(80),
        status            VARCHAR(16) NOT NULL,
        employee_user_id  INTEGER,
        created_at        TIMESTAMP NOT NULL DEFAULT %(now)s,
        status_at         TIMESTAMP NOT NULL DEFAULT %(now)s
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hrp_fte_request ON hrp_fte (request_id)",
    "CREATE INDEX IF NOT EXISTS idx_hrp_fte_department ON hrp_fte (department_id, status)",

    """
    CREATE TABLE IF NOT EXISTS hrp_routes (
        department_id  INTEGER PRIMARY KEY,
        approver_id    INTEGER,
        updated_by     INTEGER,
        updated_at     TIMESTAMP NOT NULL DEFAULT %(now)s
    )
    """,

    """
    CREATE TABLE IF NOT EXISTS hrp_settings (
        key         VARCHAR(40) PRIMARY KEY,
        value       JSONB NOT NULL,
        updated_by  INTEGER,
        updated_at  TIMESTAMP NOT NULL DEFAULT %(now)s
    )
    """,

    """
    CREATE TABLE IF NOT EXISTS hrp_files (
        id             SERIAL PRIMARY KEY,
        request_id     INTEGER NOT NULL,
        kind           VARCHAR(24) NOT NULL,
        blob_path      TEXT NOT NULL,
        file_name      VARCHAR(255) NOT NULL,
        content_type   VARCHAR(120),
        size_bytes     INTEGER,
        uploaded_by    INTEGER,
        uploaded_at    TIMESTAMP NOT NULL DEFAULT %(now)s
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hrp_files_request ON hrp_files (request_id)",

    # Возврат на доработку: кто вернул и с каким комментарием — заявителю видно в карточке и в «Ждут вас»;
    # следующая отправка снимает отметку.
    "ALTER TABLE hrp_requests ADD COLUMN IF NOT EXISTS returned_at TIMESTAMP",
    "ALTER TABLE hrp_requests ADD COLUMN IF NOT EXISTS returned_by INTEGER",
    "ALTER TABLE hrp_requests ADD COLUMN IF NOT EXISTS returned_comment TEXT",
    # Участники заявки: кто решал (утвердил, вернул, отклонил) и прикладывал мониторинг — видят её и после.
    "ALTER TABLE hrp_requests ADD COLUMN IF NOT EXISTS participant_ids INTEGER[] NOT NULL DEFAULT '{}'",
    # Срок мониторинга ЗП прошёл — HR сообщили (один раз: ТЗ 6, нарушение срока подзадачи).
    "ALTER TABLE hrp_requests ADD COLUMN IF NOT EXISTS monitoring_notified_at TIMESTAMP",
    # Когда начался текущий шаг согласования и сообщили ли, что он затянулся (ТЗ 6: нарушение срока согласования —
    # колокол и Telegram один раз на шаг). Следующий шаг, новый круг и смена согласующего начинают отсчёт заново.
    "ALTER TABLE hrp_requests ADD COLUMN IF NOT EXISTS step_at TIMESTAMP",
    "ALTER TABLE hrp_requests ADD COLUMN IF NOT EXISTS step_notified_at TIMESTAMP",

    # ФТ-47: FTE заявки закрыта внутренним ресурсом или бывшим сотрудником — вместо нового кандидата. Строка держит
    # штатную единицу (fte_id) и месячную задачу, в факт которой она засчитана (plan_id). Ошибочную отметку HR
    # отменяет (cancelled_*), строка остаётся в истории (ТЗ 8.2: сущности не удаляются).
    """
    CREATE TABLE IF NOT EXISTS hrp_internal_closures (
        id                SERIAL PRIMARY KEY,
        request_id        INTEGER NOT NULL,
        plan_id           INTEGER,
        fte_id            INTEGER,
        variant           VARCHAR(16) NOT NULL,
        employee_user_id  INTEGER NOT NULL,
        comment           TEXT,
        created_by        INTEGER NOT NULL,
        created_at        TIMESTAMP NOT NULL DEFAULT %(now)s,
        cancelled_at      TIMESTAMP,
        cancelled_by      INTEGER,
        cancel_reason     TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hrp_internal_closures_request ON hrp_internal_closures (request_id)",
    "CREATE INDEX IF NOT EXISTS idx_hrp_internal_closures_plan ON hrp_internal_closures (plan_id) WHERE cancelled_at IS NULL",

    # ФТ-8: подзадачи месячной задачи (поиск, собеседования, оффер): исполнитель, срок, статус. Отменённая остаётся в
    # истории (ТЗ 8.2); просрочку сообщают один раз (overdue_notified_at), новый срок снимает отметку.
    """
    CREATE TABLE IF NOT EXISTS hrp_plan_subtasks (
        id                   SERIAL PRIMARY KEY,
        plan_id              INTEGER NOT NULL,
        kind                 VARCHAR(16) NOT NULL,
        title                VARCHAR(200) NOT NULL,
        assignee_id          INTEGER,
        due_date             DATE,
        status               VARCHAR(16) NOT NULL DEFAULT 'open',
        done_at              TIMESTAMP,
        done_by              INTEGER,
        created_by           INTEGER NOT NULL,
        created_at           TIMESTAMP NOT NULL DEFAULT %(now)s,
        updated_at           TIMESTAMP NOT NULL DEFAULT %(now)s,
        overdue_notified_at  TIMESTAMP
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hrp_plan_subtasks_plan ON hrp_plan_subtasks (plan_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_hrp_plan_subtasks_due ON hrp_plan_subtasks (due_date) WHERE status = 'open'",

    # Справочники ТЗ 3.1 для приёма и увольнения (очереди 2–3): типы договоров (код — тот же, что users.employment_type
    # у ТД/ГПХ/СМЗ; «иные» HR заводит сам), ролевые чек-листы должности, сроки offboarding, причины увольнения.
    # Удаления нет — выключатель is_active (ТЗ 8.2: сущности не удаляются).
    """
    CREATE TABLE IF NOT EXISTS hrp_contract_types (
        code         VARCHAR(16) PRIMARY KEY,
        short_name   VARCHAR(16) NOT NULL,
        name         VARCHAR(120) NOT NULL,
        is_active    BOOLEAN NOT NULL DEFAULT TRUE,
        position     INTEGER NOT NULL DEFAULT 0,
        updated_by   INTEGER,
        updated_at   TIMESTAMP NOT NULL DEFAULT %(now)s
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS hrp_position_checklists (
        id             SERIAL PRIMARY KEY,
        vacancy_id     INTEGER NOT NULL,
        event          VARCHAR(16) NOT NULL,
        department_id  INTEGER,
        text           VARCHAR(300) NOT NULL,
        offset_days    INTEGER NOT NULL DEFAULT 0,
        required       BOOLEAN NOT NULL DEFAULT TRUE,
        position       INTEGER NOT NULL DEFAULT 0
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hrp_position_checklists_vacancy ON hrp_position_checklists (vacancy_id, event, position)",
    """
    CREATE TABLE IF NOT EXISTS hrp_offboarding_steps (
        id              SERIAL PRIMARY KEY,
        title           VARCHAR(200) NOT NULL,
        executor        VARCHAR(16) NOT NULL,
        department_id   INTEGER,
        executor_label  VARCHAR(80),
        offset_days     INTEGER NOT NULL DEFAULT 0,
        contract_types  VARCHAR(16)[] NOT NULL DEFAULT '{}',
        required        BOOLEAN NOT NULL DEFAULT TRUE,
        is_active       BOOLEAN NOT NULL DEFAULT TRUE,
        position        INTEGER NOT NULL DEFAULT 0,
        updated_by      INTEGER,
        updated_at      TIMESTAMP NOT NULL DEFAULT %(now)s
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS hrp_dismissal_reasons (
        id          SERIAL PRIMARY KEY,
        code        VARCHAR(32) UNIQUE,
        name        VARCHAR(200) NOT NULL,
        initiator   VARCHAR(16) NOT NULL,
        is_active   BOOLEAN NOT NULL DEFAULT TRUE,
        position    INTEGER NOT NULL DEFAULT 0,
        updated_by  INTEGER,
        updated_at  TIMESTAMP NOT NULL DEFAULT %(now)s
    )
    """,

    # Журнал справочников (ТЗ 8.2): должности, сроки, согласующие и маршрут — кто, когда, было → стало.
    """
    CREATE TABLE IF NOT EXISTS hrp_audit (
        id            SERIAL PRIMARY KEY,
        entity        VARCHAR(24) NOT NULL,
        entity_id     INTEGER,
        kind          VARCHAR(32) NOT NULL,
        actor_id      INTEGER,
        actor_name    VARCHAR(200),
        payload       JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at    TIMESTAMP NOT NULL DEFAULT %(now)s
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hrp_audit_entity ON hrp_audit (entity, entity_id, id)",

    # ТЗ 8.2: «Неизменяемый журнал». Функция пересоздаётся каждый старт (таблиц не блокирует),
    # триггеры заводятся один раз (_install_immutable_journal).
    """
    CREATE OR REPLACE FUNCTION hrp_events_immutable() RETURNS trigger AS $hrp$
    BEGIN
        RAISE EXCEPTION 'Журнал HR-процесса не редактируется и не удаляется';
    END
    $hrp$ LANGUAGE plpgsql
    """,
]

_IMMUTABLE_TRIGGERS = (
    ('hrp_request_events', 'hrp_request_events_no_change', 'BEFORE UPDATE OR DELETE', 'FOR EACH ROW'),
    ('hrp_request_events', 'hrp_request_events_no_truncate', 'BEFORE TRUNCATE', 'FOR EACH STATEMENT'),
    ('hrp_audit', 'hrp_audit_no_change', 'BEFORE UPDATE OR DELETE', 'FOR EACH ROW'),
    ('hrp_audit', 'hrp_audit_no_truncate', 'BEFORE TRUNCATE', 'FOR EACH STATEMENT'),
)


def statements():
    return [sql % {'now': _NOW} if '%(now)s' in sql else sql for sql in _STATEMENTS]


def _install_immutable_journal(cursor):
    for table, name, event, scope in _IMMUTABLE_TRIGGERS:
        cursor.execute("SELECT 1 FROM pg_trigger WHERE tgname = %s AND tgrelid = %s::regclass", (name, table))
        if cursor.fetchone() is None:
            cursor.execute('CREATE TRIGGER %s %s ON %s %s EXECUTE FUNCTION hrp_events_immutable()'
                           % (name, event, table, scope))


def _working_user(cursor, user_id):
    cursor.execute("SELECT 1 FROM users WHERE id = %s AND COALESCE(status, 'working') NOT IN ('fired', 'dismissal')",
                   (int(user_id),))
    return cursor.fetchone() is not None


def seed(cursor):
    """Начальные значения — один раз (метка seeded в hrp_settings): HR потом правит их сам, и старт
    пода не возвращает удалённое."""
    cursor.execute("SELECT 1 FROM hrp_settings WHERE key = 'seeded'")
    if cursor.fetchone() is not None:
        return False
    values = {
        'sla_days': dict(rules.DEFAULT_SLA_DAYS),
        'monitoring_days': rules.DEFAULT_MONITORING_DAYS,
    }
    if _working_user(cursor, SEED_FOUNDER_ID):
        values['default_approver_id'] = SEED_FOUNDER_ID
        values['individual_approver_id'] = SEED_FOUNDER_ID
    for key, value in values.items():
        cursor.execute("""
            INSERT INTO hrp_settings (key, value) VALUES (%s, %s::jsonb) ON CONFLICT (key) DO NOTHING
        """, (key, json.dumps(value)))
    if _working_user(cursor, SEED_DEVELOPMENT_DIRECTOR_ID):
        cursor.execute("""
            INSERT INTO hrp_routes (department_id, approver_id)
            SELECT d.id, %s FROM departments d WHERE lower(d.code) = ANY(%s)
            ON CONFLICT (department_id) DO NOTHING
        """, (SEED_DEVELOPMENT_DIRECTOR_ID, list(SEED_DEVELOPMENT_DEPARTMENTS)))
    cursor.execute("INSERT INTO hrp_settings (key, value) VALUES ('seeded', 'true'::jsonb) ON CONFLICT (key) DO NOTHING")
    return True


def seed_directories(cursor):
    """Справочники ТЗ 3.1 — значениями ТЗ, один раз (метка directories_seeded): дальше их ведёт HR, и старт пода не
    возвращает выключенное. Отдел шага увольнения — по коду, если такой отдел есть; нет — HR выберет сам."""
    cursor.execute("SELECT 1 FROM hrp_settings WHERE key = 'directories_seeded'")
    if cursor.fetchone() is not None:
        return False
    for position, (code, short, name) in enumerate(rules.DEFAULT_CONTRACT_TYPES):
        cursor.execute("""
            INSERT INTO hrp_contract_types (code, short_name, name, position) VALUES (%s, %s, %s, %s)
            ON CONFLICT (code) DO NOTHING
        """, (code, short, name, position))
    cursor.execute("SELECT COUNT(*) FROM hrp_offboarding_steps")
    if not cursor.fetchone()[0]:
        for position, (title, executor, label, department_code, offset, contracts) in enumerate(rules.SEED_OFFBOARDING):
            department_id = None
            if department_code:
                cursor.execute("SELECT id FROM departments WHERE lower(code) = %s AND COALESCE(is_active, TRUE) "
                               "ORDER BY id LIMIT 1", (department_code,))
                row = cursor.fetchone()
                department_id = int(row[0]) if row else None
            cursor.execute("""
                INSERT INTO hrp_offboarding_steps (title, executor, department_id, executor_label, offset_days,
                                                   contract_types, position)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, (title, executor, department_id, label or None, offset, sorted(contracts), position))
    for position, (code, name, initiator) in enumerate(rules.SEED_DISMISSAL_REASONS):
        cursor.execute("""
            INSERT INTO hrp_dismissal_reasons (code, name, initiator, position) VALUES (%s, %s, %s, %s)
            ON CONFLICT (code) DO NOTHING
        """, (code, name, initiator, position))
    cursor.execute("INSERT INTO hrp_settings (key, value) VALUES ('directories_seeded', 'true'::jsonb) "
                   "ON CONFLICT (key) DO NOTHING")
    return True


def init_hr_process_schema(cursor):
    # Два пода, стартующие разом, не задвоят засев: схема и засев — по очереди до конца транзакции.
    cursor.execute("SELECT pg_advisory_xact_lock(hashtext('hr_process_schema'))")
    for statement in statements():
        cursor.execute(statement)
    _install_immutable_journal(cursor)
    if seed(cursor):
        log.info('HR-процесс: справочник согласующих и сроки заполнены значениями ТЗ')
    if seed_directories(cursor):
        log.info('HR-процесс: справочники договоров, сроков и причин увольнения заполнены значениями ТЗ')
