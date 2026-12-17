# -*- coding: utf-8 -*-
"""HTTP раздела «Касания» (Flask Blueprint).

Зависимости приходят аргументами фабрики, а не импортом bot_schedule2: тот сам
подключает этот модуль, и обратный импорт был бы циклом (как в wiki/routes.py,
crm/routes.py и parcels/routes.py).

ПОРТАЛ К СТАНЦИИ НЕ ХОДИТ. Станция стоит в корпоративной сети; 25.08.2026 её
вывели наружу через прокси с basic-auth, в тот же день сервис лёг, и доступ
закрыли. Поэтому за данными ходит мост внутри сети (`cdr_bridge/`), а здесь
только два вида ручек:

    /api/cdr/*         разделу — читают нашу базу, наружу не ходят никогда
    /api/cdr/agent/*   мосту — закрыты подписью Ed25519 (CDR_AGENT_KEYS) либо,
                       пока ключей нет, общим токеном CDR_AGENT_TOKEN

Ручки моста намеренно БЕЗ `require_api_key`: у моста нет ни cookie портала, ни
JWT. Проверка идёт первой строкой тела. Основной путь — подпись каждого запроса
закрытым ключом моста (`cdr/agent_auth.py`): портал держит только открытый ключ,
и утечка настроек портала ничего не даёт. Общий токен остался запасным путём на
время переезда: как только на портале задан хотя бы один ключ, токен не
принимается вовсе — два способа входа одновременно это два способа ошибиться.
Токен сверяется `hmac.compare_digest` (обычное `==` утекает его по времени).

Как это выглядит для человека
-----------------------------
Раздел не «строит отчёт по кнопке» и не заводит таблицу заданий. Единица работы —
сутки, и состояние суток само по себе является прогрессом:

    GET  /api/cdr/period   что есть за период + страница таблицы + сводка;
                           недостающие сутки ставит в очередь мосту
    POST /api/cdr/sync     то же явно, с force для перечитывания закрытых суток
    GET  /api/cdr/stats    разрезы по операторам и по дням
    GET  /api/cdr/export   xlsx за период
    GET  /api/cdr/reports/inbound     «Отчёт по входу»: линия по дням и очередям
    POST /api/cdr/directory/refresh   пересобрать справочник номеров
    POST /api/cdr/recording           запись звонка: ссылка плееру или срочный заказ мосту
    GET  /api/cdr/recording/<id>      как там заказ (cdr/recordings.py)

Фронт опрашивает /period, пока `coverage.pending` не станет нулём. Перезапуск
чего угодно — портала, моста, VM — ничего не ломает: незакрытые сутки вернутся в
очередь по возрасту отметки о взятии.

Выгрузка синхронная, в отличие от «Провайдера ЭДО»: там минуты уходили на обход
чужого кабинета, а здесь длинная часть уже произошла, и сборка книги из базы —
это секунды (30 тысяч строк за 4,4 с, замерено 25.08.2026, при потолке waitress
в 120 секунд).
"""

import base64
import binascii
import hmac
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import wraps
from io import BytesIO

from flask import Blueprint, g, jsonify, request, send_file

from . import (access, agent_auth, config, directory as directory_mod, inbound_report,
               inbound_staffing, lead_queries, lead_report, leads as leads_mod, lines as lines_mod,
               missed_config, no_operator, queries, queue_facts, recordings, report, schema,
               staffing_queries, sync, touches as touches_mod, zones)

log = logging.getLogger(__name__)

XLSX_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'

# Страница таблицы. Пятьдесят — как в реестре посылок; больше на экран всё равно
# не помещается, а каждая строка тянет ссылку на запись.
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

# Сколько суток мост забирает за один заход. По одним: сутки читаются секунды, а
# отдавать их надо сразу — иначе прогресс в разделе стоит на месте всю пачку.
AGENT_JOBS_PER_POLL = 1

# Касаний в одних сутках у отдела продаж ~3,4 тысячи (замерено). Сорок тысяч —
# это десятикратный запас; больше похоже не на сутки, а на ошибку моста.
MAX_TOUCHES_PER_DAY = 40000

# Звонков «прямо сейчас в очередях» в одном приращении. Мост сам режет список до двухсот
# (queue_facts.OPEN_CALL_LIMIT); больше — не очередь отдела продаж, а ошибка.
MAX_QUEUE_CALLS = 500

# Сколько молчания считаем обрывом. Мост здоровается не реже раза в минуту, так
# что пять минут — это пять пропущенных ударов, а не «он просто задумался».
BRIDGE_SILENT_MINUTES = 5

# Сколько строк отдаём в файл максимум. Квартал ОП — это ~310 тысяч касаний;
# потолок листа Excel миллион, так что упереться можно только в терпение.
MAX_EXPORT_ROWS = 500000

# Насколько долго справочник номеров считается свежим.
DIRECTORY_TTL_HOURS = 12

# Парк исходящего касания — по очереди, куда уходят входящие на тот же номер
# (cdr/lines.py). Берём входящие за столько суток и держим ответ столько минут:
# номера между парками переводят раз в месяцы, а запрос — GROUP BY по двум месяцам.
LINE_PARKS_WINDOW_DAYS = 60
LINE_PARKS_TTL_MINUTES = 10

# Заказов записей за один опрос моста. Файл разговора — единицы мегабайт, и три за
# заход укладываются в один цикл моста, не задерживая сутки.
AUDIO_JOBS_PER_POLL = 3

# Мост с 1.8.0 ждёт заказов длинным опросом: портал держит запрос, пока заказа нет, и отвечает,
# как только он появился. До этого мост спрашивал раз в минуту, и запись, которая едет три
# секунды, человек ждал минуту-две (15.12.2026, отдел продаж). Заказы такому мосту — по одному:
# за следующим он приходит сразу, и срочный заказ человека ждёт одну чужую запись, а не партию.
AUDIO_WAIT_MAX_SECONDS = 20
# Как часто за время ожидания смотреть в очередь. Заказ мог лечь через другой экземпляр портала,
# поэтому смотрим в базу, а не в память процесса; запрос — по индексу статуса.
AUDIO_RECHECK_SECONDS = 1.0

# Потолок одного файла записи: час разговора в WAV 8 кГц — это 58 МБ, у отдела продаж
# разговоры в минуты. Больше похоже не на запись, а на ошибку.
MAX_AUDIO_BYTES = 30 * 1024 * 1024

# Режим «Сделки». Записей в файл — не больше стольких: месяц «Основы» это ~27 тысяч,
# и на полторы сотни колонок больше двух месяцев в одной книге уже не открывается.
MAX_EXPORT_LEADS = 60000

# Догрузка сделок из источника по кнопке — не длиннее стольких суток за раз: месяц
# «Основы» — это 280 страниц amoCRM плюс столько же пачек контактов.
LEADS_SYNC_MAX_DAYS = 31

# Прогон догрузки, не закрывшийся за это время, считается брошенным — можно начинать новый.
LEADS_SYNC_STALE_MINUTES = 30

# Догрузка идёт в фоне одним потоком: ответ ручке возвращается сразу, а прогресс человек
# видит по журналу прогонов «Воронки ОП» (op_funnel_sync_runs). Один поток — чтобы два
# клика не гнали одну выгрузку дважды параллельно.
_LEAD_SYNC_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix='cdr-leads-sync')

# Автодогрузка карточек. Раздел сам ставит мосту недостающие сутки звонков — так же он сам
# дочитывает карточки: сегодняшние (ночная выгрузка «Воронки ОП» идёт только за закрытые
# сутки, а человек смотрит сегодня) и те, что лежат без телефона (снимок до 16.09.2026 их
# не хранил). Человек пришёл за данными, а не за кнопкой «а теперь загрузите их».
LEADS_AUTO_TODAY_MINUTES = 30      # сегодняшние карточки перечитываются не чаще
LEADS_AUTO_BACKFILL_HOURS = 6      # добор телефонов повторяется не чаще, если счётчик не сдвинулся
# Состояние автодогрузки на источник. В памяти процесса: экземпляр на Render один, а
# переживать перезапуск этому состоянию незачем — оно только не даёт запускать одно и то
# же дважды.
_LEAD_AUTO = {}


