"""SQL раздела «Провайдер ЭДО».

Функции принимают ГОТОВЫЙ курсор (из Database._get_cursor) и не управляют ни
транзакцией, ни соединением — как в crm/queries.py и oktell_guard/queries.py.

Тело файла (BYTEA) читается ТОЛЬКО job_file(): список выгрузок и карточка его не
трогают, иначе каждый опрос прогресса тянул бы мегабайты.
"""

import json

import psycopg2
from psycopg2.extras import Json, execute_values

# Колонки карточки, которые уходят в интерфейс. Тела файлов и куки здесь нет и
# быть не должно.
JOB_COLUMNS = (
    'id', 'created_by', 'created_by_name', 'created_at', 'started_at', 'finished_at',
    'status', 'source_name', 'source_size', 'rows_total', 'rows_resolved', 'rows_failed',
    'requests_count', 'progress_percent', 'progress_note', 'duration_ms', 'error',
    'error_code', 'stats', 'file_name', 'file_size', 'attempts',
)

# Сколько дней подтверждение карточкой считается свежим.
#
# Сутки (30.11.2026; было семь). С тех пор как карточкой проверяется каждая строка
# (engine.VERIFY_BY_CARD), недельный кеш стал опасен: 27.11 карточки сказали
# «Бумажный» ~21 тыс. водителей, а 30.11 они уже на Sapar — неделя переписала бы
# сегодняшний ответ вчерашним. Суток хватает на перезапуски и повторы того же дня,
# а кеш лишь подтверждает: расходится с сегодняшним списком — карточку спрашивают
# заново (engine._verify_by_card).
CARD_CACHE_DAYS = 1


def _columns(cursor):
    return [column[0] for column in (cursor.description or [])]


def _row_to_dict(cursor, row):
    if row is None:
        return None
    return dict(zip(_columns(cursor), row))


def _day(value):
    """DATE из базы → «ГГГГ-ММ-ДД», NULL → '': строка результата обхода уезжает
    в контрольную точку (JSONB), а date модуль json не сериализует."""
    return value.isoformat() if hasattr(value, 'isoformat') else str(value or '')


# ── Задания ──────────────────────────────────────────────────────────────────

def create_job(cursor, *, user_id, user_name, source_name, source_bytes,
               owner_instance=None):
    """Карточка «формируется» + исходник. Раздел показывает её сразу, не дожидаясь
    первого запроса в Fleet: обход занимает минуты, и человеку нужно видеть, что
    его файл принят.

    owner_instance — идентификатор процесса, который взялся считать. По нему
    следующий процесс отличает «работа идёт» от «процесс умер вместе с потоком».
    """
    cursor.execute(
        """
        INSERT INTO fleet_edm_jobs (created_by, created_by_name, source_name, source_size,
                                    status, started_at, progress_note, progress_at,
                                    owner_instance)
        VALUES (%s, %s, %s, %s, 'running', NOW(), 'Файл принят, разбираем', NOW(), %s)
        RETURNING id
        """,
        (int(user_id) if user_id else None, (user_name or None),
         (source_name or None), len(source_bytes or b''), (owner_instance or None)),
    )
    job_id = int(cursor.fetchone()[0])
    cursor.execute(
        """
        INSERT INTO fleet_edm_job_files (job_id, kind, file_name, content)
        VALUES (%s, 'source', %s, %s)
        ON CONFLICT (job_id, kind) DO UPDATE SET content = EXCLUDED.content,
                                                 file_name = EXCLUDED.file_name
        """,
        (job_id, (source_name or None), psycopg2.Binary(source_bytes or b'')),
    )
    return job_id


def update_progress(cursor, job_id, *, percent=None, note=None, rows_total=None,
                    rows_resolved=None, requests_count=None):
    """Прогресс живёт в базе, а не в памяти процесса: деплой посреди выгрузки не
    должен превращать «идёт 40%» в пустоту, а сам раздел люди открывают с разных
    вкладок и устройств."""
    sets, params = [], []
    if percent is not None:
        sets.append('progress_percent = %s')
        params.append(max(0, min(100, int(percent))))
    if note is not None:
        sets.append('progress_note = %s')
        params.append(str(note)[:500])
    if rows_total is not None:
        sets.append('rows_total = %s')
        params.append(int(rows_total))
    if rows_resolved is not None:
        sets.append('rows_resolved = %s')
        params.append(int(rows_resolved))
    if requests_count is not None:
        sets.append('requests_count = %s')
        params.append(int(requests_count))
    # Отметку времени ставим всегда, даже если менять больше нечего: по ней
    # видно, что выгрузка жива, — см. orphan_jobs и touch_job.
    sets.append('progress_at = NOW()')
    params.append(int(job_id))
    cursor.execute(
        "UPDATE fleet_edm_jobs SET {} WHERE id = %s".format(', '.join(sets)),
        params,
    )


