# -*- coding: utf-8 -*-
"""Схема раздела «Удаленный КЦ» (до 07.10.2026 — «Обзвон из телефона»). Все таблицы
с префиксом dial_list_.

Идемпотентно (CREATE ... IF NOT EXISTS), вызывается один раз при старте из
Database._init_db через init_dial_list_schema(cursor) — как у op_funnel и
oktell_guard. Порядок внутри: CREATE TABLE → ALTER → CREATE INDEX.

Модель:

    dial_list_department_settings  на отдел: включён ли режим, размер порции,
                                   правила повтора, имя компании Binotel (по нему
                                   сервер находит ключ API в своём окружении),
                                   что показывать линии оператора как номер
                                   звонящего. Секретов в таблице нет.
    dial_list_user_settings        персональное включение (NULL = как у отдела):
                                   нужно для пилота на одном-двух операторах,
                                   потому что телефон раскатывается всем сразу.
    dial_list_lead_batches         загрузки списков водителей (файл ФИО+телефон)
                                   отделом-обзвонщиком; focused — файл отмечен на
                                   точечную обработку (batch_focus.py).
    dial_list_batch_leads          какие водители были в каком файле (каждая загрузка;
                                   вместе с first/last_batch_id лида — все его файлы).
    dial_list_leads                база водителей ОТДЕЛА: ФИО, номер, сколько раз
                                   звонили, дозвонились ли. Номер уникален в
                                   пределах отдела: у каждого отдела-обзвонщика
                                   свои списки (решение владельца 22.09.2026).
                                   pinned_operator_id — водитель закреплён за
                                   оператором (pins.py).
    dial_list_portions             выдача: кому, когда, сколько строк, когда
                                   закрыта (все строки обработаны).
    dial_list_assignments          строка выдачи: лид → оператор; состояние
                                   issued/done и итог подтверждённой попытки.
    dial_list_attempts             попытка звонка: generalCallID от Binotel,
                                   события с телефона, финальная disposition и
                                   откуда она пришла (webhook / poll / api_error /
                                   timeout).
    dial_list_webhook_log          сырые POST'ы Binotel «API Call Completed» —
                                   на время внедрения, чтобы видеть, что именно
                                   присылает АТС; чистится по возрасту.
    dial_list_line_members         сотрудник ДРУГОГО отдела на линии отдела: отдел
                                   и номер линии, её учётка у Binotel. Его
                                   собственные SIP-настройки при этом не меняются.
    dial_list_offers               акции и офферы отдела (автообзвон Тез КЦ): что
                                   оператор может предложить водителю в разговоре.
    dial_list_attempt_offers       какие офферы оператор отметил в итоге звонка.
    dial_list_wa_messages          журнал и outbox отправок шаблона WhatsApp водителю:
                                   у Тез — ChatApp, у удалённого КЦ — Syntony
                                   (syntony_messages.py); строка пишется до запроса.
    dial_list_wa_media             файл шаблона с вложением (картинка, видео, PDF):
                                   загружает руководитель, уходит в ChatApp с шаблоном.
    dial_list_sign_report_chats    в какие Telegram-группы отдел шлёт картинку
                                   «Подписание водителей по городам» (10:00 и 19:00)
                                   и чем кончилась последняя отправка.
    dial_list_report_roster        состав этого отчёта: список водителей месяца
                                   (СМЗ-ИП), загруженный кнопкой «Города по ИИН».
    dial_list_site_leads           заявки водителей с сайта (Тильда, site_leads.py): журнал,
                                   пишется до раскладки в базу месяца отдела.

Профиль отдела (dial_list_department_settings.profile, 15.10.2026): 'remote_cc' —
удалённый КЦ, как было; 'tez' — автообзвон Тез КЦ на том же движке: база без ИИН,
«цель» лида — водитель вышел на линию (поездка в TEZ APP, trips_check.py), сроки
повторов и перезвонов (next_call_at, owner_*), постобработка, офферы, WhatsApp.
'activation' (26.11.2026) — «Активация водителей» для СЗоВ: движок автообзвона Тез, цель —
trips_goal поездок (CRM), вторая цель — провайдер ЭДО Sapar (Fleet), activation_check.py.

Почему свои таблицы настроек, а не колонки в sip_department_config:
_SIP_OPERATOR_SELECT читает строки по индексам, и каждая новая колонка там —
правка в трёх местах с риском сдвинуть соседей. Здесь настройки читает только
этот модуль.
"""

