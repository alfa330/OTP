# -*- coding: utf-8 -*-
"""HTTP-эндпоинты раздела «Воронка найма» (Flask Blueprint /api/hiring).

Blueprint собирается фабрикой и получает зависимости аргументами — bot_schedule2 сам подключает
модуль, обратный импорт был бы циклом (как у rental/ и twofa/). Соглашения портала: методы
включают OPTIONS и первым делом отдаётся preflight, авторизация — общий require_api_key,
ошибка — {"error": "...", "code": "..."}.

    GET    ''                               экран: права, справочники, состояние интеграций
    GET    /desk                             рабочий стол: план найма, задачи на сегодня, моя воронка, мотивация
    GET    /board                            канбан: колонки с порцией карточек и счётчиками; период from/to — по дате
                                             отклика, на все колонки; «Отклики» — по источникам (groups), expand —
                                             «Показать все»; «Приглашен в офис / на обучение» — по дням (days),
                                             office_/training_open|expand
    GET    /cards                            список по фильтрам (и по ids — для клика по цифре дашборда)
    POST   /cards                            отклик вручную
    GET    /cards/<id>                       карточка целиком (гасит уведомления по ней)
    PATCH  /cards/<id>                       поля карточки, источник (source_id)
    POST   /cards/<id>/take                  «Взять в работу»
    POST   /cards/<id>/touches               касание: звонок (исход можно не указывать — ждём телефонию), WhatsApp, комментарий
    PATCH  /cards/<id>/touches/<touch_id>    дописать касание: комментарий, следующий контакт, исход звонка без телефонии
    PUT    /cards/<id>/substage              подстатус: статус связи «В работе» (дозвон, переписка, недозвон), «Пришел» в офисе
    POST   /cards/<id>/interview             итог собеседования — в офисе или онлайн
    POST   /cards/<id>/move                  переход по этапам
    POST   /cards/<id>/reschedule            перенос даты визита в офис или обучения (и в другую группу) — с причиной; время
                                             собеседования онлайн
    POST   /cards/<id>/reassign              переназначить / вернуть в пул (руководитель)
    PUT    /cards/<id>/motivation            выплачено / отменено (руководитель рекрутинга)
    POST   /upload                           файл базы контактов (multipart: file, source_id)
    GET    /batches, /batches/<id>           партии загрузки
    GET    /reports/dashboard[/export]       итоговый дашборд (ТЗ 8.1), выгрузка
    GET    /reports/cards?key=               список карточек за цифрой дашборда
    GET    /reports/cards/export?day=&day_to= все карточки, поступившие за дни, — строкой на карточку (руководитель)
    GET    /reports/sources[/export|/cards]  по источникам: воронка этапов (взяты в работу → работают сейчас), конверсия,
                                             отказы и отсев с причинами за дни from–to, отбор sources (HR, 10.12.2026)
    GET    /reports/motivation[/export]      начисления месяца
    GET    /reports/day[/export|/cards]      отчёт за день (HR-3) и за период (day_to): воронка по каналам, по рекрутерам,
                                             эффективность
    PUT    /reports/day/note                 «Другая работа» за день — свой текст рекрутера
    GET    /notify, PUT /notify              «Уведомления» рекрутера (IC-373): по каким источникам откликов слать отбивку
                                             о новом отклике в Telegram, привязан ли Telegram, имя бота для ссылки
    …/people, /sources, /vacancies, /reasons, /plans, /integrations — настройки; у источника — цвет (каналы слиты
                                             с источниками 20.11.2026, своих ручек у каналов больше нет)
    PUT    /integrations/hh/settings         вакансии hh.kz: какие отслеживать и с какой вакансией iCORE
    POST   /integrations/hh/vacancies/<вакансия hh>/previous|clear   перенести отклики, пришедшие до включения / убрать из
                                             «Откликов» нетронутые карточки выключенной вакансии
    GET    /hh/base                          вкладка «База hh»: вакансии кабинета с поиском по базе резюме, мост
    GET    /hh/base/<вакансия hh>/resumes    найденные резюме вакансии по баллу ИИ (view=new|screened|taken|rejected)
    GET    /hh/base/resume/<id>[?refresh=1]  резюме целиком; refresh — мост перечитывает его на hh (рекрутер открыл)
    POST   /hh/base/resume/<id>/take|check   «Взять в работу» (контакты — щелчком на hh) / проверить контакты сейчас
    POST   /hh/base/resume/<id>/status       «Не подходит» без причины (вкладка до IC-5) / вернуть в список
    POST   /hh/base/resume/<id>/keep         «Вернуть в список» из «Отсеяно» — бот кандидата больше не отсеивает
    POST   /hh/base/resume/<id>/rate         оценка рекрутера «Подходит» / «Не подходит» с причиной (IC-5)
    GET    /hh/base/<вакансия hh>/stats      статистика отбора: релевантность, её ход, причины, уточнения бота (IC-5)
    PUT    /hh/search/<вакансия hh>          поиск по базе: тумблер, портрет сотрудника, ключевые слова (руководитель)
    PUT    /hh/search/<вакансия hh>/filters  фильтры поиска как на hh (рекрутер и руководитель; «отсев по баллу» —
                                             руководитель)
    POST   /hh/search/<вакансия hh>/reasons, PATCH …/reasons/<код>   свои причины «Не подходит» у вакансии, скрыть
                                             общую у неё (руководитель)
    POST   /hh/search/<вакансия hh>/keywords|run   «Подобрать с ИИ» / «Искать сейчас»
    POST   /hh/search/<вакансия hh>/learn|lessons/remove   уточнить критерии сейчас / убрать уточнение (руководитель)
    GET    /groups[?pick=1], POST /groups,   группы на обучение с вместимостью: тренер ведёт свои, руководитель —
    PATCH  /groups/<id>                      любые; pick — выбор при приглашении (действующие, свободные места)
    POST   /groups/<id>/transfer             перевести стажёра из журнала: забрать в эту группу или отдать в другую,
                                             со всеми отметками журнала (тренер группы и руководитель)
    GET    /groups/<id>/journal/search?q=    поиск стажёра из журнала по другим группам (ФИО, телефон, № кандидата)
    PUT    /groups/<id>/attestation          аттестация стажёра «Сдал / Не сдал» или снять (тренер группы и руководитель)
    PUT    /cards/<id>/attestation           «Сдал аттестацию» из карточки — та же отметка: тренер группы, закреплённый
                                             рекрутер, руководитель
    PUT    /cards/<id>/name                  ФИО стажёра: тренер его группы, закреплённый рекрутер, руководитель
    PUT    /cards/<id>/vacancy               вакансия стажёра — они же; отдел стажёрской учётки идёт за вакансией
    POST   /cards/<id>/account/delete        удалить (деактивировать) стажёрскую учётку: тренер группы и руководитель
    GET    /whatsapp, POST /whatsapp/command номер WhatsApp найма: состояние, QR, «Подключить / Возобновить / Отвязать»
    PUT    /whatsapp/settings                кто отвечает с телефона (его первый ответ берёт карточку в работу)
    GET    /cards/<id>/whatsapp              переписка карточки с номером найма
    GET    /wa/chats[/summary]               окно «Чаты»: список чатов (ждущие ответа сверху), счётчик для вкладки
    GET    /wa/chats/<key>/messages          лента чата, неотправленное, можно ли писать
    POST   /wa/chats/<key>/send              ответ кандидату (JSON или multipart с файлом) — в очередь шлюза
    POST   /wa/chats/<key>/handled           «Ответ не нужен»
    POST   /wa/outbox/<id>/retry, DELETE     «Повторить» / «Убрать» неотправленное
    …/wa/templates                           общие шаблоны ответов команды найма

Внешний вход откликов (Kaspi, таргет, любой интегратор) — отдельный Blueprint
/api/hiring/external/responses по ключу партнёра с областью «Отклики в воронку найма». Анкета по QR (IC-373) — отдельный
Blueprint /api/hiring/apply без входа: GET — задача на вычисление, POST — анкета (hiring/apply.py). Отклики hh.kz приносит мост
на шлюзе — POST /api/hiring/hh/agent/push по подписи шлюза (build_hiring_hh_agent_blueprint); задания поиска по базе
резюме он забирает длинным опросом POST /api/hiring/hh/agent/tasks.
"""

import logging
import os
import threading
import time
from datetime import datetime, timedelta
from decimal import Decimal
from functools import wraps
from urllib.parse import quote

from flask import Blueprint, Response, jsonify, request

from . import (access, apply, day_report, hh, hh_base, nl_routes, notices, queries, raw_export, reports, rules,
               source_report, wa_chat, wa_live)
from .nonlinear import NlError
from .service import HiringError

log = logging.getLogger(__name__)

EXTERNAL_MAX_ITEMS = 100
EXTERNAL_MAX_BODY = 256 * 1024
EXTERNAL_PER_MINUTE = 30


