# -*- coding: utf-8 -*-
"""Пояс сессии PostgreSQL — UTC, что бы ни стояло на сервере.

Код портала везде исходит из того, что сессия базы живёт в UTC — так на Render (SHOW TimeZone =
UTC, op_funnel/queries.py, db/schedules.py): `DEFAULT CURRENT_TIMESTAMP` и `NOW()` у колонок
TIMESTAMP без пояса, сравнения таких колонок с NOW(), `::date`, `CURRENT_DATE`, строки
TIMESTAMPTZ, которые фронт режет как UTC. Managed PostgreSQL в Yandex Cloud по умолчанию отдаёт
сессию в Europe/Moscow: 24.11.2026 копия прода на нём отвечала `…+03:00` там, где Render отвечает
`…+00:00` за ту же запись, и новые строки легли бы на три часа вперёд старых. Поэтому пояс
закрепляет само соединение, а не настройка кластера, которую легко потерять при переезде.

Почему SET после подключения, а не стартовый параметр libpq `options=-c TimeZone=UTC`: в облаке
соединения идут через пулер Odyssey (порт 6432), а стартовые параметры пулер может и не пропустить —
тогда отказ подключения был бы у всех. SET держится в сессионном режиме пулера — том же, на котором
работают LISTEN/NOTIFY живых потоков.

Модуль без зависимостей от проекта: его импортируют и пул (db/core.py), и соединения LISTEN
(bot_schedule2.py), и «ИИ-оценка» (call_qa/config.py).

Подпись соединений (раздел «База данных», 07.12.2026). В pg_stat_activity все соединения портала были
«unknown - 10.21.0.18:…» — видно узел кластера, но не процесс: при упоре в предел соединений роли
(25.11.2026: пять подов × пол пула) не понять, кто их держит. Теперь процесс подписывает свои соединения
«icore-<роль>-<под>» (icore-api-x2kqz): libpq берёт имя из PGAPPNAME сам, для любого соединения процесса —
пула, LISTEN, «ИИ-оценки». Стартовый параметр application_name пулер Odyssey пропускает (проверено на проде
07.12.2026: сеанс с именем виден в pg_stat_activity как «<имя> - <адрес>:<порт>»). PGAPPNAME из окружения
(если девопс задаст свой) не перезаписывается.
"""
import os
import re
import socket

import psycopg2
import psycopg2.extensions

SESSION_TIME_ZONE = 'UTC'
APPLICATION_PREFIX = 'icore-'


def process_application_name(role=None, host=None):
    """Имя соединений процесса: «icore-<роль>-<хвост имени пода>».

    Под в k8s — portal-7d9c8b6f5d-x2kqz: хвост после последнего дефиса уникален среди реплик и короток. Только
    латиница и цифры: имя уходит стартовым параметром, и лишний знак не должен стоить подключения."""
    role = str(role if role is not None else (os.getenv('OTP_ROLE') or 'all')).strip().lower()
    role = re.sub(r'[^a-z0-9]', '', role)[:12] or 'all'
    if host is None:
        try:
            host = os.getenv('HOSTNAME') or socket.gethostname() or ''
        except OSError:
            host = ''
    pod = re.sub(r'[^A-Za-z0-9]', '', str(host).rsplit('-', 1)[-1])[:16]
    return APPLICATION_PREFIX + role + ('-' + pod if pod else '')


os.environ.setdefault('PGAPPNAME', process_application_name())


def pin_session_time_zone(conn):
    """Поставить сессии пояс UTC и сразу зафиксировать.

    COMMIT обязателен: SET внутри транзакции, которую потом откатят, откатился бы вместе с ней,
    а соединение пула живёт долго и откатывается после каждой ошибки запроса.
    """
    cursor = conn.cursor()
    try:
        cursor.execute("SET TIME ZONE %s", (SESSION_TIME_ZONE,))
    finally:
        cursor.close()
    conn.commit()


class UtcConnection(psycopg2.extensions.connection):
    """Соединение psycopg2, чья сессия сразу в UTC.

    Подставляется как `connection_factory` и в `psycopg2.connect`, и в пулы psycopg2 — они
    передают её в connect сами, так что пояс получает каждое новое физическое соединение.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        pin_session_time_zone(self)
