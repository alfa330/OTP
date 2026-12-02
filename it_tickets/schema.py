from psycopg2.extras import Json

from .workflow import DEFAULT_TYPES


def install(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS ith_settings (
            id integer PRIMARY KEY CHECK(id=1), data jsonb NOT NULL, revision integer NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS ith_cases (
            task_id integer PRIMARY KEY REFERENCES tasks ON DELETE CASCADE,
            kind text NOT NULL, kind_name text NOT NULL, template text NOT NULL,
            department_id integer REFERENCES departments, phone text NOT NULL DEFAULT '',
            impact text NOT NULL DEFAULT '', fields jsonb NOT NULL DEFAULT '{}',
            priority text NOT NULL CHECK(priority IN ('Low','Medium','High','Disaster')),
            state text NOT NULL CHECK(state IN ('new','active','waiting','returned','resolved','closed')),
            owner_id integer REFERENCES users, opened_at timestamp NOT NULL,
            response_due timestamp NOT NULL, restore_due timestamp, solve_due timestamp NOT NULL,
            taken_at timestamp, restored_at timestamp, resolved_at timestamp, paused_at timestamp,
            wait_reason text, contact_result text, last_update timestamp NOT NULL,
            revision integer NOT NULL DEFAULT 1, route_updated boolean NOT NULL DEFAULT false,
            purchase_id integer, hr_event_id bigint UNIQUE
        );
        CREATE INDEX IF NOT EXISTS idx_ith_case_state_due ON ith_cases(state, solve_due);
        ALTER TABLE ith_cases ADD COLUMN IF NOT EXISTS paused_minutes double precision NOT NULL DEFAULT 0;
        ALTER TABLE ith_cases ADD COLUMN IF NOT EXISTS problem text;
        ALTER TABLE ith_cases ADD COLUMN IF NOT EXISTS imported_at timestamp;
        CREATE TABLE IF NOT EXISTS ith_ivr_audio (
            id bigserial PRIMARY KEY, department_id integer NOT NULL REFERENCES departments, line text NOT NULL,
            file_name text NOT NULL, mime text NOT NULL, audio bytea NOT NULL, actor_id integer REFERENCES users,
            uploaded_at timestamp NOT NULL DEFAULT (now() AT TIME ZONE 'Asia/Almaty')
        );
        CREATE TABLE IF NOT EXISTS ith_history (
            id bigserial PRIMARY KEY, task_id integer REFERENCES ith_cases ON DELETE CASCADE,
            actor_id integer REFERENCES users, at timestamp NOT NULL DEFAULT (now() AT TIME ZONE 'Asia/Almaty'),
            kind text NOT NULL, detail text NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_ith_history_task ON ith_history(task_id,id);
        CREATE TABLE IF NOT EXISTS ith_duty (
            night date PRIMARY KEY, primary_id integer NOT NULL REFERENCES users,
            reserve_id integer NOT NULL REFERENCES users, CHECK(primary_id <> reserve_id)
        );
        CREATE TABLE IF NOT EXISTS ith_notice (
            id bigserial PRIMARY KEY, task_id integer REFERENCES ith_cases ON DELETE CASCADE,
            user_id integer REFERENCES users ON DELETE CASCADE, chat_id bigint, event_key text NOT NULL,
            message text NOT NULL, telegram boolean NOT NULL, pin boolean NOT NULL DEFAULT false,
            created_at timestamp NOT NULL DEFAULT (now() AT TIME ZONE 'Asia/Almaty'),
            sent_at timestamp, message_id bigint, read_at timestamp, retry_at timestamptz,
            UNIQUE(event_key, user_id), UNIQUE(event_key, chat_id)
        );
        CREATE INDEX IF NOT EXISTS idx_ith_notice_due ON ith_notice(id) WHERE telegram AND sent_at IS NULL;
        CREATE TABLE IF NOT EXISTS ith_hr_events (
            id bigserial PRIMARY KEY, employee_id integer REFERENCES users ON DELETE SET NULL, action text NOT NULL,
            day date NOT NULL, department_id integer REFERENCES departments, name text NOT NULL, position text NOT NULL,
            processed boolean NOT NULL DEFAULT false, UNIQUE(employee_id,action,day)
        );
    """)
    settings = {
        "types": [
            {"id": k, "name": v, "template": k} for k, v in DEFAULT_TYPES.items()
        ],
        "systems": ["iCore", "Почта", "СИП / телефония"],
        "programs": [],
        "routes": [],
        "group_ids": [],
    }
    cursor.execute(
        "INSERT INTO ith_settings(id,data) VALUES (1,%s) ON CONFLICT DO NOTHING",
        (Json(settings),),
    )
    cursor.execute("""
        INSERT INTO ith_cases(task_id,kind,kind_name,template,department_id,fields,priority,state,owner_id,opened_at,
                              response_due,solve_due,taken_at,resolved_at,last_update,imported_at)
        SELECT t.id,'other',COALESCE(NULLIF(j.category,''),'Другое'),'other',u.department_id,COALESCE(j.fields,'{}'::jsonb),
               CASE t.priority WHEN 'critical' THEN 'Disaster' WHEN 'urgent' THEN 'High' ELSE 'Low' END,
               CASE t.status WHEN 'in_progress' THEN 'active' WHEN 'completed' THEN 'resolved'
                    WHEN 'accepted' THEN 'closed' WHEN 'returned' THEN 'returned' ELSE 'new' END,
               CASE WHEN t.status <> 'assigned' THEN t.assigned_to END,t.created_at,
               COALESCE(t.started_at,t.due_at,t.created_at + interval '4 hours'),
               COALESCE(t.due_at,t.created_at + interval '3 days'),t.started_at,
               CASE WHEN t.status IN ('completed','accepted') THEN t.updated_at END,t.updated_at,now() AT TIME ZONE 'Asia/Almaty'
          FROM tasks t JOIN task_projects p ON p.id=t.project_id LEFT JOIN users u ON u.id=t.created_by
          LEFT JOIN LATERAL (SELECT category,fields FROM it_tickets WHERE task_id=t.id ORDER BY id DESC LIMIT 1) j ON true
         WHERE p.code='ITH' AND NOT EXISTS (SELECT 1 FROM ith_cases c WHERE c.task_id=t.id)
           -- Шаблон регламента — не заявка: его итерации живут обычными задачами.
           AND NOT (t.is_regulation AND t.regulation_parent_id IS NULL)
        ON CONFLICT DO NOTHING
    """)
    cursor.execute("""
        CREATE OR REPLACE FUNCTION ith_guard_task_workflow() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE c ith_cases%ROWTYPE; expected_status text; expected_priority text;
        BEGIN
            SELECT * INTO c FROM ith_cases WHERE task_id=OLD.id;
            IF NOT FOUND THEN
                IF NEW.project_id IS DISTINCT FROM OLD.project_id AND EXISTS (SELECT 1 FROM task_projects WHERE id=NEW.project_id AND code='ITH') THEN
                    RAISE EXCEPTION 'Выберите категорию и создайте заявку в IT Helpdesk' USING ERRCODE='23514';
                END IF;
                RETURN NEW;
            END IF;
            expected_status := CASE c.state WHEN 'new' THEN 'assigned' WHEN 'active' THEN 'in_progress'
                WHEN 'waiting' THEN 'in_progress' WHEN 'resolved' THEN 'completed' WHEN 'returned' THEN 'returned'
                ELSE 'accepted' END;
            expected_priority := CASE c.priority WHEN 'Disaster' THEN 'critical' WHEN 'High' THEN 'urgent' ELSE 'normal' END;
            IF NEW.project_id IS DISTINCT FROM OLD.project_id OR (NEW.is_backlog AND NOT OLD.is_backlog)
              OR (NEW.status IS DISTINCT FROM OLD.status AND NEW.status IS DISTINCT FROM expected_status)
              OR (NEW.priority IS DISTINCT FROM OLD.priority AND NEW.priority IS DISTINCT FROM expected_priority)
              OR (NEW.due_at IS DISTINCT FROM OLD.due_at AND NEW.due_at IS DISTINCT FROM c.solve_due)
              OR (NEW.assigned_to IS DISTINCT FROM OLD.assigned_to AND NEW.assigned_to IS DISTINCT FROM c.owner_id)
            THEN RAISE EXCEPTION 'Измените заявку в карточке IT Helpdesk' USING ERRCODE='23514'; END IF;
            RETURN NEW;
        END $$;
        DO $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='ith_task_workflow' AND tgrelid='tasks'::regclass) THEN
                CREATE TRIGGER ith_task_workflow BEFORE UPDATE OF status,priority,due_at,assigned_to,is_backlog,project_id
                    ON tasks FOR EACH ROW EXECUTE FUNCTION ith_guard_task_workflow();
            END IF;
        END $$;
    """)
    cursor.execute("""
        CREATE OR REPLACE FUNCTION ith_capture_employment() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE action_name text; effective_day date;
        BEGIN
            IF NEW.status IN ('dismissal','fired') THEN
                IF TG_OP='UPDATE' AND OLD.status IN ('dismissal','fired') THEN RETURN NEW; END IF;
                action_name := 'Удалить'; effective_day := (now() AT TIME ZONE 'Asia/Almaty')::date;
                SELECT COALESCE((SELECT start_date FROM operator_schedule_status_periods WHERE operator_id=NEW.id
                     AND status_code='dismissal' AND start_date<=effective_day AND (end_date IS NULL OR end_date>=effective_day)
                     ORDER BY start_date DESC LIMIT 1),effective_day) INTO effective_day;
            -- Учётки — к выходу сотрудника: дата приёма, внесённая задним числом давно
            -- работающим (впервые заполнили карточки), заявок «Создать» не плодит.
            ELSIF NEW.hire_date IS NOT NULL
                    AND NEW.hire_date >= (now() AT TIME ZONE 'Asia/Almaty')::date - 7
                    AND (TG_OP='INSERT' OR OLD.hire_date IS NULL OR OLD.status IN ('dismissal','fired')) THEN
                action_name := 'Создать'; effective_day := NEW.hire_date;
            ELSE RETURN NEW; END IF;
            INSERT INTO ith_hr_events(employee_id,action,day,department_id,name,position)
            VALUES(NEW.id,action_name,effective_day,NEW.department_id,NEW.name,COALESCE(NULLIF(NEW.job_title,''),NEW.role,''))
            ON CONFLICT DO NOTHING;
            RETURN NEW;
        END $$;
        CREATE OR REPLACE FUNCTION ith_capture_dismissal_period() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.status_code='dismissal' AND (TG_OP='INSERT' OR OLD.status_code IS DISTINCT FROM NEW.status_code
                OR OLD.start_date IS DISTINCT FROM NEW.start_date) THEN
                INSERT INTO ith_hr_events(employee_id,action,day,department_id,name,position)
                SELECT id,'Удалить',NEW.start_date,department_id,name,COALESCE(NULLIF(job_title,''),role,'')
                FROM users WHERE id=NEW.operator_id ON CONFLICT DO NOTHING;
            END IF;
            RETURN NEW;
        END $$;
        DO $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='ith_dismissal_period' AND tgrelid='operator_schedule_status_periods'::regclass) THEN
                CREATE TRIGGER ith_dismissal_period AFTER INSERT OR UPDATE OF status_code,start_date ON operator_schedule_status_periods
                FOR EACH ROW EXECUTE FUNCTION ith_capture_dismissal_period();
            END IF;
        END $$;
        DO $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='ith_employment_change' AND tgrelid='users'::regclass) THEN
                CREATE TRIGGER ith_employment_change AFTER INSERT OR UPDATE OF hire_date,status ON users
                FOR EACH ROW EXECUTE FUNCTION ith_capture_employment();
            END IF;
        END $$;
    """)