def _json(value):
    if isinstance(value, dict):
        return {key: _json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat(timespec='seconds')
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


def _bad(message, code, status=400):
    return jsonify({"error": message, "code": code}), status


def _int(value):
    if value is None or value == '' or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def bot_username_from_env():
    """Имя бота портала для ссылки «Открыть бота» — getMe по BOT_TOKEN, как в «Кодах 2FA». None — не узнали."""
    token = (os.environ.get('BOT_TOKEN') or '').strip()
    if not token:
        return None
    from twofa.telegram import BotApi   # лениво: клиент Bot API «Кодов 2FA» нужен только здесь
    return BotApi(token).username()


class BotName:
    """Имя бота с памятью: экран «Уведомлений» не ждёт Telegram на каждом открытии. Не узнали — спросим снова не раньше
    чем через 5 минут (как twofa.routes._BotName)."""

    RETRY_SECONDS = 300

    def __init__(self, fetch):
        self._fetch = fetch
        self._value = None
        self._tried_at = None
        self._lock = threading.Lock()

    def get(self):
        if self._value or (self._tried_at is not None and time.time() - self._tried_at < self.RETRY_SECONDS):
            return self._value
        with self._lock:
            if not self._value and (self._tried_at is None or time.time() - self._tried_at >= self.RETRY_SECONDS):
                self._tried_at = time.time()
                try:
                    self._value = (str(self._fetch() or '').strip().lstrip('@')) or None
                except Exception:  # noqa: BLE001 — нет имени: экран покажет подсказку без ссылки
                    self._value = None
        return self._value


def response_groups(cards, counts, sources):
    """«Отклики» по источникам (владелец 20.11.2026: «столбец Отклики разделить на каналы с названием и кол-вом»):
    только непустые, в порядке справочника источников; карточки без источника — последней группой. cards — порция
    колонки (уже наружу), counts — {source_id: сколько всего с учётом отборов и периода}, sources — справочник целиком:
    выключенный источник у карточек остаётся и группу свою держит. Карточки группы — номерами (card_ids): сами карточки
    лежат в колонке, второй их копией ответ доски вырос бы вдвое."""
    order = {row['id']: index for index, row in enumerate(sources)}
    by_id = {row['id']: row for row in sources}
    groups = []
    for source_id, total in counts.items():
        source = by_id.get(source_id) or {}
        groups.append({'source_id': source_id, 'name': source.get('name') or 'Без источника', 'color': source.get('color'),
                       'total': int(total), 'card_ids': [card['id'] for card in cards if card.get('source_id') == source_id]})
    groups.sort(key=lambda group: (group['source_id'] not in order, order.get(group['source_id'], 0), group['source_id'] or 0))
    return groups


def _source_ids_arg(value, limit=50):
    """«4,10,none» из строки запроса → ([4, 10], True): id источников (в пределах int4) и группа без источника."""
    tokens = [part.strip() for part in str(value or '').split(',')[:limit]]
    ids = [number for number in (_int(token) for token in tokens) if number and 0 < number < 2 ** 31]
    return ids, 'none' in tokens


def day_groups(cards, counts, today):
    """«Приглашен в офис» / «Приглашен на обучение» по дням (владелец 24.11.2026: «разбивку по датам приглашения начиная
    от сегодня… раскрыть и посмотреть людей, которые приглашены к этому дню»; «прошлые дни должны уходить вниз»): порядок —
    rules.day_order. cards — порция колонки (строки базы), counts — {день: сколько всего с учётом отборов}; карточки
    группы — номерами, как у групп «Откликов»."""
    return [{'day': day.isoformat() if day else None, 'total': int(counts[day]),
             'card_ids': [card['id'] for card in cards if rules.board_day(card) == day]}
            for day in rules.day_order(counts, today)]


def _days_arg(value, limit=100):
    """«2026-11-24,2026-11-25,none» из строки запроса → ([даты], True): дни колонки и группа без даты; неразборчивое
    отбрасывается."""
    tokens = [part.strip() for part in str(value or '').split(',')[:limit]]
    days = []
    for token in tokens:
        try:
            days.append(datetime.strptime(token, '%Y-%m-%d').date())
        except ValueError:
            continue
    return days, 'none' in tokens


# Параметры доски для дней колонок: раскрытые дни и дни, где нажали «Показать ещё».
DAY_ARGS = ((rules.INVITED_OFFICE, 'office_open', 'office_expand'),
            (rules.ONLINE_INTERVIEW, 'online_open', 'online_expand'),
            (rules.INVITED_TRAINING, 'training_open', 'training_expand'))
# Версия цепочки кнопок карточки, которую ведёт сервер: 2 — схема владельца 04.12.2026 (статус связи, «Собеседование онлайн»,
# «Пришел» → итог → обучение, «Не пришел» → «Не отвечает звонок/чат»); 3 — перевод на обучение спрашивает ФИО и дату
# рождения стажёра; 4 — обучение заканчивает «Сдал аттестацию», а «Вышел на линию» ставится с операторским аккаунтом (владелец
# 17.12.2026). Портал выходит раньше сервера и без этой отметки в мете раздела рисует прежние кнопки и окна.
FLOW_VERSION = 4
# Страница, открытая до выкладки шага цепочки, шлёт переход со старой отметкой flow (или без неё) и нужного поля не
# знает — к отказу добавляется просьба обновить её. Код отказа → (с какой версии страница поле знает, что в ней появится).
STALE_PAGE_HINTS = {
    'HIRING_NEED_RESULT': (2, 'в карточке появится поле итога'),
    'HIRING_NEED_TRAINEE_NAME': (3, 'в окне перевода появятся ФИО и дата рождения стажёра'),
    'HIRING_NO_OPERATOR': (4, 'в карточке появится эта кнопка'),
}


def public_card(card, ctx):
    """Карточка наружу: телефон только тому, кому положено (ТЗ 2)."""
    data = _json(dict(card))
    if not access.sees_phone(ctx, card):
        data['phone'] = None
        data['whatsapp'] = None
        data['phone_hidden'] = True
        # Дата рождения — личные данные того же круга, что и телефон; возраст из анкеты по QR — тоже (пометка «младше
        # 18» остаётся: по ней рекрутер решает, брать ли карточку).
        data['birth_date'] = None
        if isinstance(data.get('form_answers'), dict):
            data['form_answers'] = dict(data['form_answers'], age=None)
    else:
        data['phone_pretty'] = rules.pretty_phone(card.get('phone'))
        data['whatsapp_link'] = rules.whatsapp_link(card.get('whatsapp') or card.get('phone'))
    data['no_answer_suggest'] = (card.get('stage') == rules.IN_WORK
                                 and int(card.get('no_answer_streak') or 0) >= rules.NO_ANSWER_SUGGEST_AFTER)
    # Из пула путь один — «Взять в работу» (отдельная кнопка и ручка /take), поэтому целей перехода у
    # карточки пула нет: иначе интерфейс рисовал бы второй путь в «В работе» мимо закрепления. «Вышел на линию» — цель, только
    # когда операторский аккаунт уже есть (has_operator выясняет карточка целиком, в списках его нет).
    data['targets'] = [] if card.get('stage') in rules.POOL_STAGES else [
        target for target in rules.TARGETS_FROM.get(card.get('stage'), ())
        if card.get('has_operator') or not rules.TRANSITIONS[(card['stage'], target)].get('operator')]
    return data


def build_hiring_blueprint(*, db, require_api_key, build_cors_preflight_response, resolve_requester, service,
                           dial_list=None, listen_connect=None, stream_limit=20, base_stream_limit=20, hr_service=None,
                           bot_username=None):
    """hr_service — сервис HR-процесса (hr_process/service.py) или None: вкладка «Заявки» (заявки на найм,
    согласование, месячная задача из заявок) и её ручки /requests… живут в этом же Blueprint.
    dial_list — () -> сервис раздела «Удаленный КЦ» (dial_list.service.DialListService) или None.
    Через него руководитель рекрутинга сажает рекрутера на линию Binotel прямо из настроек воронки,
    чтобы отклики прозванивались из iCore Phone (владелец 30.10.2026). Без него линии недоступны.
    listen_connect — () -> отдельное соединение с базой для слушателя тычков окна «Чаты» и вкладки «База hh»
    (hiring/wa_live.py), stream_limit / base_stream_limit — сколько окон «Чатов» / вкладок «Базы hh» держат живой канал
    одновременно; без listen_connect оба живут на опросе.
    bot_username — () -> имя бота портала для ссылки «Открыть бота» в «Уведомлениях»; по умолчанию getMe по BOT_TOKEN."""
    bp = Blueprint('hiring', __name__, url_prefix='/api/hiring')
    bot_name = BotName(bot_username or bot_username_from_env)

    def _dial_list():
        try:
            return dial_list() if callable(dial_list) else dial_list
        except Exception:  # noqa: BLE001
            return None

    def hiring_route(rule, methods=('GET',), nonlinear=False):
        """nonlinear — ручка вкладки «Нелинейные вакансии» (и экран раздела): к ней пускают и того, кому вкладку открыли
        HRD или суперадмин, без других ролей воронки (access.can_nonlinear). К остальным ручкам такого человека не
        пускают."""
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
                        return jsonify({"error": message}), status
                    ctx = service.context(requester_id)
                    if not ctx:
                        return jsonify({"error": "Пользователь не найден"}), 404
                    # После пилота заявок раздел открыт и участнику заявок без ролей воронки (вкладка «Заявки»).
                    opened = access.can_open_section(ctx) or (hr_service is not None and hr_service.opens_section(ctx))
                    if not opened and not (nonlinear and access.can_nonlinear(ctx)):
                        return _bad('Раздел «Воронка найма» вам не открыт', 'HIRING_SECTION_CLOSED', 403)
                    return handler(*args, ctx=ctx, **kwargs)
                except HiringError as exc:
                    return _bad(exc.message, exc.code, exc.status)
                except NlError as exc:
                    return jsonify({"error": exc.message, "code": exc.code, "fields": exc.fields}), exc.status
                except Exception as exc:  # noqa: BLE001
                    log.exception('hiring: ошибка в %s', rule)
                    return jsonify({"error": "Внутренняя ошибка раздела «Воронка найма»",
                                    "detail": type(exc).__name__}), 500

            return wrapper

        return decorator

    def _manage_only(ctx):
        if not access.can_manage(ctx):
            raise HiringError('HIRING_FORBIDDEN', 'Настройки ведёт руководитель рекрутинга', 403)

    def _body():
        return request.get_json(silent=True) or {}

    def _dictionaries(cursor, ctx):
        caps = access.capabilities(ctx)
        return {
            'sources': _json(queries.list_sources(cursor, active_only=not caps['manage'])),
            'vacancies': _json(queries.list_vacancies(cursor, active_only=not caps['manage'])),
            'reasons': _json(queries.list_reasons(cursor, active_only=not caps['manage'])),
            'groups': _json(queries.list_groups(cursor, active_only=not caps['manage'])),
            'recruiters': _json(queries.recruiters_with_cards(cursor)),
            'cities': queries.distinct_cities(cursor),
            'departments': _json(queries.departments(cursor)) if caps['manage'] else [],
        }

    # ─── Экран ───────────────────────────────────────────────────────────────

    def _with_requests_caps(caps, ctx):
        """Вкладка «Заявки» (HR-процесс): права и сколько заявок ждут человека. Сбой HR-процесса воронку не роняет."""
        if hr_service is None:
            return caps
        try:
            hr_caps = hr_service.capabilities(ctx)
            caps.update(hr_caps)
            caps['requests_waiting'] = hr_service.waiting_count(ctx) if hr_caps.get('requests') else 0
        except Exception:  # noqa: BLE001
            log.exception('hiring: права вкладки «Заявки» не посчитаны')
        return caps

    @hiring_route('', nonlinear=True)
    def hiring_screen(ctx):
        caps = _with_requests_caps(access.capabilities(ctx), ctx)
        with db._get_cursor() as cursor:
            payload = {
                'capabilities': caps,
                'me': {'id': ctx['user_id'], 'name': ctx['name'], 'scope_label': access.scope_label(ctx)},
                'dictionaries': _dictionaries(cursor, ctx),
                'meta': {
                    'stages': [{'code': code, 'label': label} for code, label in rules.STAGES],
                    'substages': {stage: [{'code': code, 'label': label} for code, label in items]
                                  for stage, items in rules.SUBSTAGES.items()},
                    'call_results': [{'code': code, 'label': label} for code, label in rules.CALL_RESULTS],
                    'targets': rules.TARGETS_FROM,
                    'stage_dates': [{'code': code, 'label': label} for code, label in reports.STAGE_DATE_OPTIONS],
                    'shifts_to_hire': rules.SHIFTS_TO_HIRE,
                    'shifts_for_trainer': rules.SHIFTS_FOR_TRAINER,
                    'idle_days': rules.IDLE_RETURN_DAYS,
                    'grant_kinds': [{'code': code, 'label': rules.GRANT_LABELS[code]} for code in rules.GRANT_KINDS],
                    'reason_kinds': [{'code': code, 'label': rules.REASON_KIND_LABELS[code]} for code in rules.REASON_KINDS],
                    'reschedule_reasons': [{'code': code, 'label': label, 'needs_comment': code in rules.RESCHEDULE_NEEDS_COMMENT}
                                           for code, label in rules.RESCHEDULE_REASONS],
                    'motivation_labels': rules.MOTIVATION_LABELS,
                    'flow': FLOW_VERSION,
                    # Журнал группы у тренера: дни обучения и присутствие (портал без этой отметки открывает по
                    # нажатию на группу её настройки, как раньше).
                    'journal': True,
                    # Сервер заводит стажёрские учётки при переводе на обучение.
                    'accounts': service.has_accounts(),
                    # Дата рождения стажёра в окне перевода необязательна (владелец 07.12.2026): портал без этой отметки
                    # спрашивает её обязательно — прежний сервер без даты перевод не пропустил бы.
                    'birth_date_optional': True,
                    # ФИО стажёра меняет и тренер его группы (07.12.2026): в карточке у тренера — «Изменить ФИО».
                    'trainee_rename': True,
                    # Вакансию стажёра меняет и тренер его группы (17.12.2026): в карточке — «Сменить» у вакансии.
                    'trainee_vacancy': True,
                    # «Перенести обучение» переводит и в другую группу (владелец 05.12.2026): портал без этой отметки
                    # переносит только дату в прежней группе, как раньше.
                    'reschedule_group': True,
                    # «Отчёты → Источники» (HR, 10.12.2026): страница без этой отметки вида не рисует.
                    'reports_sources': True,
                    'no_response_hours': rules.NO_RESPONSE_HOURS,
                },
                'integrations': _json(queries.list_integrations(cursor)) if caps['manage'] else [],
                'server_time': rules.now_almaty().isoformat(timespec='seconds'),
            }
        return jsonify(payload)

    # ─── Рабочий стол ────────────────────────────────────────────────────────

    @hiring_route('/desk')
    def hiring_desk(ctx):
        caps = access.capabilities(ctx)
        now = rules.now_almaty()
        month = str(request.args.get('month') or rules.month_of(now))
        try:
            month_start, month_end = rules.month_bounds(month)
        except (TypeError, ValueError):
            month = rules.month_of(now)
            month_start, month_end = rules.month_bounds(month)
        recruiter_id = _int(request.args.get('recruiter_id')) if caps['lead'] else ctx['user_id']
        if not caps['lead']:
            recruiter_id = ctx['user_id']
        today = datetime(now.year, now.month, now.day)
        # Фильтры рабочего стола (ТЗ 3): вакансия, город, источник, этап — на задачи и воронку.
        desk_filters = {
            'vacancy_id': _int(request.args.get('vacancy_id')), 'city': request.args.get('city') or None,
            'source_id': _int(request.args.get('source_id')),
            'stage': request.args.get('stage') if request.args.get('stage') in rules.STAGE_CODES else None,
        }
        with db._get_cursor() as cursor:
            plans = queries.list_plans(cursor, month_start.date(), recruiter_id=recruiter_id)
            facts = queries.plan_facts(cursor, month_start, month_end)
            for plan in plans:
                if desk_filters['vacancy_id'] and plan['vacancy_id'] and plan['vacancy_id'] != desk_filters['vacancy_id']:
                    plan['hidden'] = True
                plan['fact'] = sum(1 for fact in facts
                                   if (not plan['vacancy_id'] or fact['vacancy_id'] == plan['vacancy_id'])
                                   and (not plan['department_id'] or fact['department_id'] == plan['department_id'])
                                   and (not plan['recruiter_id'] or fact['recruiter_id'] == plan['recruiter_id']))
                plan['remaining'] = max(0.0, float(plan['plan_fte'] or 0) - plan['fact'])
                plan['overdue'] = bool(plan['planned_date'] and plan['planned_date'] < today.date() and plan['remaining'] > 0)
            # Месячная задача из заявок (HR-процесс): статус и структура; отменённая на столе не стоит.
            plans = [plan for plan in _plans_with_process(cursor, plans)
                     if not plan.get('hidden') and plan.get('status') != 'cancelled']
            for plan in plans:
                # ФТ-47: FTE, закрытые внутренним ресурсом или бывшим сотрудником, — тоже факт задачи.
                if plan.get('internal_closed'):
                    plan['fact'] += int(plan['internal_closed'])
                    plan['remaining'] = max(0.0, float(plan['plan_fte'] or 0) - plan['fact'])
                    plan['overdue'] = bool(plan['planned_date'] and plan['planned_date'] < today.date()
                                           and plan['remaining'] > 0)
                if plan.get('status') in ('paused', 'closed'):
                    plan['overdue'] = False
            tasks = queries.desk_tasks(cursor, recruiter_id or ctx['user_id'], today, today + timedelta(days=1), desk_filters)
            # Приглашённые на обучение, кого тренер отметил «Не был» в журнале группы и кто так и не пришёл.
            absent = queries.training_absent_cards(cursor, recruiter_id or ctx['user_id'], desk_filters)
            funnel_counts = queries.stage_counts_for_recruiter(cursor, recruiter_id, month_start, month_end, desk_filters)
            motivation = queries.motivation_list(cursor, month_start, month_end, recruiter_id=recruiter_id)
        funnel = []
        previous = None
        base = funnel_counts.get(rules.IN_WORK, 0)
        for stage in rules.FUNNEL_STAGES:
            count = int(funnel_counts.get(stage, 0))
            before = rules.funnel_previous_count(stage, previous, funnel_counts)
            funnel.append({'stage': stage, 'label': rules.FUNNEL_LABELS[stage], 'count': count,
                           'from_previous': 100.0 if previous is None and count else rules.through_rate(count, before),
                           'through': rules.through_rate(count, base)})
            previous = count
        grouped = {'today': [], 'overdue': [], 'office': [], 'online': [], 'retry': [], 'absent': absent}
        absent_ids = {card['id'] for card in absent}
        for card in tasks:
            if card['id'] in absent_ids:
                continue
            next_at = card.get('next_contact_at')
            if card['stage'] == rules.INVITED_OFFICE and card.get('office_visit_at') and today <= card['office_visit_at'] < today + timedelta(days=1):
                grouped['office'].append(card)
            elif card['stage'] == rules.ONLINE_INTERVIEW and card.get('online_at') and today <= card['online_at'] < today + timedelta(days=1):
                grouped['online'].append(card)
            elif next_at and next_at < today:
                grouped['overdue'].append(card)
            elif next_at and today <= next_at < today + timedelta(days=1):
                grouped['today'].append(card)
            else:
                grouped['retry'].append(card)
        return jsonify({
            'month': month,
            'recruiter_id': recruiter_id,
            'plans': _json(plans),
            'tasks': {key: [public_card(card, ctx) for card in items] for key, items in grouped.items()},
            'funnel': funnel,
            'motivation': {
                'counted': sum(1 for row in motivation if row['status'] in (rules.MOTIVATION_COUNTED, rules.MOTIVATION_PAID)),
                'pending': sum(1 for row in motivation if row['status'] == rules.MOTIVATION_PENDING),
                'items': _json(motivation),
            },
        })

    # ─── Доска и списки ──────────────────────────────────────────────────────

    def _filters_from_args(ctx):
        args = request.args
        caps = access.capabilities(ctx)
        filters = {
            'vacancy_id': _int(args.get('vacancy_id')), 'city': args.get('city') or None,
            'source_id': _int(args.get('source_id')), 'recruiter_id': _int(args.get('recruiter_id')),
            'stage': args.get('stage') or None, 'query': args.get('q') or None,
        }
        # «Мои и пул» осмысленно только рекрутеру: тренеру и руководителю отдела такой отбор
        # пересёкся бы с их кругом (группы, отдел) в пустоту.
        if args.get('mine') in ('1', 'true') and caps['recruiter']:
            filters['mine_user_id'] = ctx['user_id']
        # Удалённый рекрутер телефонов в пуле не видит — и искать по цифрам телефона может только
        # среди своих карточек, иначе поиск отвечал бы «есть/нет» о скрытом номере.
        if caps['remote']:
            filters['phone_scope_user_id'] = ctx['user_id']
        if args.get('from'):
            try:
                filters['from'] = datetime.fromisoformat(str(args.get('from'))[:10])
            except ValueError:
                pass
        if args.get('to'):
            try:
                filters['to'] = datetime.fromisoformat(str(args.get('to'))[:10]) + timedelta(days=1)
            except ValueError:
                pass
        # Чем период режет колонки после «Откликов» — выбор у дат (владелец 07.12.2026): по дню взятия (по умолчанию) или
        # по дню отклика.
        filters['period_by'] = rules.period_basis(args.get('period_by'))
        return filters

    @hiring_route('/board')
    def hiring_board(ctx):
        caps = access.capabilities(ctx)
        # Период (from / to, по дате отклика, «по» — включительно) — среди отборов и режет все колонки (владелец 24.11.2026:
        # «сделать пикер периода общим на все столбцы»; до этого он был только у «Откликов»).
        filters = _filters_from_args(ctx)
        expand = _source_ids_arg(request.args.get('expand'))[0]
        # Группы «Откликов» свёрнуты, пока их не раскрыли (решение владельца 20.11.2026): open — раскрытые, карточки
        # приходят только им. Без open — всем группам (старая страница во время выкладки).
        opened = _source_ids_arg(request.args.get('open')) if 'open' in request.args else None
        # «Приглашен в офис / на обучение» по дням (владелец 24.11.2026) — свёрнуты так же: карточки только раскрытым дням.
        # Без office_open / training_open — всем дням (старая страница во время выкладки).
        days_open = ({stage: _days_arg(request.args.get(open_arg)) for stage, open_arg, _more in DAY_ARGS}
                     if any(open_arg in request.args for _stage, open_arg, _more in DAY_ARGS) else None)
        expand_days = {stage: _days_arg(request.args.get(more_arg))[0] for stage, _open, more_arg in DAY_ARGS}
        with db._get_cursor() as cursor:
            columns, counts, by_source = queries.board(cursor, caps, ctx['user_id'], filters, expand_sources=expand,
                                                       responses_open=opened, days_open=days_open, expand_days=expand_days)
            by_day = queries.board_days(cursor, caps, ctx['user_id'], filters)
            sources = queries.list_sources(cursor)
        today = rules.now_almaty().date()
        payload = []
        for code, label in rules.BOARD_COLUMNS:
            rows = columns.get(code, [])
            column = {'stage': code, 'label': label, 'total': counts.get(code, 0),
                      'cards': [public_card(card, ctx) for card in rows]}
            if code == rules.RESPONSES:
                column['groups'] = response_groups(column['cards'], by_source, sources)
            elif code in rules.DATED_STAGES:
                column['days'] = day_groups(rows, by_day.get(code, {}), today)
            payload.append(column)
        # День сервера (Алматы): по нему расставлены дни колонок, по нему же экран подписывает «Сегодня» и «Завтра».
        # period_by — чем период отобрал колонки после «Откликов»: по нему страница узнаёт, что сервер умеет переключатель
        # у дат (фронт выкладывается пушем раньше бэкенда — у старого сервера переключателя не показываем).
        return jsonify({'columns': payload, 'today': today.isoformat(), 'period_by': filters['period_by']})

    @hiring_route('/cards')
    def hiring_cards(ctx):
        caps = access.capabilities(ctx)
        filters = _filters_from_args(ctx)
        ids = request.args.get('ids')
        if ids:
            filters['ids'] = [int(x) for x in str(ids).split(',') if x.strip().isdigit()][:2000]
        limit = max(1, min(_int(request.args.get('limit')) or 100, 500))
        offset = max(0, _int(request.args.get('offset')) or 0)
        with db._get_cursor() as cursor:
            total, rows = queries.list_cards(cursor, caps, ctx['user_id'], filters, limit=limit, offset=offset)
        return jsonify({'total': total, 'items': [public_card(card, ctx) for card in rows]})

    @hiring_route('/cards', methods=('POST',))
    def hiring_add_response(ctx):
        outcome, card = service.add_response(ctx, _body())
        return jsonify({'outcome': outcome, 'card': public_card(card, ctx)}), 201 if outcome == 'created' else 200

    @hiring_route('/cards/<int:card_id>')
    def hiring_card(card_id, ctx):
        now = rules.now_almaty()
        with db._get_cursor() as cursor:
            card = queries.get_card(cursor, card_id)
            if not card or not service.visible(ctx, card):
                return _bad('Карточка не найдена', 'HIRING_NOT_FOUND', 404)
            queries.mark_card_seen(cursor, ctx['user_id'], card_id, now)
            # Вернулась в пул — почему и от кого (владелец 09.12.2026), как пометка на доске.
            queries.attach_pool_returns(cursor, [card])
            if card['stage'] == rules.ON_TRAINING:
                card['has_operator'] = service.has_operator(card)
            payload = {
                'card': public_card(card, ctx),
                'touches': _json(queries.card_touches(cursor, card_id)),
                'stages': _json(queries.card_stages(cursor, card_id)),
                'assignments': _json(queries.card_assignments(cursor, card_id)),
                'shifts': _json(queries.card_shifts(cursor, card_id)),
                # Собеседования карточки (в офисе и онлайн) с итогами — по порядку, нынешнее и прошлых кругов.
                'interviews': _json(queries.card_interviews(cursor, card_id)),
                # Отметки журнала группы: в какие дни обучения стажёр был и не был.
                'attendance': [{'day': day.isoformat(), 'present': present} for day, present in queries.card_attendance(cursor, card_id)],
                # Стажёрская учётка карточки — тем, кто ею распоряжается (рекрутер, руководитель, тренер группы).
                'account': service.account_brief(ctx, card),
                'motivation': _json(queries.get_motivation(cursor, card_id)),
                # Звонки из телефонии Binotel (исход, длительность, запись) — к касаниям по touch_id.
                'calls': _json(queries.card_calls(cursor, card_id)),
                # Переписка с номером WhatsApp найма — счётчик для вкладки, сама лента по запросу.
                'whatsapp': _json(queries.wa_summary(cursor, [card.get('phone'), card.get('whatsapp')]))
                if access.sees_phone(ctx, card) else None,
                # Резюме и сопроводительное письмо откликов hh (владелец 23.11.2026) — без контактов, их мост не берёт;
                # следом — резюме из базы hh, по которым карточку завели «Взять в работу» (владелец 25.11.2026).
                'hh': _json(queries.hh_card_responses(cursor, card_id)
                            + hh_base.card_entries(queries.hh_card_base_resumes(cursor, card_id))),
                'repeat_of': None,
            }
            if card.get('repeat_of_card_id'):
                previous = queries.get_card(cursor, card['repeat_of_card_id'])
                if previous:
                    payload['repeat_of'] = {'id': previous['id'], 'candidate_no': previous.get('candidate_no'),
                                            'stage': previous['stage'], 'closed_at': _json(previous.get('closed_at')),
                                            'close_reason_text': previous.get('close_reason_text')}
        caps = access.capabilities(ctx)
        payload['actor'] = sorted(rules.actor_kinds(caps, card, ctx['user_id'], ctx.get('trainer_group_ids') or ()))
        # Тренер читает всю воронку (владелец 19.11.2026): в чужой карточке — ни комментария, ни пересчёта смен.
        payload['read_only'] = not service.involved(ctx, card)
        return jsonify(payload)

    @hiring_route('/cards/<int:card_id>', methods=('PATCH',))
    def hiring_edit_card(card_id, ctx):
        return jsonify({'card': public_card(service.edit_card(ctx, card_id, _body()), ctx)})

    @hiring_route('/cards/<int:card_id>/take', methods=('POST',))
    def hiring_take(card_id, ctx):
        return jsonify({'card': public_card(service.take(ctx, card_id), ctx)})

    @hiring_route('/cards/<int:card_id>/touches', methods=('POST',))
    def hiring_touch(card_id, ctx):
        card = service.touch(ctx, card_id, _body())
        with db._get_cursor() as cursor:
            touches = queries.card_touches(cursor, card_id)
        return jsonify({'card': public_card(card, ctx), 'touches': _json(touches)}), 201

    @hiring_route('/cards/<int:card_id>/touches/<int:touch_id>', methods=('PATCH',))
    def hiring_touch_edit(card_id, touch_id, ctx):
        """Дописать касание: комментарий, следующий контакт, исход звонка, которого телефония не видела."""
        card = service.edit_touch(ctx, card_id, touch_id, _body())
        with db._get_cursor() as cursor:
            touches = queries.card_touches(cursor, card_id)
        return jsonify({'card': public_card(card, ctx), 'touches': _json(touches)})

    @hiring_route('/cards/<int:card_id>/substage', methods=('PUT',))
    def hiring_substage(card_id, ctx):
        substage = _body().get('substage') or None
        return jsonify({'card': public_card(service.set_substage(ctx, card_id, substage), ctx)})

    @hiring_route('/cards/<int:card_id>/interview', methods=('POST',))
    def hiring_interview(card_id, ctx):
        # «Написать итог» собеседования — в офисе или онлайн (схема владельца 04.12.2026) — без него на обучение
        # не пригласить.
        return jsonify({'card': public_card(service.interview_result(ctx, card_id, _body()), ctx)})

    @hiring_route('/cards/<int:card_id>/move', methods=('POST',))
    def hiring_move(card_id, ctx):
        body = _body()
        target = str(body.get('target') or '').strip()
        try:
            card = service.move(ctx, card_id, target, body)
            # Логин и пароль только что созданной учётки стажёра — в ответ на перевод, один раз.
            issued = card.pop('account_issued', None)
        except HiringError as exc:
            since, appears = STALE_PAGE_HINTS.get(exc.code, (0, ''))
            if (_int(body.get('flow')) or 0) < since:
                raise HiringError(exc.code, '%s. Обновите страницу — %s' % (exc.message, appears), exc.status)
            raise
        with db._get_cursor() as cursor:
            stages = queries.card_stages(cursor, card_id)
            motivation = queries.get_motivation(cursor, card_id)
        return jsonify({'card': public_card(card, ctx), 'stages': _json(stages), 'motivation': _json(motivation),
                        'account': issued})

    # «Сдал аттестацию» на месте прежнего «Вышел на линию» (владелец 17.12.2026): {result: 'passed' | 'failed' | null}.
    @hiring_route('/cards/<int:card_id>/attestation', methods=('PUT',))
    def hiring_card_attestation(card_id, ctx):
        return jsonify({'card': public_card(service.card_attestation(ctx, card_id, _body()), ctx)})

    # Стажёрская учётка карточки (hiring/accounts.py): новый пароль.
    @hiring_route('/cards/<int:card_id>/account/password', methods=('POST',))
    def hiring_account_password(card_id, ctx):
        return jsonify({'account': service.account_password(ctx, card_id)})

    # Удалить учётку стажёра (владелец 10.12.2026): деактивировать — вход закрыт; тренер группы и руководитель.
    @hiring_route('/cards/<int:card_id>/account/delete', methods=('POST',))
    def hiring_account_delete(card_id, ctx):
        card = service.delete_trainee_account(ctx, card_id)
        return jsonify({'card': public_card(card, ctx), 'account': service.account_brief(ctx, card)})

    @hiring_route('/cards/<int:card_id>/reschedule', methods=('POST',))
    def hiring_reschedule(card_id, ctx):
        # Перенос даты визита или обучения с причиной (владелец 24.11.2026) — HiringService.reschedule.
        return jsonify({'card': public_card(service.reschedule(ctx, card_id, _body()), ctx)})

    @hiring_route('/cards/<int:card_id>/reassign', methods=('POST',))
    def hiring_reassign(card_id, ctx):
        body = _body()
        card = service.reassign(ctx, card_id, body.get('recruiter_id'), body.get('comment'))
        with db._get_cursor() as cursor:
            assignments = queries.card_assignments(cursor, card_id)
        return jsonify({'card': public_card(card, ctx), 'assignments': _json(assignments)})

    @hiring_route('/cards/<int:card_id>/motivation', methods=('PUT',))
    def hiring_motivation(card_id, ctx):
        body = _body()
        return jsonify({'motivation': _json(service.set_motivation(ctx, card_id, body.get('status'), body.get('reason')))})

    @hiring_route('/calls/<int:call_id>/recording')
    def hiring_call_recording(call_id, ctx):
        """Ссылка на запись разговора у Binotel (живёт около часа) — тому, кто видит карточку."""
        return jsonify(service.recording_url(ctx, call_id))

    # ─── Загрузка базы ───────────────────────────────────────────────────────

    @hiring_route('/upload', methods=('POST',))
    def hiring_upload(ctx):
        file_storage = request.files.get('file')
        if file_storage is None or not file_storage.filename:
            return _bad('Приложите файл Excel или CSV', 'HIRING_NEED_FILE')
        raw = file_storage.read()
        if len(raw) > 20 * 1024 * 1024:
            return _bad('Файл больше 20 МБ', 'HIRING_FILE_TOO_BIG', 413)
        batch = service.upload_contacts(ctx, raw, file_storage.filename, _int(request.form.get('source_id')))
        return jsonify({'batch': _json(batch)}), 201

    @hiring_route('/batches')
    def hiring_batches(ctx):
        _manage_only(ctx)
        with db._get_cursor() as cursor:
            rows = queries.list_batches(cursor)
        return jsonify({'items': _json(rows)})

    @hiring_route('/batches/<int:batch_id>')
    def hiring_batch(batch_id, ctx):
        _manage_only(ctx)
        with db._get_cursor() as cursor:
            batch = queries.get_batch(cursor, batch_id)
        if not batch:
            return _bad('Партия не найдена', 'HIRING_NOT_FOUND', 404)
        return jsonify({'batch': _json(batch)})

    # ─── Отчёты ──────────────────────────────────────────────────────────────

    def _report_filters(ctx):
        caps = access.capabilities(ctx)
        forced = None if caps['reports'] else ctx['user_id']
        return reports.parse_filters(request.args, forced_recruiter_id=forced)

    @hiring_route('/reports/dashboard')
    def hiring_dashboard(ctx):
        filters = _report_filters(ctx)
        with db._get_cursor() as cursor:
            data = reports.dashboard(cursor, filters)
        return jsonify(_json(data))

    @hiring_route('/reports/dashboard/export')
    def hiring_dashboard_export(ctx):
        filters = _report_filters(ctx)
        with db._get_cursor() as cursor:
            data = reports.dashboard(cursor, filters)
        content = reports.export_dashboard(_json(data), 'Воронка найма')
        name = 'Воронка найма %s.xlsx' % (filters.get('month') or '%s — %s' % (data['filters']['from'], data['filters']['to']))
        return _xlsx(content, name)

    @hiring_route('/reports/cards')
    def hiring_report_cards(ctx):
        caps = access.capabilities(ctx)
        filters = _report_filters(ctx)
        key = str(request.args.get('key') or '').strip()
        if not key:
            return _bad('Не указано, какую цифру раскрыть', 'HIRING_NEED_KEY')
        with db._get_cursor() as cursor:
            ids = reports.card_ids_for(cursor, filters, key)
            total, rows = queries.list_cards(cursor, caps, ctx['user_id'], {'ids': ids or [0]}, limit=500)
        return jsonify({'total': total, 'items': [public_card(card, ctx) for card in rows]})

    # ─── Отчёт по источникам (просьба HR 10.12.2026) ─────────────────────────

    def _sources_scope(ctx):
        """Дни «с — по» (не дальше сегодня, не длиннее года), отбор источников и чей отчёт: рекрутеру — только его
        кандидаты, как у дашборда; руководителю — все."""
        caps = access.capabilities(ctx)
        day_from, day_to = day_report.parse_period(request.args.get('from'), request.args.get('to'), rules.now_almaty().date())
        sources = source_report.parse_sources(request.args.get('sources'))
        return day_from, day_to, sources, (None if caps['reports'] else ctx['user_id'])

    @hiring_route('/reports/sources')
    def hiring_report_sources(ctx):
        day_from, day_to, sources, recruiter = _sources_scope(ctx)
        with db._get_cursor() as cursor:
            data = source_report.build(cursor, day_from, day_to, sources=sources, recruiter_id=recruiter)
        return jsonify(_json(source_report.public(data)))

    @hiring_route('/reports/sources/cards')
    def hiring_report_sources_cards(ctx):
        caps = access.capabilities(ctx)
        day_from, day_to, sources, recruiter = _sources_scope(ctx)
        key = str(request.args.get('key') or '').strip()
        if not key:
            return _bad('Не указано, какую цифру раскрыть', 'HIRING_NEED_KEY')
        with db._get_cursor() as cursor:
            ids = source_report.card_ids_for(cursor, day_from, day_to, key, sources=sources, recruiter_id=recruiter)
            total, rows = queries.list_cards(cursor, caps, ctx['user_id'], {'ids': ids or [0]}, limit=500)
        return jsonify({'total': total, 'items': [public_card(card, ctx) for card in rows]})

    @hiring_route('/reports/sources/export')
    def hiring_report_sources_export(ctx):
        day_from, day_to, sources, recruiter = _sources_scope(ctx)
        with db._get_cursor() as cursor:
            data = source_report.build(cursor, day_from, day_to, sources=sources, recruiter_id=recruiter)
            names = {row['id']: row['name'] for row in queries.list_sources(cursor)}
        picked = [names.get(source, 'Без источника') for source in sources]
        period = day_from.isoformat() if day_from == day_to else '%s — %s' % (day_from.isoformat(), day_to.isoformat())
        return _xlsx(source_report.export(data, picked), 'Воронка найма — источники %s.xlsx' % period)

    @hiring_route('/reports/motivation')
    def hiring_report_motivation(ctx):
        filters = _report_filters(ctx)
        with db._get_cursor() as cursor:
            rows = reports.motivation_report(cursor, filters)
        return jsonify({'month': filters.get('month'), 'items': _json(rows)})

    @hiring_route('/reports/motivation/export')
    def hiring_report_motivation_export(ctx):
        filters = _report_filters(ctx)
        with db._get_cursor() as cursor:
            rows = reports.motivation_report(cursor, filters)
        label = filters.get('month') or '%s — %s' % (filters['cohort_from'].date(), (filters['cohort_to'] - timedelta(days=1)).date())
        return _xlsx(reports.export_motivation(_json(rows), label), 'Мотивация рекрутеров %s.xlsx' % label)

    # ─── Отчёт за день (HR-3) ────────────────────────────────────────────────

    def _day_scope(ctx):
        """День (или дни «с — по»: day, day_to) и чей отчёт. Рекрутеру — только свой; руководителю — команда или
        выбранный рекрутер. Тренеру и главе отдела отчёта за день нет: в нём работа рекрутеров с откликами."""
        caps = access.capabilities(ctx)
        if not caps['recruiter']:
            raise HiringError('HIRING_FORBIDDEN', 'Отчёт за день — у рекрутеров и руководителя рекрутинга', 403)
        day, day_to = day_report.parse_period(request.args.get('day'), request.args.get('day_to'),
                                              rules.now_almaty().date())
        recruiter = _int(request.args.get('recruiter_id')) if caps['reports'] else int(ctx['user_id'])
        return day, day_to, recruiter

    def _day_payload(cursor, ctx, day, day_to, recruiter):
        data = day_report.build(cursor, day, day_to=day_to, recruiter_id=recruiter, viewer_id=ctx['user_id'])
        # «Другую работу» рекрутер пишет сам — в своём отчёте и в отчёте команды за день; чужой текст и отчёт за
        # период — только читать.
        data['can_note'] = bool(not data.get('period') and (not recruiter or int(recruiter) == int(ctx['user_id'])))
        return data

    @hiring_route('/reports/day')
    def hiring_report_day(ctx):
        day, day_to, recruiter = _day_scope(ctx)
        with db._get_cursor() as cursor:
            data = _day_payload(cursor, ctx, day, day_to, recruiter)
        return jsonify(_json(data))

    @hiring_route('/reports/day/export')
    def hiring_report_day_export(ctx):
        day, day_to, recruiter = _day_scope(ctx)
        with db._get_cursor() as cursor:
            data = _day_payload(cursor, ctx, day, day_to, recruiter)
        who = (' — ' + data['recruiter']['name']) if data.get('recruiter') and data['recruiter'].get('name') else ''
        name = ('Отчёт за период %s — %s%s.xlsx' % (day.isoformat(), day_to.isoformat(), who) if data.get('period')
                else 'Отчёт за день %s%s.xlsx' % (day.isoformat(), who))
        return _xlsx(day_report.export_day(_json(data)), name)

    @hiring_route('/reports/cards/export')
    def hiring_report_cards_export(ctx):
        """Все карточки (отклики и контакты), поступившие за дни «с — по», — строкой на карточку, все поля (владелец
        01.12.2026: «выгрузить голый отчёт по всем откликам и карточкам»). Только руководителю рекрутинга: в выгрузке
        телефоны всех кандидатов."""
        if not access.capabilities(ctx)['reports']:
            return _bad('Выгрузка всех карточек — у руководителя рекрутинга', 'HIRING_FORBIDDEN', 403)
        day, day_to = day_report.parse_period(request.args.get('day'), request.args.get('day_to'),
                                              rules.now_almaty().date())
        with db._get_cursor() as cursor:
            content, _count = raw_export.export_cards(cursor, day, day_to, generated_by=ctx.get('name'))
        period = day.isoformat() if day == day_to else '%s — %s' % (day.isoformat(), day_to.isoformat())
        return _xlsx(content, 'Воронка найма — все карточки %s.xlsx' % period)

    @hiring_route('/reports/day/cards')
    def hiring_report_day_cards(ctx):
        caps = access.capabilities(ctx)
        day, day_to, recruiter = _day_scope(ctx)
        key = str(request.args.get('key') or '').strip()
        if not key:
            return _bad('Не указано, какую цифру раскрыть', 'HIRING_NEED_KEY')
        with db._get_cursor() as cursor:
            ids = day_report.card_ids_for(cursor, day, key, recruiter_id=recruiter, day_to=day_to)
            total, rows = queries.list_cards(cursor, caps, ctx['user_id'], {'ids': ids or [0]}, limit=500)
        return jsonify({'total': total, 'items': [public_card(card, ctx) for card in rows]})

    @hiring_route('/reports/day/note', methods=('PUT',))
    def hiring_report_day_note(ctx):
        if not access.is_recruiter(ctx):
            return _bad('«Другую работу» пишут рекрутеры', 'HIRING_FORBIDDEN', 403)
        body = _body()
        today = rules.now_almaty().date()
        try:
            day = datetime.strptime(str(body.get('day') or '')[:10], '%Y-%m-%d').date()
        except ValueError:
            return _bad('Укажите день', 'HIRING_BAD_DAY')
        if day > today:
            return _bad('Отчёта за этот день ещё нет', 'HIRING_BAD_DAY')
        text = body.get('body')
        if text is not None and not isinstance(text, str):
            return _bad('Текст — строкой', 'HIRING_BAD_NOTE')
        if len(text or '') > day_report.NOTE_MAX:
            return _bad('Не длиннее %d знаков' % day_report.NOTE_MAX, 'HIRING_NOTE_TOO_LONG')
        with db._get_cursor() as cursor:
            note = day_report.save_note(cursor, ctx['user_id'], day, text, rules.now_almaty())
        return jsonify({'note': _json(note)})

    def _xlsx(content, name):
        return Response(content, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', headers={
            'Content-Disposition': "attachment; filename*=UTF-8''%s" % quote(name),
            'Access-Control-Expose-Headers': 'Content-Disposition',
        })

    # ─── Настройки ───────────────────────────────────────────────────────────

    def _people_payload(cursor):
        """Выдачи плюс линия Binotel каждого (членство в линии «Удаленного КЦ»), без учёток линий."""
        rows = _json(queries.list_people(cursor))
        lines = _dial_list()
        departments = {}
        if lines is not None:
            try:
                departments = {row['department_id']: row['department_name'] for row in lines.list_departments()}
            except Exception:  # noqa: BLE001
                log.exception('hiring: отделы «Удаленного КЦ» не прочитаны')
        for row in rows:
            row['line'] = None
            if lines is None or not row.get('is_active'):
                continue
            try:
                member = lines.line_member(row['user_id'])
            except Exception:  # noqa: BLE001
                log.exception('hiring: линия сотрудника %s не прочитана', row['user_id'])
                member = None
            if member:
                row['line'] = {'department_id': member['department_id'],
                               'department_name': departments.get(member['department_id'], ''),
                               'internal_number': member['internal_number']}
        return rows

    @hiring_route('/people')
    def hiring_people(ctx):
        _manage_only(ctx)
        with db._get_cursor() as cursor:
            rows = _people_payload(cursor)
        return jsonify({'items': rows, 'lines_available': _dial_list() is not None})

    # ─── Линии «Удаленного КЦ» для рекрутеров (владелец 30.10.2026) ─────────
    # Рекрутера сажают на свободную линию Binotel отдела удалённого КЦ прямо здесь — тем же
    # сервисом, что в разделе «Удаленный КЦ» (посадка «чужого» сотрудника, seat_anyone): его
    # iCore Phone регистрируется на линии, и отклики прозваниваются кнопкой из карточки.

    def _dial_list_error(exc):
        status = int(getattr(exc, 'status', 0) or 0)
        if type(exc).__name__ == 'DialListError' and status:
            return _bad(str(exc), 'HIRING_LINE_ERROR', status)
        log.exception('hiring: сервис линий «Удаленного КЦ» упал')
        return _bad('Сервис линий «Удаленного КЦ» не ответил', 'HIRING_LINE_UNAVAILABLE', 502)

    def _recruiter_grant(cursor, user_id):
        return next((row for row in queries.list_people(cursor) if row['user_id'] == int(user_id) and row['is_active']), None)

    @hiring_route('/lines')
    def hiring_lines(ctx):
        """Отделы удалённого КЦ, а с ?department_id= — его линии Binotel и кто на них сидит."""
        _manage_only(ctx)
        lines = _dial_list()
        if lines is None:
            return _bad('Раздел «Удаленный КЦ» не подключён', 'HIRING_LINES_OFF', 503)
        department_id = _int(request.args.get('department_id'))
        try:
            departments = [{'department_id': row['department_id'], 'department_name': row['department_name']}
                           for row in lines.list_departments(profile='remote_cc')]
            payload = {'departments': departments, 'lines': [], 'sip_server': ''}
            if department_id:
                if department_id not in {row['department_id'] for row in departments}:
                    return _bad('Отдел не подключён к «Удаленному КЦ»', 'HIRING_NOT_FOUND', 404)
                payload['sip_server'] = lines.department_sip_server(department_id)
                payload['lines'] = [{
                    'internal_number': line['internal_number'], 'online': line['online'], 'status': line['status'],
                    'holder': ({'id': line['icore_user']['id'], 'name': line['icore_user']['name']}
                               if line.get('icore_user') else None),
                } for line in lines.list_lines(department_id)]
        except Exception as exc:  # noqa: BLE001
            return _dial_list_error(exc)
        return jsonify(_json(payload))

    @hiring_route('/people/<int:user_id>/line', methods=('POST', 'DELETE'))
    def hiring_people_line(user_id, ctx):
        _manage_only(ctx)
        lines = _dial_list()
        if lines is None:
            return _bad('Раздел «Удаленный КЦ» не подключён', 'HIRING_LINES_OFF', 503)
        with db._get_cursor() as cursor:
            grant = _recruiter_grant(cursor, user_id)
        if not grant:
            return _bad('Линию получает только действующий рекрутер (выдача в разделе)', 'HIRING_NOT_RECRUITER', 409)
        try:
            if request.method == 'DELETE':
                member = lines.line_member(user_id)
                if not member:
                    return _bad('У сотрудника нет линии', 'HIRING_NOT_FOUND', 404)
                lines.release_line(member['department_id'], user_id, changed_by=ctx['user_id'], seat_anyone=True)
                lines.save_user_setting(user_id, None, changed_by=ctx['user_id'])
            else:
                body = _body()
                department_id = _int(body.get('department_id'))
                number = str(body.get('internal_number') or '').strip()
                if not department_id or not number:
                    return _bad('Нужны отдел и внутренний номер линии', 'HIRING_BAD_LINE')
                lines.assign_line(department_id, user_id, number, changed_by=ctx['user_id'], seat_anyone=True)
                # Линия рекрутеру — обычная учётка телефона, не обзвон (владелец 30.10.2026): отдел
                # линии включает режим обзвона всем своим, персональное «выключено» сильнее отдела.
                lines.save_user_setting(user_id, False, changed_by=ctx['user_id'])
        except Exception as exc:  # noqa: BLE001
            return _dial_list_error(exc)
        with db._get_cursor() as cursor:
            rows = _people_payload(cursor)
        return jsonify({'items': rows, 'lines_available': True})

    @hiring_route('/people/search')
    def hiring_people_search(ctx):
        _manage_only(ctx)
        with db._get_cursor() as cursor:
            rows = queries.search_users(cursor, request.args.get('q') or '')
        return jsonify({'items': _json(rows)})

    @hiring_route('/people', methods=('POST',))
    def hiring_people_add(ctx):
        _manage_only(ctx)
        body = _body()
        user_id, kind = _int(body.get('user_id')), str(body.get('kind') or '').strip()
        if not user_id or kind not in rules.GRANT_KINDS:
            return _bad('Нужны сотрудник и вид выдачи', 'HIRING_BAD_GRANT')
        now = rules.now_almaty()
        with db._get_cursor() as cursor:
            if not queries.user_name(cursor, user_id):
                return _bad('Сотрудник не найден', 'HIRING_NOT_FOUND', 404)
            queries.upsert_person(cursor, user_id, kind, ctx['user_id'], now)
            rows = _people_payload(cursor)
        return jsonify({'items': rows, 'lines_available': _dial_list() is not None}), 201

    @hiring_route('/people/<int:user_id>', methods=('DELETE',))
    def hiring_people_remove(user_id, ctx):
        returned = service.deactivate_person(ctx, user_id)
        # Отключённый рекрутер освобождает и линию Binotel: иначе линия осталась бы занята
        # человеком, которого в воронке уже нет.
        lines = _dial_list()
        if lines is not None:
            try:
                member = lines.line_member(user_id)
                if member:
                    lines.release_line(member['department_id'], user_id, changed_by=ctx['user_id'], seat_anyone=True)
                    lines.save_user_setting(user_id, None, changed_by=ctx['user_id'])
            except Exception:  # noqa: BLE001
                log.exception('hiring: линия отключённого рекрутера %s не снята', user_id)
        with db._get_cursor() as cursor:
            rows = _people_payload(cursor)
        return jsonify({'items': rows, 'returned_to_pool': returned, 'lines_available': lines is not None})

    # Отбивка о новом отклике в Telegram (IC-373, владелец 11.12.2026): человек сам выбирает источники откликов; сами
    # источники экран берёт из справочника раздела. Без привязанного Telegram — подсказка и ссылка на бота.
    @hiring_route('/notify')
    def hiring_notify(ctx):
        return jsonify(dict(service.notify_settings(ctx), bot_username=bot_name.get()))

    @hiring_route('/notify', methods=('PUT',))
    def hiring_notify_set(ctx):
        return jsonify(dict(service.set_notify(ctx, _body()), bot_username=bot_name.get()))

    # Источники — с цветом (владелец 20.11.2026: каналы слиты с источниками, цвет выбирается прямо в источниках).
    @hiring_route('/sources', methods=('POST',))
    def hiring_source_add(ctx):
        return jsonify({'items': _json(service.add_source(ctx, _body()))}), 201

    @hiring_route('/sources/<int:source_id>', methods=('PATCH',))
    def hiring_source_edit(source_id, ctx):
        return jsonify({'items': _json(service.edit_source(ctx, source_id, _body()))})

    @hiring_route('/vacancies', methods=('POST',))
    def hiring_vacancy_add(ctx):
        _manage_only(ctx)
        body = _body()
        name = str(body.get('name') or '').strip()[:160]
        if not name:
            return _bad('Название вакансии пустое', 'HIRING_BAD_VACANCY')
        with db._get_cursor() as cursor:
            queries.create_vacancy(cursor, name, _int(body.get('department_id')), body.get('office_interview', True),
                                   ctx['user_id'], rules.now_almaty())
            rows = queries.list_vacancies(cursor)
        return jsonify({'items': _json(rows)}), 201

    @hiring_route('/vacancies/<int:vacancy_id>', methods=('PATCH',))
    def hiring_vacancy_edit(vacancy_id, ctx):
        _manage_only(ctx)
        body = _body()
        fields = {}
        if 'name' in body:
            fields['name'] = str(body.get('name') or '').strip()[:160]
            if not fields['name']:
                return _bad('Название вакансии пустое', 'HIRING_BAD_VACANCY')
        if 'department_id' in body:
            fields['department_id'] = _int(body.get('department_id'))
        if 'office_interview' in body:
            fields['office_interview'] = bool(body.get('office_interview'))
        if 'is_active' in body:
            fields['is_active'] = bool(body.get('is_active'))
        with db._get_cursor() as cursor:
            queries.update_vacancy(cursor, vacancy_id, rules.now_almaty(), **fields)
            rows = queries.list_vacancies(cursor)
        return jsonify({'items': _json(rows)})

    @hiring_route('/reasons', methods=('POST',))
    def hiring_reason_add(ctx):
        _manage_only(ctx)
        body = _body()
        kind = str(body.get('kind') or '').strip()
        name = str(body.get('name') or '').strip()[:160]
        if kind not in rules.REASON_KINDS or not name:
            return _bad('Нужны вид и название причины', 'HIRING_BAD_REASON')
        # Причины «Базы hh» о личном (возраст) — можно (владелец 03.12.2026: «это важная часть»): бот на них не учится
        # (hh_base.reason_personal, задача IC-5).
        with db._get_cursor() as cursor:
            queries.create_reason(cursor, kind, name, bool(body.get('requires_comment')), rules.now_almaty())
            rows = queries.list_reasons(cursor)
        return jsonify({'items': _json(rows)}), 201

    @hiring_route('/reasons/<int:reason_id>', methods=('PATCH',))
    def hiring_reason_edit(reason_id, ctx):
        _manage_only(ctx)
        body = _body()
        fields = {}
        if 'name' in body:
            fields['name'] = str(body.get('name') or '').strip()[:160]
            if not fields['name']:
                return _bad('Название причины пустое', 'HIRING_BAD_REASON')
        if 'requires_comment' in body:
            fields['requires_comment'] = bool(body.get('requires_comment'))
        if 'is_active' in body:
            fields['is_active'] = bool(body.get('is_active'))
        with db._get_cursor() as cursor:
            reason = queries.get_reason(cursor, reason_id)
            if not reason:
                return _bad('Такой причины нет', 'HIRING_NOT_FOUND', 404)
            same =queries.reason_by_name(cursor, reason['kind'], fields['name']) if 'name' in fields else None
            if same and int(same['id']) != int(reason_id):
                return _bad('Такая причина в этом списке уже есть', 'HIRING_REASON_EXISTS', 409)
            queries.update_reason(cursor, reason_id, **fields)
            rows = queries.list_reasons(cursor)
        return jsonify({'items': _json(rows)})

    # Группы на обучение (владелец 18.11.2026): тренер заводит свои и задаёт вместимость, руководитель
    # рекрутинга — любые. ?pick=1 — выбор при приглашении на обучение: действующие группы всех тренеров
    # со свободными местами, ближний старт сверху.
    @hiring_route('/groups')
    def hiring_groups(ctx):
        pick = request.args.get('pick') in ('1', 'true')
        return jsonify({'items': _json(service.groups(ctx, pick=pick))})

    @hiring_route('/groups', methods=('POST',))
    def hiring_group_add(ctx):
        return jsonify({'items': _json(service.create_group(ctx, _body()))}), 201

    @hiring_route('/groups/<int:group_id>', methods=('PATCH',))
    def hiring_group_edit(group_id, ctx):
        return jsonify({'items': _json(service.edit_group(ctx, group_id, _body()))})

    # Журнал группы (владелец 04.12.2026: «тренер своей группе отмечает дни обучения… и отмечает присутсвие»): дни
    # обучения и отметки «Был / Не был». Каждая ручка отдаёт журнал целиком — после правки экран рисует то, что в базе.
    @hiring_route('/groups/<int:group_id>/journal')
    def hiring_group_journal(group_id, ctx):
        return jsonify({'journal': _json(service.group_journal(ctx, group_id))})

    @hiring_route('/groups/<int:group_id>/days', methods=('POST',))
    def hiring_group_day_add(group_id, ctx):
        return jsonify({'journal': _json(service.add_group_day(ctx, group_id, _body()))})

    @hiring_route('/groups/<int:group_id>/days/<day>', methods=('DELETE',))
    def hiring_group_day_remove(group_id, day, ctx):
        force = request.args.get('force') in ('1', 'true')
        return jsonify({'journal': _json(service.remove_group_day(ctx, group_id, day, force=force))})

    @hiring_route('/groups/<int:group_id>/attendance', methods=('PUT',))
    def hiring_group_attendance(group_id, ctx):
        return jsonify({'journal': _json(service.mark_attendance(ctx, group_id, _body()))})

    # Аттестация стажёра (владелец 10.12.2026): {card_id, result: 'passed' | 'failed' | null}. Ответ — журнал целиком.
    @hiring_route('/groups/<int:group_id>/attestation', methods=('PUT',))
    def hiring_group_attestation(group_id, ctx):
        return jsonify({'journal': _json(service.set_attestation(ctx, group_id, _body()))})

    # Перевод стажёра между группами из журнала (владелец 07.12.2026): {card_id, to_group_id} — забрать в эту группу или
    # отдать в другую; отметки едут вместе с ним. Ответ — журнал этой группы.
    @hiring_route('/groups/<int:group_id>/transfer', methods=('POST',))
    def hiring_group_transfer(group_id, ctx):
        return jsonify({'journal': _json(service.transfer_trainee(ctx, group_id, _body()))})

    # ФИО стажёра — и тренеру его группы (07.12.2026): {full_name}.
    @hiring_route('/cards/<int:card_id>/name', methods=('PUT',))
    def hiring_card_name(card_id, ctx):
        return jsonify({'card': public_card(service.rename_trainee(ctx, card_id, _body()), ctx)})

    # Вакансия стажёра — и тренеру его группы (17.12.2026): {vacancy_id}; отдел учётки идёт за ней.
    @hiring_route('/cards/<int:card_id>/vacancy', methods=('PUT',))
    def hiring_card_vacancy(card_id, ctx):
        return jsonify({'card': public_card(service.change_vacancy(ctx, card_id, _body()), ctx)})

    # Поиск стажёра из журнала — по другим группам (07.12.2026): ?q= ФИО, телефон или № кандидата.
    @hiring_route('/groups/<int:group_id>/journal/search')
    def hiring_group_journal_search(group_id, ctx):
        return jsonify(_json(service.journal_search(ctx, group_id, request.args.get('q'))))

    @hiring_route('/plans')
    def hiring_plans(ctx):
        _manage_only(ctx)
        month = str(request.args.get('month') or rules.month_of(rules.now_almaty()))
        try:
            start, _end = rules.month_bounds(month)
        except (TypeError, ValueError):
            return _bad('Месяц в виде ГГГГ-ММ', 'HIRING_BAD_MONTH')
        with db._get_cursor() as cursor:
            rows = _plans_with_process(cursor, queries.list_plans(cursor, start.date()))
        return jsonify({'month': month, 'items': _json(rows)})

    @hiring_route('/plans', methods=('POST',))
    def hiring_plan_add(ctx):
        _manage_only(ctx)
        body = _body()
        try:
            start, _end = rules.month_bounds(str(body.get('month') or ''))
        except (TypeError, ValueError):
            return _bad('Месяц в виде ГГГГ-ММ', 'HIRING_BAD_MONTH')
        plan_fte = _number(body.get('plan_fte'))
        if plan_fte is None or plan_fte <= 0:
            return _bad('План в FTE должен быть больше нуля', 'HIRING_BAD_PLAN')
        with db._get_cursor() as cursor:
            # На ключ задачи из заявок вторую задачу руками не заводят (hr_process: plan_add_guard).
            hr_error = _hr_plan_guard(cursor, None, None, add_key=(start.date(), _int(body.get('vacancy_id')),
                                                                     _int(body.get('department_id'))))
            if hr_error:
                return hr_error
            queries.create_plan(cursor, start.date(), _int(body.get('vacancy_id')), _int(body.get('department_id')),
                                _int(body.get('recruiter_id')), plan_fte, _date(body.get('planned_date')),
                                str(body.get('comment') or '').strip()[:1000] or None, ctx['user_id'], rules.now_almaty())
            rows = _plans_with_process(cursor, queries.list_plans(cursor, start.date()))
        return jsonify({'items': _json(rows)}), 201

    @hiring_route('/plans/<int:plan_id>', methods=('PATCH', 'DELETE'))
    def hiring_plan_edit(plan_id, ctx):
        _manage_only(ctx)
        if request.method == 'DELETE':
            with db._get_cursor() as cursor:
                # План, собранный из заявок на найм, не удаляется: у заявок пропала бы месячная задача.
                hr_error = _hr_plan_guard(cursor, plan_id, None)
                if hr_error:
                    return hr_error
                queries.delete_plan(cursor, plan_id)
            return jsonify({'status': 'ok'})
        body = _body()
        fields = {}
        for key in ('vacancy_id', 'department_id', 'recruiter_id'):
            if key in body:
                fields[key] = _int(body.get(key))
        if 'plan_fte' in body:
            value = _number(body.get('plan_fte'))
            if value is None or value <= 0:
                return _bad('План в FTE должен быть больше нуля', 'HIRING_BAD_PLAN')
            fields['plan_fte'] = value
        if 'planned_date' in body:
            fields['planned_date'] = _date(body.get('planned_date'))
        if 'comment' in body:
            fields['comment'] = str(body.get('comment') or '').strip()[:1000] or None
        now = rules.now_almaty()
        with db._get_cursor() as cursor:
            if hr_service is not None:
                hr_service.lock_plan(cursor, plan_id)      # заявки задачи раньше задачи — как у решения по заявке
            hr_error = _hr_plan_guard(cursor, plan_id, body)
            if hr_error:
                return hr_error
            cursor.execute("SELECT recruiter_id FROM hiring_plans WHERE id = %s", (int(plan_id),))
            previous = cursor.fetchone()
            queries.update_plan(cursor, plan_id, now, **fields)
            # Назначили рекрутера на месячную задачу из заявок — её утверждённые заявки «В работе» (ТЗ раздел 4).
            if hr_service is not None and fields.get('recruiter_id'):
                hr_service.on_recruiter_set(cursor, plan_id, ctx['user_id'], ctx.get('name'), now,
                                            previous_recruiter_id=previous[0] if previous else None)
            cursor.execute("SELECT month FROM hiring_plans WHERE id = %s", (int(plan_id),))
            row = cursor.fetchone()
            rows = _plans_with_process(cursor, queries.list_plans(cursor, row[0])) if row else []
        return jsonify({'items': _json(rows)})

    def _hr_plan_guard(cursor, plan_id, body, add_key=None):
        """План из заявок правится в пределах заявок (hr_process: plan_guard), на его ключ вторая задача руками
        не заводится (add_key: месяц, должность, отдел); отказ — готовый ответ ручки."""
        if hr_service is None:
            return None
        from hr_process.rules import HrpError
        try:
            if add_key:
                hr_service.plan_add_guard(cursor, *add_key)
            else:
                hr_service.plan_guard(cursor, plan_id, body)
        except HrpError as exc:
            return _bad(exc.message, exc.code, exc.status)
        return None

    def _plans_with_process(cursor, rows):
        """Строки плана найма со статусом месячной задачи и структурой из заявок (ТЗ 3.4)."""
        if hr_service is None or not rows:
            return rows
        # Своим SAVEPOINT'ом: сбой чтения не откатывает правку плана, сделанную в той же транзакции.
        cursor.execute("SAVEPOINT hrp_plans_summary")
        try:
            from hr_process import queries as hr_queries
            summary = hr_queries.plans_summary(cursor, [row['id'] for row in rows])
            cursor.execute("RELEASE SAVEPOINT hrp_plans_summary")
        except Exception:  # noqa: BLE001
            cursor.execute("ROLLBACK TO SAVEPOINT hrp_plans_summary")
            log.exception('hiring: статус месячных задач не прочитан')
            return rows
        for row in rows:
            row.update(summary.get(int(row['id']), {}))
        return rows

    def _olx_cabinet_catalog(cursor):
        """Кабинеты, которые знает робот OLX: реестр (код и название) плюс учётки из базы."""
        catalog = []
        seen = set()
        try:
            from olx_amo import cabinets as olx_cabinets
            for cabinet in olx_cabinets.CABINETS:
                catalog.append({'code': cabinet.code, 'title': cabinet.title or cabinet.code})
                seen.add(cabinet.code)
        except Exception:  # noqa: BLE001 — робот не развёрнут: список только из базы
            pass
        for code in queries.olx_cabinet_codes(cursor):
            if code not in seen:
                catalog.append({'code': code, 'title': code})
                seen.add(code)
        return catalog

    def _integrations_payload(cursor):
        rows = _json(queries.list_integrations(cursor))
        for row in rows:
            if row['code'] == 'olx':
                row['cabinets_available'] = _olx_cabinet_catalog(cursor)
            elif row['code'] == 'hh':
                # Мост hh.kz: кто вошёл в кабинет, какие вакансии видит, с какого момента переносит, когда был на связи.
                # Вакансия hh, закреплённая за нелинейной вакансией, подписана ею — связь с вакансией iCORE у неё не
                # выбирается (её отклики идут в нелинейную вакансию).
                # У каждой вакансии — сколько её карточек в «Откликах» можно убрать: у выключенной на это есть кнопка.
                row['hh'] = _json(hh.view(queries.get_integration(cursor, 'hh'), rules.now_almaty(),
                                          nl_links=service.nonlinear.hh_links(cursor), pool=queries.hh_pool_counts(cursor)))
        return rows

    @hiring_route('/integrations')
    def hiring_integrations(ctx):
        _manage_only(ctx)
        with db._get_cursor() as cursor:
            rows = _integrations_payload(cursor)
        return jsonify({'items': rows})

    @hiring_route('/integrations/olx/settings', methods=('PUT',))
    def hiring_olx_settings(ctx):
        """Кабинеты OLX «для найма»: чаты только этих кабинетов идут в «Отклики». Кабинеты лидов
        (таксопарки) к рекрутерам не попадают — владелец 30.10.2026."""
        _manage_only(ctx)
        body = _body()
        raw = body.get('cabinets')
        if not isinstance(raw, list):
            return _bad('Нужен список кодов кабинетов', 'HIRING_BAD_SETTINGS')
        wanted = []
        with db._get_cursor() as cursor:
            known = {item['code'] for item in _olx_cabinet_catalog(cursor)}
            for code in raw:
                code = str(code or '').strip()
                if code and code not in known:
                    return _bad('Робот OLX не знает кабинет «%s»' % code[:40], 'HIRING_BAD_SETTINGS')
                if code and code not in wanted:
                    wanted.append(code)
            queries.set_integration_settings(cursor, 'olx', {'cabinets': wanted}, rules.now_almaty())
            rows = _integrations_payload(cursor)
        return jsonify({'items': rows})

    @hiring_route('/integrations/hh/settings', methods=('PUT',))
    def hiring_hh_settings(ctx):
        """Вакансии hh.kz: какие отслеживать и с какой вакансией iCORE (владелец 23.11.2026: «Добавь в настройки
        возможность выбрать какие вакансии отслеживать»; 17.12.2026: новые — «только после включения и выбора вакансии»).
        Пошла — с этой минуты. Тело: {"vacancies": {"<id вакансии hh>": {"on": bool, "vacancy_id": id}}}."""
        _manage_only(ctx)
        service.hh_settings(_body().get('vacancies'))
        with db._get_cursor() as cursor:
            rows = _integrations_payload(cursor)
        return jsonify({'items': rows})

    @hiring_route('/integrations/hh/vacancies/<vacancy_key>/previous', methods=('POST',))
    def hiring_hh_previous(vacancy_key, ctx):
        """Перенести отклики включённой вакансии, пришедшие на hh до включения."""
        service.hh_previous(ctx, vacancy_key)
        with db._get_cursor() as cursor:
            rows = _integrations_payload(cursor)
        return jsonify({'items': rows})

    @hiring_route('/integrations/hh/vacancies/<vacancy_key>/clear', methods=('POST',))
    def hiring_hh_clear(vacancy_key, ctx):
        """Убрать из «Откликов» нетронутые карточки выключенной вакансии hh. Ответ — сколько убрано и оставлено."""
        result = service.hh_clear_pool(ctx, vacancy_key)
        with db._get_cursor() as cursor:
            rows = _integrations_payload(cursor)
        return jsonify(dict(result, items=rows))

    # ─── Поиск по базе резюме hh.kz (владелец 25.11.2026, hiring/hh_base.py) ──

    @hiring_route('/hh/base')
    def hiring_hh_base(ctx):
        """Вкладка «База hh»: вакансии кабинета с поиском по базе, счёт найденных, состояние моста."""
        return jsonify(_json(service.hh_base_overview(ctx)))

    # Живой канал вкладки (владелец 26.11.2026: «то что берут в работу и т.д другие операции были в реальном времени
    # потому что пару рекрутеров могут брать в работу то что другой уже взял»): тычок «изменились кандидаты вакансии …» —
    # вкладка перечитывает плитки, список и открытое резюме обычными запросами (права — там же). Поток держит нить
    # waitress: мест base_stream_limit, сверх — 503, и вкладка остаётся на опросе.
    @hiring_route('/hh/base/stream')
    def hiring_hh_base_stream(ctx):
        service.hh_base_live_check(ctx)
        if listen_connect is None:
            return _bad('Живой канал не подключён — вкладка обновляется опросом', 'HIRING_HH_LIVE_OFF', 503)
        wa_live.ensure_listener(listen_connect)
        if not wa_live.base_hub.acquire(base_stream_limit):
            response = jsonify({"error": "Мест под живые вкладки нет — вкладка обновляется опросом",
                                "code": "HIRING_HH_LIVE_BUSY"})
            response.status_code = 503
            response.headers['Retry-After'] = '120'
            return response

        def generate():
            cursor_seq = wa_live.base_hub.current_seq()
            yield ': connected %d\n\n' % int(time.time())
            deadline = time.monotonic() + wa_live.STREAM_MAX_SECONDS
            while time.monotonic() < deadline:
                vacancies, cursor_seq = wa_live.base_hub.wait(cursor_seq, wa_live.HEARTBEAT_SECONDS)
                if vacancies is None or vacancies:
                    yield wa_live.base_frame(vacancies)
                else:
                    yield ': ping %d\n\n' % int(time.time())
            yield wa_live.sse('bye', {'reason': 'lifetime'})

        response = Response(generate(), mimetype='text/event-stream')
        response.headers['Cache-Control'] = 'no-cache'
        response.headers['X-Accel-Buffering'] = 'no'
        response.call_on_close(wa_live.base_hub.release)
        return response

    # Фото кандидата (владелец 26.11.2026: «чтобы подтянулась и аватарка»): на hh превью открывается только под сессией
    # кабинета — его приносит мост, отдаёт портал. Кэш — у браузера смотрящего, сутки.
    @hiring_route('/hh/base/photo/<resume_hash>')
    def hiring_hh_base_photo(resume_hash, ctx):
        content_type, data, _fetched_at = service.hh_base_photo(ctx, resume_hash)
        response = Response(data, mimetype=content_type)
        response.headers['Cache-Control'] = 'private, max-age=86400'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    @hiring_route('/hh/base/<vacancy_key>/resumes')
    def hiring_hh_base_resumes(vacancy_key, ctx):
        return jsonify(_json(service.hh_base_list(ctx, vacancy_key, view=request.args.get('view') or 'new',
                                                  order=request.args.get('order') or 'score',
                                                  page=request.args.get('page') or 1)))

    @hiring_route('/hh/base/resume/<int:row_id>')
    def hiring_hh_base_resume(row_id, ctx):
        """Резюме целиком; ?refresh=1 — окно открыл рекрутер: мост перечитает резюме на hh (владелец 25.11.2026:
        «обновление резюмешки в момент просмотра через наш сайт»)."""
        return jsonify(_json(service.hh_base_get(ctx, row_id, refresh=request.args.get('refresh') == '1')))

    @hiring_route('/hh/base/resume/<int:row_id>/take', methods=('POST',))
    def hiring_hh_base_take(row_id, ctx):
        return jsonify(_json(service.hh_base_take(ctx, row_id)))

    @hiring_route('/hh/base/resume/<int:row_id>/check', methods=('POST',))
    def hiring_hh_base_check(row_id, ctx):
        return jsonify(_json(service.hh_base_check(ctx, row_id)))

    # Номер с hh вручную (владелец 26.11.2026: «в хед хантере указан один номер а в карточки передается другой номер»):
    # {"phone": "+7…"} — у «берут» заводит карточку с ним, у взятого с номером из урезанного показа hh — заменяет номер.
    @hiring_route('/hh/base/resume/<int:row_id>/phone', methods=('POST',))
    def hiring_hh_base_phone(row_id, ctx):
        return jsonify(_json(service.hh_base_set_phone(ctx, row_id, _body())))

    @hiring_route('/hh/base/resume/<int:row_id>/status', methods=('POST',))
    def hiring_hh_base_status(row_id, ctx):
        return jsonify(_json(service.hh_base_status(ctx, row_id, str(_body().get('status') or ''))))

    # «Вернуть в список» из «Отсеяно» (владелец 02.12.2026): кандидат снова в «Новых», бот его больше не отсеивает.
    @hiring_route('/hh/base/resume/<int:row_id>/keep', methods=('POST',))
    def hiring_hh_base_keep(row_id, ctx):
        return jsonify(_json(service.hh_base_keep(ctx, row_id)))

    # Оценка рекрутера (задача IC-5): {"rating": "fit"|"unfit"|null, "reasons": ["other_field", …], "comment": "…"} —
    # «Не подходит» обязательно с причиной; по оценкам бот уточняет критерии отбора вакансии.
    @hiring_route('/hh/base/resume/<int:row_id>/rate', methods=('POST',))
    def hiring_hh_base_rate(row_id, ctx):
        return jsonify(_json(service.hh_base_rate(ctx, row_id, _body())))

    @hiring_route('/hh/base/<vacancy_key>/stats')
    def hiring_hh_base_stats(vacancy_key, ctx):
        """Статистика вакансии: отобрано, оценено, релевантность и её ход, причины, уточнения бота; ?days=7|30|0."""
        return jsonify(_json(service.hh_base_stats(ctx, vacancy_key, request.args.get('days') or 30)))

    @hiring_route('/hh/search/<vacancy_key>', methods=('PUT',))
    def hiring_hh_search_save(vacancy_key, ctx):
        """Поиск по базе для вакансии hh: {"enabled": bool, "portrait": "…", "keywords": ["…"]}."""
        return jsonify(_json(service.hh_search_save(ctx, vacancy_key, _body())))

    @hiring_route('/hh/search/<vacancy_key>/filters', methods=('PUT',))
    def hiring_hh_search_filters(vacancy_key, ctx):
        """Фильтры поиска как на hh (владелец 02.12.2026): {"filters": {"job_search_status": [...], "employment_form":
        [...], "work_format": [...], "experience": [...], "education_level": [...], "age": {"from", "to", "only_with"},
        "salary": {…}, "gender": {"value", "only_with"}}, "auto_screen": bool} → обзор вкладки."""
        return jsonify(_json(service.hh_search_filters(ctx, vacancy_key, _body())))

    @hiring_route('/hh/search/<vacancy_key>/reasons', methods=('POST',))
    def hiring_hh_reason_add(vacancy_key, ctx):
        """Своя причина «Не подходит» у вакансии (владелец 03.12.2026, руководитель): {"label": "…"} → обзор и code."""
        return jsonify(_json(service.hh_reason_add(ctx, vacancy_key, _body()))), 201

    @hiring_route('/hh/search/<vacancy_key>/reasons/<code>', methods=('PATCH',))
    def hiring_hh_reason_edit(vacancy_key, code, ctx):
        """Своя причина — {"label"} / {"active": false}; общая — {"hidden": bool} у этой вакансии → обзор и code."""
        return jsonify(_json(service.hh_reason_edit(ctx, vacancy_key, code, _body())))

    @hiring_route('/hh/search/<vacancy_key>/keywords', methods=('POST',))
    def hiring_hh_search_keywords(vacancy_key, ctx):
        """«Подобрать с ИИ»: {"portrait": "…"} → {"keywords": [...]} (не сохраняет — руководитель правит и сохраняет)."""
        return jsonify({'keywords': service.hh_search_keywords(ctx, vacancy_key, _body())})

    @hiring_route('/hh/search/<vacancy_key>/run', methods=('POST',))
    def hiring_hh_search_run(vacancy_key, ctx):
        return jsonify(_json(service.hh_search_run_now(ctx, vacancy_key)))

    @hiring_route('/hh/search/<vacancy_key>/learn', methods=('POST',))
    def hiring_hh_search_learn(vacancy_key, ctx):
        """«Обновить сейчас» (руководитель): уточнить критерии по оценкам рекрутеров, не дожидаясь сторожа; {"days": 30}
        → статистика вакансии."""
        return jsonify(_json(service.hh_base_learn_now(ctx, vacancy_key, _body().get('days') or 30)))

    @hiring_route('/hh/search/<vacancy_key>/lessons/remove', methods=('POST',))
    def hiring_hh_search_lesson_remove(vacancy_key, ctx):
        """Руководитель убирает уточнение бота: {"text": "…", "days": 30} → статистика вакансии."""
        return jsonify(_json(service.hh_lessons_remove(ctx, vacancy_key, _body())))

    @hiring_route('/integrations/<code>/run', methods=('POST',))
    def hiring_integration_run(code, ctx):
        """«Опросить» — у OLX. Отклики hh.kz мост приносит сам, опрашивать с портала нечего."""
        _manage_only(ctx)
        if code != 'olx':
            return _bad('Такой интеграции нет', 'HIRING_NOT_FOUND', 404)
        received = service.pull_olx()
        with db._get_cursor() as cursor:
            rows = _integrations_payload(cursor)
        return jsonify({'received': received, 'items': rows})

    # Номер WhatsApp найма: состояние сервиса на шлюзе, QR привязки и команды — руководителю.
    @hiring_route('/whatsapp')
    def hiring_whatsapp(ctx):
        return jsonify(_json(service.wa_status(ctx)))

    @hiring_route('/whatsapp/command', methods=('POST',))
    def hiring_whatsapp_command(ctx):
        return jsonify(_json(service.wa_command(ctx, _body().get('action'))))

    @hiring_route('/whatsapp/settings', methods=('PUT',))
    def hiring_whatsapp_settings(ctx):
        return jsonify(_json(service.wa_settings(ctx, _body())))

    @hiring_route('/cards/<int:card_id>/whatsapp')
    def hiring_card_whatsapp(card_id, ctx):
        return jsonify(_json(service.card_whatsapp(ctx, card_id)))

    # Кнопка «WhatsApp» карточки: адрес её чата в окне «Чаты» (нет переписки — пустой чат, написать первым).
    @hiring_route('/cards/<int:card_id>/chat', methods=('POST',))
    def hiring_card_chat(card_id, ctx):
        return jsonify(_json(service.wa_open_card_chat(ctx, card_id)))

    # Окно «Чаты»: переписка с кандидатами из портала (владелец 19.11.2026, hiring/wa_chat.py). Ключ чата —
    # номер «+7…», «wa:…» или «lid:…»: в адресе он кодируется целиком (encodeURIComponent).
    @hiring_route('/wa/chats')
    def hiring_wa_chats(ctx):
        return jsonify(_json(service.wa_chats(ctx, request.args)))

    @hiring_route('/wa/chats/summary')
    def hiring_wa_chat_summary(ctx):
        return jsonify(_json(service.wa_chat_summary(ctx)))

    # Живой канал окна «Чаты» (владелец 20.11.2026: «чаты работают не так быстро и не в реальном времени»): тычок
    # «изменилась переписка карточек …» — окно перечитывает список и открытый чат обычными запросами (wa_live.py).
    # Поток держит нить waitress: мест stream_limit, сверх — 503, и окно остаётся на опросе.
    @hiring_route('/wa/stream')
    def hiring_wa_stream(ctx):
        service.wa_live_check(ctx)
        if listen_connect is None:
            return _bad('Живой канал не подключён — окно обновляется опросом', 'HIRING_WA_LIVE_OFF', 503)
        wa_live.ensure_listener(listen_connect)
        if not wa_live.hub.acquire(stream_limit):
            response = jsonify({"error": "Мест под живые окна нет — окно обновляется опросом",
                                "code": "HIRING_WA_LIVE_BUSY"})
            response.status_code = 503
            response.headers['Retry-After'] = '120'
            return response

        def generate():
            cursor_seq = wa_live.hub.current_seq()
            yield ': connected %d\n\n' % int(time.time())
            deadline = time.monotonic() + wa_live.STREAM_MAX_SECONDS
            while time.monotonic() < deadline:
                cards, cursor_seq = wa_live.hub.wait(cursor_seq, wa_live.HEARTBEAT_SECONDS)
                if cards is None or cards:
                    yield wa_live.frame(cards)
                else:
                    yield ': ping %d\n\n' % int(time.time())
                # Открытое окно держит шлюз в частом опросе (ответ уходит быстрее), как его запросы списка.
                service.wa_live_beat()
            yield wa_live.sse('bye', {'reason': 'lifetime'})

        response = Response(generate(), mimetype='text/event-stream')
        response.headers['Cache-Control'] = 'no-cache'
        response.headers['X-Accel-Buffering'] = 'no'
        # Место возвращается, когда сервер закрывает ответ: у ни разу не прочитанного генератора finally не сработал бы.
        response.call_on_close(wa_live.hub.release)
        return response

    @hiring_route('/wa/chats/<key>/messages')
    def hiring_wa_thread(key, ctx):
        data = service.wa_thread(ctx, key, request.args)
        data['card'] = public_card(data['card'], ctx) if data.get('card') else None
        return jsonify(_json(data))

    @hiring_route('/wa/chats/<key>/send', methods=('POST',))
    def hiring_wa_send(key, ctx):
        upload = None
        # Предел — до чтения тела: файл больше 16 МБ не грузится в память процесса.
        if (request.content_length or 0) > wa_chat.MAX_FILE + 512 * 1024:
            return _bad('Файл больше 16 МБ', 'HIRING_WA_FILE_TOO_LARGE', 413)
        if request.files:
            file_storage = request.files.get('file')
            if file_storage is None or not file_storage.filename:
                return _bad('Приложите файл', 'HIRING_WA_EMPTY')
            upload = (file_storage.read(), file_storage.mimetype, file_storage.filename)
            payload = request.form.to_dict()
        else:
            payload = _body()
        return jsonify(_json(service.wa_send(ctx, key, payload, upload))), 201

    @hiring_route('/wa/chats/<key>/handled', methods=('POST',))
    def hiring_wa_handled(key, ctx):
        return jsonify(_json(service.wa_handled(ctx, key)))

    @hiring_route('/wa/outbox/<int:outbox_id>/retry', methods=('POST',))
    def hiring_wa_outbox_retry(outbox_id, ctx):
        return jsonify(_json(service.wa_outbox_retry(ctx, outbox_id)))

    @hiring_route('/wa/outbox/<int:outbox_id>', methods=('DELETE',))
    def hiring_wa_outbox_discard(outbox_id, ctx):
        return jsonify(_json(service.wa_outbox_discard(ctx, outbox_id)))

    @hiring_route('/wa/templates', methods=('GET', 'POST'))
    def hiring_wa_templates(ctx):
        if request.method == 'POST':
            return jsonify(_json(service.wa_template_save(ctx, None, _body()))), 201
        return jsonify(_json(service.wa_templates_list(ctx)))

    @hiring_route('/wa/templates/<int:template_id>', methods=('PATCH', 'DELETE'))
    def hiring_wa_template(template_id, ctx):
        if request.method == 'DELETE':
            return jsonify(_json(service.wa_template_delete(ctx, template_id)))
        return jsonify(_json(service.wa_template_save(ctx, template_id, _body())))

    @hiring_route('/notifications/seen', methods=('POST',))
    def hiring_notifications_seen(ctx):
        with db._get_cursor() as cursor:
            cleared = queries.mark_all_seen(cursor, ctx['user_id'], rules.now_almaty())
        return jsonify({'cleared': cleared})

    # HR-процесс, очередь 1 (hr_process/routes.py): заявки на найм, согласование, должности, маршрут,
    # статус месячной задачи — в этом же Blueprint, с тем же входом в раздел.
    if hr_service is not None:
        from hr_process.routes import register_routes as _register_hr_routes
        _register_hr_routes(hiring_route, hr_service=hr_service)

    # «Нелинейные вакансии» (hiring/nl_routes.py): вакансии с резюме кандидатов, статистика отчёта рекрутера и выгрузки.
    nl_routes.register(hiring_route, service=service, to_json=_json, xlsx=_xlsx)

    return bp