def finish_job(cursor, job_id, *, file_bytes=None, file_name=None, stats=None,
               error=None, error_code=None, duration_ms=None, rows_total=None,
               rows_resolved=None, rows_failed=None, requests_count=None):
    stats = stats or {}
    cursor.execute(
        """
        UPDATE fleet_edm_jobs
           SET status = %s,
               error = %s,
               error_code = %s,
               file_name = %s,
               file_size = %s,
               rows_total = COALESCE(%s, rows_total),
               rows_resolved = COALESCE(%s, rows_resolved),
               rows_failed = COALESCE(%s, rows_failed),
               requests_count = COALESCE(%s, requests_count),
               -- Длительность считаем от ПЕРВОГО старта, а не от начала последней
               -- попытки: выгрузку могли подхватывать после каждого деплоя, а
               -- человек ждал всё это время целиком.
               duration_ms = COALESCE(
                   %s,
                   (EXTRACT(EPOCH FROM (NOW() - COALESCE(started_at, created_at))) * 1000)::bigint
               ),
               stats = %s,
               progress_percent = CASE WHEN %s THEN 100 ELSE progress_percent END,
               progress_note = NULL,
               finished_at = NOW()
         WHERE id = %s
        """,
        (
            'done' if file_bytes else 'error',
            (str(error)[:2000] if error else None),
            (str(error_code)[:64] if error_code else None),
            (file_name or None),
            (len(file_bytes) if file_bytes else None),
            (int(rows_total) if rows_total is not None else None),
            (int(rows_resolved) if rows_resolved is not None else None),
            (int(rows_failed) if rows_failed is not None else None),
            (int(requests_count) if requests_count is not None else None),
            (int(duration_ms) if duration_ms is not None else None),
            Json(stats),
            bool(file_bytes),
            int(job_id),
        ),
    )
    if file_bytes:
        cursor.execute(
            """
            INSERT INTO fleet_edm_job_files (job_id, kind, file_name, content)
            VALUES (%s, 'result', %s, %s)
            ON CONFLICT (job_id, kind) DO UPDATE SET content = EXCLUDED.content,
                                                     file_name = EXCLUDED.file_name
            """,
            (int(job_id), (file_name or None), psycopg2.Binary(file_bytes)),
        )


# Итоги выгрузки в СПИСКЕ — без построчных перечней: исправления «Бумажных» и
# расхождения контрольной сверки нужны файлу и карточке выгрузки (get_job), а не
# экрану со списком, который опрашивает раздел каждые 5 секунд. 30.11.2026 ответ
# обзора весил 3,5 МБ, из них 1,7 МБ — 15 694 исправления выгрузки №65. Режем в
# запросе, а не в Python: так и старые строки не тянут мегабайты из базы.
LIST_STATS_SQL = "(j.stats #- '{verify,fixed}' #- '{check,mismatched}') AS stats"


def list_jobs(cursor, limit=50, offset=0):
    limit = max(1, min(int(limit or 50), 200))
    offset = max(0, int(offset or 0))
    columns = ', '.join(LIST_STATS_SQL if name == 'stats' else 'j.' + name
                        for name in JOB_COLUMNS)
    cursor.execute(
        """
        SELECT {columns},
               EXISTS (SELECT 1 FROM fleet_edm_job_files f
                        WHERE f.job_id = j.id AND f.kind = 'result') AS has_file
          FROM fleet_edm_jobs j
         ORDER BY created_at DESC, id DESC
         LIMIT %s OFFSET %s
        """.format(columns=columns),
        (limit, offset),
    )
    columns = _columns(cursor)
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def get_job(cursor, job_id):
    cursor.execute(
        """
        SELECT {columns},
               EXISTS (SELECT 1 FROM fleet_edm_job_files f
                        WHERE f.job_id = j.id AND f.kind = 'result') AS has_file
          FROM fleet_edm_jobs j
         WHERE j.id = %s
        """.format(columns=', '.join('j.' + name for name in JOB_COLUMNS)),
        (int(job_id),),
    )
    return _row_to_dict(cursor, cursor.fetchone())


def job_file(cursor, job_id, kind='result'):
    cursor.execute(
        """
        SELECT f.content, COALESCE(f.file_name, j.file_name) AS file_name
          FROM fleet_edm_job_files f
          JOIN fleet_edm_jobs j ON j.id = f.job_id
         WHERE f.job_id = %s AND f.kind = %s
        """,
        (int(job_id), kind),
    )
    row = cursor.fetchone()
    if not row:
        return None
    return {'content': bytes(row[0]), 'file_name': row[1]}


def has_running_job(cursor):
    """Идёт ли уже выгрузка. Второй параллельный обход не сломает данные, но
    вдвое ускорит темп запросов к Fleet — а его лимит мы не знаем."""
    cursor.execute(
        "SELECT id FROM fleet_edm_jobs WHERE status = 'running' ORDER BY id LIMIT 1"
    )
    row = cursor.fetchone()
    return int(row[0]) if row else None