def build_cdr_blueprint(*, db, require_api_key, build_cors_preflight_response,
                        resolve_requester, excel_text_warning=None, store_audio=None,
                        archived_audio=None, copy_archived_audio=None, share_call_end_parties=None,
                        inbound_line_numbers=None, sign_audio=None, audio_ttl_seconds=900,
                        portal_url=None):
    """Своего пула у раздела нет и не нужно: тяжёлую работу делает мост внутри
    корпоративной сети, а портал только читает свою базу и собирает книгу.

    store_audio(linkedid, audio_bytes, content_type, imported_call_id) -> audio_path —
    куда класть присланную мостом запись разговора (облако портала) и кому её
    приписать. Своего хранилища у раздела нет; без этого аргумента ручка приёма
    записей отвечает отказом, а заказы остаются в очереди.

    archived_audio(recording_url) -> (audio_path, байт) или None — где запись лежит в архиве в
    облаке, когда станции её нет (мост получил 404): записи до переезда АТС 11.12.2026 остались
    на офисном хранилище старой станции, часть их лежит в архиве (cdr/archive.py). Без
    этого аргумента «файла нет» закрывает заказ, как раньше.

    copy_archived_audio(архивный audio_path, linkedid, imported_call_id) -> audio_path — копия
    к записям портала для строки журнала: запись оценки хранится у нас, а не в архиве. Копирует
    само облако. Через портал файл не идёт ни в одном случае: на проде скачивание из облака
    Google в трети случаев висело 55–208 секунд (14–15.12.2026), и звонки за 1–10 декабря
    журнал ждал минутами.

    share_call_end_parties() -> сколько обновлено — дописать, кто положил трубку, звонкам
    журнала оценок, взятым раньше, чем это стало известно (исходящим до моста 1.6.0
    стороны не знал никто): по всем касаниям, где она уже есть. Своего журнала у раздела
    нет; без этого аргумента сутки просто сохраняются.

    sign_audio(audio_path) -> временная ссылка на запись в облаке для плеера раздела, живёт
    audio_ttl_seconds. Без этого аргумента готовая запись отдаётся отказом: играть нечего.

    portal_url — адрес портала для ссылок на записи: в файлах Excel и в таблице ссылка ведёт на
    плеер раздела (?view=touches&rec=<linkedid>), а не на станцию. Без него остаётся ссылка
    станции, как раньше.

    inbound_line_numbers — {очередь: номера линий} для колонки «Номера» «Отчёта по входу».
    Таблица номеров компании лежит в конфиге линий монолита, а не в пакете (репозиторий
    публичный, и место для неё одно); без аргумента отчёт собирается с пустой колонкой."""
    bp = Blueprint('cdr', __name__, url_prefix='/api/cdr')

    # {номер: очередь} для подписи парка и момент, когда его собрали. Экземпляр портала
    # один, поэтому кэш в памяти процесса честный; перезапуск просто соберёт его заново.
    line_parks = {'map': None, 'dead': frozenset(), 'at': None}

    # ── каркас пользовательского роута ───────────────────────────────────────

    def cdr_route(rule, methods=('GET',)):
        all_methods = tuple(methods) + ('OPTIONS',)

        def decorator(handler):
            @bp.route(rule, methods=list(all_methods), endpoint=handler.__name__)
            @require_api_key
            @wraps(handler)
            def wrapper(*args, **kwargs):
                if request.method == 'OPTIONS':
                    return build_cors_preflight_response()
                try:
                    requester_id, _row, error = resolve_requester()
                    if error:
                        message, status = error
                        return jsonify({"error": message}), status
                    with db._get_cursor() as cursor:
                        if not schema.schema_is_ready(cursor):
                            return jsonify({
                                "error": "Раздел «Касания» не развернулся: нет таблиц. "
                                         "Смотрите логи старта приложения.",
                                "code": "CDR_SCHEMA_MISSING",
                            }), 503
                        ctx = queries.load_access_context(cursor, requester_id)
                    if not ctx:
                        return jsonify({"error": "Пользователь не найден"}), 404
                    # Гейт здесь, а не в обработчиках: спрятанный пункт меню
                    # доступом не является, раздел открывается и прямым адресом.
                    if not access.can_open_section(ctx):
                        return jsonify({"error": "Раздел «Касания» вам не открыт",
                                        "code": "CDR_SECTION_CLOSED"}), 403
                    return handler(*args, ctx=ctx, **kwargs)
                except ValueError as exc:
                    return jsonify({"error": str(exc)}), 400
                except Exception as exc:  # noqa: BLE001
                    logging.exception('Касания: ошибка в %s', rule)
                    return jsonify({"error": "Внутренняя ошибка раздела «Касания»",
                                    "detail": str(exc)[:200]}), 500
            return wrapper
        return decorator

    # ── каркас роута моста ───────────────────────────────────────────────────

    def _authenticate_agent():
        """Кто стучится: (идентификатор ключа | None, готовый отказ | None).

        Заданы ключи — проверяется только подпись; заголовок с токеном при этом
        игнорируется даже правильный. Ключей нет — старый путь с токеном.
        Не настроено ничего (503) и не сошлось (401) — разные коды: мост должен
        отличать «портал ещё не готов» от «ключ протух». Причина отказа уходит в
        журнал, а не наружу: чужому незачем знать, на чём он споткнулся.
        """
        raw_keys = config.agent_keys_raw()
        if raw_keys:
            try:
                keys = agent_auth.parse_public_keys(raw_keys)
            except ValueError as exc:
                # Кривая настройка закрывает вход целиком, а не открывает его.
                log.error('Касания: CDR_AGENT_KEYS задан с ошибкой: %s', exc)
                return None, (jsonify({"error": "Мост не настроен на сервере: ключи "
                                                "заданы с ошибкой"}), 503)
            kid, reason = agent_auth.verify(
                request.headers, request.method, request.path,
                request.get_data(cache=True), keys)
            if kid is None:
                log.warning('Касания: мост не авторизован — %s', reason)
                return None, (jsonify({"error": "Мост не авторизован"}), 401)
            return kid, None
        expected = config.agent_token()
        if not expected:
            return None, (jsonify({"error": "Мост не настроен на сервере: не заданы ни "
                                            "CDR_AGENT_KEYS, ни CDR_AGENT_TOKEN"}), 503)
        provided = (request.headers.get('X-Agent-Token') or '').strip()
        if not provided or not _same_token(provided, expected):
            return None, (jsonify({"error": "Мост не авторизован"}), 401)
        return None, None

    def agent_route(rule):
        """Без require_api_key: у моста нет ни cookie портала, ни JWT — см.
        _authenticate_agent. Идентификатор ключа кладётся в g, чтобы ручка
        могла записать, кем именно подписан запрос."""
        def decorator(handler):
            @bp.route(rule, methods=['POST', 'OPTIONS'], endpoint='agent_' + handler.__name__)
            @wraps(handler)
            def wrapper(*args, **kwargs):
                if request.method == 'OPTIONS':
                    return build_cors_preflight_response()
                agent_key, refusal = _authenticate_agent()
                if refusal is not None:
                    return refusal
                g.cdr_agent_key = agent_key
                try:
                    payload = request.get_json(silent=True) or {}
                    return handler(payload, *args, **kwargs)
                except ValueError as exc:
                    return jsonify({"error": str(exc)}), 400
                except Exception as exc:  # noqa: BLE001
                    logging.exception('Касания: ошибка в ручке моста %s', rule)
                    return jsonify({"error": "Внутренняя ошибка",
                                    "detail": str(exc)[:200]}), 500
            return wrapper
        return decorator

    # ── разбор параметров ────────────────────────────────────────────────────

    def _period():
        day_from = sync.parse_day(request.args.get('date_from'), 'дату начала')
        day_to = sync.parse_day(request.args.get('date_to'), 'дату конца')
        if day_to < day_from:
            day_from, day_to = day_to, day_from
        span = (day_to - day_from).days + 1
        if span > sync.MAX_PERIOD_DAYS:
            raise ValueError(
                'Период %d суток — это слишком много за раз. Максимум %d: сутки '
                'отдела продаж это около 23 тысяч строк на станции.'
                % (span, sync.MAX_PERIOD_DAYS))
        return day_from, day_to

    def _filters():
        def clean(name, limit=48):
            return (str(request.args.get(name) or '').strip()[:limit]) or None
        filters = {
            'call_type': clean('call_type'),
            'result': clean('result'),
            'ext': clean('ext', 8),
            'queue': clean('queue', 8),
            'park': clean('park', 64),
            # Телефон ищем по вхождению: человек помнит четыре последние цифры.
            'phone': ''.join(ch for ch in str(request.args.get('phone') or '')
                             if ch.isdigit())[:16] or None,
            'talked_only': str(request.args.get('talked_only') or '').lower()
                           in ('1', 'true', 'yes'),
            # Только звонки, по которым робот пропущенных завёл сделку (задача #291).
            'amo_only': str(request.args.get('amo') or '').lower() in ('1', 'true', 'yes'),
        }
        if filters['park']:
            # Парк не колонка, а вывод из номера и очереди: SQL получает готовые списки.
            filters['park_filter'] = lines_mod.park_filter(filters['park'], _known_lines())
        return filters

    def _line_maps():
        """({наш номер: очередь парка}, номера, с которых входящие до очереди не доходят) —
        по входящим последних двух месяцев, из кэша.

        Номеру без своей очереди парк достаётся от соседа по исходящему маршруту станции
        (lines.borrow_route_parks): владелец 09.12.2026 — у пропущенного «парк линии всегда
        заполнен». Тем же справочником подписываются строки и строится фильтр по парку."""
        now = queries.now_almaty()
        at = line_parks['at']
        if line_parks['map'] is not None and at is not None \
                and now - at < timedelta(minutes=LINE_PARKS_TTL_MINUTES):
            return line_parks['map'], line_parks['dead']
        since = queries.today_almaty() - timedelta(days=LINE_PARKS_WINDOW_DAYS)
        with db._get_cursor() as cursor:
            rows = queries.line_queue_rows(cursor, since)
        try:
            # Своей транзакцией: имена маршрутов — подсказка парку, а не данные раздела, и сбой
            # их чтения (таблица коннектора другой схемы) не должен ронять «Касания» целиком.
            with db._get_cursor() as cursor:
                route_names = queries.station_line_names(cursor)
        except Exception:  # noqa: BLE001
            log.exception('Касания: имена исходящих маршрутов станции не прочитались')
            route_names = {}
        known = lines_mod.borrow_route_parks(lines_mod.line_queues(rows), route_names)
        dead = no_operator.dead_lines(rows)
        line_parks.update({'map': known, 'dead': dead, 'at': now})
        return known, dead

    def _known_lines():
        return _line_maps()[0]

    def _filters_note(filters):
        labels = {'call_type': 'тип', 'result': 'результат', 'ext': 'внутренний номер',
                  'queue': 'очередь', 'park': 'таксопарк', 'phone': 'телефон'}
        parts = ['%s = %s' % (labels[key], filters[key])
                 for key in labels if filters.get(key)]
        if filters.get('talked_only'):
            parts.append('только состоявшиеся разговоры')
        if filters.get('amo_only'):
            # Фильтр берёт обе CRM робота пропущенных: amoCRM до переадресации и Syntony после
            # (SALES-4) — подпись та же, что у фильтра на экране.
            parts.append('только переданные в CRM')
        return '; '.join(parts)

    # ── справочник номеров ───────────────────────────────────────────────────

    def _ensure_directory(force=False):
        """Свежий справочник, при необходимости пересобранный.

        Наружу не ходит: справочник агентов станции присылает мост и он лежит в
        cdr_agent_state. Поэтому пересборка работает и когда мост молчит — просто
        по последнему присланному снимку.
        """
        with db._get_cursor() as cursor:
            stored = queries.load_directory(cursor)
            updated_at = queries.directory_updated_at(cursor)
        if stored and not force and updated_at is not None:
            age = queries.now_almaty() - _naive(updated_at)
            if age < timedelta(hours=DIRECTORY_TTL_HOURS):
                return stored
        with db._get_cursor() as cursor:
            agents = queries.load_station_agents(cursor)
            db_rows = queries.db_operator_rows(cursor)
            built = directory_mod.build_directory(db_rows, agents)
            if built:
                queries.save_directory(cursor, built)
        return built or stored

    def _resolver(force=False):
        return directory_mod.resolver(_ensure_directory(force=force))

    # ── покрытие периода ─────────────────────────────────────────────────────

    def _coverage(day_from, day_to, enqueue, requested_by=None):
        today = queries.today_almaty()
        with db._get_cursor() as cursor:
            states = queries.day_states(cursor, day_from, day_to)
            missing = sync.days_needing_sync(states, day_from, day_to, today)
            if enqueue and missing:
                queries.enqueue_days(cursor, missing, requested_by)
                states = queries.day_states(cursor, day_from, day_to)
            bridge = queries.agent_state(cursor)
        # Ожидание считаем по свежему состоянию и ИМЕННО как «чего ещё нет», а не
        # как «что надо переспросить»: сутки, которые мост уже читает, не надо
        # переспрашивать, но готовыми они не стали — иначе полоса покажет 100% на
        # середине работы, фронт перестанет опрашивать и не увидит данных.
        awaiting = sync.days_awaiting(states, day_from, day_to, today)
        days_total = (day_to - day_from).days + 1
        done = _settled_days(states, day_from, day_to, today)
        errors = [row for row in states if row['status'] == 'error']
        return {
            'days_total': days_total,
            'days_done': done,
            'days_missing': len(awaiting),
            'pending': len(awaiting),
            'rows_fetched': sum(row['rows_fetched'] for row in states),
            'percent': int(round(100.0 * (days_total - len(awaiting)) / days_total))
                       if days_total else 100,
            'errors': [{'day': row['day'], 'error': row['error']} for row in errors],
            'days': states,
            'bridge': _bridge_view(bridge),
        }

    # ── запись звонка: слушать прямо в разделе ───────────────────────────────

    def _with_portal_link(touch):
        """Наружу ссылка на запись уходит адресом плеера раздела, а не станции: она работает и в
        файле Excel, и во вкладке, открытой до обновления, — там это по-прежнему ссылка."""
        if portal_url and touch.get('recording_url'):
            touch['recording_url'] = recordings.portal_link(portal_url, touch['linkedid'])
        return touch

    def _recording_out(job, bridge):
        """Заказ записи → что показать плееру (cdr/recordings.py)."""
        state = recordings.state_of(job)
        out = {'id': job['id'], 'state': state}
        if state == recordings.READY:
            url = sign_audio(job['audio_path']) if sign_audio is not None else None
            if url:
                return dict(out, url=url, expires_in=int(audio_ttl_seconds))
            log.error('Касания: запись %s в облаке есть, а ссылки на неё нет', job['linkedid'])
            state = out['state'] = recordings.FAILED
        if state != recordings.WAITING:
            return dict(out, message=recordings.message_of(job, state))
        # Мост молчит — запись не приедет, пока он не вернётся: человеку это надо сказать, а не
        # крутить «забираем» до бесконечности.
        return dict(out, bridge_connected=_bridge_view(bridge)['connected'])

    @cdr_route('/recording', methods=('POST',))
    def cdr_recording_order(ctx):
        """Человек нажал «запись»: ссылка сразу, если запись уже в облаке, иначе — срочный заказ
        мосту. Тело: {linkedid, again}; again — «не открылась, заберите ещё раз».

        В ответе и сам звонок: по ссылке из файла Excel раздел открывается без таблицы, и
        плееру нужно подписать, чей это разговор."""
        payload = request.get_json(silent=True) or {}
        linkedid = str(payload.get('linkedid') or '').strip()[:64]
        if not linkedid:
            raise ValueError('Не указано, какой звонок слушать')
        resolve = _resolver()
        job = bridge = None
        with db._get_cursor() as cursor:
            touch = queries.touch_by_linkedid(cursor, linkedid)
            if touch and touches_mod.has_recording(touch):
                job = queries.order_recording(cursor, linkedid, touch['recording_url'],
                                              ctx['user_id'], again=payload.get('again') is True)
                bridge = queries.agent_state(cursor)
        if not touch:
            return jsonify({"error": "Такого звонка в «Касаниях» нет",
                            "code": "CDR_TOUCH_NOT_FOUND"}), 404
        touch['operator'], touch['direction'] = resolve(touch['ext'], touch['started_at'])
        out = _recording_out(job, bridge) if job else {
            'id': None, 'state': recordings.MISSING, 'message': recordings.TEXT_NO_TALK}
        return jsonify(dict(out, call={
            'linkedid': touch['linkedid'], 'phone': touch['phone'],
            'started_at': _stamp(touch['started_at']) or '', 'ext': touch['ext'],
            'operator': touch['operator'], 'direction': touch['direction'],
            'call_type': touch['call_type'], 'talk_seconds': touch['talk_seconds']}))

    @cdr_route('/recording/<int:job_id>')
    def cdr_recording_state(job_id, ctx):
        """Экран ждёт запись: приехала, едет или не приедет."""
        with db._get_cursor() as cursor:
            job = queries.audio_job(cursor, job_id)
            bridge = queries.agent_state(cursor) if job else None
        if not job:
            return jsonify({"error": "Такой записи не заказывали",
                            "code": "CDR_RECORDING_NOT_FOUND"}), 404
        return jsonify(_recording_out(job, bridge))

    # ── роуты раздела ────────────────────────────────────────────────────────

    @cdr_route('/meta')
    def cdr_meta(ctx):
        with db._get_cursor() as cursor:
            updated_at = queries.directory_updated_at(cursor)
            bridge = queries.agent_state(cursor)
            cursor.execute("SELECT MIN(day), MAX(day) FROM cdr_sync_days "
                           "WHERE status = 'done'")
            first, last = cursor.fetchone() or (None, None)
        return jsonify({
            'capabilities': access.capabilities(ctx),
            'bridge': _bridge_view(bridge),
            'directory_updated_at': updated_at.isoformat() if updated_at else None,
            'cached_from': first.isoformat() if first else None,
            'cached_to': last.isoformat() if last else None,
            'max_period_days': sync.MAX_PERIOD_DAYS,
            'today': queries.today_almaty().isoformat(),
            # Робот пропущенных (задача #291): включён ли — от этого зависит, показывать ли
            # фильтр «переданные в CRM», пока переданных за период ещё нет.
            'missed_amo': {'enabled': missed_config.enabled()},
        })

    @cdr_route('/period')
    def cdr_period(ctx):
        day_from, day_to = _period()
        filters = _filters()
        page = max(1, int(request.args.get('page') or 1))
        page_size = min(MAX_PAGE_SIZE,
                        max(1, int(request.args.get('page_size') or DEFAULT_PAGE_SIZE)))
        enqueue = str(request.args.get('sync') or '1').lower() not in ('0', 'false', 'no')
        if enqueue and not access.can_sync(ctx):
            enqueue = False

        coverage = _coverage(day_from, day_to, enqueue, ctx['user_id'])
        resolve = _resolver()
        known, dead = _line_maps()
        with db._get_cursor() as cursor:
            total = queries.count_touches(cursor, day_from, day_to, filters)
            rows = queries.select_touches(cursor, day_from, day_to, filters,
                                          limit=page_size, offset=(page - 1) * page_size)
            summary = queries.summary(cursor, day_from, day_to, filters)
            values = queries.filter_values(cursor, day_from, day_to)
            park_keys = queries.park_keys(cursor, day_from, day_to)
        for row in rows:
            row['operator'], row['direction'] = resolve(row['ext'], row['started_at'])
            row['line_park'] = lines_mod.park(row, known)
            row['no_operator_reason'] = no_operator.reason(row, dead)
            _with_portal_link(row)
        # Парки — по тому же правилу, что подписывает строки: фильтр не обещает парк,
        # которого в таблице не окажется.
        values['parks'] = sorted({lines_mod.park(key, known) for key in park_keys} - {''})
        return jsonify({
            'period': {'from': day_from.isoformat(), 'to': day_to.isoformat()},
            'coverage': coverage,
            'summary': summary,
            'total': total,
            'page': page,
            'page_size': page_size,
            'touches': rows,
            'filter_values': values,
        })

    @cdr_route('/sync', methods=('POST',))
    def cdr_sync(ctx):
        if not access.can_sync(ctx):
            return jsonify({"error": "Обновлять данные со станции вам не разрешено",
                            "code": "CDR_SYNC_FORBIDDEN"}), 403
        day_from, day_to = _period()
        if str(request.args.get('force') or '').lower() in ('1', 'true', 'yes'):
            # «Обновить» просят в двух случаях: подозревают, что станция дописала
            # звонки задним числом, либо видят отказ и хотят ещё раз. Поэтому
            # снимаем и отметку «сутки закрыты», и счётчик попыток: человек,
            # который жмёт кнопку, глядя на ошибку, знает, что делает. Дальше
            # сутки попадают в очередь обычным путём.
            with db._get_cursor() as cursor:
                cursor.execute("UPDATE cdr_sync_days SET complete = FALSE, attempts = 0 "
                               "WHERE day BETWEEN %s AND %s", (day_from, day_to))
        return jsonify({'coverage': _coverage(day_from, day_to, True, ctx['user_id'])})

    @cdr_route('/stats')
    def cdr_stats(ctx):
        day_from, day_to = _period()
        filters = _filters()
        resolve = _resolver()
        with db._get_cursor() as cursor:
            by_ext = queries.operator_stats(cursor, day_from, day_to, filters)
            daily = queries.daily_stats(cursor, day_from, day_to, filters)
        return jsonify({'operators': _group_operators(by_ext, resolve), 'daily': daily})

    @cdr_route('/export')
    def cdr_export(ctx):
        day_from, day_to = _period()
        filters = _filters()
        resolve = _resolver()
        known, dead = _line_maps()
        with db._get_cursor() as cursor:
            total = queries.count_touches(cursor, day_from, day_to, filters)
            if total > MAX_EXPORT_ROWS:
                return jsonify({
                    "error": "В периоде %d касаний — это больше, чем помещается в один "
                             "файл (%d). Возьмите период короче." % (total, MAX_EXPORT_ROWS),
                    "code": "CDR_EXPORT_TOO_BIG",
                }), 400
            summary = queries.summary(cursor, day_from, day_to, filters)
            by_ext = queries.operator_stats(cursor, day_from, day_to, filters)
            daily = queries.daily_stats(cursor, day_from, day_to, filters)
            by_type = queries.breakdown(cursor, day_from, day_to, 'call_type', filters)
            by_result = queries.breakdown(cursor, day_from, day_to, 'result', filters)
            states = queries.day_states(cursor, day_from, day_to)

            def stream():
                for touch in queries.iter_touches(cursor, day_from, day_to, filters):
                    touch['operator'], touch['direction'] = resolve(
                        touch['ext'], touch['started_at'])
                    touch['line_park'] = lines_mod.park(touch, known)
                    touch['no_operator_reason'] = no_operator.reason(touch, dead)
                    yield _with_portal_link(touch)

            days_total = (day_to - day_from).days + 1
            # Считаем «улаженные», а не «закрытые»: сегодняшние сутки complete не
            # получают никогда, и лист «Контекст» иначе писал бы «суток не хватает: 1»
            # у совершенно полного файла.
            done = _settled_days(states, day_from, day_to, queries.today_almaty())
            workbook, written = report.build_workbook(
                stream(),
                period_from=day_from.isoformat(), period_to=day_to.isoformat(),
                summary=summary, operators=_group_operators(by_ext, resolve),
                daily=daily, by_type=by_type, by_result=by_result,
                generated_by=ctx.get('name') or '',
                filters_note=_filters_note(filters),
                coverage={'days_total': days_total, 'days_done': done,
                          'days_missing': days_total - done,
                          'rows_fetched': sum(row['rows_fetched'] for row in states)},
                text_warning_patch=excel_text_warning)
        log.info('Касания: выгрузка %s..%s — %d строк, собрал %s',
                 day_from, day_to, written, ctx.get('name'))
        return send_file(workbook, mimetype=XLSX_MIME, as_attachment=True,
                         download_name=report.report_filename(day_from, day_to))

    def _inbound_staffing(day_from, day_to):
        """«CR%» и «ОСС» по дням периода: {день: показатели} (cdr/inbound_staffing.py).

        События телефонов читаются с запасом: сутками раньше — чтобы смена телефона,
        начатая накануне, нарезалась целиком, и до конца суток после периода — ночная
        смена последнего дня кончается утром следующего."""
        now = queries.now_almaty()
        model = inbound_staffing.GROUP_MODEL
        since = datetime.combine(day_from, datetime.min.time()) - timedelta(days=1)
        until = min(datetime.combine(day_to, datetime.min.time()) + timedelta(days=2),
                    now + timedelta(minutes=1))
        with db._get_cursor() as cursor:
            operator_ids = staffing_queries.roster(cursor, model, day_from, day_to)
            if not operator_ids:
                return {}
            memberships = staffing_queries.memberships(cursor, operator_ids, day_from, day_to)
            exts = staffing_queries.operator_exts(cursor, operator_ids)
            names = staffing_queries.operator_names(cursor, operator_ids)
            shifts = staffing_queries.scheduled_shifts(cursor, operator_ids, day_from, day_to)
            events = staffing_queries.phone_events(cursor, operator_ids, since, until)
            moments = staffing_queries.human_call_moments(
                cursor, exts.values(), day_from - timedelta(days=1), day_to + timedelta(days=1))
        intervals = {
            operator_id: inbound_staffing.online_intervals(
                events.get(operator_id) or (), moments.get(exts.get(operator_id)) or ())
            for operator_id in operator_ids}
        staffing = inbound_staffing.day_staffing(
            sync.days_in_period(day_from, day_to), shifts=shifts,
            intervals_by_operator=intervals, memberships=memberships, now=now)
        # Лист «Смены» называет человека по имени: по id смену в графике не найти.
        for stats in staffing.values():
            for row in stats['shifts']:
                row['name'] = names.get(row['operator_id']) or ''
        return staffing

    @cdr_route('/reports/inbound')
    def cdr_inbound_report(ctx):
        """«Отчёт по входу»: входящая линия по дням и очередям (cdr/inbound_report.py).

        Фильтры раздела сюда не доходят намеренно: отчёт — срез линии целиком, и
        суженный по оператору или результату он считал бы AR и SL по обрывку."""
        day_from, day_to = _period()
        # План суток — факт недельной давности, поэтому данные нужны на неделю раньше
        # периода. Недостающие сутки уходят мосту в очередь так же, как при открытии
        # раздела; ждать их здесь не станем — в «Пояснениях» файла сказано, каких нет.
        plan_from = day_from - timedelta(days=inbound_report.PLAN_SHIFT_DAYS)
        coverage = _coverage(plan_from, day_to, access.can_sync(ctx), ctx['user_id'])
        missing = sync.days_awaiting(coverage['days'], plan_from, day_to,
                                     queries.today_almaty())
        with db._get_cursor() as cursor:
            touches = queries.incoming_touches_compact(cursor, plan_from, day_to)
        # Смены и занятость — отдельным чтением и со своим отказом: без них отчёт о
        # звонках всё равно верен, а в файле будет сказано, чего в нём нет.
        try:
            staffing, staffing_failed = _inbound_staffing(day_from, day_to), False
        except Exception:  # noqa: BLE001
            log.exception('Касания: отчёт по входу %s..%s — смены и занятость не посчитались',
                          day_from, day_to)
            staffing, staffing_failed = None, True
        workbook, days = inbound_report.build_workbook(
            touches, day_from=day_from, day_to=day_to,
            generated_by=ctx.get('name') or '', missing_days=missing,
            line_numbers=inbound_line_numbers,
            staffing=staffing, staffing_failed=staffing_failed)
        log.info('Касания: отчёт по входу %s..%s — %d сут., входящих %d, собрал %s',
                 day_from, day_to, days, len(touches), ctx.get('name'))
        return send_file(workbook, mimetype=XLSX_MIME, as_attachment=True,
                         download_name=inbound_report.report_filename(day_from, day_to))

    @cdr_route('/directory/refresh', methods=('POST',))
    def cdr_directory_refresh(ctx):
        if not access.can_sync(ctx):
            return jsonify({"error": "Пересобирать справочник вам не разрешено"}), 403
        built = _ensure_directory(force=True)
        return jsonify({'operators': len(built or {})})

    # ── режим «Сделки»: записи источника и их звонки ─────────────────────────
    # Сделки берутся из снимка «Воронки ОП» (op_funnel_leads): та же ночная выгрузка,
    # что кормит воронку, ходит в amoCRM и партнёрские ручки СРМ — второй поход за теми
    # же лидами ради другого экрана был бы дублем. Звонки — из cdr_touches. Правила
    # привязки — cdr/leads.py, книга и JSON — cdr/lead_report.py.

    def _lead_scope():
        source = (request.args.get('source') or 'amo').strip()[:24]
        info = dict(leads_mod.source_info(source), key=source)
        day_from, day_to = _period()
        today = queries.today_almaty()
        raw_to = request.args.get('touches_to')
        # Звонки по умолчанию берутся на сутки дольше периода записей — ради дожима
        # последних заявок, как во всех выгрузках до этого раздела.
        touches_to = (sync.parse_day(raw_to, 'дату конца звонков') if raw_to
                      else day_to + timedelta(days=1))
        touches_to = min(max(touches_to, day_to), max(today, day_to))
        return source, info, day_from, day_to, touches_to

    def _lead_filters():
        def clean(name, limit=120):
            return (str(request.args.get(name) or '').strip()[:limit]) or None

        def flag(name):
            return str(request.args.get(name) or '').lower() in ('1', 'true', 'yes')

        presence = clean('presence', 12) or 'all'
        stream_type = str(request.args.get('stream_type') or '').strip()
        return {
            'park': clean('park'), 'city': clean('city'), 'stage': clean('stage', 300),
            'lead_type': clean('lead_type', 16), 'owner': clean('owner', 200),
            'phone': ''.join(ch for ch in str(request.args.get('phone') or '')
                             if ch.isdigit())[:16] or None,
            'stream_type': stream_type if stream_type.isdigit() else None,
            'presence': presence if presence in ('all', 'with', 'without') else 'all',
            'talked_only': flag('talked_only'),
            'own_only': flag('own_only'),
            'no_window': flag('no_window'),
        }

    def _lead_filters_note(filters, values):
        labels = {'park': 'парк', 'city': 'город', 'stage': 'статус', 'lead_type': 'тип лида',
                  'stream_type': 'поток'}
        parts = ['%s = %s' % (labels[key], filters[key]) for key in labels if filters.get(key)]
        if filters.get('owner'):
            owner = next((o['label'] for o in (values or {}).get('owners', [])
                          if o['key'] == filters['owner']), filters['owner'])
            parts.append('ответственный = %s' % owner)
        if filters.get('phone'):
            parts.append('телефон содержит %s' % filters['phone'])
        if filters.get('presence') == 'with':
            parts.append('только записи со звонками')
        elif filters.get('presence') == 'without':
            parts.append('только записи без звонков')
        if filters.get('talked_only'):
            parts.append('только состоявшиеся разговоры')
        if filters.get('own_only'):
            parts.append('только звонки ответственного')
        if filters.get('no_window'):
            parts.append('без окна по дате')
        return '; '.join(parts)

    def _lead_view(lead, prepared):
        stage = lead.get('stage_raw') or ' · '.join(
            part for part in (lead.get('call_status'), lead.get('dialog_status')) if part)
        reason = lead.get('reason_raw') or ''
        if lead.get('sub_reason_raw'):
            reason = ('%s — %s' % (reason, lead['sub_reason_raw'])) if reason else lead['sub_reason_raw']
        phones = prepared['phones']
        dup_n, dup_i = prepared.get('dup_n', 1), prepared.get('dup_i', 1)
        return {
            'key': str(lead.get('lead_key') or ''),
            'source': lead.get('source'), 'stream_type': lead.get('stream_type') or 0,
            'work_day': lead['work_day'].isoformat() if lead.get('work_day') else None,
            'moment': _stamp(prepared.get('moment')),
            'full_name': lead.get('full_name') or '',
            'phone': phones[0] if phones else (lead.get('phone') or ''),
            'phones': phones,
            'owner': (lead.get('owner_name') or lead.get('owner_external_name')
                      or lead.get('owner_raw') or ''),
            'owner_ext': lead.get('owner_ext') or '',
            'owner_user_id': lead.get('user_id'),
            'park': lead.get('park_name') or '', 'city': lead.get('city') or '',
            'base_title': lead.get('base_title') or '',
            'stage': stage, 'reason': reason, 'comment': lead.get('comment') or '',
            'tags': lead.get('tags') or '', 'utm_source': lead.get('utm_source') or '',
            'lead_type': lead.get('lead_type') or '',
            'registered': bool(lead.get('registered')),
            'updated_at': _stamp(lead.get('updated_at')),
            'dup': ('%d из %d' % (dup_i, dup_n)) if dup_n > 1 else '',
        }

    def _assemble_leads(ctx, info, day_from, day_to, touches_to, filters, enqueue):
        resolve = _resolver()
        with db._get_cursor() as cursor:
            leads = lead_queries.select_leads(cursor, info['key'], info['direction'],
                                              day_from, day_to, filters)
            prepared = [{'key': '%s:%s' % (lead.get('stream_type') or 0, lead.get('lead_key')),
                         'phones': leads_mod.lead_phones(lead),
                         'moment': leads_mod.lead_moment(lead), 'row': lead} for lead in leads]
            phones = {phone for item in prepared for phone in item['phones']}
            touches = lead_queries.select_touches_for_phones(cursor, phones, day_from, touches_to)
            values = lead_queries.filter_values(cursor, info['key'], info['direction'],
                                                day_from, day_to)
            present_days = lead_queries.lead_days(cursor, info['key'], info['direction'],
                                                  day_from, day_to)
            without_phone = lead_queries.count_without_phones(cursor, info['key'],
                                                              info['direction'], day_from, day_to)
            last_run = lead_queries.last_lead_run(cursor, info['direction'])
        # Сутки звонков, которых в базе ещё нет, ставятся мосту в очередь так же, как в
        # режиме «Звонки»: человек пришёл за данными, а не за кнопкой «загрузите их».
        cdr_coverage = _coverage(day_from, touches_to, enqueue, ctx['user_id'])
        # И карточки дочитываются сами — сегодняшние и те, что без телефона. Только на
        # запросах с sync=1 (первый заход, смена условий): опрос прогресса идёт с sync=0.
        auto = (_maybe_auto_refresh(info, day_from, day_to, present_days, without_phone,
                                    ctx['user_id'])
                if enqueue else _auto_state(info['key']))

        for touch in touches:
            touch['operator'], touch['direction'] = resolve(
                touch['ext'], _stamp(touch['started_at']) or '')
        assigned = leads_mod.assign_touches(prepared, touches, window_to=touches_to,
                                            no_window=filters.get('no_window', False))
        rows = []
        for item in prepared:
            lead = item['row']
            own = assigned.get(item['key'], [])
            owner_exts = {lead['owner_ext']} if lead.get('owner_ext') else set()
            owner_name = lead.get('owner_name') or lead.get('owner_external_name') or ''
            # «Ответственный звонил» решается по ВСЕМ звонкам записи, до сужения
            # фильтрами: иначе в режиме «только свои звонки» ответ был бы всегда «да».
            called = leads_mod.responsible_called(owner_exts, owner_name, own)
            if filters.get('own_only'):
                own = leads_mod.own_touches(owner_exts, owner_name, own)
            if filters.get('talked_only'):
                own = [t for t in own if int(t.get('talk_seconds') or 0) > 0]
            agg = leads_mod.aggregate(item, own)
            if filters.get('presence') == 'with' and not agg['touches']:
                continue
            if filters.get('presence') == 'without' and agg['touches']:
                continue
            view = _lead_view(lead, item)
            rows.append({'lead': view, 'touches': own, 'agg': agg, 'owner_called': called,
                         'lead_type': view['lead_type'], 'stage': view['stage'],
                         'park': view['park']})
        summary = leads_mod.summarize(rows)
        blocks, full_url = leads_mod.blocks_for(summary['max_touches'])
        today = queries.today_almaty()
        missing_days = [day.isoformat() for day in sync.days_in_period(day_from, day_to)
                        if day <= today and day.isoformat() not in present_days]
        return {
            'rows': rows, 'summary': summary, 'blocks': blocks, 'full_url': full_url,
            'values': values, 'cdr_coverage': cdr_coverage,
            'leads_coverage': {'days': present_days, 'missing_days': missing_days,
                               'without_phone': without_phone, 'last_run': last_run,
                               'auto': _auto_view(auto)},
            'filters_note': _lead_filters_note(filters, values),
        }

    def _auto_state(source):
        return _LEAD_AUTO.setdefault(source, {
            'active': False, 'kind': None, 'started_at': None, 'done_at': None,
            'today_at': None, 'last_without': None, 'error': None,
        })

    def _auto_view(state):
        return {'active': bool(state.get('active')), 'kind': state.get('kind'),
                'started_at': _stamp(state.get('started_at')),
                'done_at': _stamp(state.get('done_at')), 'error': state.get('error')}

    def _maybe_auto_refresh(info, day_from, day_to, present_days, without_phone, user_id):
        """Запустить фоном то, чего не хватает карточкам периода. Возвращает состояние.

        Два повода, оба с ограничением частоты:
          * в периоде есть сегодня, а сегодняшних карточек в снимке нет или их читали
            больше LEADS_AUTO_TODAY_MINUTES назад — перечитать сегодняшние сутки;
          * у карточек «Основы» нет телефонов — дочитать контакты (только колонки
            контакта, итоги воронки не трогаются). Повтор — когда счётчик пустых
            сдвинулся или прошло LEADS_AUTO_BACKFILL_HOURS: у части сделок телефона
            нет и в amoCRM, и без этого добор крутился бы вечно.
        """
        source = info['key']
        state = _auto_state(source)
        if state['active']:
            return state
        now = queries.now_almaty()
        today = queries.today_almaty()
        want_today = (day_to >= today and (
            today.isoformat() not in present_days
            or _stale_minutes(state['today_at'], LEADS_AUTO_TODAY_MINUTES)))
        want_backfill = (source == 'amo' and without_phone > 0 and (
            state['last_without'] != without_phone
            or _stale(state['done_at'], hours=LEADS_AUTO_BACKFILL_HOURS)))
        if not (want_today or want_backfill):
            return state
        state.update(active=True, started_at=now, error=None,
                     kind='backfill' if want_backfill else 'today')
        # Добор — не длиннее месяца за раз: месяц «Основы» это сотни страниц amoCRM.
        backfill_from = max(day_from, day_to - timedelta(days=LEADS_SYNC_MAX_DAYS - 1))

        def job():
            from op_funnel import sync as funnel_sync  # локально: пакет читает окружение
            error = None
            try:
                if want_today:
                    funnel_sync.sync_direction(db, info['direction'], today, today, force=False,
                                               started_by=user_id,
                                               note='из раздела «Касания», автообновление')
                    state['today_at'] = queries.now_almaty()
                if want_backfill:
                    funnel_sync.backfill_amo_contacts(db, backfill_from, day_to)
            except Exception as exc:  # noqa: BLE001 — отказ показывается в разделе
                error = str(exc)[:300]
                log.exception('Касания: автодогрузка карточек %s %s..%s упала',
                              source, day_from, day_to)
            left = without_phone
            if want_backfill and error is None:
                try:
                    with db._get_cursor() as cursor:
                        left = lead_queries.count_without_phones(
                            cursor, source, info['direction'], backfill_from, day_to)
                except Exception:  # noqa: BLE001
                    log.exception('Касания: не удалось пересчитать карточки без телефона')
            state.update(active=False, done_at=queries.now_almaty(), error=error,
                         last_without=left if want_backfill else state['last_without'])

        _LEAD_SYNC_POOL.submit(job)
        return state

    def _lead_out(row):
        agg = dict(row['agg'])
        for key in ('first_at', 'first_out_at', 'last_at'):
            agg[key] = _stamp(agg.get(key))
        return dict(row['lead'], agg=agg, owner_called=row['owner_called'],
                    touches=[_with_portal_link(_touch_out(t)) for t in row['touches']])

    @cdr_route('/leads')
    def cdr_leads(ctx):
        source, info, day_from, day_to, touches_to = _lead_scope()
        filters = _lead_filters()
        page = max(1, int(request.args.get('page') or 1))
        page_size = min(MAX_PAGE_SIZE,
                        max(1, int(request.args.get('page_size') or DEFAULT_PAGE_SIZE)))
        enqueue = (str(request.args.get('sync') or '1').lower() not in ('0', 'false', 'no')
                   and access.can_sync(ctx))
        built = _assemble_leads(ctx, info, day_from, day_to, touches_to, filters, enqueue)
        rows = built['rows']
        start = (page - 1) * page_size
        return jsonify({
            'source': info,
            'sources': [dict(value, key=key) for key, value in leads_mod.SOURCES.items()],
            'period': {'from': day_from.isoformat(), 'to': day_to.isoformat(),
                       'touches_to': touches_to.isoformat()},
            'summary': dict(built['summary'], blocks=built['blocks'], full_url=built['full_url']),
            'total': len(rows), 'page': page, 'page_size': page_size,
            'leads': [_lead_out(row) for row in rows[start:start + page_size]],
            'filter_values': built['values'],
            'coverage': built['cdr_coverage'],
            'leads_coverage': built['leads_coverage'],
            'filters_note': built['filters_note'],
        })

    @cdr_route('/leads/export')
    def cdr_leads_export(ctx):
        source, info, day_from, day_to, touches_to = _lead_scope()
        filters = _lead_filters()
        built = _assemble_leads(ctx, info, day_from, day_to, touches_to, filters, False)
        rows = built['rows']
        if len(rows) > MAX_EXPORT_LEADS:
            return jsonify({
                "error": "В периоде %d %s — больше, чем помещается в один файл (%d). "
                         "Возьмите период короче." % (len(rows), info['subjects'], MAX_EXPORT_LEADS),
                "code": "CDR_EXPORT_TOO_BIG",
            }), 400
        for row in rows:
            for touch in row['touches']:
                _with_portal_link(touch)
        common = dict(
            source_info=info, period_from=day_from.isoformat(), period_to=day_to.isoformat(),
            touches_to=touches_to.isoformat(), summary=built['summary'], blocks=built['blocks'],
            full_url=built['full_url'], filters_note=built['filters_note'],
            generated_by=ctx.get('name') or '', cdr_coverage=built['cdr_coverage'],
            leads_coverage=built['leads_coverage'],
            grace_minutes=int(leads_mod.GRACE.total_seconds() // 60),
            no_window=filters.get('no_window', False), own_only=filters.get('own_only', False))
        wanted = str(request.args.get('format') or 'xlsx').lower()
        if wanted == 'json':
            payload = lead_report.build_json(rows, **common)
            stream = BytesIO(json.dumps(payload, ensure_ascii=False, indent=1,
                                        default=str).encode('utf-8'))
            log.info('Касания: выгрузка сделок %s %s..%s в JSON — %d записей, собрал %s',
                     source, day_from, day_to, len(rows), ctx.get('name'))
            return send_file(stream, mimetype='application/json', as_attachment=True,
                             download_name=lead_report.report_filename(info, day_from, day_to, 'json'))
        workbook, written = lead_report.build_workbook(
            rows, text_warning_patch=excel_text_warning, **common)
        log.info('Касания: выгрузка сделок %s %s..%s — %d записей, собрал %s',
                 source, day_from, day_to, written, ctx.get('name'))
        return send_file(workbook, mimetype=XLSX_MIME, as_attachment=True,
                         download_name=lead_report.report_filename(info, day_from, day_to))

    @cdr_route('/leads/sync', methods=('POST',))
    def cdr_leads_sync(ctx):
        """Догрузить записи источника за период — той же выгрузкой, что у «Воронки ОП».

        Идёт в фоне: месяц «Основы» — минуты чтения amoCRM, а ответ ручке должен
        прийти сразу. Прогресс виден по последнему прогону в `leads_coverage`.
        Зафиксированные сутки воронки не переписываются (force=False): их итог уже
        назван на планёрке; дописываются только сутки без снимка и незакрытые.
        """
        if not access.can_sync(ctx):
            return jsonify({"error": "Догружать карточки из источника вам не разрешено",
                            "code": "CDR_SYNC_FORBIDDEN"}), 403
        source, info, day_from, day_to, _touches_to = _lead_scope()
        if (day_to - day_from).days + 1 > LEADS_SYNC_MAX_DAYS:
            raise ValueError('Догрузка за раз — не больше %d суток: месяц «Основы» это сотни '
                             'страниц amoCRM. Возьмите период короче.' % LEADS_SYNC_MAX_DAYS)
        with db._get_cursor() as cursor:
            last_run = lead_queries.last_lead_run(cursor, info['direction'])
        if (last_run and last_run.get('status') == 'running'
                and not _stale_minutes(last_run.get('started_at'), LEADS_SYNC_STALE_MINUTES)):
            return jsonify({"error": "Выгрузка по этому источнику уже идёт — дождитесь её",
                            "code": "CDR_LEADS_SYNC_BUSY", "run": last_run}), 409
        if _auto_state(source)['active']:
            return jsonify({"error": "Раздел уже дочитывает карточки этого источника — дождитесь",
                            "code": "CDR_LEADS_SYNC_BUSY"}), 409

        def job():
            from op_funnel import sync as funnel_sync  # локально: пакет читает окружение
            today = queries.today_almaty()
            with db._get_cursor() as cursor:
                present = lead_queries.lead_days(cursor, source, info['direction'], day_from, day_to)
                without_phone = lead_queries.count_without_phones(
                    cursor, source, info['direction'], day_from, day_to)
            missing = [day for day in sync.days_in_period(day_from, day_to)
                       if day <= today and day.isoformat() not in present]
            # Полная выгрузка нужна, когда в снимке нет суток (или период задевает
            # незакрытые). Если сутки на месте и не хватает только телефонов, читать
            # источник дважды незачем — сразу к добору контактов.
            if missing or day_to >= today or source != 'amo' or not without_phone:
                try:
                    funnel_sync.sync_direction(db, info['direction'], day_from, day_to,
                                               force=False, started_by=ctx['user_id'],
                                               note='из раздела «Касания»')
                except Exception:  # noqa: BLE001 — отказ уже записан в журнал прогонов
                    log.exception('Касания: догрузка сделок %s %s..%s упала',
                                  source, day_from, day_to)
                    return
            if source != 'amo':
                return
            # Зафиксированные сутки выгрузка выше не переписывает, а сделки «Основы»,
            # снятые до 16.09.2026, лежат без телефонов. Дочитываем им контакты
            # отдельно — только колонки контакта, итоги не трогаются.
            try:
                with db._get_cursor() as cursor:
                    left = lead_queries.count_without_phones(cursor, source, info['direction'],
                                                             day_from, day_to)
                if left:
                    funnel_sync.backfill_amo_contacts(db, day_from, day_to)
            except Exception:  # noqa: BLE001
                log.exception('Касания: добор телефонов amoCRM %s..%s упал', day_from, day_to)

        _LEAD_SYNC_POOL.submit(job)
        return jsonify({'status': 'started', 'source': source,
                        'period': {'from': day_from.isoformat(), 'to': day_to.isoformat()}}), 202

    # ── роуты моста ──────────────────────────────────────────────────────────

    @agent_route('/agent/poll')
    def poll(payload):
        """Мост здоровается и забирает задание. Один запрос вместо двух.

        Отдаём и границы чтения — вместе с часовым хвостом следующих суток.
        Считает их портал, а не мост: правило «сутки плюс час» — часть логики
        раздела, и разъехаться двум её копиям нельзя.
        """
        agent_id = str(payload.get('agent_id') or payload.get('hostname') or '')[:120]
        with db._get_cursor() as cursor:
            queries.agent_seen(
                cursor,
                hostname=str(payload.get('hostname') or '')[:120] or None,
                version=str(payload.get('version') or '')[:40] or None,
                station_url=str(payload.get('station_url') or '')[:200] or None,
                error=payload.get('error') or None,
                agent_key=g.get('cdr_agent_key'))
            jobs = queries.claim_days(cursor, agent_id, AGENT_JOBS_PER_POLL)
            agents_at = queries.agent_state(cursor).get('agents_at')
            # Уборка кэша — на холостой заход моста: своего планировщика у
            # раздела нет, а работы в этот момент всё равно нет.
            if not jobs and queries.cleanup_due(cursor):
                removed = queries.drop_expired(cursor)
                if removed:
                    log.info('Касания: убрано %d касаний старше срока хранения', removed)
        result = []
        for job in jobs:
            day = sync.parse_day(job['day'])
            from_dt, to_dt = sync.window_for(day)
            result.append({'day': job['day'], 'from_dt': from_dt, 'to_dt': to_dt,
                           'attempt': job['attempts']})
        return jsonify({
            'jobs': result,
            # Справочник агентов просим не чаще раза в полсуток: он меняется,
            # когда кого-то нанимают, а не когда идёт звонок.
            'want_directory': _stale(agents_at, hours=DIRECTORY_TTL_HOURS),
        })

    @agent_route('/agent/day')
    def day(payload):
        """Мост присылает сутки: либо касания, либо отказ.

        Касания складываются в ту же транзакцию, что и отметка «готово», — иначе
        существовал бы момент, когда сутки уже помечены готовыми, а строк ещё нет.
        """
        day_value = sync.parse_day(payload.get('day'), 'сутки')
        error = payload.get('error')
        if error:
            with db._get_cursor() as cursor:
                queries.mark_day_error(cursor, day_value, error)
                queries.agent_seen(cursor, error=error)
            log.warning('Касания: мост не смог забрать %s: %s', day_value,
                        str(error)[:200])
            return jsonify({'status': 'error_recorded'})

        touches = payload.get('touches')
        if not isinstance(touches, list):
            raise ValueError('Ожидался список касаний в поле touches')
        if len(touches) > MAX_TOUCHES_PER_DAY:
            raise ValueError('Слишком много касаний за сутки: %d при потолке %d'
                             % (len(touches), MAX_TOUCHES_PER_DAY))
        rows_fetched = int(payload.get('rows_fetched') or 0)
        clean = _dedupe(_clean_touch(item, day_value) for item in touches)
        complete = day_value < queries.today_almaty()
        with db._get_cursor() as cursor:
            stored = queries.store_day(cursor, day_value, clean)
            queries.mark_day_done(cursor, day_value, rows_fetched, len(clean), complete)
            queries.agent_seen(cursor, days_sent=1, rows_read=rows_fetched)
            if not complete:
                _poke_wallboard(cursor)
        log.info('Касания: мост прислал %s — строк CDR %d, касаний %d (СЗоВ %d)',
                 day_value, rows_fetched, len(clean), stored[zones.SZOV])
        _share_call_end_parties(day_value)
        return jsonify({'status': 'ok', 'stored': len(clean), 'complete': complete})

    def _share_call_end_parties(day_value):
        """Кто положил трубку — звонкам журнала оценок, взятым раньше, чем это стало
        известно. После каждой присылки суток: мост присылает их ночным проходом по
        вчерашним и при перечитке. Проход общий, по всем касаниям, а не по этим суткам,
        поэтому сбой здесь лечит любая следующая присылка; сами сутки он не роняет — они
        уже сохранены."""
        if share_call_end_parties is None:
            return
        try:
            updated = share_call_end_parties()
        except Exception:  # noqa: BLE001
            log.exception('Касания: после суток %s сторона отбоя не дошла до журнала оценок',
                          day_value)
            return
        if updated:
            log.info('Касания: после суток %s кто положил трубку дописано %d звонкам журнала '
                     'оценок', day_value, updated)

    @agent_route('/agent/live')
    def live(payload):
        """Живое приращение сегодняшних суток: что изменилось за последние секунды.

        Мост держит хвост дня в памяти и каждые двадцать секунд досылает только
        новые и изменившиеся касания (и ключи исчезнувших). Принимаем ТОЛЬКО
        сегодняшние и вчерашние сутки: чужой день сюда прислать нельзя даже
        подписанным запросом — прошлое переписывает лишь полный проход по суткам.
        """
        day_value = sync.parse_day(payload.get('day'), 'сутки')
        today = queries.today_almaty()
        if not (today - timedelta(days=1) <= day_value <= today):
            raise ValueError('Живое приращение принимается только за сегодня и вчера, '
                             'а не за %s' % day_value.isoformat())
        touches = payload.get('touches')
        if touches is None:
            touches = []
        if not isinstance(touches, list):
            raise ValueError('Ожидался список касаний в поле touches')
        if len(touches) > MAX_TOUCHES_PER_DAY:
            raise ValueError('Слишком много касаний за сутки: %d при потолке %d'
                             % (len(touches), MAX_TOUCHES_PER_DAY))
        removed = payload.get('removed') or []
        if not isinstance(removed, list) or len(removed) > MAX_TOUCHES_PER_DAY:
            raise ValueError('Поле removed должно быть небольшим списком ключей')
        clean = _dedupe(_clean_touch(item, day_value) for item in touches)
        # Звонки из журнала очередей, которых ещё нет в CDR (мост 1.4.0). Поля нет или
        # None — мост их не знает, и прежний снимок не трогаем: «не знаю» не значит «никого».
        queue_calls = payload.get('queue_calls')
        if queue_calls is not None:
            if not isinstance(queue_calls, list) or len(queue_calls) > MAX_QUEUE_CALLS:
                raise ValueError('Поле queue_calls должно быть небольшим списком звонков')
            # Список читает только робот пропущенных ОП: звонок в очереди СЗоВ ему не ответ.
            queue_calls = [call for call in (_clean_queue_call(item) for item in queue_calls)
                           if call and not zones.is_szov_queue(call.get('queue'))]
        with db._get_cursor() as cursor:
            stored = queries.store_live(cursor, day_value, clean)
            dropped = queries.delete_everywhere(
                cursor, day_value, [k for k in removed if isinstance(k, dict)])
            queries.agent_seen(cursor, live=True, agent_key=g.get('cdr_agent_key'))
            if queue_calls is not None:
                queries.save_queue_calls(cursor, queue_calls)
            if (stored or dropped) and day_value == today:
                _poke_wallboard(cursor)
        return jsonify({'status': 'ok', 'stored': stored, 'removed': dropped})

    @agent_route('/agent/directory')
    def agent_directory(payload):
        """Справочник агентов станции: ext → имя. Только станция знает, кто
        владеет номером сейчас, — у нас номер уволившегося остаётся висеть."""
        agents = payload.get('agents')
        if not isinstance(agents, dict):
            raise ValueError('Ожидался словарь agents: {ext: имя}')
        cleaned = {str(k)[:8]: str(v or '')[:200] for k, v in list(agents.items())[:5000]}
        with db._get_cursor() as cursor:
            queries.save_station_agents(cursor, cleaned)
            queries.agent_seen(cursor)
        _ensure_directory(force=True)
        return jsonify({'status': 'ok', 'agents': len(cleaned)})

    @agent_route('/agent/audio_poll')
    def audio_poll(payload):
        """Мост спрашивает, какие записи разговоров заказаны (cdr_audio_jobs).

        wait — сколько секунд мост готов ждать (с 1.8.0): пока заказов нет, ответ держим, а
        появился — отдаём его сразу. Поле wait в ответе говорит мосту, что портал ждать умеет:
        по прежнему порталу он между опросами делает паузу сам. Соединение с базой берётся на
        каждую проверку заново — за двадцать секунд ожидания пул не должен его терять.

        Без agent_seen: заказ записи — не пульс моста, живость считает /agent/poll."""
        agent_id = str(payload.get('agent_id') or payload.get('hostname') or '')[:120]
        wait = _audio_wait(payload.get('wait'))
        deadline = time.monotonic() + (wait or 0)
        while True:
            with db._get_cursor() as cursor:
                jobs = queries.claim_audio_jobs(cursor, agent_id,
                                                AUDIO_JOBS_PER_POLL if wait is None else 1)
            left = deadline - time.monotonic()
            if jobs or left <= 0:
                break
            time.sleep(min(left, AUDIO_RECHECK_SECONDS))
        answer = {'jobs': [{'id': job['id'], 'linkedid': job['linkedid'],
                            'recording_url': job['recording_url']} for job in jobs]}
        if wait is not None:
            answer['wait'] = wait
        return jsonify(answer)

    def _restore_from_archive(job):
        """Станции файла нет (404) — запись могла остаться в архиве в облаке (cdr/archive.py).

        «Касаниям» и разбору «Маркетинга» годится сама архивная запись: плеер получит подписанную
        ссылку прямо на неё. Строке журнала — копия у записей портала (copy_archived_audio).

        → (audio_path, None) — нашлась, заказ закрыт; (None, причина) — в архиве есть, но копия не
        вышла: повторить; (None, None) — в архиве нет или архив не ответил: заказ закрывается
        «нет файла», как раньше. Наружу не бросает: архив — запасной путь, не обязательный."""
        if archived_audio is None:
            return None, None
        try:
            found = archived_audio(job['recording_url'])
        except Exception:  # noqa: BLE001 — недоступный архив не должен ронять приём отказа
            log.warning('Касания: архив записей не ответил по %s', job['linkedid'], exc_info=True)
            return None, None
        if not found:
            return None, None
        audio_path, size = found
        imported_call_id = job.get('imported_call_id')
        if imported_call_id is not None:
            if copy_archived_audio is None:
                return None, None
            try:
                audio_path = copy_archived_audio(audio_path, job['linkedid'], imported_call_id)
            except Exception as exc:  # noqa: BLE001
                log.warning('Касания: запись %s из архива не скопировалась: %s', job['linkedid'], exc)
                return None, 'портал: запись из архива не сохранилась: %s' % str(exc)[:300]
        with db._get_cursor() as cursor:
            queries.mark_audio_done(cursor, job['id'], audio_path, size)
        log.info('Касания: запись %s взята из архива (станции её нет), %d байт, %s', job['linkedid'],
                 int(size or 0), 'копия для журнала' if imported_call_id is not None else 'без копии')
        return audio_path, None

    @agent_route('/agent/audio')
    def audio(payload):
        """Мост присылает запись (base64) или отказ по заказу.

        Файл кладёт в облако вызывающий через store_audio: у раздела своего
        хранилища нет, а путь и владелец записи (строка пула) — дело журнала."""
        try:
            job_id = int(payload.get('job_id'))
        except (TypeError, ValueError):
            raise ValueError('job_id обязателен')
        with db._get_cursor() as cursor:
            job = queries.audio_job(cursor, job_id)
        if not job:
            raise ValueError('Заказ записи %d не найден' % job_id)
        status = str(payload.get('status') or 'ok')
        if status != 'ok':
            error = str(payload.get('error') or status)[:500]
            if status == 'missing':
                restored, retry_error = _restore_from_archive(job)
                if restored:
                    return jsonify({'status': 'ok', 'audio_path': restored, 'source': 'archive'})
                if retry_error:
                    # Запись в архиве есть, а копия для журнала не вышла: это не «файла нет», а
                    # сбой, — заказ вернётся мосту следующей попыткой и снова дойдёт сюда.
                    with db._get_cursor() as cursor:
                        queries.mark_audio_failed(cursor, job_id, retry_error)
                    return jsonify({'status': 'failure_recorded'})
            with db._get_cursor() as cursor:
                queries.mark_audio_failed(cursor, job_id, error, missing=(status == 'missing'))
            log.warning('Касания: запись %s не забралась (%s): %s', job['linkedid'], status, error)
            return jsonify({'status': 'failure_recorded'})
        if store_audio is None:
            raise RuntimeError('Хранилище записей на портале не подключено')
        raw = payload.get('audio_b64')
        if not isinstance(raw, str) or not raw:
            raise ValueError('Ожидалась запись в поле audio_b64')
        try:
            audio_bytes = base64.b64decode(raw, validate=True)
        except (binascii.Error, ValueError):
            raise ValueError('audio_b64 не разбирается')
        if not audio_bytes or len(audio_bytes) > MAX_AUDIO_BYTES:
            raise ValueError('Размер записи %d байт вне допустимого' % len(audio_bytes))
        content_type = str(payload.get('content_type') or 'audio/wav')[:64]
        try:
            audio_path = store_audio(job['linkedid'], audio_bytes, content_type,
                                     job.get('imported_call_id'))
        except Exception as exc:
            # Облако не приняло — заказ вернётся мосту следующей попыткой, а не
            # повиснет в «running» до протухания.
            with db._get_cursor() as cursor:
                queries.mark_audio_failed(cursor, job_id, 'портал: %s' % str(exc)[:300])
            raise
        with db._get_cursor() as cursor:
            queries.mark_audio_done(cursor, job_id, audio_path, len(audio_bytes))
        log.info('Касания: запись %s принята, %d байт → %s', job['linkedid'],
                 len(audio_bytes), audio_path)
        return jsonify({'status': 'ok', 'audio_path': audio_path})

    return bp


# ── помощники ────────────────────────────────────────────────────────────────

def _poke_wallboard(cursor):
    """Касания сегодняшних суток изменились — «Табло ОП» перечитает снимок сразу (тычок уходит
    при коммите той же транзакции, см. pbx/realtime.py), а не на своём опросе."""
    from pbx import realtime as pbx_realtime
    pbx_realtime.notify(cursor, 'board', why='touches')


def _settled_days(states, day_from, day_to, today):
    """Сколько суток периода в порядке. То же правило, что у прогресса, — иначе
    «готово» на экране и «полнота данных» в файле разошлись бы."""
    total = (day_to - day_from).days + 1
    return total - len(sync.days_awaiting(states, day_from, day_to, today))


def _audio_wait(value):
    """Сколько секунд держать опрос записей. None — мост ждать не просил (до 1.8.0): ответ
    сразу и партией. Чужое или испорченное значение длиннее потолка не станет."""
    if value is None:
        return None
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    if seconds != seconds:   # NaN
        return None
    return max(0.0, min(seconds, AUDIO_WAIT_MAX_SECONDS))


def _same_token(provided, expected):
    """Сверка токена за постоянное время.

    Сравниваем БАЙТЫ, а не строки: `hmac.compare_digest` на строках с не-ASCII
    бросает TypeError, и токен с кириллицей давал бы 500 на каждый запрос моста
    вместо честного 401. Это не выдумка — ровно на этом уже спотыкался агент
    «Ограничителя Перезвона»: заголовки ходят в latin-1, и такой токен ронял
    вообще все его запросы, а снаружи это выглядело как «агент не работает».

    Сам по себе не-ASCII токен рабочим быть не может (в HTTP-заголовок он не
    поместится), но отвечать на него надо «не авторизован», а не падать.
    """
    try:
        return hmac.compare_digest(provided.encode('utf-8'), expected.encode('utf-8'))
    except (AttributeError, UnicodeError):
        return False


def _naive(value):
    """Отметка из базы → наивное местное время для сравнения с now_almaty()."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return datetime.min
    if not isinstance(value, datetime):
        return datetime.min
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone(timedelta(hours=5))).replace(tzinfo=None)


def _stale(value, hours):
    if not value:
        return True
    return (queries.now_almaty() - _naive(value)) > timedelta(hours=hours)


def _stamp(value):
    """datetime → 'ГГГГ-ММ-ДД ЧЧ:ММ:СС' для JSON; строку пропускаем как есть."""
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d %H:%M:%S')
    return str(value)[:19].replace('T', ' ')


def _touch_out(touch):
    out = dict(touch)
    out['started_at'] = _stamp(touch.get('started_at')) or ''
    out['answered_at'] = _stamp(touch.get('answered_at')) or ''
    out['has_recording'] = touches_mod.has_recording(touch)
    return out


def _bridge_view(state):
    """Состояние моста для интерфейса.

    `connected` — не «когда-то здоровался», а «здоровался только что». Без этого
    «нет данных за вчера» и «мост умер неделю назад» выглядели бы одинаково.
    """
    state = dict(state or {})
    last_seen = state.get('last_seen_at')
    state['connected'] = bool(last_seen) and not _stale_minutes(last_seen,
                                                                BRIDGE_SILENT_MINUTES)
    state['silent_minutes'] = (
        None if not last_seen
        else int((queries.now_almaty() - _naive(last_seen)).total_seconds() // 60))
    return state


def _stale_minutes(value, minutes):
    if not value:
        return True
    return (queries.now_almaty() - _naive(value)) > timedelta(minutes=minutes)


# Ссылка на запись уходит прямо в href на странице раздела. Тело запроса моста
# приходит по сети, и доверять ему схемой URL нельзя: `javascript:` в href — это
# исполнение чужого кода в сессии супервайзера. Пускаем только http и https.
_URL_SCHEMES = ('http://', 'https://')


def _safe_url(value):
    if not value:
        return None
    url = str(value).strip()[:1000]
    return url if url.lower().startswith(_URL_SCHEMES) else None


def _dedupe(items):
    """Убирает повторы по ключу (linkedid, телефон) и выбрасывает пустые.

    Не паранойя, а защита вставки: `INSERT ... ON CONFLICT DO UPDATE` падает с
    «cannot affect row a second time», если один ключ встретился в пачке дважды,
    и уронил бы ВСЕ сутки целиком. Склейка на мосте дублей не делает, но тело
    запроса приходит снаружи, и полагаться на его чистоту нельзя.

    Побеждает последний: если мост почему-то прислал два варианта одного звонка,
    более поздний в списке ближе к тому, что видит станция сейчас.
    """
    out = {}
    for item in items:
        if item:
            out[(item['linkedid'], item['phone'])] = item
    return list(out.values())


def _seconds_or_none(value):
    """Секунды из тела моста. None — «станция не сказала», и это НЕ ноль: ноль в
    ожидании означает «ответили в ту же секунду», а отсутствие — что мерить нечем.

    Потолок — сутки: чужое или испорченное значение должно испортить одно поле,
    а не среднее ожидание на стене."""
    if value is None or value == '':
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if 0 <= number <= 86400 else None


def _ms_or_none(value):
    """Миллисекунды звона из тела моста. Потолок — тот же, что у моста
    (`queue_facts.MAX_RING_MS`): больше — испорченное поле, а не звон."""
    if value is None or value == '':
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if 0 <= number <= queue_facts.MAX_RING_MS else None


def _clean_touch(item, day_value):
    """Приводит присланное мостом касание к тому, что примет база.

    Обрезка здесь, а не на вставке: длинное значение из чужого источника должно
    испортить одну ячейку, а не уронить вставку всех суток целиком.
    """
    if not isinstance(item, dict):
        return None
    started = str(item.get('started_at') or '')[:19]
    if len(started) < 19 or started[:10] != day_value.isoformat():
        # Касание не этих суток — мост читает с часовым хвостом, и хвост не
        # должен удваивать данные: он нужен только чтобы собрать плечи.
        return None
    # Правило нормализации одно на портал и мост — берём его из модуля склейки.
    # Своя копия здесь однажды разошлась бы, и портал принимал бы за клиента то,
    # что склейка клиентом не считает (например номер из трёх цифр).
    phone = touches_mod.norm_phone(item.get('phone'))
    if not phone or not item.get('linkedid'):
        return None
    answered = str(item.get('answered_at') or '')[:19]
    queued = str(item.get('queued_at') or '')[:19]
    return {
        'linkedid': str(item['linkedid'])[:64],
        'phone': phone,
        'started_at': started,
        'answered_at': answered if len(answered) == 19 else '',
        # Точные факты журнала очередей станции. Их может не быть вовсе (старый мост,
        # журнал не прочитался) — тогда пусто, и табло считает ожидание по-прежнему.
        'queued_at': queued if len(queued) == 19 else '',
        'wait_seconds': _seconds_or_none(item.get('wait_seconds')),
        'talk_measured_seconds': _seconds_or_none(item.get('talk_measured_seconds')),
        'hangup_side': str(item.get('hangup_side') or '')[:16],
        # Сколько звонил телефон, когда клиент положил трубку («Клиент сбросил»).
        'ring_ms': _ms_or_none(item.get('ring_ms')),
        # Наш номер. Тем же правилом, что номер клиента: не десять цифр — пусто, и
        # мусор из тела запроса в колонку не попадёт. Старый мост поля не шлёт.
        'line_number': touches_mod.norm_phone(item.get('line_number')),
        'ext': str(item.get('ext') or '')[:8],
        'call_type': str(item.get('call_type') or '')[:32] or 'Исходящий',
        'result': str(item.get('result') or '')[:32] or 'неизвестно',
        'talk_seconds': max(0, int(item.get('talk_seconds') or 0)),
        'dial_seconds': max(0, int(item.get('dial_seconds') or 0)),
        'queue': str(item.get('queue') or '')[:64],
        'recording_url': _safe_url(item.get('recording_url')),
        'legs': max(1, min(int(item.get('legs') or 1), 32000)),
    }


def _clean_queue_call(item):
    """Звонок из журнала очередей, присланный мостом, → то, что сохраним. Мусор — None.

    Тело приходит снаружи, поэтому всё режется и нормализуется здесь: номер — тем же
    правилом, что у касаний, времена — ровно девятнадцать знаков или пусто."""
    if not isinstance(item, dict):
        return None
    phone = touches_mod.norm_phone(item.get('phone'))
    linkedid = str(item.get('linkedid') or '')[:64]
    if not phone or not linkedid:
        return None
    queued = str(item.get('queued_at') or '')[:19]
    answered = str(item.get('answered_at') or '')[:19]
    return {
        'linkedid': linkedid,
        'phone': phone,
        'queue': str(item.get('queue') or '')[:8],
        'queued_at': queued if len(queued) == 19 else '',
        'answered_at': answered if len(answered) == 19 else '',
        'ended': bool(item.get('ended')),
    }


def _group_operators(by_ext, resolve):
    """Разрез по номерам → разрез по людям.

    У человека бывает несколько внутренних номеров (пересадили за другой стол), а
    у номера — несколько владельцев по времени. Поэтому группируем по ФИО, а
    номера собираем в строку: «касаний у Жупан Аружан» — это вопрос про человека,
    а не про телефон.
    """
    grouped = {}
    for row in by_ext:
        # Резолвим на СУТКИ строки, а не на начало периода: номер уволившегося
        # отдают новому сотруднику, и если период захватывает день передачи, весь
        # номер записался бы на одного из двоих.
        name, direction = resolve(row['ext'], row.get('day'))
        bucket = grouped.setdefault(name or '—', {
            'operator': name or '—', 'direction': direction, 'exts': set(),
            'touches': 0, 'talks': 0, 'talk_seconds': 0, 'phones': 0,
        })
        if row['ext']:
            bucket['exts'].add(row['ext'])
        bucket['touches'] += row['touches']
        bucket['talks'] += row['talks']
        bucket['talk_seconds'] += row['talk_seconds']
        # Клиенты по номерам почти не пересекаются, но сумма — верхняя оценка, и
        # называть её «уникальными» было бы неправдой.
        bucket['phones'] += row['phones']
    out = []
    for bucket in grouped.values():
        bucket['exts'] = ','.join(sorted(bucket['exts']))
        out.append(bucket)
    out.sort(key=lambda item: -item['touches'])
    return out