def _date(value):
    text = str(value or '').strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text[:10]).date()
    except ValueError:
        return None


def _number(value):
    try:
        return float(value) if value not in (None, '') else None
    except (TypeError, ValueError):
        return None


# ─── Сервис номера WhatsApp найма на шлюзе (wa_bridge/) ──────────────────────

def build_hiring_wa_agent_blueprint(*, service, build_cors_preflight_response):
    """Ручки сервиса WhatsApp на шлюзе. Без логина портала: сервис доказывает, что он шлюз, подписью
    Ed25519 — тем же протоколом и ключами, что мост «Касаний» и автоинформатор (cdr/agent_auth.py,
    открытые ключи — CDR_AGENT_KEYS).

        POST /api/hiring/wa/agent/poll          {state, detail, ack, features} → {command, next_poll_sec, resend?}
        POST /api/hiring/wa/agent/events        {events: [...]}      → {accepted, outcomes}
        POST /api/hiring/wa/agent/media/<id>    файл сообщения телом → {stored}; 404 — сообщение ещё не дошло
        POST /api/hiring/wa/agent/outbox/<id>/file  файл ответа из окна «Чаты» — шлюзу для отправки кандидату
    """
    from cdr import agent_auth
    from cdr import config as cdr_config

    bp = Blueprint('hiring_wa_agent', __name__, url_prefix='/api/hiring/wa/agent')

    def _authenticate():
        raw_keys = cdr_config.agent_keys_raw()
        if not raw_keys:
            return _bad('Шлюз не настроен на сервере: нет открытых ключей', 'HIRING_WA_NOT_READY', 503)
        try:
            keys = agent_auth.parse_public_keys(raw_keys)
        except ValueError as exc:
            log.error('WhatsApp найма: CDR_AGENT_KEYS задан с ошибкой: %s', exc)
            return _bad('Шлюз не настроен на сервере: ключи заданы с ошибкой', 'HIRING_WA_NOT_READY', 503)
        kid, reason = agent_auth.verify(request.headers, request.method, request.path, request.get_data(cache=True), keys)
        if kid is None:
            log.warning('WhatsApp найма: сервис шлюза не авторизован — %s', reason)
            return _bad('Шлюз не авторизован', 'HIRING_WA_UNAUTHORIZED', 401)
        return None

    def agent_route(rule):
        def decorator(handler):
            @bp.route(rule, methods=['POST', 'OPTIONS'], endpoint='hiring_wa_agent_' + handler.__name__)
            @wraps(handler)
            def wrapper():
                if request.method == 'OPTIONS':
                    return build_cors_preflight_response()
                refusal = _authenticate()
                if refusal is not None:
                    return refusal
                try:
                    return jsonify(handler(request.get_json(silent=True) or {}))
                except HiringError as exc:
                    return _bad(exc.message, exc.code, exc.status)
                except Exception:  # noqa: BLE001
                    log.exception('WhatsApp найма: ошибка в ручке сервиса %s', rule)
                    return _bad('Внутренняя ошибка', 'HIRING_WA_INTERNAL', 500)
            return wrapper
        return decorator

    @agent_route('/poll')
    def poll(payload):
        return service.wa_poll(payload)

    @agent_route('/events')
    def events(payload):
        return service.wa_events(payload)

    # Файл сообщения: id — в пути (путь входит в подпись), файл — телом (sha256 тела тоже в подписи).
    @bp.route('/media/<wa_id>', methods=['POST', 'OPTIONS'], endpoint='hiring_wa_agent_media')
    def media(wa_id):
        if request.method == 'OPTIONS':
            return build_cors_preflight_response()
        refusal = _authenticate()
        if refusal is not None:
            return refusal
        try:
            return jsonify(service.wa_media(wa_id, request.get_data(cache=True)))
        except HiringError as exc:
            return _bad(exc.message, exc.code, exc.status)
        except Exception:  # noqa: BLE001
            log.exception('WhatsApp найма: файл сообщения не сохранён')
            return _bad('Внутренняя ошибка', 'HIRING_WA_INTERNAL', 500)

    # Файл исходящего сообщения (окно «Чаты»): шлюз забирает его, чтобы отправить кандидату. POST — как у всех
    # ручек шлюза: подпись покрывает метод, путь и тело (пустое).
    @bp.route('/outbox/<int:outbox_id>/file', methods=['POST', 'OPTIONS'], endpoint='hiring_wa_agent_outbox_file')
    def outbox_file(outbox_id):
        if request.method == 'OPTIONS':
            return build_cors_preflight_response()
        refusal = _authenticate()
        if refusal is not None:
            return refusal
        try:
            data, ctype = service.wa_outbox_file(outbox_id)
        except HiringError as exc:
            return _bad(exc.message, exc.code, exc.status)
        except Exception:  # noqa: BLE001
            log.exception('WhatsApp найма: файл исходящего сообщения не отдан шлюзу')
            return _bad('Внутренняя ошибка', 'HIRING_WA_INTERNAL', 500)
        return Response(data, mimetype=ctype)

    return bp