# Залипаний подряд с учётом только что умершей попытки: прожила она дольше
# long_attempt_seconds (от attempt_started_at до последнего удара пульса) — счёт с
# нуля, умерла быстро — плюс одно. Один и тот же текст в orphan_jobs и claim_job:
# решение «закрыть» и «подхватить» обязано считать одинаково.
_STALLS_AFTER_SQL = """
    (CASE WHEN COALESCE(progress_at, started_at, created_at)
               - COALESCE(attempt_started_at, started_at, created_at)
               >= make_interval(secs => %(long_attempt)s)
          THEN 0 ELSE stalls + 1 END)"""

# Попытка, прожившая столько, сделала настоящую работу: её убила выкладка, а не
# клинч в одном месте (клинч падает за минуты — №44: 35 подхватов за полтора часа).
LONG_ATTEMPT_SECONDS = 600


def orphan_jobs(cursor, instance_id, silence_seconds=90, own_silence_seconds=600,
                max_attempts=40, max_attempts_total=150,
                long_attempt_seconds=LONG_ATTEMPT_SECONDS):
    """Выгрузки, за которыми больше никого нет, — их нужно подхватить.

    Поток выгрузки живёт в памяти процесса, а процесс на Render перезапускается
    от каждого пуша в main: 21.08.2026 деплоев было 61, и обе выгрузки того дня
    (6 962 и 15 738 строк) погибли ровно так. Раньше такую карточку закрывали
    ошибкой «запустите заново» — то есть перекладывали работу робота на человека,
    который к тому же не мог знать, сколько раз ещё придётся запускать.

    Отличаем смерть от жизни ДВУМЯ признаками, а не одним:

    * чужой owner_instance + полторы минуты молчания — это точно мёртвый процесс,
      потому что живая выгрузка отмечается в базе каждые 15 секунд (heartbeat);
    * свой owner_instance + десять минут молчания — это уже наш собственный
      подвисший поток; ждём дольше, чтобы не отнять работу у живого.

    Про попытки. Каждый подхват увеличивает attempts, и порог подняли с двенадцати
    до сорока 01.09.2026 — потому что рассуждение под старым числом перестало быть
    верным. Оно звучало так: «двенадцать заведомо больше, чем деплоев успевает
    случиться за одну выгрузку, ведь самая долгая укладывается в четверть часа».
    Укладывалась — пока провайдера брали только из списка. С подтверждением по
    карточкам (см. engine.VERIFY_BY_CARD) выгрузка на 25 126 строк идёт час-два:
    карточка стоит один запрос на человека, а кабинет под нагрузкой отдаёт их
    десятками в минуту. За это время деплоев набегает столько же, сколько раньше
    за всю жизнь выгрузки: 01.09.2026 у живой выгрузки №36 набралось четыре
    попытки за полчаса, и все четыре — чужие деплои, а не сбои.

    Порог всё равно нужен: он ловит выгрузку, которая падает всегда в одном и том
    же месте (такой клинч случился в тот же день — см. card_task в engine.py).
    Но ловить он должен настоящее залипание, а не обычный рабочий день с деплоями.

    27.11.2026 порог считает ЗАЛИПАНИЯ, а не подхваты: max_attempts — попыток
    подряд, умерших быстрее long_attempt_seconds (stalls). Выгрузка №65 на 244 616
    строк — ~37 тысяч карточек, сутки работы одной учёткой; 26.11 её подхватили 12
    раз за 7,5 часа выкладками прода, и каждая попытка до выкладки честно работала
    (10–111 минут). Сорок подхватов всего — это «шесть часов при нынешнем темпе
    перезапусков», а ей нужны сутки. Общий предел max_attempts_total остаётся
    страховкой от клинча, где попытка живёт долго и падает всегда в одном месте.
    """
    params = {'instance': instance_id, 'silence': int(silence_seconds),
              'own_silence': int(own_silence_seconds), 'max_attempts': int(max_attempts),
              'max_total': int(max_attempts_total), 'long_attempt': int(long_attempt_seconds)}
    cursor.execute(
        """
        UPDATE fleet_edm_jobs
           SET status = 'error',
               error = 'Выгрузку прерывали слишком часто — она не смогла дойти до конца.',
               error_code = 'too_many_restarts',
               finished_at = NOW()
         WHERE status = 'running'
           AND ({stalls} >= %(max_attempts)s OR attempts >= %(max_total)s)
           AND COALESCE(progress_at, started_at, created_at)
               < NOW() - make_interval(secs => %(silence)s)
        RETURNING id
        """.format(stalls=_STALLS_AFTER_SQL),
        params,
    )
    exhausted = [int(row[0]) for row in cursor.fetchall()]

    cursor.execute(
        """
        SELECT id
          FROM fleet_edm_jobs
         WHERE status = 'running'
           AND {stalls} < %(max_attempts)s
           AND attempts < %(max_total)s
           AND (""".format(stalls=_STALLS_AFTER_SQL) + """
                 (owner_instance IS DISTINCT FROM %(instance)s
                  AND COALESCE(progress_at, started_at, created_at)
                      < NOW() - make_interval(secs => %(silence)s))
                 OR
                 (owner_instance = %(instance)s
                  AND COALESCE(progress_at, started_at, created_at)
                      < NOW() - make_interval(secs => %(own_silence)s))
               )
         ORDER BY id
        """,
        params,
    )
    return {'resume': [int(row[0]) for row in cursor.fetchall()], 'exhausted': exhausted}


