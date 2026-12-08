"""Раздел «Тренажёр»: голосовой разговор с ИИ и разбор после него.

Два режима одной механики:

    driver  — ИИ играет ВОДИТЕЛЯ, стажёр отвечает как оператор, в конце разбор.
    mentor  — наоборот: человек спрашивает, ИИ отвечает как ОПЫТНЫЙ ОПЕРАТОР,
              опираясь на базу знаний вики.

Режим «наставник» НЕ строит свой поиск. Он вызывает тот же движок, что и
чат-помощник вики: тот же периметр статей (человек слышит только то, что ему
разрешено читать), тот же гибридный поиск, тот же генератор. Второй RAG рядом с
существующим означал бы вторую точку правды и второй набор прав.

МИКРОФОН ЧЕРЕЗ ЭТОТ СЕРВЕР НЕ ИДЁТ. Прод работает на waitress (WSGI), где
WebSocket невозможен, а гнать непрерывный поток через SSE значит платить лишним
кругом и base64. Поэтому микрофон соединяется с Soniox НАПРЯМУЮ по короткому
ключу из /tokens, а озвучку отдаёт сервер: у неё круг один на реплику, зато
права, роль собеседника и замеры остаются здесь.

ВСЁ, ЧТО ЗДЕСЬ ЗОВЁТ GEMINI, ХОДИТ ЧЕРЕЗ VERTEX. Ключ AI Studio раздел пережил
ровно сутки: 22.08.2026 он ответил «Your prepayment credits are depleted» — и
разом умерли все три звена, которые на нём висели (роль водителя, разбор и
озвучка). Vertex считает обычным счётом Google Cloud, а не предоплаченными
кредитами, и постоянного ключа не требует вовсе. Ключ AI Studio остался вторым
номером в цепочке: вернутся кредиты — вернётся и он, без правки кода.

Раздел закрыт для всех, кроме супер-админа и тренера: он тестовый, тратит
платные квоты и выдаёт браузеру ключи к внешним сервисам. Тренер добавлен
25.09.2026 по задаче #362 — он участвует в разработке звонка ИИ-водителя.
"""
from __future__ import annotations

import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache, wraps

import httpx
from flask import Blueprint, jsonify, request

from . import crm_check, driver_account, qa, scenarios

# ── тарифы, по которым считается стоимость прогона ───────────────────────────
# Лежат здесь и копируются в саму сессию (rates jsonb): тарифы меняются, а
# вопрос «сколько стоил вон тот прогон» задаётся задним числом.
RATES_USD = {
    'stt_per_min': 0.0020,        # Soniox stt-rt-v5: $0.12/час
    'tts_out_per_min': 0.0180,    # Gemini Live, выходное аудио: $12/1M при 25 ток/с
    'tts_in_per_mtok': 0.75,      # текст, который отдаём на озвучку
    'llm_in_per_mtok': 1.50,      # gemini-3.5-flash, вход
    'llm_out_per_mtok': 9.00,     # он же, выход
    'note': 'прайс ai.google.dev на 22.08.2026; проверять при смене моделей',
}

SONIOX_TEMP_KEY_URL = 'https://api.soniox.com/v1/auth/temporary-api-key'
GEMINI_GENERATE = 'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent'
GEMINI_LIVE_WS = ('wss://generativelanguage.googleapis.com/ws/'
                  'google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent')

# Цепочки провайдеров по умолчанию. Vertex первым не из предпочтения, а потому
# что по ключу AI Studio в этом проекте денег нет: держать его первым значит
# дарить каждой реплике лишний круг до отказа. Переопределяются переменными
# TRAINER_LLM_CHAIN / TRAINER_TTS_CHAIN, код при смене порядка не трогается.
DEFAULT_LLM_CHAIN = ('vertex', 'gemini', 'claude')
DEFAULT_TTS_CHAIN = ('vertex', 'live')

# Формат аудио у обоих провайдеров озвучки: PCM 16 бит, моно. Частоту НЕ
# зашиваем — Vertex объявляет её в mimeType ('audio/l16; rate=24000'), и браузер
# получает её первым же событием потока.
DEFAULT_TTS_RATE = 24000
_RATE_IN_MIME = re.compile(r'rate=(\d+)')

# Vertex иногда заканчивает поток озвучки не «STOP», а «OTHER». До 30.11.2026
# сервер этого не видел: поток закрывался без исключения — значит, «всё
# прозвучало». Проба в тот день (по 6 одинаковых запросов): казахская диктовка
# номера обрывалась на половине в 2-3 случаях из 6, обычная казахская фраза в
# 2 из 6 выходила ДЛИННЕЕ нормы, а русская диктовка в 3 из 6 не дала ни куска
# звука. В журнале прода — около 1 % реплик водителя короче своего текста.
# Без звука реплика синтезируется заново: человек ещё ничего не услышал, и
# повтор стоит только паузы. Со звуком — нет: по длительности не отличить
# обрыв от «сказал всё и сверху лишнее», и повтор с начала фразы в половине
# случаев прозвучал бы дважды. Такой случай пишется в журнал сессии.
TTS_ATTEMPTS = 3


def _incidents_text(incidents):
    """Строка журнала сессии про озвучку, которая кончилась не «STOP»."""
    parts = []
    for item in incidents:
        if item.get('audio_ms'):
            seconds = f"{item['audio_ms'] / 1000:.1f}".replace('.', ',')
            parts.append(f"попытка {item['attempt']}: {item['reason']} после {seconds} с звука "
                         f"на {item['chars']} знаков — реплика могла оборваться на полуслове")
        else:
            parts.append(f"попытка {item['attempt']}: {item['reason']} без звука — синтез повторён")
    return 'Vertex закончил озвучку не «STOP»: ' + '; '.join(parts)


# «Работа в CRM» звонка учебного рабочего места (владелец, 30.11.2026: стажёр по
# случайному аккаунту водителя «оставляет обращение, заполняет тикеты»). Пункты
# считает браузер — вся учебная CRM живёт там (crmWork.js), — а сервер хранит
# их в сессии, чтобы результат видел в «Журнале» тренер, а не только стажёр
# в окне разбора, которое закрывается навсегда.
CRM_WORK_ITEMS = 30
CRM_FORM_FIELDS = 30
_CRM_KEY = re.compile(r'^[a-z_]{1,32}$')

# Реплика водителя, которой нет вслух: он молча ждёт. wait — оператор попросил
# подождать (узнано без модели, scenarios.is_wait_request), silence — модель
# ответила «…» на оборванную фразу (правило 11 промпта).
SILENT_KINDS = ('wait', 'silence')


def crm_work_record(payload):
    """Тело запроса → значение trainer_sessions.crm_work, или None.

    Пункт — {title, ok, detail}, как его показал разбор: ok True — сделано
    верно, False — ошибка или не сделано, None — сведения без оценки. Счёт
    «сделано из оценённых» пересчитывается здесь, а не берётся из запроса.
    """
    items = (payload or {}).get('items')
    if not isinstance(items, list) or not items:
        return None
    out = []
    for item in items[:CRM_WORK_ITEMS]:
        if not isinstance(item, dict):
            return None
        title = str(item.get('title') or '').strip()[:160]
        ok = item.get('ok')
        if not title or not (ok is None or isinstance(ok, bool)):
            return None
        # key — какой это пункт (category, comment, …): по нему на пункт ложится
        # вердикт модели (crm_check). Чужое — без ключа, как у записей до 02.12.
        key = str(item.get('key') or '').strip()
        out.append({'key': key if _CRM_KEY.match(key) else None, 'title': title, 'ok': ok,
                    'detail': str(item.get('detail') or '').strip()[:300]})
    rated = [item for item in out if item['ok'] is not None]
    record = {'items': out, 'done': sum(1 for item in rated if item['ok']), 'total': len(rated)}
    # Обращение и запрос в Яндекс так, как их заполнил стажёр, — по ним модель
    # судит категорию, комментарий и текст (crm_check.form_text).
    form = _crm_pairs((payload or {}).get('form'), CRM_FORM_FIELDS, 1000)
    if form:
        record['form'] = form
    yandex = (payload or {}).get('yandex')
    if isinstance(yandex, dict):
        record['yandex'] = {
            'topics': str(yandex.get('topics') or '').strip()[:300],
            'park': str(yandex.get('park') or '').strip()[:120],
            'text': str(yandex.get('text') or '').strip()[:2000],
            'fields': _crm_pairs(yandex.get('fields'), 10, 300),
        }
    return record


def _crm_pairs(raw, limit, value_limit):
    """[[подпись, значение], …] из запроса — только непустые строки, с обрезкой."""
    if not isinstance(raw, list):
        return []
    pairs = []
    for pair in raw[:limit]:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            continue
        label, value = (str(part or '').strip() for part in pair)
        if label and value:
            pairs.append([label[:80], value[:value_limit]])
    return pairs


def _vertex_url(project, region, model, method):
    """Адрес publisher-модели Vertex. region='global' живёт на голом хосте."""
    host = ('aiplatform.googleapis.com' if region == 'global'
            else f'{region}-aiplatform.googleapis.com')
    return (f'https://{host}/v1/projects/{project}/locations/{region}'
            f'/publishers/google/models/{model}:{method}')


@lru_cache(maxsize=1)
def _http():
    """Один клиент на процесс: TLS-рукопожатие не оплачивается каждой репликой.

    Раздел ходит к Vertex дважды за реплику — за текстом и за озвучкой, — и
    каждый раз открывал своё соединение. Рукопожатие стоит двух лишних обходов
    и сидит ровно в паузе перед голосом. Замер 22.08.2026 на одном запросе к
    Vertex: по новому соединению 626 мс, по готовому 155 мс.

    httpx.Client потокобезопасен, а waitress держит несколько потоков — отсюда
    запас соединений в пуле.
    """
    return httpx.Client(timeout=90,
                        limits=httpx.Limits(max_keepalive_connections=8,
                                            max_connections=16))


def _gemini_headers(key):
    """Ключ Gemini передаётся ЗАГОЛОВКОМ, а не '?key=' в адресе.

    httpx логирует полный URL на уровне INFO, и query-параметр с ключом попадал
    в логи Render открытым текстом (обнаружено 22.08.2026). Заголовок в лог не
    пишется. Проверено, что и REST, и WebSocket Live принимают x-goog-api-key.
    """
    return {'x-goog-api-key': key}
CLAUDE_URL = 'https://api.anthropic.com/v1/messages'

MAX_TURNS = 60
MAX_TEXT = 2000


def _json_value(raw):
    """JSONB из базы — словарь (psycopg2 разбирает сам) или строка (заглушки тестов)."""
    if raw is None or isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