# ─── Мост hh.kz на шлюзе (cdr_bridge/hh_bridge.py) ───────────────────────────

def build_hiring_hh_agent_blueprint(*, service, build_cors_preflight_response):
    """Мост hh.kz на шлюзе (владелец 23.11.2026). Без логина портала: мост доказывает, что он шлюз, подписью Ed25519 —
    тем же протоколом и ключами, что мост «Касаний» и сервис WhatsApp найма (cdr/agent_auth.py, CDR_AGENT_KEYS).

        POST /api/hiring/hh/agent/push   {session, detail, account, vacancies, items} → {results, settings, next_poll_sec}
        POST /api/hiring/hh/agent/tasks  {done, wait} → {accepted, tasks, wait_sec} — длинный опрос заданий поиска по
                                         базе резюме (владелец 25.11.2026): ответ сразу, как появится задание
    """
    from cdr import agent_auth
    from cdr import config as cdr_config

    bp = Blueprint('hiring_hh_agent', __name__, url_prefix='/api/hiring/hh/agent')

    def _refusal():
        """Подпись шлюза: None — проверена, иначе готовый отказ."""
        raw_keys = cdr_config.agent_keys_raw()
        if not raw_keys:
            return _bad('Шлюз не настроен на сервере: нет открытых ключей', 'HIRING_HH_NOT_READY', 503)
        try:
            keys = agent_auth.parse_public_keys(raw_keys)
        except ValueError as exc:
            log.error('Мост hh: CDR_AGENT_KEYS задан с ошибкой: %s', exc)
            return _bad('Шлюз не настроен на сервере: ключи заданы с ошибкой', 'HIRING_HH_NOT_READY', 503)
        kid, reason = agent_auth.verify(request.headers, request.method, request.path, request.get_data(cache=True), keys)
        if kid is None:
            log.warning('Мост hh: шлюз не авторизован — %s', reason)
            return _bad('Шлюз не авторизован', 'HIRING_HH_UNAUTHORIZED', 401)
        return None

    @bp.route('/push', methods=['POST', 'OPTIONS'], endpoint='hiring_hh_agent_push')
    def push():
        if request.method == 'OPTIONS':
            return build_cors_preflight_response()
        refusal = _refusal()
        if refusal is not None:
            return refusal
        try:
            return jsonify(_json(service.hh_agent_push(request.get_json(silent=True) or {})))
        except HiringError as exc:
            return _bad(exc.message, exc.code, exc.status)
        except Exception:  # noqa: BLE001
            log.exception('Мост hh: доклад не принят')
            return _bad('Внутренняя ошибка', 'HIRING_HH_INTERNAL', 500)

    @bp.route('/tasks', methods=['POST', 'OPTIONS'], endpoint='hiring_hh_agent_tasks')
    def tasks():
        if request.method == 'OPTIONS':
            return build_cors_preflight_response()
        refusal = _refusal()
        if refusal is not None:
            return refusal
        try:
            return jsonify(_json(service.hh_agent_tasks(request.get_json(silent=True) or {})))
        except HiringError as exc:
            return _bad(exc.message, exc.code, exc.status)
        except Exception:  # noqa: BLE001
            log.exception('Мост hh: задания поиска по базе не отданы')
            return _bad('Внутренняя ошибка', 'HIRING_HH_INTERNAL', 500)

    return bp


