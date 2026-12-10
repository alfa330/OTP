"""Схема зон доступа по месту. Разворачивается при старте из Database._init_db (init_qr_geo_schema).

Таблицы:
    qr_geo_zones          зона: город, название, центр и радиус круга;
    qr_geo_rules          кто где проверяется: отдел, группа или сотрудник → зона; zone_id NULL —
                          «Без проверки места» (снимает проверку, заданную отделу или группе);
    qr_geo_session_state  ПОСЛЕДНЯЯ точка сессии и вердикт по ней. Только последняя: маршрут
                          человека порталу не нужен, и хранить его незачем (персональные данные);
    qr_geo_session_device что браузер сессии сказал о своём устройстве (модель, система);
    qr_geo_events         журнал: правки зон и закрытия доступа при выходе из зоны.

Время — TIMESTAMPTZ: «свежесть» точки считается от now() самой базы, без поясов в голове.
Строки сессии уходят каскадом вместе с сессией (ретенция user_sessions).
"""

_SEEN = {'ready': False, 'checked_at': 0.0}
# «Не развернулась» перепроверяем не чаще раза в минуту: проверку зовёт замок QR на каждом запросе.
_RECHECK_SECONDS = 60

_TABLES = [
    """
    CREATE TABLE IF NOT EXISTS qr_geo_zones (
        id          SERIAL PRIMARY KEY,
        name        VARCHAR(120) NOT NULL,
        city        VARCHAR(80) NOT NULL,
        lat         DOUBLE PRECISION NOT NULL CHECK (lat BETWEEN -90 AND 90),
        lng         DOUBLE PRECISION NOT NULL CHECK (lng BETWEEN -180 AND 180),
        radius_m    INTEGER NOT NULL CHECK (radius_m BETWEEN 50 AND 3000),
        created_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
        updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS qr_geo_rules (
        id            SERIAL PRIMARY KEY,
        zone_id       INTEGER REFERENCES qr_geo_zones(id) ON DELETE CASCADE,
        subject_type  VARCHAR(16) NOT NULL CHECK (subject_type IN ('department', 'group', 'user')),
        subject_id    INTEGER NOT NULL,
        added_by      INTEGER REFERENCES users(id) ON DELETE SET NULL,
        added_at      TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS qr_geo_session_state (
        session_id        UUID PRIMARY KEY REFERENCES user_sessions(session_id) ON DELETE CASCADE,
        user_id           INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        lat               DOUBLE PRECISION,
        lng               DOUBLE PRECISION,
        accuracy_m        REAL,
        verdict           VARCHAR(12) NOT NULL CHECK (verdict IN ('inside', 'outside', 'uncertain')),
        zone_id           INTEGER REFERENCES qr_geo_zones(id) ON DELETE SET NULL,
        edge_m            INTEGER,
        checked_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
        outside_since     TIMESTAMPTZ,
        closed_at         TIMESTAMPTZ,
        closed_zone_name  VARCHAR(120)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS qr_geo_session_device (
        session_id        UUID PRIMARY KEY REFERENCES user_sessions(session_id) ON DELETE CASCADE,
        model             VARCHAR(80),
        platform          VARCHAR(40),
        platform_version  VARCHAR(40),
        mobile            BOOLEAN,
        updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS qr_geo_events (
        id          BIGSERIAL PRIMARY KEY,
        created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
        kind        VARCHAR(24) NOT NULL,
        actor_id    INTEGER REFERENCES users(id) ON DELETE SET NULL,
        actor_name  VARCHAR(255),
        zone_id     INTEGER,
        zone_name   VARCHAR(120),
        user_id     INTEGER REFERENCES users(id) ON DELETE SET NULL,
        user_name   VARCHAR(255),
        details     JSONB NOT NULL DEFAULT '{}'::jsonb
    )
    """,
]

_INDEXES = [
    # Сотрудник, группа или отдел в зоне — один раз; в «Без проверки места» — один раз на всё.
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_qr_geo_rules_zone_subject "
    "ON qr_geo_rules(zone_id, subject_type, subject_id) WHERE zone_id IS NOT NULL",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_qr_geo_rules_free_subject "
    "ON qr_geo_rules(subject_type, subject_id) WHERE zone_id IS NULL",
    # Правила человека ищутся по адресату на каждом запросе к закрытому разделу.
    "CREATE INDEX IF NOT EXISTS idx_qr_geo_rules_subject ON qr_geo_rules(subject_type, subject_id)",
    "CREATE INDEX IF NOT EXISTS idx_qr_geo_events_created ON qr_geo_events(created_at DESC, id DESC)",
]


def init_qr_geo_schema(cursor):
    """Разворачивает схему. Курсор из _init_db, транзакцией правит вызывающий."""
    for statement in _TABLES:
        cursor.execute(statement)
    for statement in _INDEXES:
        cursor.execute(statement)


def schema_is_ready(cursor, now=None):
    """Развёрнута ли схема. Да — запоминаем навсегда; нет — перепроверяем раз в минуту.

    Спрашиваем последнюю по порядку таблицу: разворот идёт одним SAVEPOINT, так что есть она —
    есть и остальные.
    """
    import time

    if _SEEN['ready']:
        return True
    moment = time.monotonic() if now is None else now
    if _SEEN['checked_at'] and moment - _SEEN['checked_at'] < _RECHECK_SECONDS:
        return False
    # Без имени схемы — по search_path: на проде это public, в тесте — своя схема теста.
    cursor.execute("SELECT to_regclass('qr_geo_events') IS NOT NULL")
    row = cursor.fetchone()
    _SEEN['ready'] = bool(row and row[0])
    _SEEN['checked_at'] = moment
    return _SEEN['ready']


def forget_readiness():
    """Для тестов: следующая проверка спросит базу заново."""
    _SEEN['ready'] = False
    _SEEN['checked_at'] = 0.0