DDL = [
    """
    CREATE TABLE IF NOT EXISTS dial_list_department_settings (
        department_id INTEGER PRIMARY KEY REFERENCES departments(id) ON DELETE CASCADE,
        enabled BOOLEAN NOT NULL DEFAULT FALSE,
        portion_size SMALLINT NOT NULL DEFAULT 20,
        max_attempts SMALLINT NOT NULL DEFAULT 3,
        retry_after_hours SMALLINT NOT NULL DEFAULT 24,
        binotel_company VARCHAR(32) NOT NULL DEFAULT 'remote_cc',
        caller_id_for_employee VARCHAR(32) NOT NULL DEFAULT '',
        updated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        updated_at TIMESTAMP NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS dial_list_user_settings (
        user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        enabled BOOLEAN,
        updated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        updated_at TIMESTAMP NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS dial_list_lead_batches (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        department_id INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        uploaded_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        file_name TEXT NOT NULL DEFAULT '',
        rows_total INTEGER NOT NULL DEFAULT 0,
        rows_new INTEGER NOT NULL DEFAULT 0,
        rows_duplicate INTEGER NOT NULL DEFAULT 0,
        rows_invalid INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS dial_list_leads (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        department_id INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        phone_norm VARCHAR(16) NOT NULL,
        full_name TEXT NOT NULL DEFAULT '',
        first_batch_id UUID REFERENCES dial_list_lead_batches(id) ON DELETE SET NULL,
        last_batch_id UUID REFERENCES dial_list_lead_batches(id) ON DELETE SET NULL,
        upload_count INTEGER NOT NULL DEFAULT 1,
        status VARCHAR(16) NOT NULL DEFAULT 'new'
            CHECK (status IN ('new', 'in_progress', 'done', 'excluded')),
        attempts_total SMALLINT NOT NULL DEFAULT 0,
        last_attempt_at TIMESTAMP WITH TIME ZONE,
        answered_at TIMESTAMP WITH TIME ZONE,
        period DATE NOT NULL DEFAULT (date_trunc('month', CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty'))::date,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT uq_dial_list_leads_period_phone UNIQUE (department_id, period, phone_norm)
    )
    """,
    # Итоги звонка (запрос владельца 23.09.2026): справочник отдела, оператор
    # обязан выбрать один после каждого разговора; цвет и порядок задаёт
    # руководитель. Не удаляются, а выключаются — история на них ссылается.
    """
    CREATE TABLE IF NOT EXISTS dial_list_outcomes (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        department_id INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        name VARCHAR(64) NOT NULL,
        color VARCHAR(7) NOT NULL DEFAULT '#8E8E93',
        position SMALLINT NOT NULL DEFAULT 0,
        requeue BOOLEAN NOT NULL DEFAULT FALSE,
        is_active BOOLEAN NOT NULL DEFAULT TRUE,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    # Скрипт разговора отдела (владелец, 25.09.2026): основной текст с лёгкой
    # разметкой и быстрые вопросы с ответами — оператор читает их на телефоне
    # прямо во время звонка. Версия растёт при каждом сохранении: по ней телефон
    # понимает, что пора перечитать. Вопросы не удаляются, а выключаются.
    """
    CREATE TABLE IF NOT EXISTS dial_list_scripts (
        department_id INTEGER PRIMARY KEY REFERENCES departments(id) ON DELETE CASCADE,
        body TEXT NOT NULL DEFAULT '',
        version INTEGER NOT NULL DEFAULT 1,
        updated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS dial_list_script_questions (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        department_id INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        position SMALLINT NOT NULL DEFAULT 0,
        question VARCHAR(200) NOT NULL,
        answer TEXT NOT NULL DEFAULT '',
        is_active BOOLEAN NOT NULL DEFAULT TRUE,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS dial_list_portions (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        operator_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        department_id INTEGER REFERENCES departments(id) ON DELETE SET NULL,
        size SMALLINT NOT NULL,
        issued_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
        closed_at TIMESTAMP WITH TIME ZONE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS dial_list_assignments (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        portion_id UUID NOT NULL REFERENCES dial_list_portions(id) ON DELETE CASCADE,
        lead_id UUID NOT NULL REFERENCES dial_list_leads(id) ON DELETE CASCADE,
        operator_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        position SMALLINT NOT NULL,
        state VARCHAR(16) NOT NULL DEFAULT 'issued'
            CHECK (state IN ('issued', 'done')),
        result VARCHAR(16) NOT NULL DEFAULT ''
            CHECK (result IN ('', 'answered', 'busy', 'no_answer', 'other', 'failed')),
        attempts SMALLINT NOT NULL DEFAULT 0,
        done_at TIMESTAMP WITH TIME ZONE,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS dial_list_attempts (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        assignment_id UUID NOT NULL REFERENCES dial_list_assignments(id) ON DELETE CASCADE,
        operator_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        internal_number VARCHAR(64) NOT NULL DEFAULT '',
        general_call_id VARCHAR(32),
        requested_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
        api_error TEXT NOT NULL DEFAULT '',
        state VARCHAR(16) NOT NULL DEFAULT 'requested'
            CHECK (state IN ('requested', 'failed', 'leg_ringing', 'leg_answered', 'ended', 'finished')),
        disposition VARCHAR(32) NOT NULL DEFAULT '',
        billsec INTEGER NOT NULL DEFAULT 0,
        waitsec INTEGER NOT NULL DEFAULT 0,
        final_source VARCHAR(16) NOT NULL DEFAULT '',
        phone_event_at TIMESTAMP WITH TIME ZONE,
        phone_ended_at TIMESTAMP WITH TIME ZONE,
        finished_at TIMESTAMP WITH TIME ZONE,
        updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS dial_list_webhook_log (
        id BIGSERIAL PRIMARY KEY,
        received_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
        remote_addr VARCHAR(64) NOT NULL DEFAULT '',
        general_call_id VARCHAR(32) NOT NULL DEFAULT '',
        matched BOOLEAN NOT NULL DEFAULT FALSE,
        payload JSONB NOT NULL DEFAULT '{}'::jsonb
    )
    """,
    # Секреты в базе не хранятся (решение владельца 23.09.2026: ключи и токены —
    # только в окружении Render). Колонки первой версии удаляем вместе со всем,
    # что в них могли успеть записать; имя компании добавляем.
    "ALTER TABLE dial_list_department_settings DROP COLUMN IF EXISTS binotel_api_key",
    "ALTER TABLE dial_list_department_settings DROP COLUMN IF EXISTS binotel_api_secret",
    "ALTER TABLE dial_list_department_settings DROP COLUMN IF EXISTS webhook_token",
    "ALTER TABLE dial_list_department_settings ADD COLUMN IF NOT EXISTS binotel_company VARCHAR(32) NOT NULL DEFAULT 'remote_cc'",
    # Журнал водителей (запрос владельца 23.09.2026): руководитель видит по каждому
    # человеку ответственного, статус и историю звонков и может вручную вернуть
    # его в список или исключить. Ручные действия — отдельной таблицей, чтобы в
    # истории было видно, кто и когда вмешался; заметка руководителя — на лиде.
    """
    CREATE TABLE IF NOT EXISTS dial_list_lead_events (
        id BIGSERIAL PRIMARY KEY,
        lead_id UUID NOT NULL REFERENCES dial_list_leads(id) ON DELETE CASCADE,
        department_id INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        kind VARCHAR(16) NOT NULL
            CHECK (kind IN ('requeue', 'exclude', 'restore', 'note')),
        note TEXT NOT NULL DEFAULT '',
        created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS note TEXT NOT NULL DEFAULT ''",
    # Базы по месяцам (запрос владельца 23.09.2026): один и тот же номер может
    # повторяться в базе другого месяца, внутри месяца — нет. Уникальность
    # переезжает с (отдел, номер) на (отдел, месяц, номер); старое ограничение
    # снимаем по автоимени Postgres.
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS period DATE NOT NULL"
    " DEFAULT (date_trunc('month', CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty'))::date",
    "ALTER TABLE dial_list_leads DROP CONSTRAINT IF EXISTS dial_list_leads_department_id_phone_norm_key",
    """
    DO $$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'uq_dial_list_leads_period_phone') THEN
            ALTER TABLE dial_list_leads
                ADD CONSTRAINT uq_dial_list_leads_period_phone UNIQUE (department_id, period, phone_norm);
        END IF;
    END $$
    """,
    "ALTER TABLE dial_list_lead_batches ADD COLUMN IF NOT EXISTS period DATE",
    # Какой месяц сейчас обзванивается; NULL — текущий календарный.
    "ALTER TABLE dial_list_department_settings ADD COLUMN IF NOT EXISTS active_period DATE",
    # Итог и комментарий оператора по попытке; когда телефон принял плечо —
    # по этому признаку сервер понимает, что разговор был и итог обязателен.
    "ALTER TABLE dial_list_attempts ADD COLUMN IF NOT EXISTS outcome_id UUID REFERENCES dial_list_outcomes(id) ON DELETE SET NULL",
    "ALTER TABLE dial_list_attempts ADD COLUMN IF NOT EXISTS operator_comment TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE dial_list_attempts ADD COLUMN IF NOT EXISTS outcome_at TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE dial_list_attempts ADD COLUMN IF NOT EXISTS leg_answered_at TIMESTAMP WITH TIME ZONE",
    # Отбой оператором (решение владельца 24.09.2026): когда оператор сам нажал
    # «Завершить» (operator_hangup_at) и Binotel сообщил, что водитель не ответил,
    # попытка отменяется (cancelled) — не считается строке и лиду, итог по ней не
    # ставится. leg_sec — сколько секунд плечо было принято телефоном (для журнала).
    "ALTER TABLE dial_list_attempts ADD COLUMN IF NOT EXISTS operator_hangup_at TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE dial_list_attempts ADD COLUMN IF NOT EXISTS cancelled BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE dial_list_attempts ADD COLUMN IF NOT EXISTS leg_sec INTEGER NOT NULL DEFAULT 0",
    # Сброс на гудках (владелец, 11.10.2026): телефон сам положил плечо, потому что
    # водитель за пять гудков не взял трубку. Это недозвон, а не отбой оператора:
    # попытка в счёт, итог по ней не нужен (если водитель так и не ответил).
    "ALTER TABLE dial_list_attempts ADD COLUMN IF NOT EXISTS ring_timeout_at TIMESTAMP WITH TIME ZONE",
    # Что телефон услышал на плече (владелец, 12.10.2026; телефон с 3.22.34):
    #   auto_hangup    почему плечо положил сам телефон: 'ring_timeout' — гудки кончились,
    #                  'announcement' — сообщение сети «абонент недоступен» (это всегда
    #                  недозвон, что бы ни ответил Binotel); '' — телефон плечо не клал
    #                  (и все попытки до 3.22.34: у них причину знает только ring_timeout_at)
    #   talk_detected  был ли разговор: FALSE — телефон его не услышал, итог нужен, только
    #                  если Binotel подтвердит ответ водителя; TRUE — был (по Binotel или по
    #                  звуку), итог нужен сразу, и отбой оператора тогда не отмена; NULL —
    #                  телефон не сообщил (до 3.22.34) — тогда всё решается, как раньше
    "ALTER TABLE dial_list_attempts ADD COLUMN IF NOT EXISTS auto_hangup VARCHAR(16) NOT NULL DEFAULT ''",
    "ALTER TABLE dial_list_attempts ADD COLUMN IF NOT EXISTS talk_detected BOOLEAN",
    # Замер точности распознавания сообщения сети (ревью 13.10.2026: по речи его не отличить от
    # мелодии вместо гудков, режим announcement_mode выбирает владелец по этим числам):
    #   announcement_suspected  распознавание по речи сработало на плече хоть раз (в любом режиме);
    #                           NULL — телефон не сообщил (до этой сборки)
    #   announcement_by         кто решил, что это сообщение сети, у auto_hangup 'announcement':
    #                           'auto' / 'sit' — телефон (по речи / по тону SIT), 'operator' —
    #                           оператор по подсказке; NULL — не сообщил. На счёт попытки не влияют.
    "ALTER TABLE dial_list_attempts ADD COLUMN IF NOT EXISTS announcement_suspected BOOLEAN",
    "ALTER TABLE dial_list_attempts ADD COLUMN IF NOT EXISTS announcement_by VARCHAR(16)",
    # Типы итога (запрос владельца 29.09.2026): у итога может быть свой список
    # вложенных типов («Отказ» → «Дорого», «Уже работает в другом парке»), чтобы
    # типизировать сами итоги. Отдельная таблица, а не parent_id в
    # dial_list_outcomes: иначе каждый запрос к итогам (сохранение списком,
    # выдача телефону, фишки журнала, лимит в 30) начал бы видеть типы как
    # итоги. Цвета и «перезвонить» у типа нет — они берутся у итога. Типы не
    # удаляются, а выключаются: история попыток на них ссылается.
    """
    CREATE TABLE IF NOT EXISTS dial_list_outcome_subtypes (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        outcome_id UUID NOT NULL REFERENCES dial_list_outcomes(id) ON DELETE CASCADE,
        department_id INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        name VARCHAR(64) NOT NULL,
        position SMALLINT NOT NULL DEFAULT 0,
        is_active BOOLEAN NOT NULL DEFAULT TRUE,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    # Тип пишется в той же попытке, что и итог; NULL — без типа (старые
    # телефоны и итоги без типов).
    "ALTER TABLE dial_list_attempts ADD COLUMN IF NOT EXISTS outcome_subtype_id UUID"
    " REFERENCES dial_list_outcome_subtypes(id) ON DELETE SET NULL",
    # ИИН и подписание документов (запрос владельца 29.09.2026, см. signing.py и
    # sign_check.py). ИИН обязателен в файле базы, по нему Sapar говорит, подписал
    # ли водитель документы за прошлый месяц. '' — строки, загруженные до ИИН.
    #   sign_status     общий статус пакета документов (signing.SIGN_RANK), '' — не
    #                   проверяли; CHECK нет намеренно: статусы задаёт Sapar
    #   sign_docs       номер/статус/время подписи каждого документа — для карточки
    #   sign_checked_at когда Sapar ответил последний раз (по нему «пора ли снова»)
    #   signed_at       когда водитель подписал (последняя подпись пакета); не NULL —
    #                   подписал: из пула ушёл навсегда. С 19.11.2026 ставится и при
    #                   «на проверке у Яндекса»; таких круг ещё спрашивает до «Подписано»,
    #                   но лишь обновляет статус и документы — signed_at не сдвигается
    #   success_*       кому засчитана успешка; success_resolved_at — решение принято
    #                   (NULL при signed_at — ждём конца звонка, начатого до подписи).
    #                   success_attempt_id без FK: лид → попытки → выдачи → лид был бы
    #                   кольцом внешних ключей с каскадами навстречу друг другу.
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS iin VARCHAR(12) NOT NULL DEFAULT ''",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS sign_status VARCHAR(16) NOT NULL DEFAULT ''",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS sign_docs JSONB NOT NULL DEFAULT '[]'::jsonb",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS sign_checked_at TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS sign_error TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS signed_at TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS signed_detected_at TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS success_attempt_id UUID",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS success_operator_id INTEGER"
    " REFERENCES users(id) ON DELETE SET NULL",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS success_resolved_at TIMESTAMP WITH TIME ZONE",
    # Строки файла без ИИН или с ошибкой в нём — не загружаются, считаются отдельно.
    "ALTER TABLE dial_list_lead_batches ADD COLUMN IF NOT EXISTS rows_bad_iin INTEGER NOT NULL DEFAULT 0",
    # Сотрудник ДРУГОГО отдела на линии (запрос владельца 07.10.2026: «добавлять на
    # линию любого сотрудника по ФИО»). Своему сотруднику отдела линия пишется в его
    # же SIP-настройки (users.sip_number + user_sip_settings); чужому так нельзя: там
    # лежит телефония его отдела — у СЗоВ users.sip_number это логин Oktell, по нему
    # работают табло и «Ограничитель», у отдела продаж — номер локальной АТС. Поэтому
    # привязка живёт отдельно и ничего в его отделе не трогает:
    #   department_id    отдел ЛИНИИ (удалённый КЦ), а не отдел человека
    #   sip_login/…      учётка линии от Binotel — как у своих, наружу не отдаётся;
    #                    при снятии с линии пароль стирается
    #   released_at      NULL — сидит на линии сейчас. Строки не удаляются: по ним
    #                    видно, кто, кого и когда сажал и снимал.
    """
    CREATE TABLE IF NOT EXISTS dial_list_line_members (
        id BIGSERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        department_id INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        internal_number VARCHAR(64) NOT NULL,
        sip_login VARCHAR(128) NOT NULL DEFAULT '',
        sip_password VARCHAR(255) NOT NULL DEFAULT '',
        assigned_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        assigned_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
        released_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        released_at TIMESTAMP WITH TIME ZONE
    )
    """,
    # Автообзвон Тез КЦ (ТЗ руководителя Тез и решения владельца 15.10.2026): тот же движок
    # с профилем отдела. Значения профиля — 'remote_cc' | 'tez'; проверяет их код
    # (service.PROFILES), CHECK в базе не заводим: новый профиль — правка кода, а не миграция.
    # Отдел, подключённый раньше, остаётся 'remote_cc' — переключает админ в настройках.
    #   auto_dial            автоцикл в «Активном»: телефон сам звонит подряд (у tez при подключении — да)
    #   call_interval_sec    пауза между звонками автоцикла, 0..600
    #   wrapup_sec           срок постобработки: 0 — без срока, иначе 10..1800
    #   retry_schedule_min   паузы перед повторами недозвона в минутах: элемент i — перед попыткой
    #                        i+2, последний повторяется; [] — как раньше, retry_after_hours
    #   callback_own_minutes сколько перезвон/дожим ждёт своего оператора после срока, 0..1440
    #   followup_after_min   через сколько после обещанного выхода на линию «дожать», 0..1440
    #   wa_license_id        лицензия ChatApp (caWhatsApp); NULL — WhatsApp выключен
    #   wa_templates         разрешённые руководителем шаблоны: [{id, title, text, params}]
    "ALTER TABLE dial_list_department_settings ADD COLUMN IF NOT EXISTS profile VARCHAR(16) NOT NULL"
    " DEFAULT 'remote_cc'",
    "ALTER TABLE dial_list_department_settings ADD COLUMN IF NOT EXISTS auto_dial BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE dial_list_department_settings ADD COLUMN IF NOT EXISTS call_interval_sec SMALLINT NOT NULL"
    " DEFAULT 10",
    "ALTER TABLE dial_list_department_settings ADD COLUMN IF NOT EXISTS wrapup_sec SMALLINT NOT NULL DEFAULT 60",
    "ALTER TABLE dial_list_department_settings ADD COLUMN IF NOT EXISTS retry_schedule_min JSONB NOT NULL"
    " DEFAULT '[]'::jsonb",
    "ALTER TABLE dial_list_department_settings ADD COLUMN IF NOT EXISTS callback_own_minutes SMALLINT NOT NULL"
    " DEFAULT 120",
    "ALTER TABLE dial_list_department_settings ADD COLUMN IF NOT EXISTS followup_after_min SMALLINT NOT NULL"
    " DEFAULT 60",
    "ALTER TABLE dial_list_department_settings ADD COLUMN IF NOT EXISTS wa_license_id INTEGER",
    "ALTER TABLE dial_list_department_settings ADD COLUMN IF NOT EXISTS wa_templates JSONB NOT NULL"
    " DEFAULT '[]'::jsonb",
    # Сообщение о подписании у «Удаленного КЦ» (владелец 15.12.2026, syntony_messages.py): номер WhatsApp в Syntony, с
    # которого уходят шаблоны wa_templates; '' — выключено. У Тез вместо него — лицензия ChatApp (wa_license_id).
    "ALTER TABLE dial_list_department_settings ADD COLUMN IF NOT EXISTS wa_channel VARCHAR(16) NOT NULL DEFAULT ''",
    # Сроки лида (автообзвон Тез). У удалённого КЦ next_call_at всегда NULL — пул как раньше.
    #   next_call_at         общий пул не выдаёт лида раньше этого момента (NULL — сразу)
    #   owner_operator_id    чей перезвон/дожим; owner_call_at — когда ему звонить;
    #   due_kind             почему: 'callback' (перезвон) | 'online' (обещал выйти на линию) | ''
    #   promised_online_at   последнее обещанное время выхода на линию — не чистится никогда:
    #                        по нему аналитика видит «обещал и не вышел»
    #   trip_*, month_first_order_at, last_order_before_at — ответ TEZ APP (trips_check.py);
    #                        вышел на линию — signed_at = month_first_order_at, sign_status 'online'
    #   driver_id            id водителя в TEZ APP — на будущее (API его пока не отдаёт)
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS next_call_at TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS owner_operator_id INTEGER"
    " REFERENCES users(id) ON DELETE SET NULL",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS owner_call_at TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS due_kind VARCHAR(16) NOT NULL DEFAULT ''",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS promised_online_at TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS trip_checked_at TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS trip_error TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS month_first_order_at TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS last_order_before_at TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS driver_id VARCHAR(64) NOT NULL DEFAULT ''",
    # registered_at и last_order_at (05.11.2026) здесь не нужны: с 06.11.2026 «Воронка ОП» считает по
    # базе успешек, и ответ TEZ APP о водителе хранится там (tez_leads). Колонки прожили день пустыми:
    # у Тез КЦ база автообзвона пуста, а у удалённого КЦ поездки не проверяются.
    "ALTER TABLE dial_list_leads DROP COLUMN IF EXISTS registered_at",
    "ALTER TABLE dial_list_leads DROP COLUMN IF EXISTS last_order_at",
    # Аккаунт водителя в TEZ APP для карточки водителя (владелец 06.11.2026: «зарегистрирован или нет» —
    # в карточке оператора и журнала). Пишет проверка поездок тем же ответом (trips_check.py), запросов не
    # прибавилось. Имена свои, не registered_at: строкой выше та колонка удаляется на каждом старте.
    #   account_registered_at  создание аккаунта (registered_at TEZ APP); NULL — аккаунта нет или не спрашивали
    #   account_checked_at     когда TEZ APP последний раз ответил про аккаунт; NULL — не спрашивали
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS account_registered_at TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS account_checked_at TIMESTAMP WITH TIME ZONE",
    # Итог с датой: 'callback' — «Перезвонить» (дата и время перезвона обязательны), 'online' —
    # «Согласен выйти на линию» (когда выйдет — обязательно). Такой итог всегда «перезвонить».
    "ALTER TABLE dial_list_outcomes ADD COLUMN IF NOT EXISTS due_kind VARCHAR(16) NOT NULL DEFAULT ''",
    # Возврат в список «в счёт попыток» (владелец, 24.11.2026: «Сброс тоже нужно перевести на 3 попытки»): итог с
    # «перезвонить» и этим флагом возвращает водителя, но попытки не обнуляет — попытка в счёт, как недозвон, и после
    # предела попыток отдела водителю больше не звонят. Без флага — как было: попытки с нуля.
    "ALTER TABLE dial_list_outcomes ADD COLUMN IF NOT EXISTS requeue_counts BOOLEAN NOT NULL DEFAULT FALSE",
    # Попытка автообзвона: дата, выбранная с итогом; начал ли звонок автоцикл; статус телефона
    # при звонке ('active' | 'outbound' | '' — не сообщил); когда телефон сообщил, что срок
    # постобработки вышел (оператор ушёл в «Офлайн», решение владельца 15.10.2026).
    "ALTER TABLE dial_list_attempts ADD COLUMN IF NOT EXISTS due_at TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE dial_list_attempts ADD COLUMN IF NOT EXISTS auto BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE dial_list_attempts ADD COLUMN IF NOT EXISTS operator_status VARCHAR(16) NOT NULL DEFAULT ''",
    "ALTER TABLE dial_list_attempts ADD COLUMN IF NOT EXISTS wrapup_expired_at TIMESTAMP WITH TIME ZONE",
    # Прямой звонок автообзвона Тез (владелец 06.11.2026: «просто звонок, а не безномерная связь»):
    # номер набрал сам телефон оператора, Binotel по API не просили; исход — по событиям телефона,
    # sip_code — последний код SIP его исходящего (486 — занято, 480/408/487 — не ответил, 0 — звонок
    # не начался). generalCallID такой попытке дописывает вебхук Binotel — по нему запись разговора.
    "ALTER TABLE dial_list_attempts ADD COLUMN IF NOT EXISTS direct BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE dial_list_attempts ADD COLUMN IF NOT EXISTS sip_code SMALLINT",
    # Акции и офферы отдела: оператор отмечает в итоге, какие предложил. Не удаляются, а
    # выключаются — история попыток на них ссылается (как итоги и их типы).
    """
    CREATE TABLE IF NOT EXISTS dial_list_offers (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        department_id INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        title VARCHAR(120) NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        position SMALLINT NOT NULL DEFAULT 0,
        is_active BOOLEAN NOT NULL DEFAULT TRUE,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS dial_list_attempt_offers (
        attempt_id UUID NOT NULL REFERENCES dial_list_attempts(id) ON DELETE CASCADE,
        offer_id UUID NOT NULL REFERENCES dial_list_offers(id) ON DELETE CASCADE,
        PRIMARY KEY (attempt_id, offer_id)
    )
    """,
    # Отправки шаблона WhatsApp оператором: строка 'sending' пишется и фиксируется ДО запроса в
    # ChatApp, итог — 'sent' / 'failed'. Неоднозначный ответ (таймаут) — 'failed', повтор только
    # новым нажатием; не чаще раза в сутки на водителя. attempt_id без FK, как success_attempt_id.
    """
    CREATE TABLE IF NOT EXISTS dial_list_wa_messages (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        department_id INTEGER REFERENCES departments(id) ON DELETE CASCADE,
        lead_id UUID NOT NULL REFERENCES dial_list_leads(id) ON DELETE CASCADE,
        attempt_id UUID,
        operator_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        license_id INTEGER,
        template_id VARCHAR(64) NOT NULL DEFAULT '',
        template_title VARCHAR(120) NOT NULL DEFAULT '',
        status VARCHAR(16) NOT NULL DEFAULT 'sending' CHECK (status IN ('sending', 'sent', 'failed')),
        provider_message_id VARCHAR(128) NOT NULL DEFAULT '',
        error TEXT NOT NULL DEFAULT '',
        created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
        sent_at TIMESTAMP WITH TIME ZONE
    )
    """,
    # Ответственный в чате ChatApp (20.11.2026: «когда сообщение отправляется через айкор фон в чатап, то не
    # видно ответственного»): шаблон, отправленный через API, ChatApp никому не назначает — после отправки
    # сервер ставит ответственным сотрудника ChatApp этого оператора (chatapp_operator_map).
    #   responsible_status         '' — не назначали (строки до 20.11.2026 и неотправленные), 'set' —
    #                              назначен, 'no_employee' — оператор не привязан к сотруднику ChatApp,
    #                              'failed' — ChatApp отказал или не ответил (текст — responsible_error)
    #   responsible_employee_id    кого назначили (или пытались) — id сотрудника ChatApp
    "ALTER TABLE dial_list_wa_messages ADD COLUMN IF NOT EXISTS responsible_status VARCHAR(16) NOT NULL DEFAULT ''",
    "ALTER TABLE dial_list_wa_messages ADD COLUMN IF NOT EXISTS responsible_employee_id BIGINT",
    "ALTER TABLE dial_list_wa_messages ADD COLUMN IF NOT EXISTS responsible_error TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE dial_list_wa_messages ADD COLUMN IF NOT EXISTS responsible_at TIMESTAMP WITH TIME ZONE",
    # Имя чата в ChatApp — ФИО водителя из базы (задача #469, п. 7: «при отправке маркетинговых шаблонов через
    # ChatApp не у всех контактов отображается ФИО»; прод 30.11: из 712 таких чатов 421 назван номером, 291 —
    # именем из профиля WhatsApp, ФИО — ни один). После отправки сервер задаёт имя чата; чатам отправок до этой
    # правки и неудавшимся попыткам его ставит фоновая доводка (service.sweep_wa_chat_names).
    #   name_status   '' — не ставили, 'set' — поставлено, 'no_name' — у водителя в базе нет ФИО,
    #                 'failed' — ChatApp отказал или не ответил (текст — name_error; доводка повторит)
    "ALTER TABLE dial_list_wa_messages ADD COLUMN IF NOT EXISTS name_status VARCHAR(16) NOT NULL DEFAULT ''",
    "ALTER TABLE dial_list_wa_messages ADD COLUMN IF NOT EXISTS name_error TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE dial_list_wa_messages ADD COLUMN IF NOT EXISTS name_at TIMESTAMP WITH TIME ZONE",
    # Номер, с которого сообщение ушло на деле (Syntony, удалённый КЦ): живой диалог водителя на другом нашем номере
    # Syntony не разрывает и пишет туда. У отправок ChatApp пусто — там лицензия (license_id).
    "ALTER TABLE dial_list_wa_messages ADD COLUMN IF NOT EXISTS channel VARCHAR(16) NOT NULL DEFAULT ''",
    # Звонки с префиксом (#451, своя маршрутизация исходящих Тез, 20.11.2026): оператор набрал префикс и номер,
    # сервер попросил Binotel позвонить с номера Тез этого префикса (service.route_call). Строка — на каждый
    # запрос, и удавшийся, и нет: сколько так звонят и сколько ждал ответа Binotel (api_ms — «никаких задержек»).
    #   status   'started' — Binotel принял звонок (general_call_id), 'failed' — отказал или не ответил (error)
    """
    CREATE TABLE IF NOT EXISTS dial_list_routed_calls (
        id BIGSERIAL PRIMARY KEY,
        department_id INTEGER REFERENCES departments(id) ON DELETE CASCADE,
        operator_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        internal_number VARCHAR(16) NOT NULL DEFAULT '',
        prefix VARCHAR(8) NOT NULL,
        pbx_number VARCHAR(16) NOT NULL,
        phone_norm VARCHAR(16) NOT NULL,
        status VARCHAR(16) NOT NULL CHECK (status IN ('started', 'failed')),
        general_call_id VARCHAR(64),
        error TEXT NOT NULL DEFAULT '',
        api_ms INTEGER,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    # Файл шаблона WhatsApp с вложением (владелец 06.11.2026): картинку, видео или PDF к шаблону типа
    # IMAGE / VIDEO / DOCUMENT загружает руководитель, при отправке он уходит в ChatApp вместе с шаблоном
    # (поле file). Ключ — лицензия и шаблон: у каждой лицензии ChatApp свои шаблоны. Файлов единицы
    # (разрешённых шаблонов не больше 10) и они небольшие (картинка — до 5 МБ, видео и PDF — до 16 МБ),
    # поэтому лежат здесь же, а не в бакете.
    """
    CREATE TABLE IF NOT EXISTS dial_list_wa_media (
        department_id INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        license_id INTEGER NOT NULL,
        template_id VARCHAR(64) NOT NULL,
        content_type VARCHAR(64) NOT NULL,
        file_name VARCHAR(200) NOT NULL DEFAULT '',
        size_bytes INTEGER NOT NULL,
        data BYTEA NOT NULL,
        uploaded_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        uploaded_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (department_id, license_id, template_id)
    )
    """,
    # Город водителя (владелец, 19.10.2026: отчёт «Подписание водителей по городам»): из колонки
    # «город» файла базы или из списка городов по ИИН (service.import_cities). '' — не указан.
    # Индекса нет: отчёт — один проход по базе месяца дважды в день.
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS city VARCHAR(64) NOT NULL DEFAULT ''",
    # Куда отдел шлёт отчёт о подписании (sign_report.py): группы из реестра бота
    # (it_ticket_channels), FK на него нет — реестр общий и чистится своим кодом, как у «Лидов OLX».
    #   last_slot     слот (10:00 / 19:00 по Алматы), который группа уже забрала: два процесса рядом
    #                 (выкладка) не пришлют отчёт дважды
    #   last_sent_at  когда отчёт последний раз дошёл; last_error — почему не дошёл последний ('' — дошёл)
    """
    CREATE TABLE IF NOT EXISTS dial_list_sign_report_chats (
        department_id INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        chat_id BIGINT NOT NULL,
        title VARCHAR(255) NOT NULL DEFAULT '',
        chat_type VARCHAR(32) NOT NULL DEFAULT '',
        added_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
        last_slot TIMESTAMP WITH TIME ZONE,
        last_sent_at TIMESTAMP WITH TIME ZONE,
        last_error TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (department_id, chat_id)
    )
    """,
    # Состав отчёта о подписании (владелец, 21.10.2026: «отчёт строго по списку»): последний загруженный
    # кнопкой «Города по ИИН» список водителей месяца (СМЗ-ИП). Есть строки у месяца — в отчёт входят только
    # водители списка; нет — вся база, как раньше. Загрузка заменяет список месяца целиком.
    """
    CREATE TABLE IF NOT EXISTS dial_list_report_roster (
        department_id INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        period DATE NOT NULL,
        iin VARCHAR(12) NOT NULL,
        city VARCHAR(64) NOT NULL DEFAULT '',
        uploaded_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (department_id, period, iin)
    )
    """,
    # ID водителя (владелец, 29.10.2026: «в детализацию и в отчеты добавить id и иин водителя») —
    # Yandex Driver Id из Sapar (driver_ids.py): NULL — Sapar ещё не спрашивали, '' — спросили, а он
    # водителя не знает, иначе ID через запятую. Индекса нет: читают выгрузки по уже отобранным строкам.
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS yandex_driver_ids TEXT",
    # Точечная обработка (владелец, 17.11.2026; правило — batch_focus.py): файлы базы месяца, которые
    # руководитель отметил «в работу». Отмечен хоть один файл месяца — пул выдаёт водителей только
    # отмеченных файлов; ни одного — всю базу месяца, как раньше. focused_at / focused_by — когда и кто
    # отметил (разбор «почему этот файл не обзванивали»); FK на users нет намеренно: стартовый DDL не
    # должен ждать блокировку users.
    "ALTER TABLE dial_list_lead_batches ADD COLUMN IF NOT EXISTS focused BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE dial_list_lead_batches ADD COLUMN IF NOT EXISTS focused_at TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE dial_list_lead_batches ADD COLUMN IF NOT EXISTS focused_by INTEGER",
    # Какие водители были в каком файле (точечная обработка, ревью 17.11.2026). first/last_batch_id помнят
    # только первую и последнюю загрузку водителя: третья загрузка увела бы его из отмеченного «среднего»
    # файла — из пула и из прогресса этого файла. Пишется при каждой загрузке (import_leads) для всех строк
    # файла — новых, повторных и привязанных; принадлежность к файлу = first ∪ last ∪ эта таблица, поэтому
    # прежние загрузки (до 17.11.2026 ни один водитель не загружался трижды) переносить не нужно.
    """
    CREATE TABLE IF NOT EXISTS dial_list_batch_leads (
        batch_id UUID NOT NULL REFERENCES dial_list_lead_batches(id) ON DELETE CASCADE,
        lead_id UUID NOT NULL REFERENCES dial_list_leads(id) ON DELETE CASCADE,
        PRIMARY KEY (batch_id, lead_id)
    )
    """,
    # Аренда фонового прогона (26.11.2026, «Активация водителей», activation_check.py): на /api прода отвечают
    # несколько процессов, и планировщик есть в каждом. Прогон идёт, только если взял аренду (until в будущем —
    # занято другим процессом), — иначе два процесса вдвое грузили бы CRM и кабинет Fleet одними запросами.
    # last_summary — сводка последнего прогона для экрана руководителя (её видит любой процесс).
    """
    CREATE TABLE IF NOT EXISTS dial_list_check_leases (
        name VARCHAR(32) PRIMARY KEY,
        owner VARCHAR(64) NOT NULL DEFAULT '',
        until TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
        last_summary JSONB
    )
    """,
    # Закреплённые водители (владелец, 18.11.2026; правило — pins.py): водитель выдаётся только оператору
    # pinned_operator_id — первым в его списке и мимо отметок файлов, остальным — никогда, пока тот работает в
    # отделе. pinned_at / pinned_by — когда и кто закрепил. FK на users нет намеренно, как у focused_by: стартовый
    # DDL не должен ждать блокировку users. Индекса нет: пул и так читает всю базу месяца отдела, а закреплённых —
    # сотни из десятков тысяч.
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS pinned_operator_id INTEGER",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS pinned_at TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS pinned_by INTEGER",
    # Доля повторов в пачке (владелец, 24.11.2026: «таких повторов до окончания общего списка в выдаваемых пачках
    # должно быть не больше 20%… чтобы операторы не получали пачками повторы»): повтор — водитель, с которым уже
    # говорили (answered_at) и которого итог вернул в список. NULL — значение профиля по умолчанию
    # (REPEAT_SHARE_DEFAULTS в service.py: удалённый КЦ — 20, Тез — без ограничения).
    "ALTER TABLE dial_list_department_settings ADD COLUMN IF NOT EXISTS repeat_share_pct SMALLINT",
    # Активация водителей (СЗоВ, 26.11.2026; профиль 'activation', правила — activation.py и activation_check.py):
    # база — новички, не добравшие trips_goal поездок; вторая цель — перевести водителя на провайдера ЭДО Sapar.
    #   trips_goal          сколько завершённых поездок — «добрал» (водитель уходит из обзвона), 1..1000
    # Поля водителя (у других профилей пусты):
    #   driver_id           (колонка Тез) — ID водителя в Яндексе (contractor_id, 32 hex), по нему CRM и Fleet
    #   trips_total         завершённые поездки за всё время аккаунта; NULL — не знаем. Пишет CRM-проверка
    #                       (trip_checked_at / trip_error — колонки Тез), до неё — число из файла
    #   fleet_park_id       ID парка в Яндекс.Fleet (из CRM): карточка водителя во Fleet открывается только с ним
    #   park_name           «Диспетчерская» из файла
    #   edm_provider        провайдер ЭДО: имя, как его пишет кабинет Fleet ('' — не знаем); edm_source — откуда:
    #                       'file' (файл базы) | 'card' (карточка Fleet) | 'none' (у водителя провайдера нет);
    #                       edm_checked_at — когда это было верно; edm_error — почему последняя проверка не удалась
    #   sapar_at            когда проверка увидела переход на Sapar (раньше знали другого провайдера)
    #   sapar_attempt_id / sapar_operator_id / sapar_resolved_at — успешка «перевёл на Sapar», как success_* у
    #                       цели: последний разговор от 10 с до sapar_at; NULL resolved — решение ещё не принято.
    #                       Без FK на users и попытки — по тем же причинам, что success_attempt_id и pinned_by.
    "ALTER TABLE dial_list_department_settings ADD COLUMN IF NOT EXISTS trips_goal SMALLINT NOT NULL DEFAULT 50",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS trips_total INTEGER",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS fleet_park_id VARCHAR(64) NOT NULL DEFAULT ''",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS park_name VARCHAR(128) NOT NULL DEFAULT ''",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS edm_provider VARCHAR(64) NOT NULL DEFAULT ''",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS edm_source VARCHAR(8) NOT NULL DEFAULT ''",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS edm_checked_at TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS edm_error TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS sapar_at TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS sapar_attempt_id UUID",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS sapar_operator_id INTEGER",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS sapar_resolved_at TIMESTAMP WITH TIME ZONE",
    # Режим линий (владелец 26.11.2026: «в удалённом КЦ уже есть линии — надо добавить возможность просто переключать
    # для них режимы… не меняя сотрудника: линии общие, а что отображается в iCORE Phone, зависит от включённого
    # режима»). Отдел «Активации» без своих линий (отдел СЗоВ) работает на линиях другого отдела:
    #   host_department_id   отдел, чьи линии он берёт (удалённый КЦ); NULL — у отдела свои линии на Binotel
    # dial_list_operator_modes — оператор на линии отдела host_department_id сейчас работает в обзвоне department_id
    # (строки нет — в обзвоне своей линии). Читается, только пока оператор сидит на линии этого host: пересадили на
    # другую линию — режим не действует (и при посадке/снятии строка удаляется). FK нет намеренно, как у pinned_by:
    # стартовый DDL не должен ждать блокировки users и departments.
    "ALTER TABLE dial_list_department_settings ADD COLUMN IF NOT EXISTS host_department_id INTEGER",
    """
    CREATE TABLE IF NOT EXISTS dial_list_operator_modes (
        user_id INTEGER PRIMARY KEY,
        department_id INTEGER NOT NULL,
        host_department_id INTEGER NOT NULL,
        set_by INTEGER,
        set_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    # Режим «Вход» (владелец 18.12.2026: «у тех, кто на удалённом КЦ, переключение режимов, чтобы они на линии могли
    # принимать вход») — department_id 0 (service.INBOUND_UNIT): линия остаётся за человеком, телефон — на АТС его отдела.
    # back_unit — из какого обзвона ушёл (NULL — со своей линии): вернувшись сам, продолжит в нём.
    "ALTER TABLE dial_list_operator_modes ADD COLUMN IF NOT EXISTS back_unit INTEGER",
    # Переключение режима «после итога» (владелец 09.12.2026: «надо всех операторов перевести в режим удаленного кц а
    # то у некоторых… не переводиться на другие режимы»). Того, у кого идёт звонок или не поставлен итог, режим сразу не
    # переключает (итог ставят из справочника обзвона, где был разговор) — раньше его просто пропускали, и оператор,
    # ушедший без итога (06.12: разговор 78 с, выход из аккаунта), не переключался вовсе. Теперь просьба руководителя
    # ждёт здесь и исполняется, как только оператор свободен (итог поставлен, звонок кончился):
    #   department_id        обзвон, куда переключить; 0 — «Вход»; NULL — на свою линию
    #   host_department_id   отдел линий, на которых просили
    # Строка одна на оператора: новая просьба заменяет прежнюю. FK нет намеренно, как у dial_list_operator_modes.
    """
    CREATE TABLE IF NOT EXISTS dial_list_operator_mode_requests (
        user_id INTEGER PRIMARY KEY,
        department_id INTEGER,
        host_department_id INTEGER NOT NULL,
        set_by INTEGER,
        set_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    # Вкладки итогов (владелец 27.11.2026, «Активация водителей»: у звонка три цели — будет ли водитель ездить,
    # переведёт ли провайдера ЭДО на правильный, рассказали ли ему про акции; «лучше чтобы выходили табы и
    # переключаясь по табам он выбирал итоги звонка по каждому табу», и у итогов любой вкладки — подтипы):
    #   dial_list_department_settings.outcome_groups — вкладки отдела по порядку [{key, name, required}]; NULL или []
    #                                                 — вкладок нет, справочник один, как было
    #   dial_list_outcomes.group_key                  — вкладка итога ('' — у отдела без вкладок). Первая вкладка —
    #                                                 главная: её итог — outcome_id попытки, он ведёт обзвон (даты,
    #                                                 возврат в список, вкладки итогов в телефоне)
    #   dial_list_attempt_outcomes                    — итоги попытки на остальных вкладках, строка на вкладку. FK на
    #                                                 попытку нет намеренно (горячая таблица: стартовый DDL не должен
    #                                                 ждать её блокировки); на итог и тип — есть.
    "ALTER TABLE dial_list_department_settings ADD COLUMN IF NOT EXISTS outcome_groups JSONB",
    "ALTER TABLE dial_list_outcomes ADD COLUMN IF NOT EXISTS group_key VARCHAR(32) NOT NULL DEFAULT ''",
    """
    CREATE TABLE IF NOT EXISTS dial_list_attempt_outcomes (
        attempt_id UUID NOT NULL,
        group_key VARCHAR(32) NOT NULL,
        outcome_id UUID NOT NULL REFERENCES dial_list_outcomes(id),
        outcome_subtype_id UUID REFERENCES dial_list_outcome_subtypes(id),
        created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (attempt_id, group_key)
    )
    """,
    # Аккаунт водителя Тез в TEZ APP для перехода «Профиль» в админку (задача #469, п. 4, driver_accounts.py): ID пишется
    # в driver_id («123» — водитель, «client:456» — клиент), здесь — когда TEZ APP спрашивали и почему не ответил.
    #   tez_account_checked_at   NULL — не спрашивали; ответ «аккаунта нет» переспрашивается через неделю
    #   tez_account_error        сбой последнего запроса ('' — ответил); со сбоем — переспрос через час
    # Индекса по отметке нет — по той же причине, что у trip_checked_at (см. ниже про HOT-обновления).
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS tez_account_checked_at TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS tez_account_error TEXT NOT NULL DEFAULT ''",
    # Комментарий к водителю без звонка (задача #469, п. 6: «если оператор связался с водителем через переписку,
    # получил согласие или решил вопрос, информация должна фиксироваться в карточке… дата, время и автор»). Пишет
    # оператор из iCORE Phone (POST …/leads/<id>/comment); в телефоне он становится «прошлым комментарием» водителя
    # (_LAST_COMMENT_JOIN_SQL — вместе с комментариями к итогам звонков), в журнале на сайте — строкой истории.
    # Только пополняется. FK на users нет намеренно (как у pinned_by): стартовый DDL не должен ждать блокировки users.
    """
    CREATE TABLE IF NOT EXISTS dial_list_lead_comments (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        lead_id UUID NOT NULL REFERENCES dial_list_leads(id) ON DELETE CASCADE,
        department_id INTEGER NOT NULL,
        author_id INTEGER,
        body TEXT NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    # Дополнительные номера водителя (задача #469, п. 5: «несколько контактных номеров в одну карточку водителя… учитывать
    # каждый при сверке с админ-панелью… заказы с любого из привязанных номеров — в успешные сделки оператору… без
    # дублей»). Водитель — основной номер в базе отдела (phone_norm, как у dial_list_leads): номера живут при водителе,
    # а не при строке месяца, и действуют во всех его месяцах. Дополнительный номер в отделе — у одного водителя
    # (uq_dial_list_driver_phones_extra). Сверку поездок в TEZ APP сводит common/driver_phones.py.
    """
    CREATE TABLE IF NOT EXISTS dial_list_driver_phones (
        id BIGSERIAL PRIMARY KEY,
        department_id INTEGER NOT NULL,
        phone_norm VARCHAR(16) NOT NULL,
        extra_phone VARCHAR(16) NOT NULL,
        added_by INTEGER,
        added_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    # Заявки водителей с сайта (владелец 09.12.2026: «нужно сделать так что бы лиды падали оттуда [Тильда, проект Tez
    # Driver] к нам… и сделать возможность их обработки как базы тез кц приоритетом»; правила — site_leads.py). Строка
    # журнала пишется до раскладки в базу: Тильда ждёт ответа 5 секунд, заявка не должна потеряться на сбое раскладки.
    #   tranid               номер заявки Тильды — повторная отправка той же заявки не задваивается
    #   key_id / key_department_id  ключ партнёра, которым пришла, и его отдел (куда класть)
    #   info                 ответы анкеты коротко («тариф Комфорт, новый водитель, каз.») — телефон и журнал
    #   fields               поля анкеты как пришли, без служебных полей Тильды и ключей доступа
    #   status               pending → loaded / repeat / reopened / kept / invalid; error — добор повторит (tries)
    #   department_id, period, lead_id  куда легла: водитель базы месяца (без FK — журнал переживёт удаление базы)
    #   mirrored_at          легла в базу успешек (tez_leads); mirror_claimed_at — её сейчас кладут (поток или добор)
    """
    CREATE TABLE IF NOT EXISTS dial_list_site_leads (
        id BIGSERIAL PRIMARY KEY,
        source VARCHAR(16) NOT NULL DEFAULT 'tilda',
        tranid VARCHAR(64) NOT NULL DEFAULT '',
        form_id VARCHAR(64) NOT NULL DEFAULT '',
        page_url TEXT NOT NULL DEFAULT '',
        received_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
        key_id INTEGER,
        key_department_id INTEGER,
        phone_norm VARCHAR(16) NOT NULL DEFAULT '',
        full_name TEXT NOT NULL DEFAULT '',
        city VARCHAR(64) NOT NULL DEFAULT '',
        info VARCHAR(200) NOT NULL DEFAULT '',
        fields JSONB NOT NULL DEFAULT '{}'::jsonb,
        status VARCHAR(16) NOT NULL DEFAULT 'pending',
        error TEXT NOT NULL DEFAULT '',
        tries SMALLINT NOT NULL DEFAULT 0,
        department_id INTEGER,
        period DATE,
        lead_id UUID,
        processed_at TIMESTAMP WITH TIME ZONE,
        mirrored_at TIMESTAMP WITH TIME ZONE,
        mirror_claimed_at TIMESTAMP WITH TIME ZONE,
        mirror_tries SMALLINT NOT NULL DEFAULT 0,
        mirror_error TEXT NOT NULL DEFAULT ''
    )
    """,
    # Водитель с заявкой с сайта: когда пришла последняя заявка и ответы её анкеты. Горячая заявка — пока после неё нет
    # разговора (site_leads.hot_sql): автоцикл и «Ещё» дают её первой. NULL — заявок с сайта не было.
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS site_lead_at TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS site_info VARCHAR(200) NOT NULL DEFAULT ''",
    # Откуда загрузка базы: '' — файл руководителя, 'site' — «Заявки с сайта» месяца (один на отдел и месяц, всегда в
    # работе — отметкой «в работу» не отмечается).
    "ALTER TABLE dial_list_lead_batches ADD COLUMN IF NOT EXISTS source VARCHAR(16) NOT NULL DEFAULT ''",
    # Индексов по отметкам проверок (sign_checked_at, trip_checked_at) нет НАМЕРЕННО.
    # Отметку пишет каждая проверка подписи и поездок — у каждого неподписавшего раз в
    # час-три, ~100 тыс. обновлений в сутки. Пока отметка стояла в индексе, обновление было
    # не-HOT: новая версия строки шла во все индексы лида и с полными образами страниц в
    # журнал (замер 15–19.10.2026: 3,3 ГБ WAL за 4 дня — треть всего WAL базы). Выборку
    # «кому пора» (два раза в час, ~13 тыс. неподписавших) Postgres и без индекса делает за
    # те же ~0,1 с: время уходит на сортировку, а не на поиск (EXPLAIN на проде 19.10).
    # Стоят до индексов: это правка таблицы, а не новый индекс.
    "DROP INDEX IF EXISTS idx_dial_list_leads_sign_due",
    "DROP INDEX IF EXISTS idx_dial_list_leads_trip_due",
    # Место на странице под HOT-обновление отметки: без него новая версия строки уходит на
    # другую страницу и снова пишет все индексы. Ставится один раз (ALTER берёт блокировку).
    """
    DO $$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_class
                        WHERE oid = 'dial_list_leads'::regclass
                          AND reloptions @> ARRAY['fillfactor=80']) THEN
            ALTER TABLE dial_list_leads SET (fillfactor = 80);
        END IF;
    END $$
    """,
    # Обзвоны (владелец 05.12.2026: «должна быть возможность создавать новые обзвоны и выбрать цель без создания нового
    # отдела вообще… легко туда подключать операторов»; «быстро создавать новые обзвоны с изменением деталей проверки»).
    # Обзвон — «отдел» раздела без строки в departments: его id стоит в department_id всех таблиц раздела, как у отдела,
    # и движок (база, выдачи, итоги, журнал, режим линий, проверки) работает с ним без правок (campaigns.py). Реестр:
    #   id                  id обзвона: у новых — из dial_list_campaign_ids (с 1 000 000, мимо id отделов); у обзвона,
    #                       который был отделом («Активация» СЗоВ), — id того отдела: данные остаются, где были
    #   owner_department_id чей обзвон: по нему зона руководителя
    #   name                название в переключателе раздела
    #   archived_at         архивный обзвон в переключателе не показывается; данные остаются
    # Проверка обзвона — в его настройках:
    #   check_kind          'trips' — добрал trips_goal поездок (CRM); 'provider' — перешёл на target_provider (Fleet)
    #   target_provider     целевой провайдер ЭДО обзвона 'provider' — как его пишет Fleet; по умолчанию Sapar
    # Внешних ключей на departments у таблиц, куда пишет обзвон, больше нет (снимаются один раз; на готовой схеме guard
    # их не трогает): строки в departments у обзвона нет. Ключи линий (dial_list_line_members) и отчётов удалённого КЦ —
    # всегда отделов — остаются. FK реестра на departments нет намеренно, как у dial_list_operator_modes.
    "CREATE SEQUENCE IF NOT EXISTS dial_list_campaign_ids START WITH 1000000",
    """
    CREATE TABLE IF NOT EXISTS dial_list_campaigns (
        id INTEGER PRIMARY KEY,
        owner_department_id INTEGER NOT NULL,
        name VARCHAR(120) NOT NULL,
        created_by INTEGER,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
        archived_at TIMESTAMP WITH TIME ZONE
    )
    """,
    "ALTER TABLE dial_list_department_settings ADD COLUMN IF NOT EXISTS check_kind VARCHAR(16) NOT NULL DEFAULT 'trips'",
    "ALTER TABLE dial_list_department_settings ADD COLUMN IF NOT EXISTS target_provider VARCHAR(64) NOT NULL DEFAULT 'Sapar'",
    *[f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {table}_department_id_fkey" for table in (
        "dial_list_department_settings", "dial_list_lead_batches", "dial_list_leads", "dial_list_outcomes",
        "dial_list_scripts", "dial_list_script_questions", "dial_list_portions", "dial_list_lead_events",
        "dial_list_outcome_subtypes", "dial_list_offers", "dial_list_wa_messages", "dial_list_routed_calls",
        "dial_list_wa_media")],
    # «Активация» СЗоВ (отдел на линиях удалённого КЦ, 26.11.2026) — первый обзвон; название — как в разделе.
    """
    INSERT INTO dial_list_campaigns (id, owner_department_id, name)
    SELECT s.department_id, s.department_id, 'Активация'
    FROM dial_list_department_settings s
    WHERE s.profile = 'activation' AND s.host_department_id IS NOT NULL
    ON CONFLICT (id) DO NOTHING
    """,
    # Тез КЦ: возврат в обзвон повторной загрузкой (владелец, 14.12.2026: «Вернуть в обзвон с пометкой что он уже был.
    # Если с последней загрузки этого водителя прошло больше 1 месяца то он попадает как новый»). База к месяцу не
    # привязана (12.12.2026), и водитель, по которому обзвон закончен (итог, попытки кончились, вышел на линию), в новом
    # файле был просто повтором.
    #   returned_at       когда файл вернул водителя в обзвон — начало его нового круга: успешку дают разговоры после
    #                     него, «уже работал при загрузке» — заказ до него; NULL — не возвращали
    #   returned_mark     пометка «уже был в базе» (прошлая загрузка — не раньше месяца назад); FALSE — «как новый»
    #   prev_uploaded_at  когда водителя загружали до возврата (для пометки)
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS returned_at TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS returned_mark BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS prev_uploaded_at TIMESTAMP WITH TIME ZONE",
    # Прежний выход на линию возвращённого водителя — в историю (круг: от загрузки или прошлого возврата до нового
    # возврата): «Аналитика» прошлых месяцев и успешки операторов в них от возврата не меняются.
    """
    CREATE TABLE IF NOT EXISTS dial_list_lead_cycles (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        lead_id UUID NOT NULL REFERENCES dial_list_leads(id) ON DELETE CASCADE,
        department_id INTEGER NOT NULL,
        started_at TIMESTAMP WITH TIME ZONE NOT NULL,
        signed_at TIMESTAMP WITH TIME ZONE NOT NULL,
        success_attempt_id UUID,
        success_operator_id INTEGER,
        month_first_order_at TIMESTAMP WITH TIME ZONE,
        closed_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
        batch_id UUID
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_dial_list_lead_cycles_lead ON dial_list_lead_cycles(lead_id)",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_lead_cycles_signed ON dial_list_lead_cycles(department_id, signed_at)",
    # Один лид — максимум в одной ОТКРЫТОЙ выдаче: два оператора не должны
    # звонить одному водителю одновременно.
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_dial_list_assignments_open_lead
        ON dial_list_assignments(lead_id) WHERE state = 'issued'
    """,
    "CREATE INDEX IF NOT EXISTS idx_dial_list_leads_pool ON dial_list_leads(department_id, status, attempts_total, last_attempt_at)",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_assignments_portion ON dial_list_assignments(portion_id)",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_assignments_lead ON dial_list_assignments(lead_id, state)",
    # Выдачи оператора за месяц: «Мой прогресс» и вкладки итогов на телефоне.
    "CREATE INDEX IF NOT EXISTS idx_dial_list_assignments_operator_created ON dial_list_assignments(operator_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_portions_operator_open ON dial_list_portions(operator_id, closed_at)",
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_dial_list_attempts_general_call
        ON dial_list_attempts(general_call_id) WHERE general_call_id IS NOT NULL
    """,
    "CREATE INDEX IF NOT EXISTS idx_dial_list_attempts_assignment ON dial_list_attempts(assignment_id)",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_attempts_operator_state ON dial_list_attempts(operator_id, state)",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_attempts_requested ON dial_list_attempts(requested_at)",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_webhook_log_received ON dial_list_webhook_log(received_at)",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_lead_events_lead ON dial_list_lead_events(lead_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_leads_journal ON dial_list_leads(department_id, updated_at)",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_leads_name ON dial_list_leads(department_id, lower(full_name))",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_leads_period ON dial_list_leads(department_id, period)",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_outcomes_department ON dial_list_outcomes(department_id, position)",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_attempts_outcome ON dial_list_attempts(outcome_id)",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_script_questions_department ON dial_list_script_questions(department_id, position)",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_attempts_pending_outcome ON dial_list_attempts(operator_id) WHERE outcome_id IS NULL AND leg_answered_at IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_outcome_subtypes_outcome ON dial_list_outcome_subtypes(outcome_id, position)",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_attempts_outcome_subtype ON dial_list_attempts(outcome_subtype_id)",
    # ИИН уникален в базе месяца отдела, как и номер: один водитель — одна строка,
    # одна успешка. В DO-блоке: дубль, если он всё же окажется в данных, не должен
    # выключить весь раздел (схема идёт под одним SAVEPOINT) — без индекса дубли
    # ловит проверка при загрузке.
    """
    DO $$
    BEGIN
        CREATE UNIQUE INDEX IF NOT EXISTS uq_dial_list_leads_period_iin
            ON dial_list_leads(department_id, period, iin) WHERE iin <> '';
    EXCEPTION WHEN unique_violation THEN
        RAISE WARNING 'dial_list: в базах есть повторы ИИН — индекс uq_dial_list_leads_period_iin не создан';
    END $$
    """,
    # Успешки оператора по дням (сводка «Операторы», аналитика).
    "CREATE INDEX IF NOT EXISTS idx_dial_list_leads_success_operator"
    " ON dial_list_leads(success_operator_id, signed_at) WHERE success_attempt_id IS NOT NULL",
    # Подписавшие, по кому решение об успешке ещё не принято.
    "CREATE INDEX IF NOT EXISTS idx_dial_list_leads_success_pending ON dial_list_leads(signed_at)"
    " WHERE signed_at IS NOT NULL AND success_resolved_at IS NULL",
    # Сотрудник другого отдела на линии: один человек — одна линия, одна линия —
    # один человек. Только среди действующих привязок: история снятых не мешает.
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_dial_list_line_members_user
        ON dial_list_line_members(user_id) WHERE released_at IS NULL
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_dial_list_line_members_line
        ON dial_list_line_members(department_id, internal_number) WHERE released_at IS NULL
    """,
    # Живые попытки (13.10.2026): один опрос call-details на компанию (live_calls) каждые
    # несколько секунд ищет их по состоянию и возрасту, а «следующий звонок оператора»
    # (superseded_at) и добор исходов — по оператору и времени звонка.
    "CREATE INDEX IF NOT EXISTS idx_dial_list_attempts_live ON dial_list_attempts(requested_at)"
    " WHERE state IN ('requested', 'leg_ringing', 'leg_answered', 'ended')",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_attempts_operator_requested"
    " ON dial_list_attempts(operator_id, requested_at)",
    # Автообзвон Тез (15.10.2026). Пул по сроку — только открытые лиды; свои сроки оператора
    # (перезвон, дожим) — по владельцу. «Кому пора проверять поездки» индекса не имеет — см.
    # выше про отметки проверок.
    "CREATE INDEX IF NOT EXISTS idx_dial_list_leads_next_call ON dial_list_leads(department_id, period, next_call_at)"
    " WHERE status IN ('new', 'in_progress')",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_leads_owner_due ON dial_list_leads(owner_operator_id, owner_call_at)"
    " WHERE owner_operator_id IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_wa_messages_lead ON dial_list_wa_messages(lead_id, created_at)",
    # Звонки с префиксом (#451) — по оператору и времени: сколько и как быстро Binotel их начинал.
    "CREATE INDEX IF NOT EXISTS idx_dial_list_routed_calls_operator ON dial_list_routed_calls(operator_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_attempt_offers_offer ON dial_list_attempt_offers(offer_id)",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_offers_department ON dial_list_offers(department_id, position)",
    # Отмеченные файлы месяца (batch_focus.in_work_sql): пул на каждой выдаче спрашивает, отмечен ли в
    # месяце отдела хоть один файл.
    "CREATE INDEX IF NOT EXISTS idx_dial_list_lead_batches_focused ON dial_list_lead_batches(department_id, period)"
    " WHERE focused",
    # Файлы водителя — прогресс файлов сводки ищет их по водителю.
    "CREATE INDEX IF NOT EXISTS idx_dial_list_batch_leads_lead ON dial_list_batch_leads(lead_id)",
    # Режим линий: кто сейчас работает в обзвоне отдела (сводка «Операторы», вкладка «Линии»).
    "CREATE INDEX IF NOT EXISTS idx_dial_list_operator_modes_department ON dial_list_operator_modes(department_id)",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_attempt_outcomes_outcome ON dial_list_attempt_outcomes(outcome_id)",
    # Комментарии без звонка: последний своего оператора по водителю (строки телефона) и история водителя.
    "CREATE INDEX IF NOT EXISTS idx_dial_list_lead_comments_lead ON dial_list_lead_comments(lead_id, author_id, created_at)",
    # Дополнительный номер — у одного водителя отдела; водителя ищут по основному номеру.
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_dial_list_driver_phones_extra ON dial_list_driver_phones(department_id, extra_phone)",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_driver_phones_main ON dial_list_driver_phones(department_id, phone_norm)",
    # Заявки с сайта (site_leads.py): повторная отправка той же заявки — по номеру заявки Тильды; заявки водителя —
    # история журнала; добор — по времени прихода; горячие заявки базы месяца — подзапросом пула; файл «Заявки с
    # сайта» — один на отдел и месяц.
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_dial_list_site_leads_tranid ON dial_list_site_leads(source, tranid)"
    " WHERE tranid <> ''",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_site_leads_lead ON dial_list_site_leads(lead_id, received_at)",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_site_leads_received ON dial_list_site_leads(received_at)",
    "CREATE INDEX IF NOT EXISTS idx_dial_list_leads_site ON dial_list_leads(department_id, period, site_lead_at)"
    " WHERE site_lead_at IS NOT NULL",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_dial_list_lead_batches_site ON dial_list_lead_batches(department_id, period)"
    " WHERE source = 'site'",
]


def init_dial_list_schema(cursor):
    """Создать/дополнить схему. Безопасно вызывать на каждом старте."""
    for statement in DDL:
        cursor.execute(statement)