def build_trainer_blueprint(*, db, require_api_key, build_cors_preflight_response,
                            resolve_requester, is_super_admin_role, env,
                            is_trainer_role=None, run_job=None,
                            is_trainee_role=None, trainee_qr_locked=None):
    """Собирает Blueprint раздела.

    is_super_admin_role, is_trainer_role — (role) -> bool из монолита:
    нормализация ролей и таблица уровней живут там, дублировать их здесь
    значило бы завести вторую трактовку слов «супер-админ» и «тренер».
    is_trainer_role необязателен: не передали — раздел остаётся за одним
    супер-админом, то есть ошибка подключения закрывает, а не открывает.

    is_trainee_role — (role) -> bool: стажёр (решение владельца 08.12.2026 —
    «Тренажёр» среди четырёх его разделов). trainee_qr_locked — (user_id) ->
    bool: заперт ли стажёр замком QR в этой сессии (замок открывает тренер
    сканом). Оба необязательны тем же правилом: стажёр без is_trainee_role в
    раздел не входит, а без trainee_qr_locked считается запертым — ошибка
    подключения закрывает, а не открывает.

    env — (key, default=None) -> str: доступ к секретам. Приходит аргументом,
    чтобы раздел не решал сам, откуда берутся ключи (на проде это окружение
    Render, локально — .env.codex.local).

    run_job — (fn, *args) -> None: как запустить фоновую задачу (ИИ-оценку
    звонка). По умолчанию — свой пул на два потока: общий пул бота занимать
    нельзя, оценка держит поток десятки секунд. Тесты передают синхронный запуск.
    """
    bp = Blueprint('trainer', __name__, url_prefix='/api/trainer')

    if run_job is None:
        jobs = ThreadPoolExecutor(max_workers=2, thread_name_prefix='trainer-qa')

        def submit_job(fn, *args):
            jobs.submit(fn, *args)
    else:
        submit_job = run_job

    def can_open_section(role):
        """Кто входит в раздел: супер-админ и тренер (задача #362, 25.09.2026),
        стажёр (решение владельца 08.12.2026, за QR — см. trainer_route).

        Тренер — роль целиком, а не «чистый» тренер: глава-тренер тоже тренер.
        Двойник правила — canAccessVoiceTrainerSection в src/App.jsx; там оно
        решает только пункт меню, обязательная граница — здесь.
        """
        if is_super_admin_role(role):
            return True
        if is_trainee(role):
            return True
        return bool(is_trainer_role is not None and is_trainer_role(role))

    def is_trainee(role):
        """Стажёр: раздел открыт, но журнал — только свои звонки, и вход — за QR."""
        return bool(is_trainee_role is not None and is_trainee_role(role))

    def own_sessions_only(user):
        """Чьи звонки видны в журнале: стажёру — только свои. Супер-админ и тренер
        разбирают звонки всех — ради этого журнал и заведён."""
        return is_trainee(user['role'])

    def trainer_route(rule, methods=('GET',)):
        """Каркас роута: preflight, авторизация, гейт раздела, ошибки."""
        all_methods = tuple(methods) + ('OPTIONS',)

        def decorator(handler):
            @bp.route(rule, methods=list(all_methods), endpoint=handler.__name__)
            @require_api_key
            @wraps(handler)
            def wrapper(*args, **kwargs):
                if request.method == 'OPTIONS':
                    return build_cors_preflight_response()
                try:
                    requester_id, _requester, error = resolve_requester()
                    if error:
                        message, status = error
                        return jsonify({'error': message}), status

                    with db._get_cursor() as cursor:
                        cursor.execute('SELECT id, name, role FROM users WHERE id = %s',
                                       (requester_id,))
                        row = cursor.fetchone()
                    if not row:
                        return jsonify({'error': 'Пользователь не найден'}), 404
                    user = {'id': row[0], 'name': row[1], 'role': row[2]}
                    # Гейт здесь, а не во фронте: спрятанный пункт меню доступом
                    # не является, раздел открывается и прямым адресом.
                    if not can_open_section(user['role']):
                        return jsonify({
                            'error': 'Раздел «Тренажёр» доступен супер-админу, тренеру и стажёру',
                            'code': 'TRAINER_FORBIDDEN',
                        }), 403
                    # Стажёр входит после QR — его открывает тренер (решение
                    # владельца 08.12.2026). Экран с замком — удобство, доступом
                    # является этот ответ.
                    if is_trainee(user['role']) and (
                            trainee_qr_locked is None or trainee_qr_locked(user['id'])):
                        return jsonify({
                            'error': 'Раздел «Тренажёр» откроется после QR-подтверждения доступа',
                            'code': 'SENSITIVE_ACCESS_REQUIRED',
                        }), 403
                    return handler(*args, user=user, **kwargs)
                except Exception as exc:  # noqa: BLE001
                    logging.exception('trainer: ошибка в %s', rule)
                    return jsonify({
                        'error': 'Внутренняя ошибка раздела «Тренажёр»',
                        'detail': str(exc)[:200],
                    }), 500

            return wrapper

        return decorator

    def _body():
        return request.get_json(silent=True) or {}

    # ── внешние провайдеры: доступ и порядок ─────────────────────────────────

    _vertex_cache = {}

    def _vertex_auth():
        """Короткий OAuth-токен сервисного аккаунта GCP и его проект.

        Кредентиалы кешируются, а не токен: google-auth обновляет его сам, и
        отдельного расписания для этого заводить не нужно.

        Сервис-аккаунт берётся из окружения тем же env, что и остальные секреты:
        решать, откуда они приходят, раздел не должен. Значение многострочное —
        построчный парсер .env его рвёт, поэтому здесь читается ровно первый
        JSON-объект, а не строка.
        """
        creds = _vertex_cache.get('creds')
        if creds is None:
            raw = (env('GOOGLE_APPLICATION_CREDENTIALS_CONTENT') or '').lstrip()
            if not raw:
                raise RuntimeError('нет GOOGLE_APPLICATION_CREDENTIALS_CONTENT')
            if raw[:1] in ('"', "'"):
                raw = raw[1:]
            info = json.JSONDecoder().raw_decode(raw[raw.find('{'):])[0]
            from google.oauth2 import service_account

            creds = service_account.Credentials.from_service_account_info(
                info, scopes=['https://www.googleapis.com/auth/cloud-platform'])
            _vertex_cache['creds'] = creds
        if not creds.valid:
            import google.auth.transport.requests as gtr

            creds.refresh(gtr.Request())
        return creds.token, creds.project_id

    def _vertex_region():
        return env('TRAINER_VERTEX_REGION', 'global')

    def _chain(variable, fallback, default):
        """Порядок провайдеров звена: переменная окружения или значение по умолчанию.

        fallback — прежний одиночный переключатель (TRAINER_LLM). Он остаётся
        рабочим: тот, кого им назвали, просто встаёт в цепочке первым, а не
        отменяет её. Раньше «первый» значил «единственный плюс жёсткий резерв»,
        и когда у AI Studio кончились деньги, менять было нечего.
        """
        raw = (env(variable) or '').strip()
        if raw:
            picked = [item.strip().lower() for item in raw.split(',') if item.strip()]
            if picked:
                return picked
        first = (env(fallback) or '').strip().lower() if fallback else ''
        if first in default:
            return [first] + [name for name in default if name != first]
        return list(default)

    def _llm_chain():
        return _chain('TRAINER_LLM_CHAIN', 'TRAINER_LLM', DEFAULT_LLM_CHAIN)

    def _tts_chain():
        return _chain('TRAINER_TTS_CHAIN', None, DEFAULT_TTS_CHAIN)

    def _tts_model(name):
        return (env('TRAINER_VERTEX_TTS_MODEL', 'gemini-3.1-flash-tts-preview')
                if name == 'vertex'
                else env('TRAINER_LIVE_MODEL', 'gemini-3.1-flash-live-preview'))

    def _provider_ready(name):
        """Есть ли чем ходить к провайдеру. Про деньги на счету это не говорит."""
        if name == 'vertex':
            return bool(env('GOOGLE_APPLICATION_CREDENTIALS_CONTENT'))
        if name in ('gemini', 'live'):
            return bool(env('GEMINI_API_KEY'))
        if name == 'claude':
            return bool(env('CLAUDE_API_KEY') or env('ANTHROPIC_API_KEY'))
        if name == 'soniox':
            return bool(env('SONIOX_API_KEY'))
        return False

    def _link_state(chain):
        return {'chain': list(chain),
                'ready': [name for name in chain if _provider_ready(name)],
                'missing': [name for name in chain if not _provider_ready(name)]}

    def _barge_rules():
        """Когда речь человека обрывает собеседника, а когда — нет.

        До 22.08.2026 правила не было вовсе: перебиванием считался ЛЮБОЙ
        непустой токен распознавания. На проде это убило 20 % реплик — девять
        из сорока пяти не прозвучали ни одним байтом, потому что хвост фразы
        самого человека («…чем могу вам помочь?» → отдельным сообщением
        «Помочь?») приходил ровно в те полсекунды, пока синтез ещё не начал
        звучать. Отставание события перебивания от реплики: 176-2461 мс при
        первом звуке не раньше 700 мс.

        Отсюда и пороги: главный из них — «пока не прозвучало ни сэмпла,
        перебивать нечего», остальные отсекают поддакивание и шум.
        """
        return {
            # Аварийный выключатель: 0 возвращает поведение до правки, без
            # пересборки фронта.
            'enabled': env('TRAINER_BARGE_ENABLED', '1') not in ('0', 'false', ''),
            # Скос двух часов: выходная задержка звуковой подсистемы плюс запас
            # 80 мс, который браузер кладёт перед первым куском. Это устройство
            # тракта, а не подобранное число.
            'grace_ms': int(env('TRAINER_BARGE_GRACE_MS', '250')),
            # «Ага», «иә», «мхм» длятся 250-400 мс. Оценка, не замер: длительностей
            # токенов на проде пока нет — они появятся в payload события barge_in.
            'min_ms': int(env('TRAINER_BARGE_MIN_MS', '350')),
            'min_words': int(env('TRAINER_BARGE_MIN_WORDS', '2')),
            # Пол против явного шума. По проду известна только уверенность по
            # реплике целиком: p10 0,864, медиана 0,970.
            'min_confidence': float(env('TRAINER_BARGE_MIN_CONF', '0.7')),
            # Доля слов, совпавших с тем, что собеседник произносит прямо сейчас.
            'echo_ratio': float(env('TRAINER_BARGE_ECHO_RATIO', '0.6')),
            # После подтверждённого перебивания следующая реплика не начинает
            # звучать раньше — иначе хвост той же речи убьёт и её.
            'backoff_ms': int(env('TRAINER_BARGE_BACKOFF_MS', '800')),
        }

    def _log_event(cursor, session_id, user_id, level, code, message=None, payload=None):
        cursor.execute(
            """
            INSERT INTO trainer_events (session_id, user_id, level, code, message, payload)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (session_id, user_id, level, code, (message or '')[:500],
             json.dumps(payload, ensure_ascii=False) if payload else None))

    # ── служебное ────────────────────────────────────────────────────────────

    @trainer_route('/ping')
    def trainer_ping(user):
        """Готовность раздела: есть ли схема и чем выполнять каждое звено.

        Отвечаем не списком ключей, а звеньями. Ключ в окружении и рабочий ключ
        — разные вещи: 22.08.2026 GEMINI_API_KEY был на месте, а звук пропал,
        потому что кредиты кончились. Поэтому здесь видно ЦЕПОЧКУ каждого звена
        и кто в ней вообще способен выйти на связь, а живой отказ провайдера
        приходит текстом ошибки прямо в разговор.
        """
        schema_ready = True
        try:
            with db._get_cursor() as cursor:
                cursor.execute('SELECT 1 FROM trainer_sessions LIMIT 1')
        except Exception:
            schema_ready = False
        links = {'stt': _link_state(['soniox']),
                 'llm': _link_state(_llm_chain()),
                 'tts': _link_state(_tts_chain())}
        return jsonify({
            'ok': True,
            'schema_ready': schema_ready,
            'links': links,
            'dead_links': [name for name, state in links.items() if not state['ready']],
            'keys': {
                'soniox': bool(env('SONIOX_API_KEY')),
                'vertex': bool(env('GOOGLE_APPLICATION_CREDENTIALS_CONTENT')),
                'gemini': bool(env('GEMINI_API_KEY')),
                'claude': bool(env('CLAUDE_API_KEY') or env('ANTHROPIC_API_KEY')),
            },
            'modes': ['driver', 'mentor'],
            'rates': RATES_USD,
        })

    @trainer_route('/scenarios')
    def trainer_scenarios(user):
        return jsonify({'scenarios': [
            {'key': key, 'title': value['title'], 'difficulty': value['difficulty'],
             'lang': value['lang'], 'opening': value['opening'],
             'expected': value['expected']}
            for key, value in scenarios.SCENARIOS.items()
        ]})

    @trainer_route('/cases/<key>')
    def trainer_case(user, key):
        """Дело водителя для учебного рабочего места (CRM в среде Windows).

        Звонок ИИ-водителя приходит в учебный iCORE Phone, а оператор ищет
        его в учебной CRM — по этим данным. Отдаём только public: ответ и
        критерии остаются здесь (scenarios.public_case).

        ?seed=N — случайный аккаунт водителя на этот звонок (владелец,
        30.11.2026): тот же seed браузер присылает в POST /sessions, и
        ИИ-водитель знает о себе ровно то, что стажёр видит в CRM."""
        raw_seed = request.args.get('seed')
        seed = driver_account.parse_seed(raw_seed) if raw_seed is not None else None
        if raw_seed is not None and seed is None:
            return jsonify({'error': 'неверный seed'}), 400
        case = scenarios.public_case(key, seed)
        if case is None:
            return jsonify({'error': 'Дело не найдено'}), 404
        return jsonify(case)

    @trainer_route('/tokens', methods=('POST',))
    def trainer_tokens(user):
        """Короткоживущий ключ для браузера: только распознавание.

        Постоянные ключи в браузер не попадают: ключ Soniox живёт 10 минут и
        годен единственно на транскрипцию. Ключ Gemini браузеру не нужен вовсе —
        озвучивает сервер.
        """
        out, problems = {}, []

        soniox_key = env('SONIOX_API_KEY')
        if soniox_key:
            try:
                response = httpx.post(
                    SONIOX_TEMP_KEY_URL,
                    headers={'Authorization': f'Bearer {soniox_key}'},
                    json={'usage_type': 'transcribe_websocket', 'expires_in_seconds': 600},
                    timeout=20)
                if response.status_code in (200, 201):
                    data = response.json()
                    out['soniox'] = {'api_key': data.get('api_key'),
                                     'expires_at': data.get('expires_at')}
                else:
                    problems.append(f'soniox: HTTP {response.status_code}')
            except Exception as exc:  # noqa: BLE001
                problems.append(f'soniox: {type(exc).__name__}')
        else:
            problems.append('soniox: нет ключа в окружении')

        # Ключей озвучки браузеру НЕ выдаём вовсе: озвучивает сервер. Раньше
        # здесь выписывался ещё и токен Gemini — он жёг квоту и светил ключ в
        # логах, а Live API его всё равно не принимал.
        tts = _link_state(_tts_chain())
        if not tts['ready']:
            problems.append('озвучка: ни одного провайдера — '
                            + ', '.join(tts['missing']))

        out['problems'] = problems
        out['stt'] = {'model': 'stt-rt-v5',
                      'url': 'wss://stt-rt.soniox.com/transcribe-websocket',
                      'endpoint_ms': int(env('TRAINER_ENDPOINT_MS', '600')),
                      # Выдержка браузера после того, как распознавание поставило
                      # точку: короткая у законченной фразы, длинная у оборванной.
                      # Отсюда, а не из кода фронта, — чтобы подбирать её
                      # переменной окружения, без пересборки и выкатки Pages.
                      'hold': {'short': int(env('TRAINER_HOLD_SHORT_MS', '300')),
                               'long': int(env('TRAINER_HOLD_LONG_MS', '1200'))},
                      # Пороги «что считать перебиванием». Тоже с сервера и по
                      # той же причине: фронт едет на GitHub Pages, его сборка
                      # стоит десяти минут и может тихо не доехать. Подбирать
                      # пороги пересборкой фронта — не вариант.
                      'barge': _barge_rules()}
        # Частота — только подсказка на случай, если провайдер её не объявит:
        # настоящую браузер получает событием 'start' в потоке озвучки.
        # chars_per_sec нужен, чтобы браузер перевёл «прозвучало N миллисекунд»
        # в «прозвучало N знаков»: пословных меток синтез не отдаёт.
        out['tts'] = {'chain': tts['chain'],
                      'model': _tts_model((tts['ready'] or tts['chain'] or ['vertex'])[0]),
                      'rate': DEFAULT_TTS_RATE,
                      'chars_per_sec': float(env('TRAINER_CHARS_PER_SEC', '13.3')),
                      # Телефонный тракт — только там, где собеседник ЗВОНИТ.
                      # Наставник не звонит из машины, он объясняет регламент, и
                      # узкая полоса делает его речь просто хуже.
                      'telephone_modes': [m.strip() for m
                                          in env('TRAINER_PHONE_MODES', 'driver').split(',')
                                          if m.strip()]}
        return jsonify(out)

    # ── внутреннее: озвучка ──────────────────────────────────────────────────
    #
    # Провайдер — генератор (текст, голос) → куски (base64, частота). Кусками, а
    # не файлом: реплика начинает звучать, пока она ещё синтезируется, и человек
    # ждёт первый звук, а не весь ответ.

    def _tts_vertex(text, voice, head, notes=None):
        """Vertex, streamGenerateContent. Основной путь озвучки.

        head — заголовок промпта: манера персонажа плюс команда «произнеси
        ровно» (scenarios.say_exactly). Манера стоит перед командой не случайно:
        если команда не последняя строка, модель зачитывает стиль вслух.

        Долго считалось, что обычный TTS для диалога не годится: generateContent
        отдаёт готовый файл целиком за 5-6 секунд. Это правда — но ровно про
        generateContent. streamGenerateContent на Vertex отдаёт то же аудио
        кусками, и первый кусок приходит не позже, чем у Live API. Замер
        22.08.2026 на реплике водителя: 177 кусков, первый через 1338 мс, весь
        ответ за 3519 мс; Live на той же длине давал первый звук за 1300-1500 мс.
        То есть переезд на Vertex ничего не стоит по задержке.

        Казахский проверен обратным прогоном через Soniox: WER 0 %, все токены
        размечены как kk. Голоса те же самые (Charon, Achird, Algenib, Gacrux,
        Iapetus) — подбор персонажей по основному тону переносить не пришлось.

        Конец потока читается по finishReason (см. TTS_ATTEMPTS): «OTHER» без
        звука — новая попытка, после TTS_ATTEMPTS попыток — исключение, и
        /speak берёт следующего провайдера; «OTHER» со звуком — реплика
        отдана как есть. Каждый такой случай дописывается в notes, а /speak
        кладёт их в журнал сессии.
        """
        model = env('TRAINER_VERTEX_TTS_MODEL', 'gemini-3.1-flash-tts-preview')
        token, project = _vertex_auth()
        url = _vertex_url(project, _vertex_region(), model,
                          'streamGenerateContent') + '?alt=sse'
        body = {
            'contents': [{'role': 'user',
                          'parts': [{'text': head + text}]}],
            'generationConfig': {
                'responseModalities': ['AUDIO'],
                'speechConfig': {'voiceConfig': {
                    'prebuiltVoiceConfig': {'voiceName': voice}}},
            },
        }
        headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}
        for attempt in range(1, TTS_ATTEMPTS + 1):
            reason, sent, rate = None, 0, DEFAULT_TTS_RATE
            with _http().stream('POST', url, headers=headers, json=body) as response:
                if response.status_code >= 400:
                    detail = response.read().decode('utf-8', 'ignore')
                    raise RuntimeError(f'HTTP {response.status_code} {detail[:160]}')
                for line in response.iter_lines():
                    if not line.startswith('data:'):
                        continue
                    try:
                        message = json.loads(line[5:].strip())
                    except ValueError:
                        continue
                    candidate = (message.get('candidates') or [{}])[0]
                    reason = candidate.get('finishReason') or reason
                    for part in ((candidate.get('content') or {}).get('parts') or []):
                        inline = part.get('inlineData') or {}
                        chunk = inline.get('data')
                        if not chunk:
                            continue
                        found = _RATE_IN_MIME.search(inline.get('mimeType') or '')
                        rate = int(found.group(1)) if found else DEFAULT_TTS_RATE
                        sent += len(chunk) * 3 // 4
                        yield chunk, rate
            # Поток без finishReason — законченный, как и до 30.11.2026: обрыв
            # соединения сюда не доходит, он прилетает исключением httpx.
            if reason in (None, 'STOP'):
                return
            if notes is not None:
                notes.append({'attempt': attempt, 'reason': reason,
                              'audio_ms': _audio_ms(sent, rate), 'chars': len(text)})
            if sent:
                return
        raise RuntimeError(f'Vertex не дал звука: finishReason {reason}, попыток {TTS_ATTEMPTS}')

    def _tts_live(text, voice, head, notes=None):
        """Gemini Live API по ключу AI Studio. Резерв.

        Остаётся в цепочке ради дня, когда кредиты пополнят. Отказ читается ИЗ
        КАДРА ЗАКРЫТИЯ, а не из исключения: сокет здесь не рвётся, он
        закрывается вежливо, с кодом и текстом причины. Пока это не читалось,
        «кончились деньги» доходило до человека как полная тишина без единого
        сообщения — сутки раздел молчал именно поэтому.
        """
        import struct
        import websocket                     # локальный импорт: нужен только тут
        from websocket import ABNF

        model = env('TRAINER_LIVE_MODEL', 'gemini-3.1-flash-live-preview')
        api_key = env('GEMINI_API_KEY')
        if not api_key:
            raise RuntimeError('нет GEMINI_API_KEY')
        socket = websocket.create_connection(
            GEMINI_LIVE_WS, header=[f'x-goog-api-key: {api_key}'], timeout=60)
        try:
            socket.send(json.dumps({'setup': {
                'model': f'models/{model}',
                'generationConfig': {
                    'responseModalities': ['AUDIO'],
                    'speechConfig': {'voiceConfig': {
                        'prebuiltVoiceConfig': {'voiceName': voice}}},
                }}}))
            socket.send(json.dumps({'clientContent': {
                'turns': [{'role': 'user',
                           'parts': [{'text': head + text}]}],
                'turnComplete': True}}))
            while True:
                # recv_data_frame, а не recv: сам отвечает на ping и, главное,
                # отдаёт кадр закрытия вместо пустой строки.
                opcode, frame = socket.recv_data_frame()
                if opcode == ABNF.OPCODE_CLOSE:
                    data = frame.data or b''
                    code = struct.unpack('!H', data[:2])[0] if len(data) >= 2 else None
                    reason = data[2:].decode('utf-8', 'ignore')
                    raise RuntimeError(f'сокет закрыт ({code}) {reason[:200]}')
                raw = frame.data
                if isinstance(raw, bytes):
                    raw = raw.decode('utf-8', 'ignore')
                if not raw:
                    break
                message = json.loads(raw)
                if 'setupComplete' in message:
                    continue
                content = message.get('serverContent') or {}
                for part in ((content.get('modelTurn') or {}).get('parts') or []):
                    chunk = (part.get('inlineData') or {}).get('data')
                    if chunk:
                        yield chunk, DEFAULT_TTS_RATE
                if content.get('turnComplete') or content.get('generationComplete'):
                    break
        finally:
            try:
                socket.close()
            except Exception:
                pass

    _TTS_PROVIDERS = {'vertex': _tts_vertex, 'live': _tts_live}

    def _audio_ms(total_bytes, rate):
        """Длительность речи из числа байтов: PCM 16 бит, моно."""
        return int(total_bytes / 2 / rate * 1000) if rate else 0

    def _write_tts_metrics(*, turn_id, first_ms, total_bytes, rate, label):
        """Замеры синтеза в реплику. Зовётся ровно из одного места — из finally.

        Своя функция нужна, чтобы запись гарантированно случилась и при обычном
        конце потока, и при обрыве, и чтобы её нельзя было случайно обойти новой
        веткой выхода из генератора.
        """
        if not turn_id or not total_bytes:
            return
        audio_ms = _audio_ms(total_bytes, rate)
        try:
            with db._get_cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE trainer_turns SET tts_model = %s, tts_ttfb_ms = %s,
                           tts_audio_ms = %s, tts_bytes = %s
                     WHERE id = %s
                    """, (label, first_ms, audio_ms, total_bytes, turn_id))
                cursor.execute(
                    """
                    UPDATE trainer_sessions s SET audio_out_ms = s.audio_out_ms + %s,
                           tts_model = COALESCE(%s, s.tts_model)
                      FROM trainer_turns t
                     WHERE t.id = %s AND t.session_id = s.id
                    """, (audio_ms, label, turn_id))
        except Exception:
            logging.exception('trainer: не удалось записать замеры озвучки')

    def _apply_spoken(cursor, spoken, session_id=None):
        """«Сколько из реплики реально дошло до уха» — из браузера в базу.

        Знает это только браузер: сервер видит, что клиент закрыл поток, но не
        видит, что успело прозвучать в колонках. Из этих двух чисел потом
        режется история для модели — поэтому применять их надо ДО того, как
        история прочитана.

        Идемпотентно: в audio_heard_ms прибавляется РАЗНИЦА с прежним значением,
        а не само значение. Один и тот же факт может прийти дважды — и потоком
        PATCH, и полем prev следующей реплики.
        """
        if not isinstance(spoken, dict):
            return
        # Значения приходят из браузера, и это НЕОБЯЗАТЕЛЬНЫЙ замер. Разбирать
        # их голым int() внутри той же транзакции, что рождает ответ
        # собеседника, нельзя: одна кривая цифра откатила бы весь ход — реплика
        # человека не сохранилась бы, а ответ пропал.
        try:
            turn_id = int(spoken.get('turn_id') or 0)
            ms = max(0, min(int(spoken.get('spoken_ms') or 0), 24 * 3600 * 1000))
            raw_chars = spoken.get('spoken_chars')
            chars = None if raw_chars is None else max(0, min(int(raw_chars), MAX_TEXT))
        except (TypeError, ValueError):
            logging.warning('trainer: непригодный замер услышанного, пропускаем')
            return
        cut = bool(spoken.get('cut'))
        if not turn_id:
            return
        # Реплика обязана принадлежать этой сессии: залипший prev от прошлого
        # разговора иначе испортил бы чужие замеры.
        if session_id:
            cursor.execute(
                'SELECT COALESCE(spoken_ms, 0) FROM trainer_turns '
                ' WHERE id = %s AND session_id = %s', (turn_id, session_id))
        else:
            cursor.execute('SELECT COALESCE(spoken_ms, 0) FROM trainer_turns WHERE id = %s',
                           (turn_id,))
        row = cursor.fetchone()
        if not row:
            return
        cursor.execute(
            """
            UPDATE trainer_turns
               SET spoken_ms = %s, spoken_chars = %s, speech_cut = %s
             WHERE id = %s
            """, (ms, chars, cut, turn_id))
        delta = ms - int(row[0] or 0)
        if delta:
            cursor.execute(
                """
                UPDATE trainer_sessions s SET audio_heard_ms = GREATEST(0, s.audio_heard_ms + %s)
                  FROM trainer_turns t
                 WHERE t.id = %s AND t.session_id = s.id
                """, (delta, turn_id))

    @trainer_route('/speak', methods=('POST',))
    def trainer_speak(user):
        """Озвучка ответа: сервер синтезирует, браузер слушает SSE.

        Почему не напрямую из браузера, как распознавание: постоянному ключу и
        сервисному аккаунту в браузере не место, а Live API эфемерные токены не
        принимает (проверено 22.08.2026 — сокет закрывается с 1008). Цена
        решения — один лишний сетевой круг на реплику; звук при этом всё равно
        течёт кусками, а не ждёт полной генерации.

        Провайдеры идут цепочкой. Переключаемся ТОЛЬКО пока не прозвучало ни
        одного куска: если звук уже пошёл, второй провайдер начал бы читать ту
        же реплику с начала поверх первой. После первого куска отказ — это конец
        реплики, а не повод пробовать снова.

        Тайминги считает сервер и он же кладёт их в реплику: браузеру остаётся
        досказать своё — когда звук реально зазвучал в колонках.
        """
        payload = _body()
        text = (payload.get('text') or '').strip()[:MAX_TEXT]
        turn_id = payload.get('turn_id')
        session_id = payload.get('session_id')
        if not text:
            return jsonify({'error': 'нечего произносить'}), 400

        # Голос и манеру берём из сессии, а не из тела запроса: иначе их можно
        # было бы подменить из браузера. Проверка по списку — там только мужские
        # голоса, отобранные замером основного тона.
        voice, scenario_key, mode = scenarios.MENTOR_VOICE, None, None
        if session_id:
            with db._get_cursor() as cursor:
                cursor.execute(
                    'SELECT tts_voice, scenario_key, mode FROM trainer_sessions '
                    ' WHERE id = %s AND user_id = %s', (session_id, user['id']))
                row = cursor.fetchone()
            if row and row[0] in scenarios.MALE_VOICES:
                voice = row[0]
            if row:
                scenario_key, mode = row[1], row[2]
        # Манера речи говорящего. Замер 22.08.2026: она исполняется моделью
        # (темп 1,60 против 2,62 слов/с) и ничего не стоит по задержке.
        head = scenarios.say_exactly(scenario_key, mode)

        def sse(event):
            return 'data: ' + json.dumps(event, ensure_ascii=False) + '\n\n'

        def generate():
            started = time.perf_counter()
            first_ms, total_bytes = None, 0
            used, used_model, rate = None, None, DEFAULT_TTS_RATE
            fails = []
            # Поток провайдера кончился не так, как надо (Vertex: finishReason не
            # STOP), — даже если реплика в итоге прозвучала. Человеку об этом
            # знать незачем, а журналу — нужно: иначе обрыв неотличим от целой.
            incidents = []
            # Отказ ПОСЛЕ первого куска — единственный случай «оборвалась на
            # полуслове». Отказ до звука, после которого реплику целиком
            # прочитал следующий провайдер, человек не заметил: до 30.11.2026 он
            # тоже назывался обрывом и всплывал у стажёра ошибкой на экране.
            cut = None
            finished = False

            # Всё тело — под try/finally, и замеры пишутся в finally. Иначе их
            # не пишут ВООБЩЕ в самом частом случае: браузер, перебив реплику,
            # закрывает поток, генератор получает GeneratorExit (это
            # BaseException, обычный except его не ловит), и весь хвост после
            # цикла просто не выполняется. На проде так осталось без замеров
            # 24 реплики из 59 — то есть каждая оборванная.
            try:
                for name in _tts_chain():
                    producer = _TTS_PROVIDERS.get(name)
                    if producer is None:
                        fails.append(f'{name} — такого провайдера озвучки нет')
                        continue
                    model = _tts_model(name)
                    got = 0
                    try:
                        for chunk, chunk_rate in producer(text, voice, head, incidents):
                            if not got:
                                rate = chunk_rate or rate
                                yield sse({'t': 'start', 'provider': name,
                                           'model': model, 'rate': rate})
                            if first_ms is None:
                                # Отсчёт от начала запроса, а не от начала удачной
                                # попытки: провалившийся провайдер человек тоже ждал.
                                first_ms = int((time.perf_counter() - started) * 1000)
                            got += len(chunk) * 3 // 4
                            total_bytes = got
                            used, used_model = name, model
                            yield sse({'t': 'audio', 'b64': chunk})
                    except Exception as exc:  # noqa: BLE001
                        fails.append(f'{name} — {str(exc)[:200]}')
                        if got:
                            # Звук уже пошёл. Реплика обрывается на полуслове, но
                            # прозвучавшее засчитывается: иначе замеры этой реплики
                            # оказались бы пустыми при том, что человек её слышал.
                            cut = fails[-1]
                            break
                        continue
                    if got:
                        break
                    fails.append(f'{name} — ответил без звука')

                # Раньше отказ не сообщался ВООБЩЕ: провайдер закрывал соединение, а
                # раздел досылал 'done' с нулём байт. Человек видел текст реплики и
                # слышал тишину — ни строки о причине ни на экране, ни в журнале.
                problem, level, code = None, None, None
                if not total_bytes:
                    problem = '; '.join(fails) or 'озвучка не дала звука'
                    level, code = 'error', 'tts_failed'
                elif cut:
                    problem = 'реплика оборвалась на полуслове: ' + '; '.join(fails)
                    level, code = 'warn', 'tts_cut'
                if problem:
                    yield sse({'t': 'error', 'message': problem[:400]})
                if (problem or fails or incidents) and session_id:
                    try:
                        with db._get_cursor() as cursor:
                            if problem:
                                _log_event(cursor, session_id, user['id'], level, code,
                                           problem, {'chain': _tts_chain(),
                                                     'incidents': incidents or None})
                            elif fails:
                                # Реплика прозвучала целиком, но не у первого в
                                # цепочке: на экране ошибки нет, в журнале — есть.
                                _log_event(cursor, session_id, user['id'], 'warn',
                                           'tts_fallback',
                                           f'озвучил {used}; до него: ' + '; '.join(fails),
                                           {'chain': _tts_chain(),
                                            'incidents': incidents or None})
                            elif incidents:
                                # Сведения, а не тревога: без звука и с удачным
                                # повтором человек услышал только паузу, а «OTHER»
                                # со звуком — не всегда обрыв (проверка 30.11.2026:
                                # 12,0 с на диктовку, у целых — 11,7…15,7 с).
                                partial = any(item.get('audio_ms') for item in incidents)
                                _log_event(cursor, session_id, user['id'], 'info',
                                           'tts_incomplete' if partial else 'tts_retry',
                                           _incidents_text(incidents),
                                           {'incidents': incidents, 'turn_id': turn_id,
                                            'audio_ms': _audio_ms(total_bytes, rate)})
                    except Exception:
                        logging.exception('trainer: не записалось событие отказа озвучки')

                finished = True
                yield sse({'t': 'done',
                           'ttfb_ms': first_ms,
                           'audio_ms': _audio_ms(total_bytes, rate),
                           'bytes': total_bytes, 'rate': rate,
                           'model': f'{used}:{used_model}' if used else None,
                           'provider': used, 'error': problem})
            finally:
                # Здесь НЕЛЬЗЯ делать yield: генератор уже закрывают, и попытка
                # выдать ещё одно событие превратится в RuntimeError в логах на
                # каждом перебивании.
                _write_tts_metrics(turn_id=turn_id, first_ms=first_ms,
                                   total_bytes=total_bytes, rate=rate,
                                   label=f'{used}:{used_model}' if used else None)
                if not finished and session_id:
                    # Пишем и когда байтов НОЛЬ: «поток закрылся, не отдав ни
                    # куска» — это и есть силуэт реплики, которая не прозвучала
                    # вовсе. Без этой строки его не отличить от «не звонили».
                    try:
                        with db._get_cursor() as cursor:
                            _log_event(cursor, session_id, user['id'],
                                       'info' if total_bytes else 'warn',
                                       'tts_aborted',
                                       'браузер закрыл поток озвучки'
                                       + ('' if total_bytes else ' до первого звука'),
                                       {'bytes': total_bytes, 'turn_id': turn_id,
                                        'audio_ms': _audio_ms(total_bytes, rate)})
                    except Exception:
                        logging.exception('trainer: не записалось событие обрыва озвучки')

        from flask import Response, stream_with_context
        response = Response(stream_with_context(generate()), mimetype='text/event-stream')
        response.headers['Cache-Control'] = 'no-cache'
        response.headers['X-Accel-Buffering'] = 'no'
        return response

    # ── жизненный цикл разговора ─────────────────────────────────────────────

    @trainer_route('/sessions', methods=('POST',))
    def trainer_session_create(user):
        payload = _body()
        mode = payload.get('mode') if payload.get('mode') in ('driver', 'mentor') else 'driver'
        key = payload.get('scenario') or scenarios.DEFAULT
        scenario = scenarios.SCENARIOS.get(key) if mode == 'driver' else None
        if mode == 'driver' and not scenario:
            return jsonify({'error': 'неизвестный сценарий'}), 400
        # Аккаунт водителя этого звонка: браузер присылает только число, сам
        # аккаунт сервер собирает из него сам (driver_account.make_account).
        seed = driver_account.parse_seed(payload.get('seed')) if mode == 'driver' else None

        with db._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO trainer_sessions
                    (user_id, mode, scenario_key, scenario_title, difficulty, lang,
                     stt_model, llm_provider, llm_model, tts_model, tts_voice,
                     rates, client, driver_seed)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, started_at
                """,
                (user['id'], mode,
                 key if mode == 'driver' else None,
                 scenario['title'] if scenario else 'Наставник по базе знаний',
                 scenario['difficulty'] if scenario else None,
                 scenario['lang'] if scenario else (payload.get('lang') or 'ru'),
                 'stt-rt-v5',
                 _driver_provider(), _driver_model(),
                 env('TRAINER_LIVE_MODEL', 'gemini-3.1-flash-live-preview'),
                 (scenario or {}).get('voice') if scenario
                 else scenarios.MENTOR_VOICE,
                 json.dumps(RATES_USD, ensure_ascii=False),
                 json.dumps(payload.get('client') or {}, ensure_ascii=False),
                 seed))
            row = cursor.fetchone()
            session_id = row[0]
            _log_event(cursor, session_id, user['id'], 'info', 'session_start',
                       f'режим {mode}', {'scenario': key})
        # Новый разговор — заново читаем права: внутри разговора периметр
        # наставника берётся из кеша, и без этого сброса выданный доступ ждал бы
        # истечения срока жизни кеша.
        _scope_cache.pop(user['id'], None)

        opening = scenario['opening'] if scenario else None
        opening_turn_id = None
        if opening:
            with db._get_cursor() as cursor:
                # id приветствия ОТДАЁМ браузеру: без него озвучка первой реплики
                # идёт с turn_id = null, и её замеры не пишутся никогда. На проде
                # так остались без единой цифры все 10 приветствий.
                opening_turn_id = _save_turn(cursor, session_id, 0, 'driver', opening, {})
                cursor.execute('UPDATE trainer_sessions SET turns_count = 1 WHERE id = %s',
                               (session_id,))
        return jsonify({
            'session_id': session_id,
            'mode': mode,
            'started_at': row[1].isoformat() if row[1] else None,
            'opening': opening,
            'opening_turn_id': opening_turn_id,
            'title': scenario['title'] if scenario else 'Наставник по базе знаний',
            'difficulty': scenario['difficulty'] if scenario else None,
        })

    @trainer_route('/sessions/<int:session_id>/turn', methods=('POST',))
    def trainer_turn(user, session_id):
        """Реплика человека → ответ собеседника. Замеры пишутся на обе реплики."""
        payload = _body()
        text = (payload.get('text') or '').strip()[:MAX_TEXT]
        if not text:
            return jsonify({'error': 'пустая реплика'}), 400

        with db._get_cursor() as cursor:
            session = _load_session(cursor, session_id, user['id'])
            if not session:
                return jsonify({'error': 'сессия не найдена'}), 404
            if session['status'] != 'active':
                return jsonify({'error': 'сессия уже закрыта'}), 409
            # СТРОГО ДО чтения истории: prev говорит, сколько из прошлой реплики
            # собеседника человек реально услышал, а история для модели режется
            # именно по этому числу. Прийти этот факт мог бы и отдельным PATCH,
            # но тот уходит «выстрелил и забыл», и этот запрос его обгоняет —
            # история собралась бы из несказанного.
            _apply_spoken(cursor, payload.get('prev'), session_id)
            history = _load_history(cursor, session_id)
            if len(history) >= MAX_TURNS:
                return jsonify({'error': 'слишком длинный разговор'}), 409
            idx = len(history)
            # Реплика человека со всеми замерами распознавания, которые пришли
            # из браузера: там они и измеряются, сюда попадают как есть.
            human_role = 'trainee' if session['mode'] == 'driver' else 'asker'
            _save_turn(cursor, session_id, idx, human_role, text, {
                'stt_lang': payload.get('stt_lang'),
                'stt_langs': payload.get('stt_langs'),
                'stt_confidence': payload.get('stt_confidence'),
                'stt_tokens': payload.get('stt_tokens'),
                'stt_audio_ms': payload.get('stt_audio_ms'),
                'endpoint_delay_ms': payload.get('endpoint_delay_ms'),
                'hold_ms': payload.get('hold_ms'),
                'barge_in': bool(payload.get('barge_in')),
            })

        started = time.perf_counter()
        if session['mode'] == 'driver' and scenarios.is_wait_request(text):
            # «Минутку, сейчас посмотрю» — водитель молча ждёт (тренер,
            # 02.12.2026: «он не дожидается ответа»). Модель не зовём вовсе.
            reply, meta = '', {'kind': 'wait'}
        elif session['mode'] == 'driver':
            reply, meta = _driver_reply(session, history, text)
            # Правило 11 промпта: на оборванную фразу модель отвечает «…» —
            # тоже молчание, озвучивать нечего.
            if not meta.get('error') and scenarios.is_silence_reply(reply):
                reply, meta = '', {**meta, 'kind': 'silence'}
        else:
            reply, meta = _mentor_reply(user, history, text)
        elapsed_ms = int((time.perf_counter() - started) * 1000)

        with db._get_cursor() as cursor:
            if meta.get('error'):
                _log_event(cursor, session_id, user['id'], 'error', 'reply_failed',
                           meta['error'], meta)
                return jsonify({'error': 'ИИ не ответил', 'detail': meta['error']}), 503
            if meta.get('switched'):
                _log_event(cursor, session_id, user['id'], 'warn', 'provider_switched',
                           meta['switched'], meta)
            reply_role = 'driver' if session['mode'] == 'driver' else 'mentor'
            turn_id = _save_turn(cursor, session_id, idx + 1, reply_role, reply, {
                'kind': meta.get('kind'),
                'llm_provider': meta.get('provider'),
                'llm_model': meta.get('model'),
                'llm_total_ms': elapsed_ms,
                'llm_first_token_ms': meta.get('first_token_ms'),
                'llm_input_tokens': meta.get('input_tokens'),
                'llm_output_tokens': meta.get('output_tokens'),
                'llm_cached_tokens': meta.get('cached_tokens'),
                'sources': meta.get('sources'),
                'raw': meta.get('raw'),
            })
            cursor.execute(
                """
                UPDATE trainer_sessions
                   SET turns_count = %s,
                       llm_provider = COALESCE(%s, llm_provider),
                       llm_model = COALESCE(%s, llm_model),
                       barge_ins = barge_ins + %s,
                       audio_in_ms = audio_in_ms + %s
                 WHERE id = %s
                """,
                (idx + 2, meta.get('provider'), meta.get('model'),
                 1 if payload.get('barge_in') else 0,
                 int(payload.get('stt_audio_ms') or 0), session_id))

        return jsonify({
            'turn_id': turn_id,
            'idx': idx + 1,
            'role': reply_role,
            'text': reply,
            # Водитель молча ждёт: браузеру нечего озвучивать, реплика в журнале
            # остаётся пустой строкой с видом wait/silence.
            'silent': meta.get('kind') in SILENT_KINDS,
            'sources': meta.get('sources') or [],
            'kind': meta.get('kind'),
            'llm_ms': elapsed_ms,
            'provider': meta.get('provider'),
            'model': meta.get('model'),
        })

    @trainer_route('/turns/<int:turn_id>', methods=('PATCH',))
    def trainer_turn_metrics(user, turn_id):
        """Замеры, которые есть только у браузера: озвучка и слышимая пауза.

        Сервер не знает, когда у стажёра в колонках появился звук, — измерить
        это можно лишь на стороне, где он играет.

        tts_audio_ms браузер НЕ шлёт и слать не должен: audio_out_ms уже
        прибавляет поток озвучки, и второе прибавление удвоило бы сессионный
        итог. Обработка здесь оставлена только ради совместимости со старым
        бандлом на Pages, который мог доехать позже сервера.

        Сколько из реплики РЕАЛЬНО прозвучало (spoken_*) идёт не общим списком
        полей, а через _apply_spoken: там прибавляется разница, и повторное
        применение того же факта ничего не портит. Этот же факт приезжает вторым
        путём — полем prev у следующей реплики, и оба пути обязаны сходиться.
        """
        payload = _body()
        fields = {
            'tts_ttfb_ms': payload.get('tts_ttfb_ms'),
            'tts_audio_ms': payload.get('tts_audio_ms'),
            'tts_bytes': payload.get('tts_bytes'),
            'tts_model': payload.get('tts_model'),
            'voice_to_voice_ms': payload.get('voice_to_voice_ms'),
        }
        spoken = None
        if payload.get('spoken_ms') is not None or payload.get('spoken_chars') is not None:
            spoken = {'turn_id': turn_id,
                      'spoken_ms': payload.get('spoken_ms'),
                      'spoken_chars': payload.get('spoken_chars'),
                      'cut': payload.get('speech_cut')}
        sets = [f'{name} = %s' for name, value in fields.items() if value is not None]
        values = [value for value in fields.values() if value is not None]
        if not sets and not spoken:
            return jsonify({'ok': True, 'updated': 0})
        if not sets:
            with db._get_cursor() as cursor:
                cursor.execute(
                    """
                    SELECT t.id FROM trainer_turns t JOIN trainer_sessions s ON s.id = t.session_id
                     WHERE t.id = %s AND s.user_id = %s
                    """, (turn_id, user['id']))
                if not cursor.fetchone():
                    return jsonify({'ok': True, 'updated': 0})
                _apply_spoken(cursor, spoken)
            return jsonify({'ok': True, 'updated': 1})
        with db._get_cursor() as cursor:
            cursor.execute(
                f"""
                UPDATE trainer_turns t SET {', '.join(sets)}
                  FROM trainer_sessions s
                 WHERE t.id = %s AND t.session_id = s.id AND s.user_id = %s
                RETURNING t.session_id
                """,
                (*values, turn_id, user['id']))
            row = cursor.fetchone()
            if row and payload.get('tts_audio_ms'):
                cursor.execute(
                    'UPDATE trainer_sessions SET audio_out_ms = audio_out_ms + %s WHERE id = %s',
                    (int(payload['tts_audio_ms']), row[0]))
            if row and spoken:
                _apply_spoken(cursor, spoken)
        return jsonify({'ok': True, 'updated': 1 if row else 0})

    @trainer_route('/sessions/<int:session_id>/event', methods=('POST',))
    def trainer_event(user, session_id):
        payload = _body()
        with db._get_cursor() as cursor:
            session = _load_session(cursor, session_id, user['id'])
            if not session:
                return jsonify({'error': 'сессия не найдена'}), 404
            _log_event(cursor, session_id, user['id'],
                       payload.get('level') or 'info',
                       (payload.get('code') or 'client')[:60],
                       payload.get('message'), payload.get('payload'))
        return jsonify({'ok': True})

    @trainer_route('/sessions/<int:session_id>/crm', methods=('POST',))
    def trainer_crm_work(user, session_id):
        """«Работа в CRM» звонка — из окна разбора учебного рабочего места.

        Пишет только хозяин сессии и в любом её статусе: CRM оформляют ПОСЛЕ
        того, как трубку положили, а разбор разговора к этому времени сессию
        уже закрыл. Повторная отправка заменяет прежнюю. at — когда стажёр
        закончил постобработку: вместе с finished_at это её длительность.
        """
        record = crm_work_record(_body())
        if record is None:
            return jsonify({'error': 'нет пунктов «Работы в CRM»'}), 400
        with db._get_cursor() as cursor:
            session = _load_session(cursor, session_id, user['id'])
            if not session:
                return jsonify({'error': 'сессия не найдена'}), 404
            # Оценка CRM (владелец, 02.12.2026): категорию, комментарий и запрос в
            # Яндекс проверяет модель — пока она думает, проверка «идёт».
            checking = session['mode'] == 'driver' and crm_check.needs_check(record)
            if checking:
                record['check'] = {'status': 'pending'}
            record['score'] = crm_check.score(record)
            cursor.execute(
                "UPDATE trainer_sessions SET crm_work = %s::jsonb || jsonb_build_object('at', NOW()) "
                ' WHERE id = %s',
                (json.dumps(record, ensure_ascii=False), session_id))
        if checking:
            record = _crm_run_check(session, session_id, record, user['id'])
        return jsonify({'ok': True, 'done': record['done'], 'total': record['total'],
                        'crm': crm_check.view(record)})

    def _crm_run_check(session, session_id, record, user_id=None):
        """Проверка оформления моделью → вердикты и оценка в crm_work сессии.

        Прямо в запросе, как разбор разговора в /finish: Gemini Flash отвечает за
        секунды, а окно разбора ждёт ответ этого запроса, не опрашивая сервер.
        """
        with db._get_cursor() as cursor:
            history = _load_history(cursor, session_id)
        raw, meta = _crm_review(session, history, record)
        if raw is None:
            check = {'status': 'error', 'error': meta.get('error'),
                     'elapsed_ms': meta.get('elapsed_ms')}
        else:
            check = {'status': 'done', 'verdicts': crm_check.verdicts_from(raw),
                     'summary': ' '.join(str(raw.get('summary') or '').split())[:600],
                     'provider': meta.get('provider'), 'model': meta.get('model'),
                     'elapsed_ms': meta.get('elapsed_ms')}
        record = {**record, 'check': check}
        record['score'] = crm_check.score(record)
        # Счёт «N из M» — с вердиктами модели, как в разборе: строка журнала
        # читает его из той же записи.
        shown = crm_check.view(record)
        record['done'], record['total'] = shown['done'], shown['total']
        with db._get_cursor() as cursor:
            cursor.execute(
                "UPDATE trainer_sessions SET crm_work = COALESCE(crm_work, '{}'::jsonb) || %s::jsonb "
                ' WHERE id = %s',
                (json.dumps({'check': check, 'score': record['score'], 'done': record['done'],
                             'total': record['total']}, ensure_ascii=False), session_id))
            if check['status'] == 'error':
                _log_event(cursor, session_id, user_id, 'error', 'crm_check_failed', check['error'])
        return record

    @trainer_route('/sessions/<int:session_id>/crm/check', methods=('POST',))
    def trainer_crm_check(user, session_id):
        """Проверить оформление в CRM ещё раз — после сбоя модели (из журнала).
        Готовую проверку не повторяет."""
        with db._get_cursor() as cursor:
            cursor.execute(
                'SELECT mode, scenario_key, driver_seed, crm_work FROM trainer_sessions WHERE id = %s',
                (session_id,))
            row = cursor.fetchone()
        if not row:
            return jsonify({'error': 'сессия не найдена'}), 404
        record = _json_value(row[3])
        if not record:
            return jsonify({'error': 'у звонка нет «Работы в CRM»'}), 409
        if (record.get('check') or {}).get('status') != 'done' and row[0] == 'driver' \
                and crm_check.needs_check(record):
            session = {'id': session_id, 'mode': row[0], 'scenario_key': row[1],
                       'driver_seed': row[2]}
            record = _crm_run_check(session, session_id, record, user['id'])
        return jsonify({'crm': crm_check.view(record)})

    @trainer_route('/sessions/<int:session_id>/finish', methods=('POST',))
    def trainer_finish(user, session_id):
        """Закрывает разговор: сводные тайминги, стоимость и — в режиме
        водителя — разбор вторым ИИ и ИИ-оценку по шкале отдела (в фоне).

        ended_by — кто положил трубку в iCORE Phone учебного места (operator /
        transfer): «ИИ-оценка» учитывает его в критериях о завершении звонка.
        """
        ended_by = qa.end_party(_body().get('ended_by'))
        with db._get_cursor() as cursor:
            session = _load_session(cursor, session_id, user['id'])
            if not session:
                return jsonify({'error': 'сессия не найдена'}), 404
            history = _load_history(cursor, session_id)
            cursor.execute(
                """
                SELECT voice_to_voice_ms, tts_audio_ms, stt_audio_ms,
                       llm_input_tokens, llm_output_tokens
                  FROM trainer_turns WHERE session_id = %s
                """, (session_id,))
            rows = cursor.fetchall()

        paces = sorted(r[0] for r in rows if r[0])
        p50 = paces[len(paces) // 2] if paces else None
        worst = paces[-1] if paces else None
        tts_ms = sum(r[1] or 0 for r in rows)
        stt_ms = sum(r[2] or 0 for r in rows)
        tok_in = sum(r[3] or 0 for r in rows)
        tok_out = sum(r[4] or 0 for r in rows)
        cost = {
            'stt': round(stt_ms / 60000 * RATES_USD['stt_per_min'], 6),
            'tts': round(tts_ms / 60000 * RATES_USD['tts_out_per_min'], 6),
            'llm': round(tok_in / 1e6 * RATES_USD['llm_in_per_mtok']
                         + tok_out / 1e6 * RATES_USD['llm_out_per_mtok'], 6),
        }
        cost['total'] = round(sum(cost.values()), 6)

        review, review_meta = None, {}
        if session['mode'] == 'driver' and history:
            review, review_meta = _review(session, history)

        with db._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE trainer_sessions
                   SET status = %s, finished_at = NOW(),
                       duration_ms = EXTRACT(EPOCH FROM (NOW() - started_at)) * 1000,
                       voice_to_voice_p50 = %s, voice_to_voice_max = %s,
                       score = %s, review = %s, review_provider = %s,
                       review_model = %s, review_ms = %s,
                       cost_usd = %s, cost_breakdown = %s, error = %s
                 WHERE id = %s
                """,
                ('finished' if not review_meta.get('error') else 'error',
                 p50, worst,
                 (review or {}).get('score'),
                 json.dumps(review, ensure_ascii=False) if review else None,
                 review_meta.get('provider'), review_meta.get('model'),
                 review_meta.get('elapsed_ms'), cost['total'],
                 json.dumps(cost, ensure_ascii=False),
                 review_meta.get('error'), session_id))
            if review_meta.get('error'):
                _log_event(cursor, session_id, user['id'], 'error', 'review_failed',
                           review_meta['error'])

        # ИИ-оценка по шкале отдела — в фоне: её модель отвечает за десятки
        # секунд, а окно разбора открывается сразу. Браузер спрашивает итог
        # через GET /sessions/<id>/qa.
        qa_state = None
        if session['mode'] == 'driver' and any(
                h['role'] == 'trainee' and h['text'].strip() for h in history):
            qa_state = _qa_start(session_id, ended_by)

        return jsonify({'ok': True, 'review': review, 'cost': cost,
                        'voice_to_voice_p50': p50, 'voice_to_voice_max': worst,
                        'review_error': review_meta.get('error'),
                        'session_id': session_id, 'qa': qa_state})

    # ── ИИ-оценка по шкале отдела (voice_trainer/qa.py) ─────────────────────

    def _qa_claim(cursor, session_id, ended_by=None):
        """Забирает оценку себе одним UPDATE: её нет, она упала или зависла.

        Одной строкой, а не «прочитать и записать»: «Повторить» могут нажать
        двое сразу, и две фоновые оценки одной сессии — двойная плата.
        Зависшая — та, что «считается» дольше qa.STALE_AFTER_S: под с ней упал.
        """
        cursor.execute(
            """
            UPDATE trainer_sessions
               SET qa_status = 'pending', qa_score = NULL,
                   qa = jsonb_build_object('started_at', NOW(),
                                           'ended_by', COALESCE(%s, qa->>'ended_by'))
             WHERE id = %s
               AND (qa_status IS NULL OR qa_status = 'error'
                    OR (qa_status = 'pending'
                        AND COALESCE((qa->>'started_at')::timestamptz, NOW() - INTERVAL '1 day')
                            < NOW() - make_interval(secs => %s)))
            RETURNING id
            """, (ended_by, session_id, qa.STALE_AFTER_S))
        return cursor.fetchone() is not None

    def _qa_start(session_id, ended_by=None):
        with db._get_cursor() as cursor:
            claimed = _qa_claim(cursor, session_id, ended_by)
        if claimed:
            submit_job(_qa_job, session_id)
        return {'status': 'pending'} if claimed else None

    def _qa_job(session_id):
        """Фоновая оценка одной сессии. Исход — в строке сессии, а не в исключении."""
        try:
            with db._get_cursor() as cursor:
                cursor.execute('SELECT qa FROM trainer_sessions WHERE id = %s', (session_id,))
                row = cursor.fetchone()
                history = _load_history(cursor, session_id)
            state = _json_value(row[0] if row else None) or {}
            outcome = qa.evaluate(history, scale_id=qa.direction_id(env),
                                  session_id=session_id, ended_by=state.get('ended_by'))
        except Exception as exc:  # noqa: BLE001
            logging.exception('trainer: ИИ-оценка сессии %s не удалась', session_id)
            message = f'{type(exc).__name__}: {str(exc)[:300]}'
            with db._get_cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE trainer_sessions
                       SET qa_status = 'error',
                           qa = COALESCE(qa, '{}'::jsonb)
                                || jsonb_build_object('error', %s, 'finished_at', NOW())
                     WHERE id = %s
                    """, (message, session_id))
                _log_event(cursor, session_id, None, 'error', 'qa_failed', message)
            return
        with db._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE trainer_sessions
                   SET qa_status = 'done', qa_score = %s,
                       qa = COALESCE(qa, '{}'::jsonb) || %s::jsonb
                            || jsonb_build_object('finished_at', NOW())
                 WHERE id = %s
                """, (outcome.get('score'), json.dumps(outcome, ensure_ascii=False),
                      session_id))

    def _qa_list_cell(values):
        """Ячейка журнала: (qa_status, qa_score, зависла) → {status, score} или None."""
        status, score, stale = (list(values) + [None, None, None])[:3]
        if not status:
            return None
        if status == 'pending' and stale:
            status = 'error'
        return {'status': status, 'score': score}

    def _qa_view(status, score, raw, stale=False):
        """Строка сессии → ответ браузеру. Зависшая «считается» — это сбой."""
        state = _json_value(raw) or {}
        error = state.get('error')
        if status == 'pending' and stale:
            status, error = 'error', 'оценка прервалась — запустите её ещё раз'
        if not status:
            return None
        return {
            'status': status, 'score': score, 'error': error,
            'scale': state.get('scale'), 'criteria': state.get('criteria') or [],
            'overall': state.get('overall') or '', 'models': state.get('models') or [],
            'rag': state.get('rag'), 'started_at': state.get('started_at'),
            'finished_at': state.get('finished_at'),
        }

    def _foreign_session(user, session_id):
        """Чужой звонок для того, кому журнал — только свои (own_sessions_only):
        ему отвечаем «не найдена», как будто звонка нет вовсе."""
        if not own_sessions_only(user):
            return False
        with db._get_cursor() as cursor:
            cursor.execute('SELECT 1 FROM trainer_sessions WHERE id = %s AND user_id = %s',
                           (session_id, user['id']))
            return cursor.fetchone() is None

    @trainer_route('/sessions/<int:session_id>/qa', methods=('GET', 'POST'))
    def trainer_session_qa(user, session_id):
        """ИИ-оценка звонка: GET — где она сейчас, POST — запустить ещё раз
        (после сбоя или если зависла; готовую не пересчитывает)."""
        if _foreign_session(user, session_id):
            return jsonify({'error': 'сессия не найдена'}), 404
        if request.method == 'POST':
            with db._get_cursor() as cursor:
                cursor.execute('SELECT mode FROM trainer_sessions WHERE id = %s', (session_id,))
                row = cursor.fetchone()
                if not row:
                    return jsonify({'error': 'сессия не найдена'}), 404
                if row[0] != 'driver':
                    return jsonify({'error': 'ИИ-оценка — только у звонка с водителем'}), 409
                claimed = _qa_claim(cursor, session_id)
            if claimed:
                submit_job(_qa_job, session_id)
        with db._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT qa_status, qa_score, qa,
                       qa_status = 'pending'
                       AND COALESCE((qa->>'started_at')::timestamptz, NOW() - INTERVAL '1 day')
                           < NOW() - make_interval(secs => %s)
                  FROM trainer_sessions WHERE id = %s
                """, (qa.STALE_AFTER_S, session_id))
            row = cursor.fetchone()
        if not row:
            return jsonify({'error': 'сессия не найдена'}), 404
        return jsonify({'qa': _qa_view(row[0], row[1], row[2], bool(row[3]))})

    # ── журнал ───────────────────────────────────────────────────────────────

    @trainer_route('/sessions')
    def trainer_sessions(user):
        mode = request.args.get('mode')
        # Стажёру — только свои звонки (own_sessions_only); остальным — все.
        owner = user['id'] if own_sessions_only(user) else None
        with db._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT s.id, s.mode, s.scenario_title, s.difficulty, s.lang, s.status,
                       s.started_at, s.duration_ms, s.turns_count, s.score,
                       s.voice_to_voice_p50, s.voice_to_voice_max, s.cost_usd,
                       s.llm_provider, s.llm_model, u.name,
                       (SELECT COUNT(*) FROM trainer_events e
                         WHERE e.session_id = s.id AND e.level = 'error'),
                       s.crm_work->'done', s.crm_work->'total',
                       s.qa_status, s.qa_score,
                       s.qa_status = 'pending'
                       AND COALESCE((s.qa->>'started_at')::timestamptz, NOW() - INTERVAL '1 day')
                           < NOW() - make_interval(secs => %s),
                       s.crm_work->'score', s.crm_work->'check'->>'status'
                  FROM trainer_sessions s
                  LEFT JOIN users u ON u.id = s.user_id
                 WHERE (%s IS NULL OR s.mode = %s)
                   AND (%s::int IS NULL OR s.user_id = %s::int)
                 ORDER BY s.started_at DESC
                 LIMIT 200
                """, (qa.STALE_AFTER_S, mode, mode, owner, owner))
            rows = cursor.fetchall()
        return jsonify({'sessions': [{
            'id': r[0], 'mode': r[1], 'title': r[2], 'difficulty': r[3], 'lang': r[4],
            'status': r[5], 'started_at': r[6].isoformat() if r[6] else None,
            'duration_ms': r[7], 'turns': r[8], 'score': r[9],
            'pace_p50': r[10], 'pace_max': r[11],
            'cost_usd': float(r[12]) if r[12] is not None else None,
            'provider': r[13], 'model': r[14], 'user': r[15], 'errors': r[16],
            # «Работа в CRM»: None — стажёр не дошёл до «Завершить постобработку»
            # (или звонок был не в учебном рабочем месте).
            'crm': ({'done': r[17], 'total': r[18],
                     # Оценка CRM из 100 (crm_check) и где её проверка моделью.
                     'score': r[22] if len(r) > 23 else None,
                     'check': r[23] if len(r) > 23 else None}
                    if r[18] is not None else None),
            # ИИ-оценка по шкале отдела: балл, «считается» или сбой (зависшая —
            # тоже сбой, её можно запустить заново).
            'qa': _qa_list_cell(r[19:22]) if len(r) > 19 else None,
        } for r in rows]})

    @trainer_route('/sessions/<int:session_id>')
    def trainer_session_detail(user, session_id):
        if _foreign_session(user, session_id):
            return jsonify({'error': 'сессия не найдена'}), 404
        with db._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, mode, scenario_key, scenario_title, difficulty, lang, status,
                       started_at, finished_at, duration_ms, turns_count, barge_ins,
                       audio_in_ms, audio_out_ms, voice_to_voice_p50, voice_to_voice_max,
                       score, review, cost_usd, cost_breakdown, rates, client,
                       llm_provider, llm_model, tts_model, error, audio_heard_ms,
                       crm_work, qa_status, qa_score, qa,
                       qa_status = 'pending'
                       AND COALESCE((qa->>'started_at')::timestamptz, NOW() - INTERVAL '1 day')
                           < NOW() - make_interval(secs => %s)
                  FROM trainer_sessions WHERE id = %s
                """, (qa.STALE_AFTER_S, session_id))
            s = cursor.fetchone()
            if not s:
                return jsonify({'error': 'сессия не найдена'}), 404
            cursor.execute(
                """
                SELECT id, idx, role, text, created_at, stt_lang, stt_langs,
                       stt_confidence, stt_tokens, stt_audio_ms, endpoint_delay_ms,
                       llm_provider, llm_model, llm_first_token_ms, llm_total_ms,
                       llm_input_tokens, llm_output_tokens, tts_model, tts_ttfb_ms,
                       tts_audio_ms, tts_bytes, voice_to_voice_ms, barge_in, sources,
                       kind, hold_ms, spoken_ms, spoken_chars, COALESCE(speech_cut, FALSE)
                  FROM trainer_turns WHERE session_id = %s ORDER BY idx
                """, (session_id,))
            turns = cursor.fetchall()
            cursor.execute(
                """
                SELECT at, level, code, message, payload FROM trainer_events
                 WHERE session_id = %s ORDER BY at
                """, (session_id,))
            events = cursor.fetchall()

        return jsonify({
            'session': {
                'id': s[0], 'mode': s[1], 'scenario_key': s[2], 'title': s[3],
                'difficulty': s[4], 'lang': s[5], 'status': s[6],
                'started_at': s[7].isoformat() if s[7] else None,
                'finished_at': s[8].isoformat() if s[8] else None,
                'duration_ms': s[9], 'turns': s[10], 'barge_ins': s[11],
                'audio_in_ms': s[12], 'audio_out_ms': s[13],
                'pace_p50': s[14], 'pace_max': s[15], 'score': s[16], 'review': s[17],
                'cost_usd': float(s[18]) if s[18] is not None else None,
                'cost_breakdown': s[19], 'rates': s[20], 'client': s[21],
                'provider': s[22], 'model': s[23], 'tts_model': s[24], 'error': s[25],
                # Синтезировано ≠ услышано: audio_out_ms — это цена, а
                # audio_heard_ms — качество. Их отношение и есть цена перебиваний.
                'audio_heard_ms': s[26],
                # «Работа в CRM» звонка: {items, done, total, at} или None.
                'crm_work': crm_check.view(_json_value(s[27])),
                # ИИ-оценка по шкале отдела (voice_trainer/qa.py) или None.
                'qa': _qa_view(s[28], s[29], s[30], bool(s[31])) if len(s) > 31 else None,
            },
            'turns': [{
                'id': t[0], 'idx': t[1], 'role': t[2], 'text': t[3],
                'at': t[4].isoformat() if t[4] else None,
                'stt': {'lang': t[5], 'langs': t[6], 'confidence': t[7],
                        'tokens': t[8], 'audio_ms': t[9], 'endpoint_ms': t[10]},
                'llm': {'provider': t[11], 'model': t[12], 'first_token_ms': t[13],
                        'total_ms': t[14], 'in': t[15], 'out': t[16]},
                'tts': {'model': t[17], 'ttfb_ms': t[18], 'audio_ms': t[19], 'bytes': t[20]},
                'pace_ms': t[21], 'barge_in': t[22], 'sources': t[23],
                'kind': t[24], 'hold_ms': t[25],
                'spoken': {'ms': t[26], 'chars': t[27], 'cut': t[28]},
            } for t in turns],
            'events': [{'at': e[0].isoformat() if e[0] else None, 'level': e[1],
                        'code': e[2], 'message': e[3], 'payload': e[4]} for e in events],
        })

    # ── внутреннее: хранение ─────────────────────────────────────────────────

    def _load_session(cursor, session_id, user_id):
        cursor.execute(
            'SELECT id, mode, scenario_key, status, user_id, driver_seed '
            'FROM trainer_sessions WHERE id = %s',
            (session_id,))
        row = cursor.fetchone()
        if not row or row[4] != user_id:
            return None
        return {'id': row[0], 'mode': row[1], 'scenario_key': row[2], 'status': row[3],
                'driver_seed': row[5] if len(row) > 5 else None}

    def _account(session):
        """Аккаунт водителя звонка (None — разговор без учебной CRM)."""
        return scenarios.driver_account(session['scenario_key'] or scenarios.DEFAULT,
                                        session.get('driver_seed'))

    def _load_history(cursor, session_id):
        """Разговор целиком. kind нужен наставнику: правило вики запрещает
        переспрашивать, если предыдущая реплика сама была уточнением.

        Рядом с текстом лежит то, что человек РЕАЛЬНО услышал: реплику могли
        оборвать на полуслове, и для модели это разные вещи. Реплики, записанные
        до появления spoken_chars, приходят с cut = False и ведут себя как
        прежде — услышано ровно то, что сгенерировано.
        """
        cursor.execute(
            """
            SELECT role, text, kind, COALESCE(speech_cut, FALSE), spoken_chars
              FROM trainer_turns WHERE session_id = %s ORDER BY idx
            """, (session_id,))
        out = []
        for role, text, kind, cut, chars in cursor.fetchall():
            text = text or ''
            cut = bool(cut) and chars is not None and 0 <= chars < len(text)
            out.append({'role': role, 'text': text, 'kind': kind, 'cut': cut,
                        'heard': text[:chars] if cut else text,
                        'unsaid': text[chars:].strip() if cut else ''})
        return out

    def _heard(turn):
        """Текст реплики для модели: услышанное плюс пометка о непрозвучавшем.

        Молча обрезать нельзя — модель придумает окончание заново, и у водителя
        меняются фамилия и сумма (этот класс ошибок раздел уже ловил). Отдать
        текст целиком тоже нельзя — модель считает, что человек всё слышал.
        """
        if not turn.get('cut') or not turn.get('unsaid'):
            return turn.get('text') or ''
        if not turn['heard'].strip():
            # Не прозвучало ни слова — говорить «часть не прозвучала» было бы
            # неправдой, а реплика вышла бы из одной служебной строки.
            return scenarios.UNHEARD_MARK.format(unsaid=turn['unsaid'][:400])
        return (turn['heard']
                + scenarios.CUT_MARK.format(unsaid=turn['unsaid'][:400]))

    def _model_turns(history, text):
        """Разговор для модели водителя: пустые реплики выпадают, подряд — склеены.

        Пустая реплика водителя — это его молчание (SILENT_KINDS): вслух ничего не
        было, и модели показывать нечего. После неё две реплики оператора идут
        подряд — их склеиваем в одну, как одна сторона и звучала: «Минутку, сейчас
        посмотрю» и «Так, вижу ваш аккаунт…» — одна мысль, а не два вопроса.
        """
        turns = []
        for item in [*history, {'role': 'trainee', 'text': text}]:
            content = _heard(item) if item.get('heard') is not None else item['text']
            if not str(content or '').strip():
                continue
            role = 'assistant' if item['role'] == 'driver' else 'user'
            if turns and turns[-1]['role'] == role:
                turns[-1]['content'] = f"{turns[-1]['content']}\n{content}"
            else:
                turns.append({'role': role, 'content': content})
        return turns

    def _save_turn(cursor, session_id, idx, role, text, extra):
        columns = ['session_id', 'idx', 'role', 'text']
        values = [session_id, idx, role, text]
        for name, value in extra.items():
            if value is None:
                continue
            columns.append(name)
            values.append(json.dumps(value, ensure_ascii=False)
                          if name in ('stt_langs', 'sources', 'raw') else value)
        placeholders = ', '.join(['%s'] * len(values))
        cursor.execute(
            f'INSERT INTO trainer_turns ({", ".join(columns)}) VALUES ({placeholders}) '
            f'ON CONFLICT (session_id, idx) DO NOTHING RETURNING id',
            values)
        row = cursor.fetchone()
        return row[0] if row else None

    # ── внутреннее: собеседники ──────────────────────────────────────────────

    def _llm_model(name):
        if name == 'vertex':
            return env('TRAINER_VERTEX_MODEL', 'gemini-3-flash-preview')
        if name == 'gemini':
            return env('TRAINER_GEMINI_MODEL', 'gemini-3.5-flash')
        return env('TRAINER_CLAUDE_MODEL', 'claude-sonnet-5')

    def _driver_provider():
        return _llm_chain()[0]

    def _driver_model():
        return _llm_model(_driver_provider())

    def _driver_reply(session, history, text):
        """Роль водителя. Порядок провайдеров — по факту доступности денег.

        Vertex стоит первым НЕ из предпочтения: по ключу AI Studio в этом
        проекте кредитов нет, а у Anthropic нет баланса. Держать их впереди
        значило бы дарить каждой реплике по кругу до отказа. Порядок меняется
        переменной TRAINER_LLM_CHAIN, без правки кода.
        """
        system = scenarios.system_prompt(session['scenario_key'] or scenarios.DEFAULT,
                                         _account(session))
        turns = _model_turns(history, text)

        order = _llm_chain()
        first = order[0]
        fails = []
        for name in order:
            caller = _LLM_PROVIDERS.get(name)
            if caller is None:
                fails.append(f'{name} — такого провайдера нет')
                continue
            try:
                reply, meta = caller(system, turns)
                if name != first:
                    meta['switched'] = f'{first} не ответил, ушли на {name}'
                return reply, meta
            except Exception as exc:  # noqa: BLE001
                fails.append(f'{name} — {str(exc)[:160]}')
        return '', {'error': '; '.join(fails)}

    def _mentor_chain():
        """Цепочка моделей наставника — своя, и это единственное расхождение с
        чат-помощником вики по существу.

        У помощника первым стоит gemini-3-flash-preview: его выбрали по КАЧЕСТВУ
        ответа, задержка там не решала. Наставника слушают, и секунда паузы
        весит иначе. Замер 22.08.2026 на пяти случаях (есть ответ / ответа нет /
        конкретное число / нет инструкции / казахский), по два прогона на модель:

            gemini-3-flash-preview   медиана 2071 мс
            gemini-3.5-flash         медиана 1174 мс   ← берём
            gemini-3.5-flash-lite    медиана  929 мс

        flash-lite не взят, хотя он быстрее всех: он ужимает ответ до отказа. На
        «что делать, если не прошёл фотоконтроль» он говорит только «в статьях
        этого нет, обратитесь к супервайзеру» и теряет то, что рядом ИЗВЕСТНО
        (из-за чего доступ ограничивают) — а наставник затем и нужен, чтобы это
        рассказать. По честности и по числам все три одинаковы: и «этого нет»
        говорят, и 11,20% называют верно, и на казахский отвечают по-казахски.

        Возврат к цепочке вики — пустая TRAINER_MENTOR_CHAIN.
        """
        raw = (env('TRAINER_MENTOR_CHAIN',
                   'vertex:gemini-3.5-flash,vertex:gemini-3-flash-preview') or '').strip()
        if not raw:
            return None                # None → generate возьмёт цепочку вики
        out = []
        for item in raw.split(','):
            provider, _, model = item.strip().partition(':')
            if provider and model:
                out.append((provider.strip().lower(), model.strip()))
        return tuple(out) or None

    # Периметр помощника — статьи, которые человеку разрешено услышать. Считать
    # его на каждую реплику незачем: за разговор права не меняются, а стоит он
    # трёх запросов в базу и полного пересчёта субъектов доступа. Держим на
    # пользователя со сроком жизни и СБРАСЫВАЕМ при создании сессии: смена прав
    # доходит к следующему разговору, а не к следующей фразе.
    _scope_cache = {}

    def _mentor_scope(cursor, user, wiki_queries, wiki_access, wiki_perimeter):
        """(article_ids, взято_из_кеша) или (None, False), если доступа нет."""
        cached = _scope_cache.get(user['id'])
        if cached and cached[0] > time.monotonic():
            return cached[1], True

        wctx = wiki_queries.load_access_context(cursor, user['id'])
        if not wctx:
            return None, False
        # Субъекты доступа контекст НЕ содержит: их досчитывает роут вики и
        # кладёт в ctx, а периметр их требует (KeyError: 'subjects'). Считаем
        # той же функцией, а не своим выводом — второй источник истины здесь
        # уже ломал исходную вику.
        wctx['subjects'] = wiki_access.collect_subjects(
            user_id=wctx['user_id'],
            otp_role=wctx['otp_role'],
            department_id=wctx['department_id'],
            headed_department_ids=wctx['headed_department_ids'],
            direction_id=wctx['direction_id'],
            group_ids=wctx['group_ids'],
            wiki_role_ids=[r.get('id') for r in wctx['wiki_roles']],
        )
        # load_capabilities не просто возвращает права, а КЛАДЁТ их в контекст —
        # периметр читает ctx['capabilities'] напрямую.
        wiki_queries.load_capabilities(cursor, wctx, wctx['subjects'])
        article_ids = wiki_perimeter.assistant_perimeter(cursor, wctx, None).get('article_ids')
        if not article_ids:
            return None, False
        ttl = float(env('TRAINER_SCOPE_TTL', '900'))
        _scope_cache[user['id']] = (time.monotonic() + ttl, article_ids)
        return article_ids, False

    def _mentor_reply(user, history, question):
        """Роль опытного оператора: ответ строится движком чат-помощника вики.

        Здесь намеренно нет ни своего поиска, ни своих правил «не выдумывать»:
        и периметр статей, и защита от выдумки уже реализованы там и покрыты
        замерами. Наш вклад — голос, скорость и запись метрик.

        СВОЁ здесь ровно две вещи, и обе — оттого что наставника СЛУШАЮТ, а не
        читают: форма ответа (scenarios.MENTOR_VOICE_RULES) и цепочка моделей
        (_mentor_chain). Почему это не мелочь — в комментариях у них самих.

        Замеры каждого шага уходят в реплику (raw.stages): пауза перед голосом —
        главная претензия к разделу, и складывается она из четырёх разных
        источников, которые иначе не различить.
        """
        try:
            from wiki import (queries as wiki_queries, perimeter as wiki_perimeter,
                              access as wiki_access)
            from wiki.ai import (answer as ai_answer, embed as ai_embed,
                                 retrieve as ai_retrieve, providers as ai_providers)
        except Exception as exc:  # noqa: BLE001
            return '', {'error': f'помощник вики недоступен: {exc}'}

        stages, clock = {}, time.perf_counter()

        def mark(name):
            nonlocal clock
            now = time.perf_counter()
            stages[name] = int((now - clock) * 1000)
            clock = now

        # ФОРМАТ ИСТОРИИ — как у чат-помощника вики (wiki/ai/store.recent_turns):
        # role + kind + text. Раньше здесь клался только kind, и движок не
        # узнавал в этом разговор: enrich_query ищет реплики с role='user' и не
        # находил ни одной (то есть короткие уточнения искались БЕЗ темы), а
        # сборка сообщений для модели считала ответы самого наставника репликами
        # человека. Обнаружено 22.08.2026 на «Жеті қазына» — наставник трижды
        # переспросил и так и не ответил, хотя акция в вике есть.
        prior = [{'role': 'user' if h['role'] == 'asker' else 'assistant',
                  'kind': ('question' if h['role'] == 'asker'
                           else (h.get('kind') or 'answer')),
                  'text': _heard(h)} for h in history][-6:]
        search_query = ai_answer.enrich_query(question, prior)
        # Переспрашивать можно только у ХОЛОДНОГО короткого вопроса — то же
        # правило, что в вике. Два случая, когда нельзя: предыдущая реплика сама
        # была уточнением (иначе разговор ходит по кругу — на проде наставник
        # переспросил дважды в одном разговоре), и вопрос короткий, но это
        # продолжение темы: запрос обогатился предыдущими репликами.
        after_clarify = bool(prior) and prior[-1].get('kind') == 'clarify'
        allow_clarify = not after_clarify and search_query == question

        def embed():
            try:
                return ai_embed.embed_query(search_query)
            except Exception:
                return None            # деградация до лексики, не отказ

        def generate(system, prompt, *, history=()):
            # Свой срок ожидания, короткий. Обычный ответ приходит за 1-1,5 с,
            # общий потолок вики — минута, и 22.08.2026 один ответ шёл 15,5 с:
            # человек в голосовом разговоре столько не ждёт. По истечении срока
            # цепочка сама уходит на следующую модель, а не сидит до конца.
            return ai_providers.generate(
                system + scenarios.MENTOR_VOICE_RULES, prompt, history=history,
                chain=_mentor_chain(),
                timeout=float(env('TRAINER_MENTOR_TIMEOUT', '12')),
                max_tokens=int(env('TRAINER_MENTOR_MAX_TOKENS', '400')))

        # Вектор считается ПАРАЛЛЕЛЬНО с запросами в базу: это два разных конца
        # света (Vertex и Postgres), и ждать их по очереди нечего. Свой пул на
        # запрос, а не общий: общий на четыре места — это готовая очередь, в
        # которой один медленный вызов держит всех (наступали в боте).
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='trainer-embed')
        try:
            vector_task = pool.submit(embed)
            try:
                with db._get_cursor() as cursor:
                    article_ids, from_cache = _mentor_scope(
                        cursor, user, wiki_queries, wiki_access, wiki_perimeter)
                    mark('scope_cached' if from_cache else 'scope')
                    if not article_ids:
                        return '', {'error': 'помощнику не выдан доступ ни к одной статье'}
                    vector = vector_task.result()
                    mark('embed_wait')
                    found = ai_retrieve.search_hybrid(
                        cursor, article_ids=article_ids, query=search_query,
                        query_vector=vector, limit=8, per_article=3)
                    mark('search')
                result = ai_answer.compose(question, found['rows'], generate,
                                           history=prior, allow_clarify=allow_clarify)
                mark('generate')
            except Exception as exc:  # noqa: BLE001
                return '', {'error': f'{type(exc).__name__}: {str(exc)[:200]}'}
        finally:
            pool.shutdown(wait=False)

        meta = result.get('meta') or {}
        usage = meta.get('usage') or {}
        text = result.get('text') or ''
        return text, {
            'provider': meta.get('provider'), 'model': meta.get('model'),
            'input_tokens': usage.get('prompt_tokens'),
            'output_tokens': usage.get('completion_tokens'),
            'kind': result.get('kind'),
            # raw — единственное место, где потом видно, ПОЧЕМУ реплика вышла
            # такой. attempts и elapsed приходят от цепочки провайдеров: без них
            # 15-секундный ответ (был на проде 22.08) не отличить от медленной
            # модели, отказа первого провайдера и повтора из-за языка.
            'raw': {'stages': stages, 'articles': len(article_ids),
                    'branches': found.get('branches'), 'chars': len(text),
                    'degraded': bool(found.get('degraded')),
                    'clarify_allowed': allow_clarify,
                    'enriched': search_query != question,
                    'provider_ms': int((meta.get('elapsed') or 0) * 1000) or None,
                    'attempts': meta.get('attempts') or None},
            'sources': [{'title': s.get('title'), 'slug': s.get('slug'),
                         'quote': s.get('quote'), 'article_id': s.get('article_id')}
                        for s in (result.get('sources') or [])],
        }

    def _model_text(parts):
        """Текст ответа модели без служебных кусков и без разметки.

        Две разные беды, и обе доходят до синтеза вслух.

        Первая: Vertex помечает куски «мышления» флагом thought, и склейка всех
        кусков подряд подмешивает их в реплику. Гашение мышления
        (thinkingBudget: 0) принимают не все модели, поэтому полагаться на него
        нельзя.

        Вторая: модель иногда пишет служебный префикс «thought:» прямо текстом.
        Поймано 22.08.2026 на приёмке казахского сценария — пять реплик из
        тринадцати начинались с него, и синтез прочитал бы это вслух латиницей.

        Разметку снимаем здесь же: правила персонажа её запрещают, но запрет в
        промпте — просьба, а звёздочки синтез читает как звёздочки.
        """
        text = ''.join(part.get('text', '') for part in parts
                       if not part.get('thought')).strip()
        text = re.sub(r'^\s*(?:thought|thinking|мысли)\s*:\s*', '', text, flags=re.I)
        text = re.sub(r'[*_`#]+', '', text)
        return ' '.join(text.split())

    def _vertex_generate(model, body, timeout):
        """Один вызов Vertex. Гашение «мышления» снимается, если модель его не берёт.

        Мышление тарифицируется как выход и добавляет секунды к паузе перед
        ответом — водителю на линии оно не нужно вовсе. Но параметр принимают не
        все модели, а менять модель переменной окружения раздел разрешает,
        поэтому отказ с 400 не должен ронять реплику.
        """
        token, project = _vertex_auth()
        url = _vertex_url(project, _vertex_region(), model, 'generateContent')
        headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}
        response = _http().post(url, headers=headers, json=body, timeout=timeout)
        if response.status_code == 400 and 'thinkingConfig' in json.dumps(body):
            body['generationConfig'].pop('thinkingConfig', None)
            response = _http().post(url, headers=headers, json=body, timeout=timeout)
        if response.status_code >= 400:
            raise RuntimeError(f'HTTP {response.status_code} {response.text[:160]}')
        return response.json()

    def _vertex_chat(system, turns):
        """Роль водителя через Vertex — основной путь.

        Замер 22.08.2026 на боевом промпте сценария: gemini-3-flash-preview
        отвечает за 1,97 с (вход 701 токен), gemini-3.5-flash — за 2,94 с.
        Взята первая: пауза до ответа здесь и так слабое место раздела.
        """
        model = _llm_model('vertex')
        data = _vertex_generate(model, {
            'system_instruction': {'parts': [{'text': system}]},
            'contents': [{'role': 'model' if t['role'] == 'assistant' else 'user',
                          'parts': [{'text': t['content']}]} for t in turns],
            'generationConfig': {'maxOutputTokens': 300, 'temperature': 0.9,
                                 'thinkingConfig': {'thinkingBudget': 0}},
        }, 45)
        parts = ((data.get('candidates') or [{}])[0].get('content') or {}).get('parts') or []
        usage = data.get('usageMetadata') or {}
        return _model_text(parts), {
            'provider': 'vertex', 'model': model,
            'input_tokens': usage.get('promptTokenCount'),
            'output_tokens': usage.get('candidatesTokenCount'),
            'cached_tokens': usage.get('cachedContentTokenCount'),
        }

    def _gemini_chat(system, turns):
        model = env('TRAINER_GEMINI_MODEL', 'gemini-3.5-flash')
        body = {
            'contents': [{'role': 'model' if t['role'] == 'assistant' else 'user',
                          'parts': [{'text': t['content']}]} for t in turns],
            'systemInstruction': {'parts': [{'text': system}]},
            'generationConfig': {'maxOutputTokens': 300, 'temperature': 0.9,
                                 'thinkingConfig': {'thinkingBudget': 0}},
        }
        response = httpx.post(GEMINI_GENERATE.format(model=model),
                              headers=_gemini_headers(env('GEMINI_API_KEY')),
                              json=body, timeout=45)
        if response.status_code >= 400:
            raise RuntimeError(f'HTTP {response.status_code} {response.text[:160]}')
        data = response.json()
        parts = ((data.get('candidates') or [{}])[0].get('content') or {}).get('parts') or []
        usage = data.get('usageMetadata') or {}
        return _model_text(parts), {
            'provider': 'gemini', 'model': model,
            'input_tokens': usage.get('promptTokenCount'),
            'output_tokens': usage.get('candidatesTokenCount'),
            'cached_tokens': usage.get('cachedContentTokenCount'),
        }

    def _claude_chat(system, turns):
        model = env('TRAINER_CLAUDE_MODEL', 'claude-sonnet-5')
        response = httpx.post(
            CLAUDE_URL,
            headers={'x-api-key': env('CLAUDE_API_KEY') or env('ANTHROPIC_API_KEY'),
                     'anthropic-version': '2023-06-01', 'content-type': 'application/json'},
            json={'model': model, 'max_tokens': 300,
                  'system': [{'type': 'text', 'text': system,
                              'cache_control': {'type': 'ephemeral'}}],
                  'messages': turns},
            timeout=45)
        if response.status_code >= 400:
            raise RuntimeError(f'HTTP {response.status_code} {response.text[:160]}')
        data = response.json()
        usage = data.get('usage') or {}
        text = ''.join(b.get('text', '') for b in data.get('content', [])
                       if b.get('type') == 'text').strip()
        return text, {
            'provider': 'claude', 'model': model,
            'input_tokens': usage.get('input_tokens'),
            'output_tokens': usage.get('output_tokens'),
            'cached_tokens': usage.get('cache_read_input_tokens'),
        }

    _LLM_PROVIDERS = {'vertex': _vertex_chat, 'gemini': _gemini_chat,
                      'claude': _claude_chat}

    def _transcript(history):
        """Стенограмма для второго ИИ: услышанное, без молчания водителя (пустой
        реплики): вслух его не было."""
        return '\n'.join(
            f"{'Стажёр' if h['role'] == 'trainee' else 'Водитель'}: {_heard(h)}"
            for h in history if _heard(h).strip())

    def _review(session, history):
        """Разбор работы стажёра вторым ИИ по стенограмме."""
        prompt = scenarios.review_prompt(session['scenario_key'] or scenarios.DEFAULT,
                                         _account(session))
        return _json_call(prompt, f'СТЕНОГРАММА:\n{_transcript(history)}',
                          scenarios.REVIEW_SCHEMA, 'разбор некому сделать')

    def _crm_review(session, history, record):
        """Оформление в CRM глазами второго ИИ: категория, комментарий, Яндекс."""
        prompt = scenarios.crm_review_prompt(session['scenario_key'] or scenarios.DEFAULT,
                                             _account(session))
        text = f'СТЕНОГРАММА:\n{_transcript(history)}\n\n{crm_check.form_text(record)}'
        return _json_call(prompt, text, scenarios.CRM_REVIEW_SCHEMA, 'проверку CRM некому сделать')

    def _json_call(prompt, text, schema, nobody):
        """Один ответ модели по JSON-схеме — цепочкой разбора (Vertex, AI Studio)."""
        started = time.perf_counter()
        # 25.11.2026: при 4000 разбор на gemini-3-flash обрывался посреди JSON —
        # «мышление» модели тарифицируется как выход и съедало лимит, и вместо
        # разбора стажёр видел «Unterminated string». Мышление — коротким
        # (thinkingConfig снимается сам, если модель его не берёт), лимит — с
        # запасом: длина ответа — разбор на полстраницы, а не роман.
        generation = {'maxOutputTokens': 16000,
                      'thinkingConfig': {'thinkingLevel': 'LOW'},
                      'responseMimeType': 'application/json',
                      'responseSchema': _gemini_schema(schema)}
        content = [{'role': 'user', 'parts': [{'text': text}]}]

        # Разбор ходит той же цепочкой, что и собеседник, за вычетом Claude:
        # схема ответа здесь задана в терминах Gemini. Раньше он висел на одном
        # ключе AI Studio — и когда тот умер, сессия закрывалась со статусом
        # «error» даже после удачного разговора.
        fails = []
        for name in [n for n in _llm_chain() if n in ('vertex', 'gemini')]:
            model = (env('TRAINER_REVIEW_VERTEX_MODEL', 'gemini-3-flash-preview')
                     if name == 'vertex'
                     else env('TRAINER_REVIEW_MODEL', 'gemini-3.5-flash'))
            try:
                if name == 'vertex':
                    data = _vertex_generate(model, {
                        'system_instruction': {'parts': [{'text': prompt}]},
                        'contents': content, 'generationConfig': generation}, 180)
                else:
                    response = httpx.post(GEMINI_GENERATE.format(model=model),
                                          headers=_gemini_headers(env('GEMINI_API_KEY')),
                                          json={'contents': content,
                                                'systemInstruction': {'parts': [{'text': prompt}]},
                                                'generationConfig': generation},
                                          timeout=120)
                    if response.status_code >= 400:
                        raise RuntimeError(f'HTTP {response.status_code} {response.text[:200]}')
                    data = response.json()
                candidate = (data.get('candidates') or [{}])[0]
                parts = (candidate.get('content') or {}).get('parts') or []
                answer = ''.join(p.get('text', '') for p in parts if not p.get('thought'))
                if candidate.get('finishReason') == 'MAX_TOKENS':
                    # Обрыв по лимиту — говорим прямо, а не «JSONDecodeError».
                    raise RuntimeError(f'ответ оборван по лимиту токенов ({len(answer)} симв.)')
                return json.loads(answer), {
                    'provider': name, 'model': model,
                    'elapsed_ms': int((time.perf_counter() - started) * 1000)}
            except Exception as exc:  # noqa: BLE001
                fails.append(f'{name} — {type(exc).__name__}: {str(exc)[:160]}')
        return None, {'error': '; '.join(fails) or nobody,
                      'elapsed_ms': int((time.perf_counter() - started) * 1000)}

    return bp


def _gemini_schema(schema):
    """Gemini не принимает additionalProperties — вычищаем, остальное совпадает."""
    if isinstance(schema, dict):
        return {k: _gemini_schema(v) for k, v in schema.items() if k != 'additionalProperties'}
    if isinstance(schema, list):
        return [_gemini_schema(x) for x in schema]
    return schema