def claim_job(cursor, job_id, instance_id, note=None,
              long_attempt_seconds=LONG_ATTEMPT_SECONDS):
    """Забрать выгрузку себе. Возвращает номер попытки либо None, если её уже
    забрал кто-то другой (на одном инстансе такого не бывает, но условие в
    UPDATE стоит дешевле, чем разбор гонки, если инстансов станет два).

    Заодно закрывается счёт прошлой попытки (stalls, см. orphan_jobs): выражение
    в SET видит строку ДО обновления, то есть её attempt_started_at и последний
    удар пульса."""
    cursor.execute(
        """
        UPDATE fleet_edm_jobs
           SET owner_instance = %(instance)s,
               attempts = attempts + 1,
               stalls = {stalls},
               attempt_started_at = NOW(),
               progress_at = NOW(),
               progress_note = COALESCE(%(note)s, progress_note)
         WHERE id = %(job_id)s
           AND status = 'running'
           AND owner_instance IS DISTINCT FROM %(instance)s
        RETURNING attempts
        """.format(stalls=_STALLS_AFTER_SQL),
        {'instance': instance_id, 'note': (str(note)[:500] if note else None),
         'job_id': int(job_id), 'long_attempt': int(long_attempt_seconds)},
    )
    row = cursor.fetchone()
    return int(row[0]) if row else None


def stop_job(cursor, job_id, by_name=None):
    """Остановить идущую выгрузку по просьбе человека.

    Карточку закрываем ЗДЕСЬ, а поток узнает об этом сам: пульс (`touch_job`)
    увидит, что запись больше не «идёт», и обход поднимет `engine.Cancelled` —
    не позже чем через 15 секунд. Ждать поток здесь было бы неправильно: он в это
    время может висеть в паузе, которую попросил кабинет, а человек уже нажал
    кнопку и ждёт ответа.

    Статус — 'error' с кодом 'stopped', а не отдельный статус: менять CHECK на
    боевой таблице ради одного значения незачем, а интерфейс всё равно рисует
    подпись по коду («Остановлена», серым, без красного).
    """
    cursor.execute(
        """
        UPDATE fleet_edm_jobs
           SET status = 'error',
               error_code = 'stopped',
               error = %s,
               progress_note = NULL,
               finished_at = NOW()
         WHERE id = %s AND status = 'running'
        RETURNING id
        """,
        ('Выгрузку остановил(а) {}'.format(by_name) if by_name else 'Выгрузку остановили',
         int(job_id)),
    )
    return bool(cursor.fetchone())


def delete_job(cursor, job_id):
    """Убрать карточку из истории вместе с файлами и контрольной точкой.

    Идущую не удаляем — сначала остановить: иначе поток продолжал бы писать
    контрольную точку в удалённое задание и падал бы на чужой ошибке.

    Файлы и строки контрольной точки уходят сами — на них ON DELETE CASCADE.
    """
    cursor.execute(
        "DELETE FROM fleet_edm_jobs WHERE id = %s AND status <> 'running' RETURNING id",
        (int(job_id),),
    )
    return bool(cursor.fetchone())


def release_job(cursor, job_id, instance_id, note=None):
    """Отдать выгрузку обратно в общую очередь, оставив её «идущей».

    Нужно, когда обход прервался не смертью процесса, а отказом кабинета: поток
    закончился, а работа — нет. Владельца обнуляем НАМЕРЕННО: подхват берёт только
    записи с чужим владельцем, и без этого обнуления выгрузка ждала бы своего же
    процесса, который её уже бросил.
    """
    cursor.execute(
        """
        UPDATE fleet_edm_jobs
           SET owner_instance = NULL,
               progress_note = COALESCE(%s, progress_note),
               progress_at = NOW()
         WHERE id = %s AND status = 'running' AND owner_instance = %s
        RETURNING id
        """,
        ((str(note)[:500] if note else None), int(job_id), instance_id),
    )
    return bool(cursor.fetchone())


