# -*- coding: utf-8 -*-
"""Внешний вход ручки знаний: ключ, вопрос, пределы, журнал.

    GET    /api/knowledge/ping                 ключ принят? чьи права, какие пределы
    GET    /api/knowledge/parks                парки, по которым можно спрашивать
    POST   /api/knowledge/search               {"park_id": 5, "question": "…", "limit": 8}
    GET    /api/knowledge/promotions           действующие акции: park_id, city, audience,
                                               profile, date (ETag; If-None-Match → 304)
    GET    /api/knowledge/articles             список статей (ETag; If-None-Match → 304)
    GET    /api/knowledge/articles/{id}        статья целиком: то же + text в Markdown
    GET    /api/knowledge/webhook              подписка на события articles.changed и
                                               promotions.changed
    PUT    /api/knowledge/webhook              {"url", "secret"?, "events"?}
    DELETE /api/knowledge/webhook              снять подписку
    GET    /api/knowledge/webhook/deliveries   последние доставки
    POST   /api/knowledge/webhook/test         прислать событие ping

Список статей и событие о его изменении — knowledge_api/catalog.py: партнёр не
опрашивает список по расписанию, а получает его целиком вебхуком, когда он
изменился (запрос Syntony и решение владельца 09.12.2026). Так же устроен список
акций (knowledge_api/promotions.py, 17.12.2026), но его событие получает только
тот, кто назвал promotions.changed в подписке сам.

Сотрудником партнёрский сервис не является: нет ни учётки, ни сессии, ни QR —
вместо них ключ партнёра в заголовке X-Api-Key (partner_keys) с областью
«Ручка знаний», выпущенный супер-админом во вкладке «Ключи» раздела «Сессии».
Что здесь сторожится и почему:

* **До ключа не делается ничего.** Ни разбор тела, ни поиск. Неверный ключ,
  отозванный ключ и ключ, которого нет, — один ответ 401: чужому незачем
  знать, на чём он споткнулся. Ключ настоящий, но без области — 403. Схема
  ключей не развёрнута — 503, а не «пускаем всех».

* **Пределы.** Вызовов в минуту на ключ (KNOWLEDGE_API_PER_MINUTE, 60) и
  одновременных поисков на всех (KNOWLEDGE_API_LANES, 4): поиск считает вектор
  у провайдера и ходит в базу, и очередь из ждущих запросов держала бы нити
  портала. Сверх предела — 429 с Retry-After, без ожидания.

* **Журнал — строкой на вызов** (partner_keys.journal), включая отказы (нет
  данных, плохой запрос, предел). Пишется отдельной транзакцией ПОСЛЕ поиска:
  падение поиска не должно унести запись о том, что спрашивали; сама запись не
  держит соединение на время поиска.

* **«Данных нет» уходит супервайзерам.** Вопрос без ответа ложится в «Вопросы
  операторов» отдела ключа (wiki/questions.py: escalate_external) — как отказ
  помощника вики. Повтор того же вопроса в открытой очереди не плодит строк,
  а считается в asked_count.

* **Список и подписка — свой предел** (LIGHT_PER_MINUTE): опрос списка не
  должен съедать вызовы поиска, которыми ИИ партнёра отвечает водителям. Тексты
  статей — тоже свой (TEXT_PER_MINUTE): первая загрузка — это вызов на каждую
  статью, и она не должна закрывать партнёру ни поиск, ни подписку.
"""

import logging
import os
import threading
import time
import uuid
from datetime import date

from flask import Blueprint, current_app, jsonify, request

from partner_keys import auth as partner_auth
from partner_keys import journal as partner_journal
from partner_keys import scopes as partner_scopes
from partner_keys import webhooks as partner_webhooks
from partner_keys.limits import RateLimiter  # noqa: F401 — общий ограничитель ключей партнёров
from wiki import questions as wiki_questions
from wiki.ai import currency as ai_currency

from . import catalog as knowledge_catalog
from . import perimeter
from . import promotions as knowledge_promotions
from . import search as knowledge_search

DEFAULT_PER_MINUTE = 60
MAX_PER_MINUTE = 600
DEFAULT_LANES = 4
MAX_LANES = 16
MAX_QUESTION_CHARS = 1000
MAX_BODY_BYTES = 16 * 1024
RETRY_AFTER_BUSY_SEC = 2
# Список статей и подписка: вызываются редко (подписка раз, список — при старте
# и для сверки), предел — свой и маленький.
LIGHT_PER_MINUTE = 30
# Тексты статей: первая загрузка — вызов на каждую из ~60 статей списка подряд, и
# она должна пройти за минуту с запасом.
TEXT_PER_MINUTE = 120