# ─── Внешний вход откликов ───────────────────────────────────────────────────

def build_hiring_external_blueprint(*, db, service, partner_auth, partner_scopes, partner_journal, rate_limiter):
    """POST /api/hiring/external/responses — отклики с площадок по ключу партнёра (область
    «Отклики в воронку найма»). Тело: один отклик или {"items": [...]} до EXTERNAL_MAX_ITEMS.
    Поля отклика: source (код источника: kaspi, target, …), full_name, phone, city, vacancy,
    campaign, ref, received_at, comment."""
    bp = Blueprint('hiring_external', __name__, url_prefix='/api/hiring/external')
    scope = partner_scopes.HIRING_LEADS

    @bp.route('/responses', methods=['POST', 'OPTIONS'])
    def external_responses():
        if request.method == 'OPTIONS':
            return '', 204
        presented = partner_auth.presented_from(request.headers)
        status, key = partner_auth.lookup(db, presented, scope=scope)
        if status == partner_auth.NOT_READY:
            return _bad('Приём откликов не настроен', 'HIRING_API_NOT_READY', 503)
        if status == partner_auth.ERROR:
            return _bad('Ключ не проверен — попробуйте позже', 'HIRING_API_UNAVAILABLE', 503)
        if status in (partner_auth.UNKNOWN, partner_auth.REVOKED):
            return _bad('Ключ не принят', 'HIRING_API_UNAUTHORIZED', 401)
        if status == partner_auth.NO_SCOPE:
            partner_journal.record(db, key, scope=scope, endpoint='POST /api/hiring/external/responses',
                                   outcome='forbidden', summary='нет области')
            return _bad('У ключа нет области «Отклики в воронку найма»', 'HIRING_API_FORBIDDEN', 403)
        allowed, retry_after = rate_limiter.allow(key['id'])
        if not allowed:
            response = _bad('Слишком часто — подождите', 'HIRING_API_RATE_LIMITED', 429)
            response[0].headers['Retry-After'] = str(int(retry_after or 1))
            return response
        if (request.content_length or 0) > EXTERNAL_MAX_BODY:
            return _bad('Тело запроса больше 256 КБ', 'HIRING_API_TOO_BIG', 413)
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return _bad('Ожидается JSON-объект', 'HIRING_API_BAD_REQUEST')
        items = body.get('items') if isinstance(body.get('items'), list) else [body]
        if not items or len(items) > EXTERNAL_MAX_ITEMS:
            return _bad('От 1 до %d откликов за запрос' % EXTERNAL_MAX_ITEMS, 'HIRING_API_BAD_REQUEST')
        source_code = str(body.get('source') or (items[0].get('source') if isinstance(items[0], dict) else '') or '').strip().lower()
        if not source_code:
            return _bad('Укажите source — код источника (kaspi, target, …)', 'HIRING_API_BAD_REQUEST')
        try:
            results = service.external_intake(items, source_code=source_code, actor_label='Партнёр: %s' % (key.get('name') or key['id']))
        except HiringError as exc:
            partner_journal.record(db, key, scope=scope, endpoint='POST /api/hiring/external/responses',
                                   outcome='rejected', summary=exc.message[:200])
            return _bad(exc.message, exc.code, exc.status)
        created = sum(1 for row in results if row['status'] == 'created')
        partner_journal.record(db, key, scope=scope, endpoint='POST /api/hiring/external/responses', outcome='ok',
                               summary='%s: %d новых из %d' % (source_code, created, len(results)),
                               details={'source': source_code, 'created': created, 'total': len(results)})
        # Партнёру — только «принят / не телефон»: чем кончился приём внутри (новая карточка, повтор по
        # открытой, телефон действующего сотрудника) и номера карточек — наши персональные данные,
        # по ним внешняя сторона перебором узнавала бы, кто у нас сотрудник и кто в найме.
        public = [{'status': 'accepted' if row['status'] in ('created', 'repeat', 'employee') else 'invalid',
                   'phone': row.get('phone')} for row in results]
        return jsonify({'results': public, 'accepted': sum(1 for row in public if row['status'] == 'accepted')})

    return bp