def touch_job(cursor, job_id, instance_id):
    """Сердцебиение: «я живой». Возвращает статус и владельца — по ним поток
    понимает, что карточку у него отняли (или закрыли), и останавливается сам.

    Без этого удара пульса раздел убивал СВОИ ЖЕ живые выгрузки: прогресс
    писался только на границах раундов, а добор карточками на прогоне 21.08.2026
    молчал двадцать минут — сторож справедливо счёл выгрузку мёртвой, хотя она
    работала (и продолжала работать ещё двадцать минут, впустую).
    """
    cursor.execute(
        """
        UPDATE fleet_edm_jobs SET progress_at = NOW()
         WHERE id = %s AND status = 'running' AND owner_instance = %s
        RETURNING status, owner_instance, attempts
        """,
        (int(job_id), instance_id),
    )
    row = cursor.fetchone()
    if row:
        return {'status': row[0], 'owner_instance': row[1], 'attempts': int(row[2]),
                'mine': True}
    cursor.execute(
        "SELECT status, owner_instance, attempts FROM fleet_edm_jobs WHERE id = %s",
        (int(job_id),),
    )
    row = cursor.fetchone()
    if not row:
        return {'status': 'gone', 'owner_instance': None, 'attempts': 0, 'mine': False}
    return {'status': row[0], 'owner_instance': row[1], 'attempts': int(row[2]),
            'mine': False}


# ── Контрольная точка обхода ─────────────────────────────────────────────────

def save_checkpoint(cursor, job_id, *, rows=None, checkpoint=None):
    """Найденное — в базу. rows: [(contractor_id, park_id, payload|None), …].

    ON CONFLICT DO UPDATE, а не DO NOTHING: сначала прилетает «парк нашли»
    (payload NULL), позже по той же строке — сам провайдер. COALESCE у park_id
    защищает от обратного порядка: добор карточкой знает провайдера и парк, а
    строка «парк без провайдера» может прийти после него из соседнего сегмента.
    """
    if rows:
        execute_values(
            cursor,
            """
            INSERT INTO fleet_edm_job_rows (job_id, contractor_id, park_id, payload)
            VALUES %s
            ON CONFLICT (job_id, contractor_id) DO UPDATE
                SET park_id = COALESCE(EXCLUDED.park_id, fleet_edm_job_rows.park_id),
                    payload = COALESCE(EXCLUDED.payload, fleet_edm_job_rows.payload)
            """,
            [(int(job_id), str(cid), (park or None), (Json(payload) if payload else None))
             for cid, park, payload in rows],
            page_size=500,
        )
    if checkpoint is not None:
        cursor.execute(
            "UPDATE fleet_edm_jobs SET checkpoint = %s, progress_at = NOW() WHERE id = %s",
            (Json(checkpoint), int(job_id)),
        )


def load_checkpoint(cursor, job_id):
    """Что уже сделано по этой выгрузке: результаты, найденные парки и этапы."""
    cursor.execute(
        "SELECT checkpoint FROM fleet_edm_jobs WHERE id = %s", (int(job_id),))
    row = cursor.fetchone()
    stages = (row[0] if row else None) or {}
    cursor.execute(
        "SELECT contractor_id, park_id, payload FROM fleet_edm_job_rows WHERE job_id = %s",
        (int(job_id),),
    )
    results, parks = {}, {}
    for contractor_id, park_id, payload in cursor.fetchall():
        if park_id:
            parks[contractor_id] = park_id
        if payload:
            results[contractor_id] = payload
    return {'results': results, 'parks': parks, 'stages': stages}


# ── Подтверждённые карточкой провайдеры (общие для всех выгрузок) ────────────

def load_known_providers(cursor, contractor_ids, max_age_days):
    """Что про этих людей известно за последние max_age_days — с датой и парком.

    В отличие от load_card_providers, отдаёт и дату: вызывающий сам решает, чему
    из этого верить (настоящему провайдеру — да, «бумажному» — нет; срок и
    правило — engine.KNOWN_PROVIDER_DAYS), а дата уходит в комментарий строки
    отчёта. Возвращает {contractor_id: {'provider_name', 'park_id', 'checked_at',
    'provider_changed_at'}}; дата смены провайдера — «ГГГГ-ММ-ДД» или ''.
    """
    ids = [str(cid) for cid in (contractor_ids or []) if cid]
    if not ids:
        return {}
    cursor.execute(
        """
        SELECT contractor_id, provider_name, park_id, checked_at, provider_changed_at
          FROM fleet_edm_card_providers
         WHERE contractor_id = ANY(%s)
           AND checked_at > NOW() - (%s || ' days')::INTERVAL
        """,
        (ids, str(int(max_age_days))),
    )
    return {row[0]: {'provider_name': row[1], 'park_id': row[2], 'checked_at': row[3],
                     'provider_changed_at': _day(row[4])}
            for row in cursor.fetchall()}


