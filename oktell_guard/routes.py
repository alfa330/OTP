"""HTTP раздела «Ограничитель Перезвона».

Blueprint, как у вики и «Обращений»: зависимости приходят аргументами, обратный
импорт из bot_schedule2 сюда был бы циклом.

Два вида роутов:

* **агентские** (`/config`, `/version`, `/heartbeat`, `/violations`) — их дёргает
  exe на машине сотрудника. Сессии портала у него нет, поэтому здесь работает
  общий токен агента (переменная окружения). Данные в этих ответах не секретные
  (адрес клиента, порог, пин сертификата), но писать в журнал должен всё же не
  кто угодно.
* **разделa** (`/settings`, `/employees`, `/report`, `/release`) — обычная
  авторизация портала плюс права: читают глава СЗоВ, глобальные админы и СВ
  СЗоВ, правят (`manage=True`) только первые двое. Разметку прав держит
  `access.py`, здесь — только расстановка `manage=` по роутам.

С 05.10.2026 у раздела две части: СЗоВ (Oktell, всё как было) и отдел продаж
(выбросы iCORE Phone в «Офлайн», правило автоофлайна — `/phone/settings`, личный
срок простоя выбранным операторам — `/phone/employees/bulk`, с 14.12.2026).
Какую часть отдать, решает `?department=` (szov | op), сверенный с открытыми
человеку частями; без него — первая открытая. Агентские роуты отдела продаж не
касаются: выбросы телефона приходят событием статуса в монолит.
"""

import hashlib
import logging
import os
import secrets
import time
from datetime import date, timedelta
from functools import wraps

from flask import Blueprint, g, jsonify, request

from . import access, phone, queries, verify

AGENT_TOKEN_ENV = 'OKTELL_GUARD_AGENT_TOKEN'
# Токен публикации: им пользуется сборка, чтобы выложить новую версию сама.
# Отдельный от агентского намеренно — этот пускает к записи файла, и он не
# уезжает ни в один exe.
PUBLISH_TOKEN_ENV = 'OKTELL_GUARD_PUBLISH_TOKEN'
RELEASE_BUCKET_ENV = ('GOOGLE_CLOUD_STORAGE_BUCKET_AGENTS', 'GOOGLE_CLOUD_STORAGE_BUCKET_TASKS',
                      'GOOGLE_CLOUD_STORAGE_BUCKET')
RELEASE_PREFIX = 'oktell_guard'
# Час, а не 15 минут как у аватаров: агент может проснуться на медленной машине,
# и протухшая на полпути ссылка означала бы, что обновление не доедет.
DOWNLOAD_URL_TTL_MINUTES = 60


def release_bucket_name() -> str:
    for name in RELEASE_BUCKET_ENV:
        value = (os.getenv(name) or '').strip()
        if value:
            return value
    return ''


# ─────────────────────────────────────────────────────────────────────────────
# Защита публикации
#
# Право выложить версию — самое опасное в системе: файл уезжает на все машины
# операторов. Поэтому здесь не только ключ, но и проверки того, ЧТО публикуют,
# и защита от перебора.
# ─────────────────────────────────────────────────────────────────────────────

MIN_PUBLISH_TOKEN_LENGTH = 24
MAX_RELEASE_BYTES = 80 * 1024 * 1024
MIN_RELEASE_BYTES = 1 * 1024 * 1024
PUBLISH_FAIL_LIMIT = 5
PUBLISH_FAIL_WINDOW_S = 900

_publish_failures = {}

# Программа «Oktell» 1.0.35+ закрывает сессию Oktell, когда iCORE Phone на том же
# компьютере подключился к обзвону, и называет это в heartbeat (last_command, тип
# phone_logout). В базу это не пишем — достаточно строки в журнале сервера, чтобы видеть,
# что закрытие происходит. Команда едет в каждом следующем heartbeat, пока не случится
# новая, поэтому помним последнюю записанную у агента.
PHONE_LOGOUT_COMMAND = 'phone_logout'
_phone_logout_logged = {}


def note_phone_logout(agent_id, command) -> bool:
    """Записать в журнал закрытие Oktell по подключению к обзвону. True — строка новая."""
    if not isinstance(command, dict) or str(command.get('type') or '') != PHONE_LOGOUT_COMMAND:
        return False
    command_id = str(command.get('id') or '')[:64]
    agent_id = str(agent_id or '')[:160]
    if not command_id or _phone_logout_logged.get(agent_id) == command_id:
        return False
    if len(_phone_logout_logged) > 5000:
        _phone_logout_logged.clear()
    _phone_logout_logged[agent_id] = command_id
    logging.info("Ограничитель Перезвона: Oktell закрыт по подключению к обзвону — агент %s, итог %s (%s)",
                 agent_id or '—', str(command.get('status') or '—')[:32], command_id)
    return True


def token_is_strong(token) -> bool:
    """Короткий или предсказуемый ключ здесь недопустим: его подберут.

    Публикация с таким ключом не включается вовсе — молча работать
    «почти защищённо» хуже, чем не работать и сказать об этом в лог.
    """
    value = str(token or '').strip()
    if len(value) < MIN_PUBLISH_TOKEN_LENGTH or not value.isascii():
        return False
    # Одни буквы или одни цифры — это не случайная строка.
    return not value.isalpha() and not value.isdigit()


def is_windows_executable(content) -> bool:
    """Публиковать можно только Windows-программу: иначе одна перепутанная
    кнопка разошлёт операторам произвольный файл, и агенты честно поставят
    его вместо себя."""
    return bool(content) and content[:2] == b'MZ'


def is_valid_version(version) -> bool:
    """Номер версии — только цифры и точки: агенты сравнивают его численно."""
    value = str(version or '').strip()
    if not value or len(value) > 32:
        return False
    parts = value.split('.')
    return 1 < len(parts) <= 4 and all(part.isdigit() and len(part) <= 4 for part in parts)


def note_publish_failure(remote_ip, now) -> int:
    """Счётчик неудачных попыток на адрес. Возвращает их число в окне."""
    bucket = [ts for ts in _publish_failures.get(remote_ip, []) if now - ts < PUBLISH_FAIL_WINDOW_S]
    bucket.append(now)
    _publish_failures[remote_ip] = bucket
    return len(bucket)