# ─── Анкета по QR (задача IC-373) ────────────────────────────────────────────

def build_hiring_apply_blueprint(*, service, secret, is_allowed_origin, build_cors_preflight_response, clock=time.time,
                                 remote_addr=None, guard=None):
    """GET/POST /api/hiring/apply — анкета кандидата со страницы icorehub.kz/job, без входа в портал. Защита — слоями,
    см. hiring/apply.py. secret — секрет сервера, общий у всех копий API (задачу, выданную одной копией, принимает
    другая). remote_addr — () -> адрес соединения (по умолчанию request.remote_addr: его же переписывает waitress, если
    когда-нибудь доверит прокси; левый край X-Forwarded-For пишет сам клиент — ему не верим). guard — потолки потока
    процесса (apply.FloodGuard): поток на анкету не занимает потоки сервера и соединения с базой, нужные порталу."""
    bp = Blueprint('hiring_apply', __name__, url_prefix='/api/hiring/apply')
    keys = apply.Keys(secret)
    address = remote_addr or (lambda: request.remote_addr)
    guard = guard or apply.FloodGuard()

    def _flooded(kind, what):
        count = guard.rejected(kind)
        if count:
            log.warning('Анкета по QR: %s — отбито без базы: %d за минуту', what, count)
        return _busy(apply.FLOOD_RETRY_AFTER)

    def _busy(retry_after):
        # Тот же ответ, что на общем потолке анкет: страница покажет «очень много анкет — попробуй позже».
        response = _bad('Сейчас очень много анкет — попробуй через 10 минут', 'APPLY_BUSY', 429)
        response[0].headers['Retry-After'] = str(retry_after)
        return response

    def _accepted():
        # Один ответ на всё принятое: новая карточка, повтор, сотрудник, ловушка, повтор задачи, телефон за сутки.
        return jsonify({'ok': True})

    def _closed():
        return jsonify({'open': False, 'error': 'Приём анкет сейчас закрыт', 'code': 'APPLY_CLOSED'}), 410

    @bp.route('', methods=['GET', 'POST', 'OPTIONS'], strict_slashes=False, endpoint='hiring_apply')
    def hiring_apply():
        if request.method == 'OPTIONS':
            return build_cors_preflight_response()
        if request.method == 'GET':
            if not guard.allow('get'):
                return _flooded('get', 'поток запросов задач выше потолка процесса')
            try:
                state = service.apply_state()
            except Exception:  # noqa: BLE001
                log.exception('Анкета по QR: состояние не прочитано')
                return _bad('Анкета временно недоступна — попробуй через минуту', 'APPLY_UNAVAILABLE', 503)
            if not state['open']:
                return jsonify({'open': False})
            maxnumber = apply.maxnumber_for(state['recent'], guard.issued())
            challenge = apply.issue_challenge(keys, now=clock(), maxnumber=maxnumber)
            return jsonify({'open': True, 'challenge': challenge, 'min_fill': apply.MIN_FILL_SECONDS})
        # Браузер со страницы шлёт Origin всегда; без него или с чужим — не наша страница.
        if not is_allowed_origin(request.headers.get('Origin')):
            return _bad('Отправка возможна только со страницы анкеты', 'APPLY_ORIGIN', 403)
        # Длина — обязательно: страница шлёт её всегда, а тело частями без длины прочиталось бы целиком.
        if request.content_length is None or request.content_length > apply.MAX_BODY:
            return _bad('Слишком большая анкета', 'APPLY_TOO_BIG', 413)
        try:
            body = request.get_json(silent=True)
        except Exception:  # noqa: BLE001 — вложенность глубже стека разбора: не ValueError, silent её не ловит
            body = None
        if not isinstance(body, dict):
            return _bad('Ожидается анкета', 'APPLY_BAD_REQUEST')
        verdict, nonce, expires = apply.check_solution(keys, body.get('proof'), now=clock())
        if verdict == 'expired':
            return _bad('Страница была открыта слишком долго — отправляем заново', 'APPLY_EXPIRED', 409)
        if verdict == 'bad':
            return _bad('Не получилось отправить — обнови страницу', 'APPLY_BAD_PROOF')
        form = body.get('form') if isinstance(body.get('form'), dict) else {}
        if verdict == 'too_fast' or str(form.get(apply.HONEYPOT_FIELD) or '').strip():
            # Скрипт: страница сама так быстро не шлёт и поле-ловушку человек не видит. Отвечаем как принятой — бот не
            # узнает, что его отсекли, и не станет подстраиваться.
            log.info('Анкета по QR: отсечён бот (%s)', 'рано' if verdict == 'too_fast' else 'ловушка')
            return _accepted()
        form, errors = apply.clean_form(form)
        if errors:
            return jsonify({'error': 'Проверь анкету', 'code': 'APPLY_INVALID', 'fields': errors}), 400
        # До базы доходят только анкеты с решённой задачей и чистыми полями — и те по ведру и по местам: поток таких
        # анкет не займёт соединения пула, нужные порталу. Решение задачи при отказе не тратится (её отметка — в базе).
        if not guard.allow('post'):
            return _flooded('post', 'поток анкет выше потолка процесса')
        with guard.db_slot() as got:
            if not got:
                return _flooded('slots', 'все места приёма в базу заняты')
            try:
                outcome, _card_id = service.apply_form(
                    form, phone_key=apply.phone_key(keys, form['phone']), client_key=apply.client_key(keys, address()),
                    nonce=nonce, expires=expires)
            except Exception:  # noqa: BLE001
                log.exception('Анкета по QR: не принята')
                return _bad('Не получилось отправить — попробуй ещё раз через минуту', 'APPLY_UNAVAILABLE', 503)
        if outcome == 'closed':
            return _closed()
        if outcome == 'limited':
            log.warning('Анкета по QR: потолок — анкета не принята')
            return _busy(600)
        log.info('Анкета по QR: %s', outcome)
        return _accepted()

    return bp