def load_card_providers(cursor, contractor_ids, max_age_days=CARD_CACHE_DAYS):
    """Что карточка говорила про этих людей и не протухло ли это.

    Возвращает {contractor_id: {'provider_name', 'provider_changed_at'}}; дата
    смены провайдера — «ГГГГ-ММ-ДД» или '' («в карточке даты нет»). Строки старше
    срока не отдаём вовсе: провайдера меняют, и подтверждение двухнедельной
    давности — это уже не подтверждение, а прошлогодний снимок. И записи, где дату
    из карточки не читали (до IC-371), тоже не отдаём: для файла это не ответ, и
    карточку спросят заново.
    """
    ids = [str(cid) for cid in (contractor_ids or []) if cid]
    if not ids:
        return {}
    cursor.execute(
        """
        SELECT contractor_id, provider_name, provider_changed_at
          FROM fleet_edm_card_providers
         WHERE contractor_id = ANY(%s)
           AND checked_at > NOW() - (%s || ' days')::INTERVAL
           AND changed_at_read
        """,
        (ids, str(int(max_age_days))),
    )
    return {row[0]: {'provider_name': row[1], 'provider_changed_at': _day(row[2])}
            for row in cursor.fetchall()}


def save_card_providers(cursor, rows):
    """rows: [(contractor_id, park_id, provider_name, provider_changed_at), …];
    дата — «ГГГГ-ММ-ДД» или '' («в карточке даты нет»).

    Пишем и совпавшие, и расходящиеся: смысл кеша в том, чтобы НЕ спрашивать
    второй раз, а совпавших как раз большинство. checked_at обновляем всегда —
    иначе строка протухнет по первой записи и её спросят заново.

    Строка из трёх полей (без даты) — ответ без даты: пишется с changed_at_read =
    FALSE, и кеш её как подтверждение не отдаст (см. load_card_providers).

    Имя сменилось — прежнее остаётся в previous_provider_name (пустое имя сменой не
    считается: это ответ «провайдера нет» про сотрудника парка).
    """
    if not rows:
        return 0
    values = []
    for row in rows:
        cid, park, name = row[0], row[1], row[2]
        read = len(row) > 3
        changed_at = str(row[3] or '').strip()[:10] if read else ''
        values.append((str(cid), (park or None), str(name or ''), changed_at or None, read))
    execute_values(
        cursor,
        """
        INSERT INTO fleet_edm_card_providers (contractor_id, park_id, provider_name,
                                              provider_changed_at, changed_at_read)
        VALUES %s
        ON CONFLICT (contractor_id) DO UPDATE
            SET park_id = COALESCE(EXCLUDED.park_id, fleet_edm_card_providers.park_id),
                previous_provider_name = CASE
                    WHEN EXCLUDED.provider_name <> '' AND fleet_edm_card_providers.provider_name <> ''
                         AND EXCLUDED.provider_name <> fleet_edm_card_providers.provider_name
                    THEN fleet_edm_card_providers.provider_name
                    ELSE fleet_edm_card_providers.previous_provider_name END,
                provider_name = EXCLUDED.provider_name,
                provider_changed_at = EXCLUDED.provider_changed_at,
                changed_at_read = EXCLUDED.changed_at_read,
                checked_at = NOW()
        """,
        values,
        template='(%s, %s, %s, %s::date, %s)',
        page_size=500,
    )
    return len(rows)


def drop_checkpoint(cursor, job_id):
    """Выгрузка дошла до конца — контрольная точка больше не нужна. Файл с
    результатом уже лежит в fleet_edm_job_files, а держать рядом ещё и 15 тысяч
    строк с ФИО и телефонами по каждому заданию значит хранить одно и то же
    дважды (см. never-commit-personal-data: чем меньше копий, тем лучше)."""
    cursor.execute("DELETE FROM fleet_edm_job_rows WHERE job_id = %s", (int(job_id),))
    cursor.execute("UPDATE fleet_edm_jobs SET checkpoint = NULL WHERE id = %s",
                   (int(job_id),))
    return cursor.rowcount


def cleanup(cursor, files_days=60, checkpoint_days=3):
    """Тела файлов старше срока удаляем, карточки оставляем: история выгрузок —
    это две сотни коротких строк, а файлы — десятки мегабайт каждый.

    Контрольные точки живут гораздо меньше: они нужны, только пока выгрузку ещё
    можно продолжить. У завершённых заданий их сносит drop_checkpoint, здесь —
    подчистка за упавшими.
    """
    cursor.execute(
        """
        DELETE FROM fleet_edm_job_files
         WHERE job_id IN (SELECT id FROM fleet_edm_jobs
                           WHERE created_at < NOW() - make_interval(days => %s))
        """,
        (int(files_days),),
    )
    removed = cursor.rowcount
    cursor.execute(
        """
        DELETE FROM fleet_edm_job_rows
         WHERE job_id IN (SELECT id FROM fleet_edm_jobs
                           WHERE status <> 'running'
                             AND COALESCE(finished_at, created_at)
                                 < NOW() - make_interval(days => %s))
        """,
        (int(checkpoint_days),),
    )
    return removed