def publish_locked(remote_ip, now) -> bool:
    bucket = [ts for ts in _publish_failures.get(remote_ip, []) if now - ts < PUBLISH_FAIL_WINDOW_S]
    return len(bucket) >= PUBLISH_FAIL_LIMIT


def build_oktell_guard_blueprint(*, db, require_api_key, build_cors_preflight_response,
                                 resolve_requester, gcs_client_factory=None,
                                 oktell_query=None):
    """oktell_query(sql) -> список строк из базы Oktell.

    Нужна для сверки: присланный выброс проверяется по истории статусов самой
    АТС. Без неё факты сохраняются со статусом «не проверено» и в отчёт не
    попадают — доверять словам программы с чужого компьютера нельзя.
    """
    bp = Blueprint('oktell_guard', __name__, url_prefix='/api/oktell_guard')

    # ── вспомогательное ─────────────────────────────────────────────────────

    def agent_authorized() -> bool:
        """Пропуск МАШИНЫ: общий токен сборки.

        Человека этот токен не называет и называть не должен — он вшит в exe и
        одинаков у всех. Его работа одна: не пускать к нашим ручкам посторонние
        запросы из интернета, потому что они пишут в базу. Кто за машиной,
        говорит сессия iCORE (agent_owner).
        """
        provided = (request.headers.get('X-Agent-Token') or '').strip()
        expected = (os.getenv(AGENT_TOKEN_ENV) or '').strip()

        if not expected:
            # Токен не задан — раздел ещё настраивают. Пускаем, но говорим об
            # этом в лог: молча работать «без охраны» хуже, чем шумно.
            logging.warning("%s не задан — агентские роуты открыты", AGENT_TOKEN_ENV)
            return True
        if not provided:
            return False
        if secrets.compare_digest(provided, expected):
            return True

        # Переходное: сборки до 1.0.17 шлют сюда ЛИЧНЫЙ токен из имени файла.
        # Опознавать по нему человека мы перестали, но отбить такую машину
        # значило бы показать оператору окно «пропуск не действует» на все
        # часы до автообновления. Убрать, когда в разделе не останется версий
        # ниже 1.0.17 (вкладка «Сотрудники», колонка версии).
        digest = hashlib.sha256(provided.encode('utf-8')).hexdigest()
        try:
            with db._get_cursor() as cursor:
                return bool(queries.user_by_token(cursor, digest))
        except Exception:
            logging.exception("Ограничитель Перезвона: не удалось проверить токен старой сборки")
            return False

    def agent_owner(cursor):
        """Сотрудник за машиной — по сессии iCORE, которой он вошёл в программе.

        Агент входит окном (как iCORE Phone) и шлёт `Authorization: Bearer`;
        глобальный before_request портала разбирает его и кладёт id в `g`. Здесь
        остаётся только прочитать — своей проверки токена не заводим, иначе она
        однажды разъедется с общей.

        None — вошедшего нет. Это не ошибка: ограничитель работает и без входа,
        просто объявления и учётку кабинета показывать некому.

        До 1.0.17 человека называл личный токен в ИМЕНИ скачанного файла. Схема
        держалась на том, что каждый скачает файл себе; на деле из 26 живых
        машин токен носили 7, а учётка кабинета не уезжала никому.
        """
        user_id = getattr(g, 'user_id', None)
        if not user_id:
            return None
        try:
            return queries.user_brief(cursor, user_id)
        except Exception:
            logging.exception("Ограничитель Перезвона: не удалось опознать вошедшего")
            return None

    # Готовность колонки канала у «Новостей» — один раз на процесс. Спрашивать
    # каталог на каждый заход агента (полсотни машин по таймеру) значило бы
    # лишний запрос к базе ради ответа, который не меняется.
    _news_channel = {'ready': False}
    # Готовность таблицы кадров — тем же приёмом: агентов полсотни, и каждый
    # ходит за объявлениями по таймеру, спрашивать базу на каждый круг незачем.
    _news_photos = {'ready': False}
    # Планировщик и волны (ТЗ #300): без него окно агента показало бы
    # объявление ВСЕМ сразу, пока портал держит его по волнам. Одна растяжка,
    # два окна — и в одном из них её как будто нет.
    _news_plan = {'ready': False}
    # Таблица попыток: тест из окна АТС — такая же попытка, как из портала, и
    # не попади она в журнал, «сдал с третьего раза» считалось бы по половине
    # операторов.
    _news_attempts = {'ready': False}
    # Время на чтение и на тест (23.09.2026): без колонок окно работает как до
    # правки — без таймеров, и замер агента просто не записывается.
    _news_limits = {'ready': False}

    def _news_limits_ready(cursor, probe):
        if not _news_limits['ready']:
            _news_limits['ready'] = probe(cursor)
        return _news_limits['ready']

    def _news_photos_ready(cursor, probe):
        if not _news_photos['ready']:
            _news_photos['ready'] = probe(cursor)
        return _news_photos['ready']

    def _news_plan_ready(cursor, probe):
        if not _news_plan['ready']:
            _news_plan['ready'] = probe(cursor)
        return _news_plan['ready']

    def _news_attempts_ready(cursor, probe):
        if not _news_attempts['ready']:
            _news_attempts['ready'] = probe(cursor)
        return _news_attempts['ready']

    def _news_channel_ready(cursor, probe):
        if not _news_channel['ready']:
            _news_channel['ready'] = probe(cursor)
        return _news_channel['ready']

    def agent_route(rule, methods=('GET',), public=False):
        """public=True — ручка без токена.

        Такая ровно одна: /version. Если её закрыть, смена токена превратится в
        ловушку — агенты со старым токеном не смогут даже узнать, что вышла
        новая версия, и застрянут на прежней навсегда. Номер версии и ссылка на
        файл секретом не являются.
        """
        all_methods = tuple(methods) + ('OPTIONS',)

        def decorator(handler):
            @bp.route(rule, methods=list(all_methods), endpoint=handler.__name__)
            @wraps(handler)
            def wrapper(*args, **kwargs):
                if request.method == 'OPTIONS':
                    return build_cors_preflight_response()
                if not public and not agent_authorized():
                    return jsonify({"error": "Агент не авторизован"}), 401
                try:
                    return handler(*args, **kwargs)
                except Exception:
                    logging.exception("Ограничитель Перезвона: ошибка в %s", rule)
                    return jsonify({"error": "Внутренняя ошибка"}), 500
            return wrapper
        return decorator

    def section_route(rule, methods=('GET',), manage=False, gate=None):
        """gate — чем закрыт вход. По умолчанию это доступ к разделу.

        manage — кто правит: True — настройки Oktell (access.can_manage_settings),
        предикат — своя часть (правило ОП: access.can_manage_phone_settings).

        Отдельным кругом закрыто только скачивание exe: он положен КАЖДОМУ
        оператору СЗоВ, а раздел с настройками — нет. Передавать сюда предикат,
        а не размазывать проверку по обработчикам, важно по той же причине, по
        которой гейт вообще живёт в декораторе: спрятанный пункт меню доступом
        не является, адрес ручки известен.
        """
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
                    # Контекст берём запросом, а не из строки базы: у неё
                    # позиционные поля, и обращение по имени молча давало None —
                    # раздел закрывался даже суперадмину.
                    with db._get_cursor() as cursor:
                        requester = queries.access_context(cursor, requester_id)
                    if not requester:
                        return jsonify({"error": "Пользователь не найден"}), 404
                    # Гейт здесь, а не в каждом обработчике: спрятанный пункт
                    # меню доступом не является, раздел открывается и прямым
                    # адресом.
                    if not (gate or access.can_view_section)(requester):
                        return jsonify({"error": "Раздел вам не открыт"}), 403
                    # manage=True — правка Oktell; предикат — своя правка (правило
                    # ОП): раздел человеку открыт, а эту часть он только читает.
                    manage_check = manage if callable(manage) else access.can_manage_settings
                    if manage and not manage_check(requester):
                        return jsonify({"error": "Недостаточно прав"}), 403
                    return handler(requester_id, requester, *args, **kwargs)
                except Exception:
                    logging.exception("Ограничитель Перезвона: ошибка в %s", rule)
                    return jsonify({"error": "Внутренняя ошибка"}), 500
            return wrapper
        return decorator

    def requested_department(requester):
        """Отдел из ?department=, сверенный с открытыми человеку. → (код, ошибка).

        Без параметра — первая открытая часть (СЗоВ раньше ОП): так глава и СВ
        СЗоВ без единой правки фронта получают ровно прежние ответы, а глава и
        СВ ОП — свою часть. Чужая часть — 403, а не пустой список: адрес ручки
        известен, и подставленный ?department= не должен ничего показывать.
        """
        visible = access.visible_department_codes(requester)
        raw = access.normalize_department_code(request.args.get('department'))
        if not raw:
            if not visible:
                return None, (jsonify({"error": "Раздел вам не открыт"}), 403)
            return visible[0], None
        if raw not in access.SECTION_DEPARTMENT_CODES:
            return None, (jsonify({"error": "Неизвестный отдел"}), 400)
        if raw not in visible:
            return None, (jsonify({"error": "Раздел вам не открыт"}), 403)
        return raw, None

    def departments_payload(requester, code):
        """Переключатель отделов: только открытые части, в порядке показа."""
        visible = set(access.visible_department_codes(requester))
        return {
            "department": code,
            "departments": [{"code": dep_code, "name": name}
                            for dep_code, name in access.SECTION_DEPARTMENTS
                            if dep_code in visible],
        }

    def sees_phone_department(requester):
        """Вход в правку правила ОП — для тех, кому часть ОП вообще открыта.

        Глава СЗоВ получает «Раздел вам не открыт» (эта часть ему и правда не
        открыта), СВ ОП — «Недостаточно прав» (видит, но не правит).
        """
        return access.can_view_department(requester, access.PHONE_DEPARTMENT_CODE)

    def signed_download_url(release, filename=None):
        """Ссылка на файл в GCS. Отдаём её и агенту, и браузеру — качают они
        напрямую у Google, а не через наш единственный инстанс.

        filename задаёт имя, под которым файл сохранится у сотрудника. Имя
        должно читаться человеком: случайный хвост рядом с предупреждением
        Windows о неизвестном издателе выглядит как вирус.
        """
        if not release or not release.get('gcs_bucket') or not release.get('gcs_path'):
            return None
        factory = gcs_client_factory
        if factory is None:
            return None
        try:
            blob = factory().bucket(release['gcs_bucket']).blob(release['gcs_path'])
            extra = {}
            if filename:
                extra['response_disposition'] = f'attachment; filename="{filename}"'
            return blob.generate_signed_url(
                version="v4",
                expiration=timedelta(minutes=DOWNLOAD_URL_TTL_MINUTES),
                method="GET",
                **extra,
            )
        except Exception:
            logging.exception("Ограничитель Перезвона: не удалось подписать ссылку на файл")
            return None

    def check_violation(item, sip_number):
        """Сверить один присланный факт с историей Oktell.

        Недоступна история — статус «не проверено»: молча засчитывать нельзя,
        но и терять факт из-за недоступности прокси тоже неправильно.
        """
        if oktell_query is None:
            return verify.PENDING, 'сверка с Oktell не подключена'
        moment = verify._parse_time(item.get('at') or item.get('happened_at'))
        if not moment:
            return verify.PENDING, 'в присланном факте нет разбираемого времени'
        window = max(int(item.get('seconds') or 0), int(item.get('threshold_s') or 0), 60)
        try:
            rows = oktell_query(verify.build_history_sql(sip_number, moment, window))
        except Exception:
            logging.exception("Ограничитель Перезвона: история Oktell недоступна")
            return verify.PENDING, 'история Oktell в момент проверки недоступна'
        return verify.verdict(item, rows)

    # ── роуты агента ────────────────────────────────────────────────────────

    @agent_route('/config')
    def oktell_guard_agent_config():
        """Настройки для конкретного сотрудника: порог персональный, если задан.

        Здесь же уезжает учётка кабинета Oktell — та, что заводят в «Настройках
        SIP». Оператор её не вводит и не знает: он вошёл своей учёткой iCORE, а
        логин с паролем АТС подставляет агент. Отдаём ТОЛЬКО вошедшему: токен
        сборки один на всех и не говорит, кто за машиной, — отдавать по нему
        чужой пароль от АТС нельзя.
        """
        sip = (request.args.get('login') or request.args.get('sip') or '').strip()
        with db._get_cursor() as cursor:
            settings = queries.get_settings(cursor)
            personal = queries.personal_rule_by_sip(cursor, sip) if sip else None
            owner = agent_owner(cursor)
            cabinet = db.get_oktell_account(owner['user_id']) if owner else None
        payload = queries.agent_config_payload(settings, personal)
        payload['known_operator'] = bool(personal)
        # Пароль кабинета — единственное секретное в этом ответе, поэтому ключа
        # просто нет, когда учётку не завели: пустая пара выглядела бы как
        # «логин без пароля» и агент пытался бы войти ею.
        if cabinet and cabinet.get('cabinet_password'):
            payload['cabinet'] = {
                'login': cabinet.get('cabinet_login') or '',
                'password': cabinet.get('cabinet_password') or '',
            }
        return jsonify(payload)

    @agent_route('/news')
    def oktell_guard_agent_news():
        """Обязательное объявление, которое надо показать этому оператору.

        Берём его у раздела «Новости» тем же кодом, что и окно на сайте
        (news.queries), — вторая копия правил адресата разъехалась бы с первой,
        и агент показывал бы не тем.

        ТОЛЬКО обязательные и ТОЛЬКО отправленные в Oktell (канал объявления,
        решение владельца 18.09.2026). Необязательное — «к сведению», его
        человек прочитает в портале: снимать ради него оператора с линии и
        закрывать ему клиент АТС значило бы терять звонки на ровном месте. А
        объявление, отправленное в портал, здесь показывать нельзя тем более —
        человек подтвердил бы одну новость дважды, в двух окнах.

        Отметку «показали» ставим здесь же и ТОЛЬКО тому объявлению, которое
        отдаём: она же точка отсчёта задержки кнопки, и поставить её всей
        очереди значило бы написать «открыл» про то, чего человек не видел.
        """
        from news import photos as news_photos
        from news import queries as news_queries
        from news.schema import channel_ready as news_channel_ready
        from news.schema import limits_ready as news_limits_ready
        from news.schema import photos_ready as news_photos_ready
        from news.schema import plan_ready as news_plan_ready

        with db._get_cursor() as cursor:
            owner = agent_owner(cursor)
            if not owner:
                # Общий токен сборки не говорит, кто за машиной. Не ошибка:
                # агент просто не показывает ничего.
                return jsonify({"item": None, "known_operator": False})
            viewer = news_queries.load_viewer_context(cursor, owner['user_id'])
            if not viewer:
                return jsonify({"item": None, "known_operator": False})
            with_photos = _news_photos_ready(cursor, news_photos_ready)
            items = news_queries.pending_for_user(
                cursor, user_id=viewer['user_id'], otp_role=viewer['otp_role'],
                subjects=viewer['subjects'], with_photos=with_photos,
                with_quiz=True, with_pass=True,
                # Волна растяжки режет очередь и здесь: расписание одно на оба
                # окна, иначе объявление, отложенное для портала, вышло бы
                # поверх клиента АТС немедленно.
                with_plan=_news_plan_ready(cursor, news_plan_ready),
                # Готовность колонки спрашиваем ОДИН раз на процесс: агентов
                # полсотни, и каждый ходит сюда по таймеру. Нет колонки —
                # канала нет, и агент работает как до этой задачи.
                channel=('oktell' if _news_channel_ready(cursor, news_channel_ready)
                         else None))
            mandatory = [item for item in items if item.get('is_mandatory')]
            if not mandatory:
                return jsonify({"item": None, "known_operator": True})
            item = mandatory[0]
            news_queries.mark_shown(cursor, news_ids=[item['id']], user_id=viewer['user_id'])
            # Сколько отведено на чтение и на тест и сколько уже потрачено.
            # Потраченное нужно окну, чтобы продолжить счёт, а не начать заново:
            # окно пересоздаётся при каждом показе. ПОСЛЕ mark_shown — у только
            # что показанного объявления строка отметки уже есть.
            if _news_limits_ready(cursor, news_limits_ready):
                item.update(news_queries.agent_time_state(
                    cursor, news_id=item['id'], user_id=viewer['user_id']))
        # Кадры подписываем ЗДЕСЬ и отдаём вместе с объявлением. Раньше их не
        # было вовсе: окно рисовалось внутри страницы АТС, и подписанная на час
        # ссылка могла протухнуть до показа. Теперь у объявления своё окно, и
        # показывается оно сразу за этим запросом — час ссылке заведомо хватает.
        if with_photos:
            item['photos'] = news_photos.sign_urls({'client': gcs_client_factory},
                                                   item.get('photos') or [])
        else:
            item['photos'] = []
        return jsonify({"item": item, "known_operator": True})

    @agent_route('/news/<int:news_id>/state')
    def oktell_guard_agent_news_state(news_id):
        """Держит ли ещё объявление этого оператора (ТЗ #300, п.16).

        Окно поверх клиента АТС, пока открыто, сервер иначе не спрашивает: снятое
        с показа по ошибке объявление висело бы у оператора до конца смены, а
        сам он оставался бы вне линии. Агент зовёт эту ручку, пока окно открыто,
        и, получив «нет», закрывает его и возвращает человека на линию.

        Ответ — тем же периметром, что у подтверждения (опубликовано, адресовано,
        волна наступила, ещё не подтверждено), и БЕЗ побочных действий: /news
        ставит отметку «показали», а здесь её ставить не за что.
        """
        from news import queries as news_queries
        from news.schema import plan_ready as news_plan_ready

        with db._get_cursor() as cursor:
            owner = agent_owner(cursor)
            if not owner:
                return jsonify({"error": "Агент не опознан"}), 403
            viewer = news_queries.load_viewer_context(cursor, owner['user_id'])
            if not viewer:
                return jsonify({"error": "Сотрудник не найден"}), 404
            required = news_queries.news_still_required(
                cursor, news_id=news_id, user_id=viewer['user_id'],
                otp_role=viewer['otp_role'], subjects=viewer['subjects'],
                with_plan=_news_plan_ready(cursor, news_plan_ready))
        return jsonify({"required": bool(required)})

    @agent_route('/news/<int:news_id>/progress', methods=('POST',))
    def oktell_guard_agent_news_progress(news_id):
        """Сколько оператор уже провёл в окне на чтении и на тесте.

        Агент шлёт замер, пока окно открыто и у объявления есть лимит, — тем же
        шагом, что проверку /state. Без этой ручки время узнавалось бы только
        при нажатии «Подтвердить», и тот, кто сидит в окне час и не жмёт ничего,
        в журнале превышением не значился бы вовсе, — а ради него лимит и заведён.

        Пишет только в СВОЮ отметку и только в существующую
        (queries.record_time_spent): чужую новость этим не «прочитать».
        """
        from news import access as news_access
        from news import queries as news_queries
        from news.schema import limits_ready as news_limits_ready

        payload = request.get_json(silent=True) or {}
        with db._get_cursor() as cursor:
            owner = agent_owner(cursor)
            if not owner:
                return jsonify({"error": "Агент не опознан"}), 403
            if not _news_limits_ready(cursor, news_limits_ready):
                return jsonify({"ok": False})
            news_queries.record_time_spent(
                cursor, news_id=news_id, user_id=owner['user_id'],
                read_seconds=news_access.clean_spent(payload.get('read_seconds')),
                quiz_seconds=news_access.clean_spent(payload.get('quiz_seconds')))
        return jsonify({"ok": True})

    @agent_route('/news/<int:news_id>/read', methods=('POST',))
    def oktell_guard_agent_news_read(news_id):
        """«Ознакомлен» из окна агента. Решает всё тот же сервер, что и на сайте.

        Выдержку кнопки, верность ответов и право подтверждать именно это
        объявление проверяет news.queries.confirm_read — та же функция, что и у
        портала. Своей проверки здесь нет намеренно: две копии правила
        разъезжаются, а это правило про документооборот.
        """
        from news import access as news_access
        from news import queries as news_queries
        from news.schema import attempts_ready as news_attempts_ready
        from news.schema import limits_ready as news_limits_ready
        from news.schema import plan_ready as news_plan_ready

        payload = request.get_json(silent=True) or {}
        with db._get_cursor() as cursor:
            owner = agent_owner(cursor)
            if not owner:
                return jsonify({"error": "Агент не опознан"}), 403
            viewer = news_queries.load_viewer_context(cursor, owner['user_id'])
            if not viewer:
                return jsonify({"error": "Сотрудник не найден"}), 404
            # Замер времени — ДО проверки ответов: неверная попытка тоже время,
            # и именно по ней видно, кто сидит в тесте, а не проходит его.
            if _news_limits_ready(cursor, news_limits_ready):
                news_queries.record_time_spent(
                    cursor, news_id=news_id, user_id=viewer['user_id'],
                    read_seconds=news_access.clean_spent(payload.get('read_seconds')),
                    quiz_seconds=news_access.clean_spent(payload.get('quiz_seconds')))
            status, detail = news_queries.confirm_read(
                cursor, news_id=news_id, user_id=viewer['user_id'],
                otp_role=viewer['otp_role'], subjects=viewer['subjects'],
                answers=payload.get('answers'), with_quiz=True, with_pass=True,
                # Порог теста и граница волны — те же, что у портала: правило
                # про документооборот, и двух копий у него быть не должно.
                with_plan=_news_plan_ready(cursor, news_plan_ready),
                with_attempts=_news_attempts_ready(cursor, news_attempts_ready))
        if status == 'not_found':
            return jsonify({"error": "Новость не найдена"}), 404
        if status == 'too_early':
            return jsonify({"error": "Кнопка станет активной чуть позже",
                            "code": "NEWS_TOO_EARLY", "remaining_seconds": detail}), 409
        if status == 'quiz_wrong':
            # Какие именно вопросы неверны, НЕ отдаём (решение владельца
            # 21.09.2026). Подсветка превращает тест в перебор: человек меняет
            # помеченный ответ, жмёт снова — и подбирает верный, ни разу не
            # вернувшись к тексту. Ради этого возврата тест и заведён. Список
            # ошибок не уходит даже в ответ: то, чего нет в сети, нельзя
            # подсмотреть и в консоли.
            return jsonify({"error": "Есть неверные ответы — перечитайте новость",
                            "code": "NEWS_QUIZ_WRONG"}), 409
        if status == 'trainer_pending':
            return jsonify({"error": "Сначала пройдите тренажёр",
                            "code": "NEWS_TRAINER_PENDING"}), 409
        return jsonify({"status": "ok"})

    @agent_route('/version', public=True)
    def oktell_guard_agent_version():
        with db._get_cursor() as cursor:
            release = queries.current_release(cursor)
        if not release:
            return jsonify({"version": "", "url": "", "sha256": ""})
        return jsonify({
            "version": release['version'],
            "sha256": release['sha256'],
            "size": release['size_bytes'],
            "url": signed_download_url(release) or "",
        })

    @agent_route('/heartbeat', methods=('POST',))
    def oktell_guard_agent_heartbeat():
        data = request.get_json(silent=True) or {}
        browser = data.get('browser') or {}
        rule = data.get('rule') or {}
        sip = str(data.get('operator_login') or '').strip()
        # rule_alive намеренно трёхзначен: True — правило считает, False — оно
        # в окне есть, но кадры до него не доходят (или выключено), None —
        # спросить было не у кого. Старые агенты поля не шлют и остаются None:
        # сводить их к False нельзя, иначе раздел покажет поломку там, где её нет.
        alive = rule.get('alive')
        with db._get_cursor() as cursor:
            personal = queries.personal_rule_by_sip(cursor, sip) if sip else None
            queries.upsert_agent(cursor, {
                'agent_id': str(data.get('agent_id') or '')[:160] or 'unknown',
                'user_id': (personal or {}).get('user_id'),
                'sip_number': sip[:64],
                'hostname': str(data.get('hostname') or '')[:128],
                'windows_user': str(data.get('windows_user') or '')[:128],
                'agent_version': str(data.get('version') or '')[:32],
                'managed_window': bool(browser.get('managed_window')),
                'session_present': bool(browser.get('session_present')),
                'unmanaged_count': len(data.get('unmanaged_windows') or []),
                'rule_alive': None if alive is None else bool(alive),
                'rule_sockets': int(rule.get('sockets') or 0),
                'rule_seconds': int(rule.get('seconds') or 0),
                'rule_version': str(rule.get('version') or '')[:64],
            })
            # Пометка «в этот день человек работал в Oktell через наше
            # приложение». Пока это только отметка в разделе; засчитывать по
            # ней смену — отдельное решение на будущее.
            if browser.get('managed_window') and browser.get('session_present'):
                queries.mark_managed_day(cursor, (personal or {}).get('user_id'))
            settings = queries.get_settings(cursor)
        note_phone_logout(data.get('agent_id'), data.get('last_command'))
        return jsonify({"ok": True, "poll_interval_s": int(settings.get('heartbeat_interval_s') or 60),
                        "report_every_s": queries.HEARTBEAT_REPORT_EVERY_S})

    def reporter_by_header():
        """Кто прислал факт — вошедший в программе. Не вошёл — отправитель
        неизвестен, и это видно в отчёте, а не подменяется догадкой."""
        with db._get_cursor() as cursor:
            return agent_owner(cursor)

    @agent_route('/violations', methods=('POST',))
    def oktell_guard_agent_violations():
        """Факты выбросов пачкой. Повтор той же записи игнорируется по client_key:
        агент переотправляет при обрыве связи, а в отчёте это один выброс."""
        data = request.get_json(silent=True) or {}
        items = data.get('violations') or []
        sip = str(data.get('operator_login') or '').strip()
        saved = 0
        rejected = 0
        reporter = reporter_by_header()
        with db._get_cursor() as cursor:
            personal = queries.personal_rule_by_sip(cursor, sip) if sip else None
            for item in items[:50]:
                status, note = check_violation(item, str(item.get('login') or sip))
                # Отправитель и субъект могут не совпадать законно: на одной
                # машине посменно работают разные операторы, а агента скачивал
                # кто-то один. Поэтому это не отказ, а пометка — достоверность
                # всё равно решает сверка с историей Oktell.
                if reporter and reporter.get('sip_number') and sip and reporter['sip_number'] != sip:
                    note = f"{note}; агент принадлежит {reporter['name']}, факт про номер {sip}"
                created = queries.record_violation(cursor, {
                    'user_id': (personal or {}).get('user_id'),
                    'sip_number': str(item.get('login') or sip)[:64],
                    # Время приводим к местному ЗДЕСЬ: браузер шлёт его по
                    # Гринвичу, и без перевода запись ложилась в базу на пять
                    # часов раньше — отчёт врал, а сверка ничего не находила.
                    'happened_at': verify._parse_time(item.get('at')),
                    'seconds': int(item.get('seconds') or 0),
                    'threshold_s': int(item.get('threshold_s') or 0),
                    'reason': str(item.get('reason') or 'recall_timeout')[:64],
                    'hostname': str(data.get('hostname') or '')[:128],
                    'windows_user': str(data.get('windows_user') or '')[:128],
                    'agent_version': str(data.get('version') or '')[:32],
                    'dry_run': bool(item.get('dry_run') or data.get('dry_run')),
                    'client_key': str(item.get('key') or '')[:128],
                    'verified': status,
                    'verified_note': note,
                    'reported_by': (reporter or {}).get('user_id'),
                })
                saved += 1 if created else 0
                if status == verify.REJECTED:
                    rejected += 1
        return jsonify({"ok": True, "saved": saved, "received": len(items), "rejected": rejected})

    # ── роуты раздела ───────────────────────────────────────────────────────

    @section_route('/settings')
    def oktell_guard_settings_get(requester_id, requester):
        department, error = requested_department(requester)
        if error:
            return error
        if department == access.PHONE_DEPARTMENT_CODE:
            # Часть ОП: только правило автоофлайна. Ничего из Oktell (адрес,
            # пин сертификата, версия агента) сюда не уезжает.
            with db._get_cursor() as cursor:
                phone_settings = queries.get_phone_settings(cursor, department)
            return jsonify(dict(
                departments_payload(requester, department),
                phone_settings=phone_settings,
                can_manage=access.can_manage_phone_settings(requester),
                group_labels={key: phone.STATUS_GROUP_LABELS[key] for key in phone.SALES_STATUS_GROUPS},
                idle_groups=list(phone.IDLE_OFFLINE_GROUPS),
            ))
        with db._get_cursor() as cursor:
            settings = queries.get_settings(cursor)
            release = queries.current_release(cursor)
        return jsonify(dict(departments_payload(requester, department), **{
            "settings": settings,
            "release": release and {
                "version": release['version'],
                "sha256": release['sha256'],
                "size": release['size_bytes'],
                "uploaded_at": release['uploaded_at'],
                "notes": release['notes'],
            },
            "can_manage": access.can_manage_settings(requester),
        }))

    @section_route('/settings', methods=('PUT', 'POST'), manage=True)
    def oktell_guard_settings_save(requester_id, requester):
        # Это настройки Oktell. Правило ОП сохраняется своей ручкой
        # (/phone/settings): ?department=op здесь молча переписал бы порог
        # «Перезвона» всем агентам СЗоВ.
        if access.normalize_department_code(request.args.get('department')) not in (
                '', access.SECTION_DEPARTMENT_CODE):
            return jsonify({"error": "Правило отдела продаж сохраняется отдельно"}), 400
        payload = request.get_json(silent=True) or {}
        with db._get_cursor() as cursor:
            settings = queries.save_settings(cursor, payload, updated_by=requester_id)
        return jsonify({"settings": settings})

    @section_route('/phone/settings', methods=('PUT', 'POST'), gate=sees_phone_department,
                   manage=access.can_manage_phone_settings)
    def oktell_guard_phone_settings_save(requester_id, requester):
        """Правило автоофлайна ОП: правят глава ОП и глобальные админы, СВ ОП
        только читает. Присланное накладывается на текущее (любой набор полей
        из enabled, threshold_s, warn_before_s, groups) и нормализуется.
        Непригодное значение — 400 с причиной: молча сохранить вместо него
        значение по умолчанию значило бы включить выбросы, которых не задавали."""
        department = access.normalize_department_code(request.args.get('department'))
        if department not in ('', access.PHONE_DEPARTMENT_CODE):
            return jsonify({"error": "Неизвестный отдел"}), 400
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            return jsonify({"error": "Ожидался объект с полями правила"}), 400
        try:
            with db._get_cursor() as cursor:
                phone_settings = queries.save_phone_settings(
                    cursor, access.PHONE_DEPARTMENT_CODE, payload, updated_by=requester_id)
        except phone.PhoneSettingsError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"phone_settings": phone_settings})

    @section_route('/phone/employees/bulk', methods=('POST',), gate=sees_phone_department,
                   manage=access.can_manage_phone_settings)
    def oktell_guard_phone_employees_bulk(requester_id, requester):
        """Личный срок простоя «Исхода» выбранным операторам ОП (владелец 14.12.2026).

        {"user_ids": [7, 8], "threshold_s": 60} — задать; "threshold_s": "default" —
        вернуть общий срок отдела. Правят те же, кто правит правило отдела (глава ОП и
        глобальные админы); СВ ОП только видит. Непригодный срок или список — 400 с
        причиной; люди не из ОП не пишутся и возвращаются в skipped. Телефон забирает
        срок вместе с настройками SIP — в течение 10 минут."""
        department = access.normalize_department_code(request.args.get('department'))
        if department not in ('', access.PHONE_DEPARTMENT_CODE):
            return jsonify({"error": "Неизвестный отдел"}), 400
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "Ожидался объект: сотрудники и срок"}), 400
        user_ids = payload.get('user_ids')
        if not isinstance(user_ids, list):
            return jsonify({"error": "Сотрудники — списком id"}), 400
        try:
            with db._get_cursor() as cursor:
                result = queries.set_phone_personal_thresholds(
                    cursor, user_ids, payload.get('threshold_s'),
                    updated_by=requester_id, department_code=access.PHONE_DEPARTMENT_CODE)
        except phone.PhoneSettingsError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"ok": True, "changed": len(result['changed']), "skipped": result['skipped']})

    @section_route('/employees')
    def oktell_guard_employees(requester_id, requester):
        department, error = requested_department(requester)
        if error:
            return error
        today = date.today()
        since = today - timedelta(days=30)
        if department == access.PHONE_DEPARTMENT_CODE:
            with db._get_cursor() as cursor:
                employees = queries.list_phone_employees(
                    cursor, department, since=since, as_of=today)
            return jsonify({"department": department, "employees": employees})
        scope = access.visible_department_code(requester)
        if scope == '':
            return jsonify({"department": department, "employees": []})
        with db._get_cursor() as cursor:
            employees = queries.list_employees(cursor, department_code=scope, since=since)
        return jsonify({"department": department, "employees": employees})

    @section_route('/employees/bulk', methods=('POST',), manage=True)
    def oktell_guard_employees_bulk(requester_id, requester):
        """Массовое изменение выделенных строк.

        threshold: число — задать, 'default' — сбросить к общему, отсутствует —
        не трогать. Три состояния, потому что «не трогать» и «сбросить» — разные
        намерения, и путать их нельзя: галочка «выключить» иначе обнуляла бы
        всем персональные пороги.
        """
        # Персональные пороги — это Oktell (oktell_guard_user_rules). Личный срок ОП
        # живёт в своей таблице и правится своей ручкой (/phone/employees/bulk): id
        # людей ОП здесь стали бы их «порогом Перезвона», если человека потом
        # переведут в СЗоВ.
        department = access.normalize_department_code(request.args.get('department'))
        if department == access.PHONE_DEPARTMENT_CODE:
            return jsonify({"error": "Личный срок отдела продаж сохраняется отдельно"}), 400
        if department not in ('', access.SECTION_DEPARTMENT_CODE):
            return jsonify({"error": "Неизвестный отдел"}), 400
        payload = request.get_json(silent=True) or {}
        with db._get_cursor() as cursor:
            changed = queries.bulk_set_rules(
                cursor,
                payload.get('user_ids'),
                threshold_s=payload.get('threshold', None),
                enabled=payload.get('enabled', None),
                updated_by=requester_id,
            )
        return jsonify({"ok": True, "changed": changed})

    @section_route('/report')
    def oktell_guard_report(requester_id, requester):
        department, error = requested_department(requester)
        if error:
            return error
        today = date.today()
        if department == access.PHONE_DEPARTMENT_CODE:
            # Даты разбираем здесь: мусор в ?from= должен быть 400, а не
            # ошибкой базы и 500.
            try:
                day_from = date.fromisoformat(request.args.get('from') or
                                              str(today - timedelta(days=13)))
                day_to = date.fromisoformat(request.args.get('to') or str(today))
            except ValueError:
                return jsonify({"error": "Даты — в виде ГГГГ-ММ-ДД"}), 400
            if day_from > day_to:
                day_from, day_to = day_to, day_from
            with db._get_cursor() as cursor:
                rows = queries.phone_report(cursor, day_from, day_to, department_code=department)
            return jsonify({"department": department, "rows": rows,
                            "from": str(day_from), "to": str(day_to),
                            "total": sum(int(row.get('kicks') or 0) for row in rows)})
        scope = access.visible_department_code(requester)
        if scope == '':
            return jsonify({"department": department, "rows": []})
        date_from = request.args.get('from') or str(today - timedelta(days=13))
        date_to = request.args.get('to') or str(today)
        with db._get_cursor() as cursor:
            rows = queries.report(cursor, date_from, date_to, department_code=scope)
            rejected = queries.rejected_count(cursor, date_from, date_to, department_code=scope)
            # Ждущие сверки показываем числом рядом с отчётом. Молчать про них
            # нельзя: в отчёт идёт только подтверждённое, и без этой цифры
            # настоящие выбросы выглядели бы как «выкидываний не было».
            pending = queries.pending_count(cursor, date_from, date_to, department_code=scope)
        return jsonify({"department": department, "rows": rows, "from": date_from, "to": date_to,
                        "rejected": rejected, "pending": pending})

    @section_route('/download', gate=access.can_download_agent)
    def oktell_guard_download(requester_id, requester):
        """«Скачать агента»: ссылка на один и тот же файл для всех.

        До 1.0.17 в ИМЯ файла уезжал личный токен: агент читал его при первом
        запуске, и так сервер знал, кто за машиной, ещё до входа в Oktell. Схема
        держалась на том, что каждый скачает файл себе. На деле файл ходил по
        рукам: из 26 живых машин токен носили 7, остальным нельзя было ни
        показать объявление, ни подставить учётку кабинета. Теперь человек
        называет себя сам — окном входа в программе, учёткой iCORE, как в iCORE
        Phone, — а файл снова один на всех.

        Ручка открыта КАЖДОМУ оператору СЗоВ (access.can_download_agent), а не
        только тем, кто видит раздел: с 07.09 по 22.09.2026 пункт «Скачать
        Oktell» стоял у них в меню, как «Скачать iCore Phone» у ОП и Тез КЦ.
        Пункт убран — агент ставится MSI через групповую политику, — сюда
        теперь ходит только кнопка «Скачать агента» в самом разделе. Круг не
        сужали: секретного тут ничего нет, сам файл и так отдаёт публичная
        /version, иначе не работало бы автообновление ни на одной машине.
        """
        with db._get_cursor() as cursor:
            release = queries.current_release(cursor)
            if not release:
                return jsonify({"error": "Версия агента ещё не загружена"}), 404
        filename = "Oktell-Perezvon-Setup.exe"
        url = signed_download_url(release, filename=filename)
        if not url:
            return jsonify({"error": "Ссылка на файл недоступна"}), 503
        return jsonify({
            "url": url,
            "filename": filename,
            "version": release['version'],
            "sha256": release['sha256'],
        })

    def publish_authorized() -> bool:
        expected = (os.getenv(PUBLISH_TOKEN_ENV) or "").strip()
        if not expected:
            return False
        if not token_is_strong(expected):
            logging.error(
                "%s слишком слаб (нужно от %d символов, латиница вперемешку с цифрами) — публикация выключена",
                PUBLISH_TOKEN_ENV, MIN_PUBLISH_TOKEN_LENGTH,
            )
            return False
        provided = (request.headers.get("X-Publish-Token") or "").strip()
        # Сравнение постоянного времени: обычное == отвечает тем быстрее, чем
        # раньше расходятся строки, и по этой разнице ключ подбирают посимвольно.
        return secrets.compare_digest(provided, expected)

    def store_release(upload, version, notes, uploaded_by=None, content=None):
        """Положить файл в GCS и отметить версию текущей."""
        bucket_name = release_bucket_name()
        if not bucket_name or gcs_client_factory is None:
            return {"error": "Хранилище файлов не настроено"}, 503
        if content is None:
            content = upload.read()
        if not content:
            return {"error": "Пустой файл"}, 400
        digest = hashlib.sha256(content).hexdigest()
        blob_path = f"{RELEASE_PREFIX}/OktellRecallGuard-{version}.exe"
        try:
            blob = gcs_client_factory().bucket(bucket_name).blob(blob_path)
            blob.upload_from_string(content, content_type='application/vnd.microsoft.portable-executable')
        except Exception:
            logging.exception("Ограничитель Перезвона: файл версии не загрузился в хранилище")
            return {"error": "Не удалось загрузить файл в хранилище"}, 502
        with db._get_cursor() as cursor:
            queries.add_release(
                cursor,
                version=version,
                filename=getattr(upload, 'filename', None) or 'OktellRecallGuard.exe',
                sha256=digest,
                size_bytes=len(content),
                gcs_bucket=bucket_name,
                gcs_path=blob_path,
                notes=notes,
                uploaded_by=uploaded_by,
            )
        return {"ok": True, "version": version, "sha256": digest, "size": len(content)}, 200

    @bp.route('/publish', methods=['POST', 'OPTIONS'], endpoint='oktell_guard_publish')
    def oktell_guard_publish():
        """Публикация версии самой сборкой — чтобы человеку не приходилось
        ничего загружать руками. Собрал exe — он сам уехал в хранилище, и
        агенты обновились по манифесту."""
        if request.method == "OPTIONS":
            return build_cors_preflight_response()

        remote_ip = (request.headers.get("X-Forwarded-For") or request.remote_addr or "").split(",")[0].strip()
        now = time.time()
        if publish_locked(remote_ip, now):
            logging.error("Публикация: адрес %s заблокирован после %d неудачных попыток",
                          remote_ip, PUBLISH_FAIL_LIMIT)
            return jsonify({"error": "Слишком много неудачных попыток, попробуйте позже"}), 429

        if not publish_authorized():
            failures = note_publish_failure(remote_ip, now)
            # Сам ключ в лог не попадает никогда — только факт и адрес.
            logging.error("Публикация: неверный ключ с адреса %s (попытка %d)", remote_ip, failures)
            return jsonify({"error": "Публикация не авторизована"}), 401

        upload = request.files.get("file")
        version = (request.form.get("version") or "").strip()
        notes = (request.form.get("notes") or "").strip()
        if not upload or not version:
            return jsonify({"error": "Нужны файл и номер версии"}), 400
        if not is_valid_version(version):
            return jsonify({"error": "Номер версии должен быть вида 1.2.3"}), 400

        content = upload.read()
        if not is_windows_executable(content):
            logging.error("Публикация: файл не является Windows-программой (адрес %s)", remote_ip)
            return jsonify({"error": "Это не Windows-программа"}), 400
        if not (MIN_RELEASE_BYTES <= len(content) <= MAX_RELEASE_BYTES):
            return jsonify({"error": "Неправдоподобный размер файла"}), 400

        expected_sha = (request.form.get("sha256") or "").strip().lower()
        actual_sha = hashlib.sha256(content).hexdigest()
        if expected_sha and not secrets.compare_digest(expected_sha, actual_sha):
            logging.error("Публикация: отпечаток не совпал с заявленным (адрес %s)", remote_ip)
            return jsonify({"error": "Отпечаток файла не совпал с заявленным"}), 400

        payload, status = store_release(upload, version, notes, content=content)
        if status == 200:
            logging.info("Публикация: версия %s выложена с адреса %s, отпечаток %s…",
                         version, remote_ip, actual_sha[:12])
        return jsonify(payload), status

    @section_route('/release', methods=('POST',), manage=True)
    def oktell_guard_release_upload(requester_id, requester):
        """Ручная загрузка версии — запасной путь, если публикация из сборки
        почему-то недоступна."""
        upload = request.files.get('file')
        version = (request.form.get('version') or '').strip()
        notes = (request.form.get('notes') or '').strip()
        if not upload or not version:
            return jsonify({"error": "Нужны файл и номер версии"}), 400
        payload, status = store_release(upload, version, notes, uploaded_by=requester_id)
        return jsonify(payload), status

    return bp