STATUSES = ('ok', 'no_data')

# На что можно подписаться. Без списка events приходит только DEFAULT_EVENTS.
EVENTS = (knowledge_catalog.EVENT_CHANGED, knowledge_promotions.EVENT_CHANGED)


def _setting(environ, name, default, ceiling):
    raw = str((environ or os.environ).get(name) or '').strip()
    if not raw.isdigit():
        return default
    return max(1, min(int(raw), ceiling))


# Метку сжатого ответа общий слой сжатия (common/http_compression.py) дописывает
# суффиксом: сжатое тело — другое представление. Клиент с gzip — а это почти любой
# HTTP-клиент — присылает в If-None-Match именно её.
GZIP_ETAG_SUFFIX = '-gzip'


def etag_matches(header, version):
    """Метка из If-None-Match, совпавшая с версией списка (без кавычек), или None.

    Слабые (W/) и «*» — тоже; метка сжатого ответа (версия + «-gzip») — тоже:
    без неё клиент с gzip не получил бы 304 ни разу."""
    for part in str(header or '').split(','):
        tag = part.strip()
        if tag == '*':
            return version
        if tag.startswith('W/'):
            tag = tag[2:]
        value = tag.strip('"')
        if value and value in (version, version + GZIP_ETAG_SUFFIX):
            return value
    return None