# ── Сессия кабинета ──────────────────────────────────────────────────────────

def save_session(cursor, *, cookies, user_agent=None, account=None, parks_count=None,
                 updated_by=None):
    """cookies — список словарей playwright/браузера либо {name: value}."""
    payload = json.dumps(cookies, ensure_ascii=False)
    cursor.execute(
        """
        INSERT INTO fleet_edm_session (id, cookies, user_agent, account, parks_count,
                                       updated_at, updated_by, last_ok_at, last_error)
        VALUES (1, %s, %s, %s, %s, NOW(), %s, NOW(), NULL)
        ON CONFLICT (id) DO UPDATE
            SET cookies = EXCLUDED.cookies,
                user_agent = EXCLUDED.user_agent,
                account = EXCLUDED.account,
                parks_count = EXCLUDED.parks_count,
                updated_at = NOW(),
                updated_by = EXCLUDED.updated_by,
                last_ok_at = NOW(),
                last_error = NULL
        """,
        (payload, (user_agent or None), (account or None),
         (int(parks_count) if parks_count else None),
         (int(updated_by) if updated_by else None)),
    )


def load_session(cursor):
    """Полная строка ВМЕСТЕ с куками — только для клиента Fleet."""
    cursor.execute(
        """
        SELECT cookies, user_agent, account, parks_count, updated_at, last_ok_at, last_error
          FROM fleet_edm_session WHERE id = 1
        """
    )
    row = _row_to_dict(cursor, cursor.fetchone())
    if not row:
        return None
    try:
        row['cookies'] = json.loads(row['cookies'] or '[]')
    except (TypeError, ValueError):
        row['cookies'] = []
    return row


def session_status(cursor):
    """То же самое БЕЗ кук — это уходит в интерфейс."""
    row = load_session(cursor)
    if not row:
        return {'configured': False}
    row.pop('cookies', None)
    row['configured'] = True
    return row


def load_helper_sessions(cursor):
    """Куки ДРУГИХ учёток того же кабинета — дополнительных (fleet_edm_extra_sessions,
    kind 'extra', 27.11.2026), кроме тех, чей вход уже признан мёртвым (last_error):
    их вернёт новый вход. Нет таблицы — обходимся тем, что есть, это не ошибка.

    Лимит на карточки у кабинета — на учётку (измерено 28.10.2026: ~22 ответа в
    минуту, чужой парк и чужой адрес не помогают, а вторая учётка отвечает 200,
    пока первая получает 429). Значит каждая учётка — ещё 22 карточки в минуту.

    Учётку раздела «Рассылки» (driver_mailing_session, ooz@) отсюда НЕ берём с
    02.12.2026 — решение владельца. С 28.10 она помогала с карточками, а с 01.12,
    когда своей учётки у раздела не стало, вела выгрузки основной: 01.12 под ней
    ушло около 14 тысяч запросов, а 30.11 Яндекс уже требовал подтвердить её
    телефон. Это единственная учётка с правом рассылки во всех 89 диспетчерских:
    заблокируют её — встанут рассылки водителям. Выгрузки идут дополнительными
    учётками (02.12: bot_1 и bot_2 видят все 89 диспетчерских). Этим же набором
    ходит активация удалённого КЦ (dial_list/activation_sources.FleetSource).
    """
    cursor.execute("SELECT to_regclass('fleet_edm_extra_sessions')")
    row = cursor.fetchone()
    if not row or not row[0]:
        return []
    helpers = []
    for row in extra_sessions(cursor, with_cookies=True):
        if row.get('cookies') and not row.get('last_error'):
            row['kind'] = 'extra'
            helpers.append(row)
    return helpers


def _parse_cookies(row):
    """Куки строки сессии из текста JSON — на месте; битые — пустой список."""
    try:
        row['cookies'] = json.loads(row.get('cookies') or '[]')
    except (TypeError, ValueError):
        row['cookies'] = []
    return row['cookies']


# ── Дополнительные учётки (27.11.2026) ───────────────────────────────────────

def save_extra_session(cursor, *, account, cookies, user_agent=None, parks_count=None,
                       updated_by=None):
    """Учётка, проверенная живым запросом (routes), — по логину: повторный вход
    той же учёткой заменяет куки и снимает отметку об ошибке."""
    cursor.execute(
        """
        INSERT INTO fleet_edm_extra_sessions (account, cookies, user_agent, parks_count,
                                              updated_at, updated_by, last_ok_at, last_error)
        VALUES (%s, %s, %s, %s, NOW(), %s, NOW(), NULL)
        ON CONFLICT (account) DO UPDATE
            SET cookies = EXCLUDED.cookies,
                user_agent = EXCLUDED.user_agent,
                parks_count = EXCLUDED.parks_count,
                updated_at = NOW(),
                updated_by = EXCLUDED.updated_by,
                last_ok_at = NOW(),
                last_error = NULL
        """,
        (str(account), json.dumps(cookies, ensure_ascii=False), (user_agent or None),
         (int(parks_count) if parks_count else None),
         (int(updated_by) if updated_by else None)),
    )


