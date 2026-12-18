# -*- coding: utf-8 -*-
"""Области доступа ключа партнёра: что именно ключ открывает. Чистая логика.

Одна область — одна дверь портала. Ручка сверяет ключ со своей областью
(auth.lookup); супер-админ в «Ключах» выбирает области при выпуске и меняет их
позже. Новая внешняя ручка = новая строка здесь и проверка в самой ручке.
"""

from collections import namedtuple

Scope = namedtuple('Scope', 'code title hint endpoints header')

KNOWLEDGE = 'knowledge'
SIGN_LINKS = 'sign_links'
DRIVER_EDO = 'driver_edo'
CRM_EMBED = 'crm_embed'
OLX_CHATS = 'olx_chats'
HIRING_LEADS = 'hiring_leads'
BINOTEL_CALLS = 'binotel_calls'
SITE_LEADS = 'site_leads'
OP_PHONE_STATUSES = 'op_phone_statuses'
CC_REQUESTS = 'cc_requests'

SCOPES = (
    Scope(KNOWLEDGE, 'Ручка знаний',
          'Материал помощника вики в правах оператора СЗоВ: партнёр присылает парк и вопрос, '
          'получает куски статей, куда регистрировать водителя, карточку парка с акциями, '
          'офисы и комиссии; список статей со ссылками — весь, и вебхуком при каждом его '
          'изменении; текст статьи целиком; действующие акции парка одним списком. Для ИИ Syntony.',
          ('POST /api/knowledge/search', 'GET /api/knowledge/parks', 'GET /api/knowledge/ping',
           'GET /api/knowledge/articles', 'GET /api/knowledge/articles/{id}',
           'GET /api/knowledge/promotions',
           'GET|PUT|DELETE /api/knowledge/webhook'),
          'X-Api-Key'),
    Scope(SIGN_LINKS, 'Ссылки на подписание',
          'Ссылки eGov на подписание документов по списку ИИН — внешний вход раздела '
          '«Ссылка на подписание».',
          ('POST /api/sign_links/external/links',),
          'X-Api-Key'),
    Scope(DRIVER_EDO, 'ЭДО водителя',
          'Статусы АВР водителя по ИИН за три последних месяца — живым запросом в Sapar, как '
          'кнопка «Обновить статус» в CRM, — и с какого числа он на Sapar. ФИО, телефон и '
          'суммы не отдаются. Для ИИ Syntony.',
          ('POST /api/edo/external/driver',),
          'X-Api-Key'),
    Scope(CRM_EMBED, 'Окно «Чатов ОП» в CRM',
          'Сервер CRM получает ссылку на окно чатов для своего пользователя — вход без '
          'пароля iCORE.',
          ('POST /api/wazzup/embed/launch',),
          'Authorization: Bearer или X-Api-Key'),
    Scope(OLX_CHATS, 'Чаты OLX',
          'Чаты девяти кабинетов OLX: список чатов и журнал откликов, переписка с '
          'кандидатом, ответ ему от имени кабинета и подписка на события вебхуком '
          '(новое сообщение, наш ответ).',
          ('GET /api/olx/cabinets', 'GET /api/olx/threads', 'GET /api/olx/threads/{cabinet}/{thread}',
           'POST /api/olx/threads/{cabinet}/{thread}/messages', 'GET /api/olx/journal',
           'GET|PUT|DELETE /api/olx/webhook'),
          'X-Api-Key'),
    Scope(HIRING_LEADS, 'Отклики в воронку найма',
          'Площадки и лид-формы (Kaspi, таргет, свой сайт) присылают отклики кандидатов — '
          'ФИО, телефон, город, вакансия, кампания; отклик попадает в колонку «Отклики» '
          'раздела «Воронка найма», дубли по телефону склеиваются.',
          ('POST /api/hiring/external/responses',),
          'X-Api-Key'),
    Scope(BINOTEL_CALLS, 'Звонки Binotel',
          'Звонки менеджеров «Фронт офисов» с линий Binotel удалённого КЦ: каждый звонок '
          'сразу после окончания приходит вебхуком (исход, ожидание, разговор, запись); '
          'история звонков, ссылка на запись и кто на какой линии. Для CRM.',
          ('GET /api/calls', 'GET /api/calls/{id}', 'GET /api/calls/{id}/recording',
           'GET /api/calls/operators', 'GET|PUT|DELETE /api/calls/webhook'),
          'X-Api-Key'),
    Scope(SITE_LEADS, 'Заявки водителей с сайта',
          'Формы сайта на Тильде (tez-driver.kz) присылают заявки водителей приёмщиком «Webhook»: имя, телефон и '
          'ответы анкеты. Заявка встаёт в базу автообзвона Тез КЦ и первой уходит следующему свободному оператору; '
          'повтор того же номера склеивается. В Тильде: Webhook URL — адрес ручки, API METHOD — HEADER, имя '
          'ключа X-Api-Key. Ключ выпускается с отделом Тез КЦ.',
          ('POST /api/dial_list/external/tilda',),
          'X-Api-Key'),
    Scope(OP_PHONE_STATUSES, 'Статусы ОП в iCORE Phone',
          'Статусы сотрудников отдела продаж в iCORE Phone: каждая смена статуса (Активный, '
          'Исход, Автодозвон, перерывы, Тренинг, Офлайн, Не в сети) сразу приходит вебхуком, '
          'текущие статусы всех — списком. Фазы звонка не передаются. Для Syntony.',
          ('GET /api/phone-statuses', 'GET /api/phone-statuses/ping',
           'GET|PUT|DELETE /api/phone-statuses/webhook'),
          'X-Api-Key'),
    Scope(CC_REQUESTS, 'Запросы КЦ из чата Тез',
          'Внутренний чат Тез создаёт запросы в «Запросы КЦ» отдела Тез КЦ: справочник отделов, типов, '
          'полей и причин; запрос от имени сотрудника iCORE, с которым связан аккаунт Тез (связь — '
          'кодом на почту сотрудника); переписка и возврат в работу; события вебхуком — принят, статус, '
          'ответ отдела, решён или отменён. Источник запроса в iCORE — «Чат Тез».',
          ('GET /api/cc-requests/ping', 'GET /api/cc-requests/catalog', 'POST|GET /api/cc-requests/links',
           'POST /api/cc-requests/links/{id}/confirm', 'GET|DELETE /api/cc-requests/links/{external_user_id}',
           'POST|GET /api/cc-requests/requests', 'GET /api/cc-requests/requests/{id}',
           'POST /api/cc-requests/requests/{id}/messages', 'POST /api/cc-requests/requests/{id}/reopen',
           'PUT|GET|DELETE /api/cc-requests/contacts/{external_id}',
           'GET /api/cc-requests/accounts/{kind}/{id}/requests', 'GET|PUT|DELETE /api/cc-requests/webhook'),
          'X-Api-Key'),
)
BY_CODE = {scope.code: scope for scope in SCOPES}
ORDER = {scope.code: index for index, scope in enumerate(SCOPES)}


def normalize(values):
    """Список кодов → проверенный список в порядке справочника. ValueError — чужой код."""
    if values is None:
        return []
    if isinstance(values, str):
        values = [values]
    cleaned = []
    for value in values:
        code = str(value or '').strip().lower()
        if not code:
            continue
        if code not in BY_CODE:
            raise ValueError('неизвестная область доступа: %s' % code[:40])
        if code not in cleaned:
            cleaned.append(code)
    return sorted(cleaned, key=ORDER.get)


def titles(codes):
    return [BY_CODE[code].title for code in (codes or ()) if code in BY_CODE]


def catalog():
    """Справочник для интерфейса — что показать в списке областей."""
    return [{'code': scope.code, 'title': scope.title, 'hint': scope.hint,
             'endpoints': list(scope.endpoints), 'header': scope.header}
            for scope in SCOPES]