def build_knowledge_blueprint(*, db, client_ip=None, search=None, environ=None,
                              per_minute=None, lanes=None, escalate=None, portal_url=None,
                              catalog=None, promotions=None, light_per_minute=None,
                              text_per_minute=None):
    """Фабрика: зависимости аргументами, bot_schedule2 не импортируется.

    search(cursor, key=, question=, park_id=, park=, limit=, max_chars=) — подменяется в тестах;
    escalate(cursor, **fields) — запись «Вопроса операторов», по умолчанию
    wiki.questions.escalate_external;
    portal_url — адрес портала для ссылок на статьи (TASK_WEB_APP_BASE_URL);
    catalog — модуль списка статей (knowledge_api.catalog) или двойник с build,
    read_article, forget и sync;
    promotions — модуль акций (knowledge_api.promotions) или двойник с load, document
    и sync.
    """
    bp = Blueprint('knowledge_api', __name__, url_prefix='/api/knowledge')
    environ = environ if environ is not None else os.environ
    per_minute = per_minute or _setting(environ, 'KNOWLEDGE_API_PER_MINUTE',
                                        DEFAULT_PER_MINUTE, MAX_PER_MINUTE)
    lanes = lanes or _setting(environ, 'KNOWLEDGE_API_LANES', DEFAULT_LANES, MAX_LANES)
    limiter = RateLimiter(per_minute)
    light_limiter = RateLimiter(light_per_minute or LIGHT_PER_MINUTE)
    text_limiter = RateLimiter(text_per_minute or TEXT_PER_MINUTE)
    slots = threading.BoundedSemaphore(lanes)
    run_search = search or knowledge_search.run
    run_escalate = escalate or wiki_questions.escalate_external
    catalog = catalog or knowledge_catalog
    promotions = promotions or knowledge_promotions

    def _ip():
        try:
            return client_ip() if client_ip else None
        except Exception:                                # noqa: BLE001
            return None

    def _refuse(status, code, message, **extra):
        payload = {'error': message, 'code': code}
        payload.update(extra)
        response = jsonify(payload)
        response.status_code = status
        return response

    @bp.after_request
    def _never_cache(response):
        # Список статей сам ставит «private, no-cache» рядом с ETag: сверяться
        # можно, хранить у посредников нельзя. Остальное не кешируется вовсе.
        response.headers.setdefault('Cache-Control', 'no-store')
        return response

    # ── Ключ ─────────────────────────────────────────────────────────────────
    def _authenticate():
        """(ключ, отказ). Проверка — partner_keys.auth с областью «Ручка знаний»."""
        status, key = partner_auth.lookup(
            db, partner_auth.presented_from(request.headers), scope=partner_scopes.KNOWLEDGE)
        if status == partner_auth.NOT_READY:
            logging.error('knowledge_api: таблиц ключей нет — вход закрыт; схема не встала')
            return None, _refuse(503, 'KNOWLEDGE_API_NOT_CONFIGURED',
                                 'Доступ по ключу на сервере не настроен')
        if status == partner_auth.NO_SCOPE:
            logging.warning('knowledge_api: ключу «%s» (%s) не открыта ручка знаний, ip %s',
                            key['name'], key['mark'], _ip() or '-')
            return None, _refuse(403, 'KNOWLEDGE_API_FORBIDDEN',
                                 'Ключу не открыта ручка знаний')
        if status != partner_auth.OK:
            logging.warning('knowledge_api: ключ не принят (%s, ip %s)', status, _ip() or '-')
            return None, _refuse(401, 'KNOWLEDGE_API_UNAUTHORIZED', 'Ключ не принят')
        return key, None

    def _acts_as(key):
        return {'role': key.get('otp_role'), 'department_id': key.get('department_id'),
                'department': key.get('department_name'),
                'department_code': key.get('department_code')}

    @bp.route('/ping', methods=['GET'])
    def knowledge_ping():
        key, refusal = _authenticate()
        if refusal is not None:
            return refusal
        return jsonify({'status': 'ok', 'key': key['name'], 'acts_as': _acts_as(key),
                        'limits': {'per_minute': per_minute, 'max_question_chars': MAX_QUESTION_CHARS,
                                   'max_fragments': knowledge_search.MAX_LIMIT}})

    @bp.route('/parks', methods=['GET'])
    def knowledge_parks():
        key, refusal = _authenticate()
        if refusal is not None:
            return refusal
        try:
            with db._get_cursor() as cursor:
                ctx = perimeter.service_context(cursor, otp_role=key['otp_role'],
                                                department_id=key['department_id'])
                spaces = perimeter.spaces(cursor, ctx)
                parks = [park for park in knowledge_search.load_parks(cursor, spaces)
                         if park['status'] == 'active']
        except Exception:                                # noqa: BLE001
            logging.exception('knowledge_api: список парков не прочитан')
            return _refuse(500, 'KNOWLEDGE_API_FAILED', 'Внутренняя ошибка — повторите запрос позже')
        return jsonify({'parks': [{'id': park['id'], 'slug': park['slug'], 'name': park['name'],
                                   'city': park['city']} for park in parks]})

    # ── Вопрос ───────────────────────────────────────────────────────────────
    def _read_body():
        if request.content_length and request.content_length > MAX_BODY_BYTES:
            return None, 'Запрос слишком большой'
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return None, 'Тело запроса должно быть JSON-объектом'
        return body, None

    def _parse(body):
        """{park_id | park, question, limit} → (поля, ошибка)."""
        question = ' '.join(str(body.get('question') or '').split())
        if not question:
            return None, 'Нужен вопрос: поле question'
        if len(question) > MAX_QUESTION_CHARS:
            return None, 'Вопрос длиннее %d знаков' % MAX_QUESTION_CHARS
        park_id = body.get('park_id')
        park = body.get('park')
        if park_id is not None:
            if isinstance(park_id, bool) or not str(park_id).strip().isdigit():
                return None, 'park_id должен быть целым числом'
            park_id = int(str(park_id).strip())
        elif park is None or not str(park).strip():
            return None, 'Нужен таксопарк: поле park_id (число) или park (slug или название)'
        limit = body.get('limit', knowledge_search.DEFAULT_LIMIT)
        if isinstance(limit, bool) or not str(limit).strip().isdigit():
            return None, 'limit должен быть целым числом от 1 до %d' % knowledge_search.MAX_LIMIT
        limit = int(str(limit).strip())
        if not 1 <= limit <= knowledge_search.MAX_LIMIT:
            return None, 'limit должен быть целым числом от 1 до %d' % knowledge_search.MAX_LIMIT
        max_chars = body.get('max_chars', knowledge_search.MAX_CHARS)
        low, high = knowledge_search.MIN_CHARS, knowledge_search.MAX_CHARS
        if isinstance(max_chars, bool) or not str(max_chars).strip().isdigit() \
                or not low <= int(str(max_chars).strip()) <= high:
            return None, 'max_chars должен быть целым числом от %d до %d' % (low, high)
        return {'question': question, 'park_id': park_id,
                'park': str(park).strip() if park is not None else None, 'limit': limit,
                'max_chars': int(str(max_chars).strip())}, None

    def _journal(key, *, request_id, park, question, outcome, http_status, fragments=(),
                 latency_ms=None, degraded=False, error_text=None, escalation=None, trace=None):
        """Запись о вызове + «Вопрос операторов», одной короткой транзакцией.

        Отказ записи не меняет ответ партнёру: ответ уже посчитан, а падение
        здесь — наша беда, не его. В лог — без текста вопроса."""
        question_id = None
        try:
            with db._get_cursor() as cursor:
                if escalation is not None:
                    try:
                        cursor.execute('SAVEPOINT knowledge_escalate')
                        question_id = run_escalate(cursor, **escalation)
                        cursor.execute('RELEASE SAVEPOINT knowledge_escalate')
                    except Exception:                    # noqa: BLE001
                        cursor.execute('ROLLBACK TO SAVEPOINT knowledge_escalate')
                        logging.exception('knowledge_api: вопрос не ушёл в «Вопросы операторов»')
                        question_id = None
                details = {
                    'park_id': park['id'] if park else None,
                    'park_name': park['name'] if park else None,
                    'fragments': knowledge_search.journal_fragments(fragments),
                    'fragments_count': len(fragments or ()),
                    'question_id': question_id,
                    'degraded': bool(degraded) or None,
                    'error_text': error_text,
                    **(trace or {}),
                }
                partner_journal.insert(
                    cursor, key, scope=partner_scopes.KNOWLEDGE, endpoint=request.path,
                    outcome=outcome, http_status=http_status, latency_ms=latency_ms,
                    summary=question or None,
                    details={name: value for name, value in details.items() if value is not None},
                    ip=_ip(), user_agent=request.headers.get('User-Agent'), request_id=request_id)
        except Exception:                                # noqa: BLE001
            logging.exception('knowledge_api: вызов ключа %s не записан в журнал', key.get('mark'))
        return question_id

    @bp.route('/search', methods=['POST'])
    def knowledge_search_route():
        key, refusal = _authenticate()
        if refusal is not None:
            return refusal
        request_id = str(uuid.uuid4())
        started = time.monotonic()

        body, problem = _read_body()
        fields = None
        if body is not None:
            fields, problem = _parse(body)
        if problem:
            _journal(key, request_id=request_id, park=None,
                     question=str((body or {}).get('question') or '')[:MAX_QUESTION_CHARS]
                     if isinstance(body, dict) else '',
                     outcome='bad_request', http_status=400, error_text=problem)
            return _refuse(400, 'KNOWLEDGE_API_BAD_REQUEST', problem, request_id=request_id)

        allowed, retry_after = limiter.allow(key['id'])
        if not allowed:
            _journal(key, request_id=request_id, park=None, question=fields['question'],
                     outcome='limit', http_status=429, error_text='per_minute')
            response = _refuse(429, 'KNOWLEDGE_API_LIMIT',
                               'Слишком много вызовов за минуту — подождите', request_id=request_id,
                               retry_after=retry_after)
            response.headers['Retry-After'] = str(retry_after)
            return response

        if not slots.acquire(blocking=False):
            _journal(key, request_id=request_id, park=None, question=fields['question'],
                     outcome='limit', http_status=429, error_text='busy')
            response = _refuse(429, 'KNOWLEDGE_API_BUSY',
                               'Слишком много одновременных запросов — повторите через пару секунд',
                               request_id=request_id, retry_after=RETRY_AFTER_BUSY_SEC)
            response.headers['Retry-After'] = str(RETRY_AFTER_BUSY_SEC)
            return response
        try:
            return _answer(key, request_id, started, fields)
        finally:
            slots.release()

    def _answer(key, request_id, started, fields):
        question = fields['question']
        try:
            with db._get_cursor() as cursor:
                result = run_search(cursor, key=key, question=question, park_id=fields['park_id'],
                                    park=fields['park'], limit=fields['limit'],
                                    max_chars=fields['max_chars'])
        except Exception as error:                       # noqa: BLE001
            logging.exception('knowledge_api: поиск упал (ключ %s)', key.get('mark'))
            _journal(key, request_id=request_id, park=None, question=question, outcome='error',
                     http_status=500, latency_ms=_elapsed(started),
                     error_text=type(error).__name__)
            return _refuse(500, 'KNOWLEDGE_API_FAILED', 'Внутренняя ошибка — повторите запрос позже',
                           request_id=request_id)

        park = result.get('park')
        if result['status'] == 'park_not_found':
            _journal(key, request_id=request_id, park=None, question=question,
                     outcome='bad_request', http_status=404, latency_ms=_elapsed(started),
                     error_text='park_not_found')
            return _refuse(404, 'KNOWLEDGE_API_PARK_NOT_FOUND',
                           'Таксопарк не найден среди открытых ключу — список в GET /api/knowledge/parks',
                           request_id=request_id)
        if result['status'] == 'park_unavailable':
            _journal(key, request_id=request_id, park=park, question=question,
                     outcome='park_unavailable', http_status=403, latency_ms=_elapsed(started))
            return _refuse(403, 'KNOWLEDGE_API_PARK_UNAVAILABLE',
                           'Этот таксопарк в архиве — по нему не спрашивают', request_id=request_id,
                           park=result['park'])

        latency = _elapsed(started)
        escalation = None
        if result['status'] == 'no_data':
            escalation = {
                'key_id': key['id'], 'key_name': key['name'],
                'department_id': key.get('department_id'),
                'space_id': (result.get('perimeter') or {}).get('space_id'),
                'park_id': park['id'], 'park_name': park['name'], 'question': question,
            }
        question_id = _journal(key, request_id=request_id, park=park, question=question,
                               outcome=result['status'], http_status=200,
                               fragments=result['fragments'], latency_ms=latency,
                               degraded=result['degraded'], escalation=escalation,
                               trace={'filtered': result.get('filtered') or None,
                                      'kb_version': result.get('kb_version')})
        payload = {
            'status': result['status'],
            'request_id': request_id,
            'park': result['park'],
            'question': question,
            'fragments': result['fragments'],
            'notes': result['notes'],
            'degraded': result['degraded'],
            'perimeter': {'articles': (result.get('perimeter') or {}).get('articles')},
            # «Сегодня» по Алматы, на которое посчитаны пометки outdated: помощник
            # даёт эту дату своей модели, без неё сроки во фрагментах не сравнить.
            'today': result.get('today'),
            # Чем разбирать спорный ответ: на какой версии базы он собран и сколько
            # кандидатов отсеяно (другой парк, архив, отстал от лучшего, повтор, объём).
            'kb_version': result.get('kb_version'),
            'filtered': result.get('filtered') or {},
        }
        if result['status'] == 'no_data':
            payload['message'] = 'Данных нет'
            payload['question_logged'] = question_id is not None
        return jsonify(payload)

    def _elapsed(started):
        return int((time.monotonic() - started) * 1000)

    # ── Список статей и подписка на его изменения ────────────────────────────
    def _record(key, *, outcome, status, summary, started, details=None):
        partner_journal.record(
            db, key, scope=partner_scopes.KNOWLEDGE, endpoint=request.path, outcome=outcome,
            http_status=status, latency_ms=_elapsed(started), summary=summary, details=details,
            ip=_ip(), user_agent=request.headers.get('User-Agent'))

    def _light(key, started, limiter=light_limiter):
        """Предел списка и подписки (или текстов): None — можно, иначе готовый ответ 429."""
        allowed, retry_after = limiter.allow(key['id'])
        if allowed:
            return None
        _record(key, outcome='limit', status=429, summary='%s: предел вызовов' % request.path,
                started=started)
        response = _refuse(429, 'KNOWLEDGE_API_LIMIT', 'Слишком много вызовов за минуту — подождите',
                           retry_after=retry_after)
        response.headers['Retry-After'] = str(retry_after)
        return response

    def _failure(key, started, summary):
        logging.exception('knowledge_api: %s (ключ %s)', summary, key.get('mark'))
        _record(key, outcome='error', status=500, summary=summary, started=started)
        return _refuse(500, 'KNOWLEDGE_API_FAILED', 'Внутренняя ошибка — повторите запрос позже')

    @bp.route('/articles', methods=['GET'])
    def knowledge_articles():
        key, refusal = _authenticate()
        if refusal is not None:
            return refusal
        started = time.monotonic()
        refusal = _light(key, started)
        if refusal is not None:
            return refusal
        try:
            with db._get_cursor() as cursor:
                document = catalog.build(cursor, key=key, portal_url=portal_url)
        except Exception:                                # noqa: BLE001
            return _failure(key, started, 'список статей не собран')
        return _versioned(key, started, document, document['version'],
                          details={'version': document['version'], 'count': document['count']},
                          summary='список статей: %d' % document['count'],
                          unchanged='список статей: без изменений')

    def _versioned(key, started, document, version, *, details, summary, unchanged):
        """Ответ с версией в ETag: та же версия у клиента — 304 без тела."""
        matched = etag_matches(request.headers.get('If-None-Match'), version)
        if matched:
            # 304 не сжимается, и метку он несёт ту, что у клиента на руках, —
            # со сжатым представлением она с суффиксом.
            response = current_app.response_class(status=304)
            response.headers['ETag'] = '"%s"' % matched
            _record(key, outcome='not_modified', status=304, started=started, details=details,
                    summary=unchanged)
        else:
            response = jsonify(document)
            # Сжатие (после всех обработчиков) сменит её на «…-gzip», если сожмёт.
            response.headers['ETag'] = '"%s"' % version
            _record(key, outcome='ok', status=200, started=started, details=details,
                    summary=summary)
        response.headers['Cache-Control'] = 'private, no-cache'
        return response

    @bp.route('/articles/<article_id>', methods=['GET'])
    def knowledge_article(article_id):
        key, refusal = _authenticate()
        if refusal is not None:
            return refusal
        started = time.monotonic()
        refusal = _light(key, started, text_limiter)
        if refusal is not None:
            return refusal
        document = None
        # Не число — тоже «статьи нет», нашим ответом, а не страницей Flask.
        if article_id.isdecimal():
            try:
                with db._get_cursor() as cursor:
                    document = catalog.read_article(cursor, int(article_id), key=key, portal_url=portal_url)
            except Exception:                            # noqa: BLE001
                return _failure(key, started, 'текст статьи %s не собран' % article_id[:20])
        if document is None:
            # «Нет» и «закрыта» — один ответ: чужой статьи для ключа не существует.
            _record(key, outcome='bad_request', status=404, started=started,
                    summary='текст статьи %s: нет или закрыта оператору' % article_id[:20])
            return _refuse(404, 'KNOWLEDGE_API_ARTICLE_NOT_FOUND', 'Статьи нет или она закрыта оператору')
        title = 'текст статьи «%s»' % document['title']
        return _versioned(key, started, document, knowledge_catalog.version_of(document),
                          details={'article_id': document['id'], 'chars': len(document['text'])},
                          summary=title, unchanged='%s: без изменений' % title)

    # ── Акции ────────────────────────────────────────────────────────────────
    def _promotion_query(args):
        """Отбор из адреса → (поля, ошибка)."""
        day = ai_currency.today()
        raw = (args.get('date') or '').strip()
        if raw:
            try:
                wanted = date.fromisoformat(raw)
            except ValueError:
                return None, 'date — дата в виде ГГГГ-ММ-ДД'
            if wanted < day:
                return None, 'date не раньше сегодняшнего дня (%s): прошедших акций ручка не отдаёт' % day
            day = wanted
        park_id = (args.get('park_id') or '').strip()
        if park_id and not park_id.isdigit():
            return None, 'park_id должен быть целым числом'
        audience, problem = knowledge_promotions.codes(args.get('audience'),
                                                       knowledge_promotions.AUDIENCE)
        if problem:
            return None, 'audience: %s' % problem
        profiles, problem = knowledge_promotions.codes(args.get('profile'),
                                                       knowledge_promotions.PROFILES)
        if problem:
            return None, 'profile: %s' % problem
        return {'day': day, 'park_id': int(park_id) if park_id else None,
                'city': ' '.join((args.get('city') or '').split()) or None,
                'audience': audience, 'profiles': profiles}, None

    @bp.route('/promotions', methods=['GET'])
    def knowledge_promotions_route():
        key, refusal = _authenticate()
        if refusal is not None:
            return refusal
        started = time.monotonic()
        # Предел — как у текстов статей: ИИ спрашивает акции парка на каждого
        # водителя, и редкий предел списка закрыл бы ему ответы.
        refusal = _light(key, started, text_limiter)
        if refusal is not None:
            return refusal
        query, problem = _promotion_query(request.args)
        if problem:
            _record(key, outcome='bad_request', status=400, summary='акции: %s' % problem,
                    started=started)
            return _refuse(400, 'KNOWLEDGE_API_BAD_REQUEST', problem)
        park = None
        try:
            with db._get_cursor() as cursor:
                ctx = perimeter.service_context(cursor, otp_role=key['otp_role'],
                                                department_id=key['department_id'])
                spaces = perimeter.spaces(cursor, ctx)
                if query['park_id'] is not None:
                    park = knowledge_search.resolve_park(cursor, spaces=spaces, park_id=query['park_id'])
                if query['park_id'] is None or (park and park['status'] == 'active'):
                    found = [promo for promo in promotions.load(
                                 cursor, space_ids=[park['space_id']] if park else spaces)
                             if knowledge_promotions.runs_on(promo, query['day'])
                             and knowledge_promotions.fits(
                                 promo, park_id=query['park_id'], city=query['city'],
                                 audience=query['audience'], profiles=query['profiles'])]
                    document = promotions.document(cursor, found, day=query['day'])
        except Exception:                                # noqa: BLE001
            return _failure(key, started, 'акции не собраны')
        if query['park_id'] is not None and (park is None or park['status'] != 'active'):
            missing = park is None
            _record(key, outcome='bad_request' if missing else 'park_unavailable',
                    status=404 if missing else 403, started=started,
                    summary='акции: парк %s не найден или в архиве' % query['park_id'])
            return _refuse(404, 'KNOWLEDGE_API_PARK_NOT_FOUND',
                           'Таксопарк не найден среди открытых ключу — список в GET /api/knowledge/parks') \
                if missing else _refuse(403, 'KNOWLEDGE_API_PARK_UNAVAILABLE',
                                        'Этот таксопарк в архиве — по нему не спрашивают')
        payload = dict({'status': 'ok', 'park': knowledge_search.park_public(park) if park else None},
                       **document)
        whose = ' парка «%s»' % park['name'] if park else ''
        return _versioned(key, started, payload, document['version'],
                          details={'park_id': query['park_id'], 'count': document['count'],
                                   'version': document['version']},
                          summary='акции%s: %d' % (whose, document['count']),
                          unchanged='акции%s: без изменений' % whose)

    def _subscription_public(item, stats=None):
        if not item:
            return None
        public = {field: item.get(field) for field in (
            'url', 'events', 'enabled', 'created_at', 'updated_at', 'last_delivered_at',
            'last_error', 'last_error_at', 'failures_in_row')}
        public['events'] = item.get('events') or list(knowledge_catalog.DEFAULT_EVENTS)
        if stats is not None:
            public['deliveries'] = stats
        return public

    def _signature_help():
        return {'header': partner_webhooks.SIGNATURE_HEADER,
                'timestamp_header': partner_webhooks.TIMESTAMP_HEADER,
                'scheme': 'sha256=hex(hmac_sha256(secret, timestamp + "." + body))',
                'event_header': partner_webhooks.EVENT_HEADER,
                'delivery_header': partner_webhooks.DELIVERY_HEADER}

    def _subscription(key_id):
        with db._get_cursor() as cursor:
            item = partner_webhooks.get_subscription(cursor, key_id, partner_scopes.KNOWLEDGE)
            stats = partner_webhooks.delivery_stats(cursor, item['id']) if item else None
        return item, stats

    def _int_arg(name, default, low, high):
        raw = (request.args.get(name) or '').strip()
        if not raw:
            return default
        try:
            return max(low, min(int(raw), high))
        except ValueError:
            return default

    @bp.route('/webhook', methods=['GET'])
    def knowledge_webhook_get():
        key, refusal = _authenticate()
        if refusal is not None:
            return refusal
        refusal = _light(key, time.monotonic())
        if refusal is not None:
            return refusal
        item, stats = _subscription(key['id'])
        return jsonify({'subscription': _subscription_public(item, stats),
                        'events': list(EVENTS), 'signature': _signature_help()})

    @bp.route('/webhook', methods=['PUT'])
    def knowledge_webhook_put():
        key, refusal = _authenticate()
        if refusal is not None:
            return refusal
        started = time.monotonic()
        refusal = _light(key, started)
        if refusal is not None:
            return refusal
        body, problem = _read_body()
        if problem:
            return _refuse(400, 'KNOWLEDGE_API_BAD_REQUEST', problem)
        url, problem = partner_webhooks.validate_url(body.get('url'))
        if problem:
            return _refuse(400, 'KNOWLEDGE_API_BAD_REQUEST', problem)
        secret, problem = partner_webhooks.normalize_secret(body.get('secret'))
        if problem:
            return _refuse(400, 'KNOWLEDGE_API_BAD_REQUEST', problem)
        events, problem = partner_webhooks.normalize_events(body.get('events'), EVENTS)
        if problem:
            return _refuse(400, 'KNOWLEDGE_API_BAD_REQUEST', problem)
        generated = secret is None
        if generated:
            secret = partner_webhooks.generate_secret()
        try:
            with db._get_cursor() as cursor:
                item = partner_webhooks.upsert_subscription(
                    cursor, key['id'], partner_scopes.KNOWLEDGE, url=url, secret=secret, events=events)
                # У нового или переписанного приёмника прежнего списка нет: забываем,
                # что ключ получал, — первым событием придёт весь список.
                catalog.forget(cursor, key['id'])
                catalog.forget(cursor, key['id'], knowledge_promotions.FEED)
        except Exception:                                # noqa: BLE001
            return _failure(key, started, 'подписка не сохранена')
        # Весь список — сразу, не дожидаясь сторожа: отдельной транзакцией после
        # записи подписки. Не вышло — подписка уже сохранена, и сторож пришлёт
        # список в течение минуты (отметка «что получал» уже стёрта).
        chosen = events or list(knowledge_catalog.DEFAULT_EVENTS)
        queued = 0
        for event, source in ((knowledge_catalog.EVENT_CHANGED, catalog),
                              (knowledge_promotions.EVENT_CHANGED, promotions)):
            if event not in chosen:
                continue
            try:
                with db._get_cursor() as cursor:
                    queued += source.sync(cursor, key, portal_url=portal_url)
            except Exception:                            # noqa: BLE001
                logging.exception('knowledge_api: список ключа %s (%s) не отправлен при подписке — '
                                  'пришлёт сторож', key.get('mark'), event)
        if queued:
            partner_webhooks.wake()
        _record(key, outcome='ok', status=200, started=started,
                summary='подписка на события: %s' % url,
                details={'url': url, 'events': chosen,
                         'first_list_queued': bool(queued)})
        payload = {'status': 'saved', 'subscription': _subscription_public(item),
                   'signature': _signature_help()}
        if generated:
            # Секрет выпустили мы — показывается один раз, дальше его нигде не прочитать.
            payload['secret'] = secret
        return jsonify(payload)

    @bp.route('/webhook', methods=['DELETE'])
    def knowledge_webhook_delete():
        key, refusal = _authenticate()
        if refusal is not None:
            return refusal
        started = time.monotonic()
        refusal = _light(key, started)
        if refusal is not None:
            return refusal
        try:
            with db._get_cursor() as cursor:
                deleted = partner_webhooks.delete_subscription(cursor, key['id'],
                                                               partner_scopes.KNOWLEDGE)
        except Exception:                                # noqa: BLE001
            return _failure(key, started, 'подписка не снята')
        _record(key, outcome='ok' if deleted else 'bad_request', status=200 if deleted else 404,
                summary='подписка снята' if deleted else 'подписки не было', started=started)
        if not deleted:
            return _refuse(404, 'KNOWLEDGE_API_NO_SUBSCRIPTION', 'Подписки нет')
        return jsonify({'status': 'deleted'})

    @bp.route('/webhook/deliveries', methods=['GET'])
    def knowledge_webhook_deliveries():
        key, refusal = _authenticate()
        if refusal is not None:
            return refusal
        refusal = _light(key, time.monotonic())
        if refusal is not None:
            return refusal
        with db._get_cursor() as cursor:
            item = partner_webhooks.get_subscription(cursor, key['id'], partner_scopes.KNOWLEDGE)
            items = partner_webhooks.recent_deliveries(cursor, item['id'], _int_arg('limit', 50, 1, 200)) \
                if item else None
        if items is None:
            return _refuse(404, 'KNOWLEDGE_API_NO_SUBSCRIPTION', 'Подписки нет')
        return jsonify({'deliveries': items})

    @bp.route('/webhook/test', methods=['POST'])
    def knowledge_webhook_test():
        key, refusal = _authenticate()
        if refusal is not None:
            return refusal
        started = time.monotonic()
        refusal = _light(key, started)
        if refusal is not None:
            return refusal
        item, _stats = _subscription(key['id'])
        if not item:
            return _refuse(404, 'KNOWLEDGE_API_NO_SUBSCRIPTION',
                           'Подписки нет — сначала PUT /api/knowledge/webhook')
        queued = partner_webhooks.publish(
            db, partner_scopes.KNOWLEDGE, partner_webhooks.PING_EVENT,
            {'key': key['name'], 'message': 'Проверка приёмника событий ручки знаний'},
            key_id=key['id'])
        _record(key, outcome='ok' if queued else 'error', status=200 if queued else 409,
                summary='проверка приёмника: %s' % ('поставлена в очередь' if queued else 'не поставлена'),
                started=started)
        if not queued:
            return _refuse(409, 'KNOWLEDGE_API_SUBSCRIPTION_DISABLED',
                           'Подписка выключена или ключу закрыта ручка знаний — событие не отправлено')
        return jsonify({'status': 'queued', 'event': partner_webhooks.PING_EVENT})

    return bp