def extra_sessions(cursor, with_cookies=False):
    """Дополнительные учётки по логину. Без with_cookies — для экрана (кук нет)."""
    cursor.execute(
        """
        SELECT account, cookies, user_agent, parks_count, updated_at, last_ok_at, last_error
          FROM fleet_edm_extra_sessions ORDER BY account
        """
    )
    columns = _columns(cursor)
    rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
    for row in rows:
        if with_cookies:
            _parse_cookies(row)
        else:
            row.pop('cookies', None)
            row.pop('user_agent', None)
    return rows


def extra_status(cursor, with_cookies=False):
    """Дополнительные учётки для экрана — без кук (with_cookies — для проверки
    связи); таблицы ещё нет (схема не догнала посреди выкладки) — пусто, а не
    упавшая ручка раздела."""
    cursor.execute("SELECT to_regclass('fleet_edm_extra_sessions')")
    row = cursor.fetchone()
    if not row or not row[0]:
        return []
    return extra_sessions(cursor, with_cookies=with_cookies)


def delete_extra_session(cursor, account):
    cursor.execute("DELETE FROM fleet_edm_extra_sessions WHERE account = %s RETURNING account",
                   (str(account),))
    return bool(cursor.fetchone())


def mark_extra_session(cursor, account, error=None, parks_count=None):
    """Итог проверки учётки: error — вход не действует (401, нет диспетчерских),
    None — жива (parks_count — сколько диспетчерских она видит сейчас). Сбои сети
    сюда не пишут: из-за моргнувшего кабинета учётка выпала бы из помощниц до
    нового входа."""
    if error:
        cursor.execute(
            "UPDATE fleet_edm_extra_sessions SET last_error = %s WHERE account = %s",
            (str(error)[:500], str(account)))
    else:
        cursor.execute(
            "UPDATE fleet_edm_extra_sessions SET last_ok_at = NOW(), last_error = NULL, "
            "parks_count = COALESCE(%s, parks_count) WHERE account = %s",
            ((int(parks_count) if parks_count else None), str(account)))


def fallback_status(cursor):
    """Запасная учётка (та же строка «Рассылок») БЕЗ кук — для экрана: жива ли
    она, когда своя не действует (см. accounts.choose). «Жива» здесь — то, что
    знает база: «Рассылки» отмечают в своей строке и успех, и 401."""
    cursor.execute("SELECT to_regclass('driver_mailing_session')")
    row = cursor.fetchone()
    if not row or not row[0]:
        return {'configured': False}
    cursor.execute(
        """
        SELECT account, parks_count, updated_at, last_ok_at, last_error,
               COALESCE(BTRIM(cookies), '') NOT IN ('', '[]', '{}') AS configured
          FROM driver_mailing_session WHERE id = 1
        """
    )
    row = _row_to_dict(cursor, cursor.fetchone())
    if not row:
        return {'configured': False}
    row['configured'] = bool(row.get('configured'))
    return row


def mark_session_ok(cursor):
    cursor.execute(
        "UPDATE fleet_edm_session SET last_ok_at = NOW(), last_error = NULL WHERE id = 1"
    )


def mark_session_error(cursor, message):
    cursor.execute(
        "UPDATE fleet_edm_session SET last_error = %s WHERE id = 1",
        (str(message)[:500],),
    )


# ── Кто пришёл ───────────────────────────────────────────────────────────────

def access_context(cursor, user_id):
    """Роль, отдел и возглавляет ли человек отдел.

    Отдельным запросом, а не разбором кортежа из _resolve_requester: там
    пользователь приходит СТРОКОЙ базы, обращение к ней по имени поля молча даёт
    None, а порядок столбцов меняется вместе с чужими правками. На этом уже
    обжигался «Ограничитель Перезвона» — раздел закрывался даже суперадмину.
    """
    if not user_id:
        return None
    cursor.execute(
        """
        SELECT u.id,
               u.name,
               u.role,
               COALESCE(d.code, '')  AS department_code,
               EXISTS (
                   SELECT 1 FROM departments h
                    WHERE h.head_user_id = u.id AND h.is_active
               )                     AS is_department_head,
               COALESCE((
                   SELECT h.code FROM departments h
                    WHERE h.head_user_id = u.id AND h.is_active
                    LIMIT 1
               ), '')                AS headed_department_code
          FROM users u
          LEFT JOIN departments d ON d.id = u.department_id
         WHERE u.id = %(user_id)s
        """,
        {'user_id': int(user_id)},
    )
    return _row_to_dict(cursor, cursor.fetchone())
