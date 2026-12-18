# -*- coding: utf-8 -*-
"""«Запросы КЦ» для чата Тез: внешний вход по ключу партнёра (18.12.2026).

Владелец, 18.12.2026: «Для разработчика Тез, чтобы реализовать отправку запросов в их
внутреннем чате в iCORE, нужно написать полную документацию по запросам в Тез КЦ, так же нужно
сделать полноценный API получения всего перечня запросов с полными настройками и с возможностью
отправлять запросы, … вплоть до вебхуков, когда запросы выполняются. А в самих запросах указывать,
что источник. Так же нужно продумать и сделать вариант связи операторских наших аккаунтов с их
аккаунтами безопасно через email».

Что здесь (ручки — partner_routes.py, договор с Тез — docs/TEZ_CC_REQUESTS_API.md):

* **Справочник** — всё, из чего Тез собирает форму запроса у себя в чате: отделы-получатели и
  их типы запросов с обязательными полями, номером заказа и файлами, сроки, дерево причин с
  подсказкой «какой отдел и тип подставить», статусы с подписями отдела. Версия — отпечаток
  содержимого: изменился справочник — событие catalog.changed.

* **Запрос из чата** — те же правила, что у окна запроса в карточке звонка (service._request_form):
  отдел, тип, обязательные поля, заказ, файлы. Причина — из дерева, ветка — по аккаунту
  (водитель, клиент). Источник — «Чат Тез», в запросе остаётся чат, из которого он пришёл.
  Повтор того же POST с тем же external_id отдаёт тот же запрос, второго не заводит.

* **Автор — сотрудник iCORE, а не «партнёр».** Аккаунт Тез связывается с учёткой iCORE: Тез
  называет почту своего пользователя, iCORE находит сотрудника Тез КЦ с этой почтой в карточке
  и шлёт ему код на почту; сотрудник вводит код в Тез (или подтверждает связь в разделе
  «Запросы КЦ» — если письмо не дошло). Связь появляется, только когда один человек держит и
  аккаунт Тез, и почту (или учётку iCORE): чужую почту в Тез вписать можно, а код с неё — нет.
  Дальше запросы из чата создаются от имени сотрудника, с его правами: переписка, возврат в
  работу — как у него в портале. Уволенный сотрудник — связь не действует.

* **События** — вебхуком по общей схеме партнёров (partner_keys/webhooks.py): подпись HMAC,
  повторы, журнал доставок. Источник событий — сама переписка запроса (каждое изменение пишет в
  неё строку): после каждой записи сервис зовёт emit_request, а сторож раз в минуту добирает то,
  что не ушло сразу. Отправленное отмечается в той же транзакции, что и событие в очереди, —
  событие не теряется и не повторяется. Строки, которые прислал сам партнёр, ему не возвращаются.
"""

import base64
import binascii
import hashlib
import html as html_module
import json
import logging
import os
import threading
import time
from datetime import datetime, timedelta

from common import mailer as default_mailer
from partner_keys import scopes as partner_scopes
from partner_keys import webhooks as partner_webhooks

from . import access, files, partner_queries as pq, queries, rules, telegram, transport
from .service import CardError

log = logging.getLogger(__name__)

SCOPE = partner_scopes.CC_REQUESTS
API_VERSION = '1.1'
DEPARTMENT_CODE = 'tez'
CATALOG_FEED = 'cc_requests.catalog'

EVENT_CREATED = 'request.created'
EVENT_STATUS = 'request.status_changed'
EVENT_ASSIGNED = 'request.assigned'
EVENT_TRANSFERRED = 'request.transferred'
EVENT_REOPENED = 'request.reopened'
EVENT_MESSAGE = 'request.message'
EVENT_REASON = 'request.reason_changed'
EVENT_LINK_CONFIRMED = 'link.confirmed'
EVENT_LINK_REVOKED = 'link.revoked'
EVENT_CATALOG = 'catalog.changed'
EVENT_PING = partner_webhooks.PING_EVENT
EVENTS = (EVENT_CREATED, EVENT_STATUS, EVENT_ASSIGNED, EVENT_TRANSFERRED, EVENT_REOPENED, EVENT_MESSAGE,
          EVENT_REASON, EVENT_LINK_CONFIRMED, EVENT_LINK_REVOKED, EVENT_CATALOG)

# Строки истории, которые партнёру событием не нужны: доставка в Telegram-группу и кто следит
# за запросом в портале — внутренняя кухня отдела.
_EVENT_ROWS = {
    rules.EVENT_TAKEN: EVENT_ASSIGNED, rules.EVENT_ASSIGNED: EVENT_ASSIGNED,
    rules.EVENT_TRANSFERRED: EVENT_TRANSFERRED, rules.EVENT_REOPENED: EVENT_REOPENED,
    rules.EVENT_TOPIC_CORRECTED: EVENT_REASON,
}

# Статус для партнёра — код стадии; «Отменён» у нас по историческим причинам 'failed' (колонка
# «Сделка провалена» доски Битрикс24), партнёру — понятное 'cancelled'.
_PARTNER_STATUS = {rules.STAGE_FAILED: 'cancelled'}
_STAGE_OF_STATUS = {value: key for key, value in _PARTNER_STATUS.items()}
PARTNER_STATUSES = tuple(_PARTNER_STATUS.get(stage, stage) for stage in rules.REQUEST_STAGES)

# Файлы через API — base64 в JSON или multipart: каждый до 20 МБ (в Telegram-группу уходят до
# 50 МБ, но JSON с base64 на 6 таких файлов — уже сотни мегабайт тела), все вместе — до 30 МБ.
FILE_MAX_BYTES = 20 * 1024 * 1024
FILES_TOTAL_MAX_BYTES = 30 * 1024 * 1024
MESSAGE_LIMIT = 3000
REASON_LIMIT = rules.NOTE_LIMIT
LIST_LIMIT_MAX = 100
# Сторож: какие строки переписки добирать (старше 10 с — их не застанем посреди записи) и как
# долго помнить отправленное (окно сторожа — двое суток, с запасом).
SWEEP_WINDOW = timedelta(days=2)
SWEEP_DELAY = timedelta(seconds=10)
EMITTED_KEEP = timedelta(days=7)


class PartnerError(Exception):
    """Отказ партнёру: message — по-русски, code — для его программы, status — HTTP, fields —
    {поле: что не так}, extra — дополнительные поля ответа (например attempts_left)."""

    def __init__(self, message, code, status=400, fields=None, extra=None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status
        self.fields = fields or None
        self.extra = extra or {}

    @classmethod
    def from_card(cls, error):
        """Отказ сервиса раздела → отказ партнёру: тексты те же, коды — свои у API."""
        code = {
            'REQUEST_EMPTY': 'CC_INVALID', 'REQUEST_INVALID': 'CC_INVALID', 'REQUEST_BAD_DESTINATION': 'CC_INVALID',
            'REQUEST_BAD_TYPE': 'CC_INVALID', 'REQUEST_TOO_MANY_FILES': 'CC_INVALID',
            'REQUEST_FILE_TOO_LARGE': 'CC_FILE_TOO_LARGE', 'REQUEST_STORAGE': 'CC_STORAGE_UNAVAILABLE',
            'REQUEST_NOT_FOUND': 'CC_NOT_FOUND', 'REQUEST_FORBIDDEN': 'CC_AUTHOR_NOT_ALLOWED',
            'REQUEST_CLOSED': 'CC_REQUEST_CLOSED', 'REQUEST_NOT_DELIVERED': 'CC_NOT_DELIVERED',
            'REQUEST_SEND_FAILED': 'CC_NOT_DELIVERED', 'REQUEST_REOPEN_FORBIDDEN': 'CC_REOPEN_FORBIDDEN',
        }.get(error.code, 'CC_INVALID' if error.status == 400 else 'CC_FAILED')
        fields = None
        if error.fields:
            # Имена полей формы портала → имена полей API.
            names = {'body': 'text', 'destination': 'destination_id', 'type': 'type_id'}
            fields = {}
            for key, value in error.fields.items():
                if key.startswith('field:'):
                    fields['fields.%s' % key[6:]] = value
                else:
                    fields[names.get(key, key)] = value
        return cls(error.message, code, error.status, fields)


def partner_status(stage):
    return _PARTNER_STATUS.get(stage, stage)


def inbound_index(index):
    """Справочник причин без дерева исходящих звонков: {id: узел} только входящих."""
    return {node_id: node for node_id, node in (index or {}).items()
            if (node.get('direction') or rules.DIRECTION_IN) == rules.DIRECTION_IN}


def stage_of(status):
    """Код статуса партнёра → стадия. None — такого статуса нет."""
    stage = _STAGE_OF_STATUS.get(status, status)
    return stage if stage in rules.REQUEST_STAGES else None


def _iso(value):
    """Наивное время Алматы → ISO с +05:00, как у остальных ручек партнёров."""
    if value is None:
        return None
    if hasattr(value, 'tzinfo') and hasattr(value, 'hour'):
        if value.tzinfo is None:
            value = value.replace(tzinfo=rules.ALMATY)
        return value.isoformat(timespec='seconds')
    return value.isoformat() if hasattr(value, 'isoformat') else str(value)


def _int_or_none(value, field):
    if value in (None, ''):
        return None
    if isinstance(value, bool):
        raise PartnerError('%s — число' % field, 'CC_INVALID', fields={field: 'Нужно число'})
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise PartnerError('%s — число' % field, 'CC_INVALID', fields={field: 'Нужно число'})
    if number <= 0:
        raise PartnerError('%s — положительное число' % field, 'CC_INVALID', fields={field: 'Нужно число больше нуля'})
    return number


def decode_files(raw):
    """Файлы из JSON: [{name, mime, content_base64}] → [{name, mime, data}]. PartnerError — не так.

    content_base64 — чистый base64 или data URL («data:image/png;base64,…»)."""
    if raw in (None, ''):
        return []
    if not isinstance(raw, list):
        raise PartnerError('files — список файлов', 'CC_INVALID', fields={'files': 'Нужен список'})
    if len(raw) > rules.REQUEST_FILES_LIMIT:
        raise PartnerError('Не больше %d файлов за раз' % rules.REQUEST_FILES_LIMIT, 'CC_INVALID',
                           fields={'files': 'Слишком много файлов'})
    result, total = [], 0
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise PartnerError('files[%d] — объект {name, mime, content_base64}' % index, 'CC_INVALID')
        content = str(item.get('content_base64') or '')
        mime = str(item.get('mime') or '').strip()[:128] or None
        if content.startswith('data:') and ',' in content:
            head, content = content.split(',', 1)
            mime = mime or head[5:].split(';', 1)[0][:128] or None
        try:
            data = base64.b64decode(''.join(content.split()), validate=True)
        except (binascii.Error, ValueError):
            raise PartnerError('files[%d].content_base64 — не base64' % index, 'CC_INVALID',
                               fields={'files[%d]' % index: 'Не base64'})
        if not data:
            continue
        if len(data) > FILE_MAX_BYTES:
            raise PartnerError('Файл «%s» больше %d МБ' % (files.safe_name(item.get('name')), FILE_MAX_BYTES // 2 ** 20),
                               'CC_FILE_TOO_LARGE', 413)
        total += len(data)
        result.append({'name': files.safe_name(item.get('name')), 'mime': mime, 'data': data})
    if total > FILES_TOTAL_MAX_BYTES:
        raise PartnerError('Файлов больше чем на %d МБ за раз — отправьте частями' % (FILES_TOTAL_MAX_BYTES // 2 ** 20),
                           'CC_FILE_TOO_LARGE', 413)
    return result


def check_uploads(uploads):
    """Файлы multipart: те же пределы, что у base64."""
    uploads = [item for item in uploads or () if item and item.get('data')]
    if len(uploads) > rules.REQUEST_FILES_LIMIT:
        raise PartnerError('Не больше %d файлов за раз' % rules.REQUEST_FILES_LIMIT, 'CC_INVALID',
                           fields={'files': 'Слишком много файлов'})
    total = 0
    for item in uploads:
        if len(item['data']) > FILE_MAX_BYTES:
            raise PartnerError('Файл «%s» больше %d МБ' % (files.safe_name(item.get('name')), FILE_MAX_BYTES // 2 ** 20),
                               'CC_FILE_TOO_LARGE', 413)
        total += len(item['data'])
    if total > FILES_TOTAL_MAX_BYTES:
        raise PartnerError('Файлов больше чем на %d МБ за раз — отправьте частями' % (FILES_TOTAL_MAX_BYTES // 2 ** 20),
                           'CC_FILE_TOO_LARGE', 413)
    return uploads


def _field_values(raw):
    """Значения полей типа: {"f1": "…"} или [{"key": "f1", "value": "…"}] → {key: value}."""
    if raw in (None, ''):
        return {}
    if isinstance(raw, dict):
        return {str(key): value for key, value in raw.items()}
    if isinstance(raw, list):
        result = {}
        for item in raw:
            if isinstance(item, dict) and item.get('key'):
                result[str(item['key'])] = item.get('value')
        return result
    raise PartnerError('fields — объект {"f1": "значение"}', 'CC_INVALID', fields={'fields': 'Нужен объект'})


def _author_id(payload):
    author = payload.get('author')
    if isinstance(author, dict):
        value = author.get('external_user_id')
    else:
        value = payload.get('author_external_user_id')
    try:
        ext = rules.clean_external_id(value)
    except ValueError as error:
        raise PartnerError(str(error), 'CC_INVALID', fields={'author.external_user_id': str(error)})
    if not ext:
        raise PartnerError('Укажите, кто пишет: author.external_user_id — ID пользователя Тез', 'CC_INVALID',
                           fields={'author.external_user_id': 'Обязательно'})
    return ext


class PartnerRequests:
    """db — база (_get_cursor); service — client_cards.service.ClientCardsService (через него
    идут создание запроса, переписка и возврат в работу — те же правила, что у портала);
    gcs — хранилище файлов раздела; mailer — common.mailer или двойник с send/configured."""

    def __init__(self, *, db, service, gcs=None, mailer=None, now=rules.now_almaty, environ=None):
        self.db = db
        self.service = service
        self._gcs = gcs or {}
        self._mailer = mailer or default_mailer
        self._now = now
        self._env = environ if environ is not None else os.environ
        self._prune_lock = threading.Lock()
        self._pruned_at = 0.0

    # ─── Настройки входа ─────────────────────────────────────────────────────

    def department_code(self):
        return str(self._env.get('CC_REQUESTS_DEPARTMENT_CODE') or DEPARTMENT_CODE).strip().lower() or DEPARTMENT_CODE

    def chat_hosts(self):
        return rules.chat_host_suffixes(self._env.get('CC_REQUESTS_CHAT_HOSTS'))

    def email_configured(self):
        try:
            return bool(self._mailer.configured())
        except Exception:  # noqa: BLE001
            return False

    def _department(self, cursor):
        department = pq.department_by_code(cursor, self.department_code())
        if not department:
            raise PartnerError('Раздел «Запросы КЦ» для отдела Тез КЦ на сервере не включён — напишите нам',
                               'CC_NOT_CONFIGURED', 503)
        return department

    # ─── Справочник ──────────────────────────────────────────────────────────

    def catalog(self):
        """Справочник целиком и его версия (отпечаток содержимого)."""
        with self.db._get_cursor() as cursor:
            department = self._department(cursor)
            return self._catalog(cursor, department)

    def _catalog(self, cursor, department):
        settings = queries.get_settings(cursor, department['id']) or {}
        labels = settings.get('stage_labels') or {}
        hidden = settings.get('stages_hidden') or []
        # Причины — дерево входящих обращений, то же, что у карточки входящего звонка: в чат клиент
        # пишет сам. У исходящих звонков своё дерево (18.12.2026) — в справочник чата оно не входит.
        tree = [node for node in queries.categories(cursor, department['id'])
                if (node.get('direction') or rules.DIRECTION_IN) == rules.DIRECTION_IN]
        index = inbound_index(queries.category_index(cursor, department['id']))
        destinations = queries.destinations(cursor, department['id'])
        types = queries.request_types(cursor, [item['id'] for item in destinations])
        default_id = settings.get('default_destination_id')
        default = next((item for item in destinations if item['id'] == default_id), None)

        def route_of(node_id):
            destination, request_type = rules.request_route(index, destinations, types, node_id)
            if destination:
                return {'destination_id': destination['id'], 'type_id': request_type['id'] if request_type else None,
                        'by': 'reason'}
            if default:
                return {'destination_id': default['id'], 'type_id': None, 'by': 'default'}
            return None

        def reason(node, path):
            titles = path + [node['title']]
            children = [reason(child, titles) for child in node.get('children') or ()]
            item = {'id': node['id'], 'title': node['title'], 'audience': node.get('audience'),
                    'path': titles, 'selectable': not children, 'children': children}
            if not children:
                item['route'] = route_of(node['id'])
            return item

        def type_doc(item):
            return {
                'id': item['id'], 'title': item['title'],
                'fields': [{'key': field['key'], 'label': field['label'], 'kind': field.get('kind') or rules.FIELD_TEXT,
                            'required': bool(field.get('required')), 'options': list(field.get('options') or [])}
                           for field in item.get('fields') or []],
                'order_number_required': bool(item.get('order_required')),
                'files_required': bool(item.get('files_required')),
                'accept_minutes': item.get('accept_min'), 'resolve_minutes': item.get('resolve_min'),
                'reason_ids': list(item.get('category_ids') or []),
            }

        document = {
            'api_version': API_VERSION,
            'department': {'id': department['id'], 'title': department['name']},
            'statuses': [{'code': partner_status(item['value']), 'label': item['label'],
                          'closed': item['value'] in rules.REQUEST_STAGES_CLOSED, 'hidden': item['hidden']}
                         for item in rules.request_stages(labels, hidden)],
            'audiences': [{'code': code, 'label': rules.AUDIENCE_LABELS[code]} for code in rules.AUDIENCES],
            'reasons': [reason(node, []) for node in tree],
            'destinations': [{
                'id': item['id'], 'title': item['title'], 'telegram_group': bool(item.get('is_ready')),
                'accept_minutes': item.get('accept_min'), 'resolve_minutes': item.get('resolve_min'),
                'pause_on_needs_info': bool(item.get('pause_on_info')),
                'reason_ids': list(item.get('category_ids') or []),
                'types': [type_doc(row) for row in types if row['destination_id'] == item['id']],
            } for item in destinations],
            'settings': {'destination_required': bool(settings.get('destination_required')),
                         'default_destination_id': default['id'] if default else None},
            'limits': {
                'text_max': rules.REQUEST_BODY_LIMIT, 'message_max': MESSAGE_LIMIT,
                'files_max': rules.REQUEST_FILES_LIMIT, 'file_max_bytes': FILE_MAX_BYTES,
                'files_total_max_bytes': FILES_TOTAL_MAX_BYTES, 'field_value_max': rules.FIELD_VALUE_LIMIT,
                'order_number_max': rules.ORDER_NUMBER_LIMIT, 'order_number_pattern': '^[0-9A-Za-zА-Яа-яЁё#/_.\\-]+$',
                'external_id_max': rules.EXTERNAL_ID_LIMIT,
            },
        }
        canonical = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(',', ':'), default=str)
        document['version'] = hashlib.sha256(canonical.encode('utf-8')).hexdigest()[:16]
        return document

    # ─── Автор: связанный сотрудник ──────────────────────────────────────────

    def _author(self, cursor, key, external_user_id, department_id):
        """(связь, контекст прав сотрудника). PartnerError — связи нет или она не действует."""
        link = pq.active_link(cursor, key['id'], external_user_id)
        if not link:
            raise PartnerError('Аккаунт Тез «%s» не связан с сотрудником iCORE — сначала свяжите его (POST /links)'
                               % external_user_id, 'CC_AUTHOR_NOT_LINKED', 403)
        ctx = queries.load_access_context(cursor, link['user_id'])
        if not ctx or not access.is_working(ctx):
            raise PartnerError('Сотрудник iCORE, с которым связан аккаунт Тез, уволен — связь не действует',
                               'CC_AUTHOR_INACTIVE', 403)
        if access.card_department_id(ctx) != int(department_id):
            raise PartnerError('Сотрудник iCORE, с которым связан аккаунт Тез, больше не в отделе Тез КЦ',
                               'CC_AUTHOR_NOT_ALLOWED', 403)
        return link, ctx

    # ─── Документ запроса для партнёра ───────────────────────────────────────

    def _documents(self, cursor, requests, key_id):
        """Запросы → документы партнёра (без переписки), одним проходом по справочникам."""
        if not requests:
            return []
        ids = [item['id'] for item in requests]
        accounts = pq.accounts_by_ids(cursor, [item.get('account_id') for item in requests])
        labels = queries.department_settings_labels(cursor, {item['department_id'] for item in requests})
        versions = pq.request_versions(cursor, ids)
        updated = pq.request_updated_at(cursor, ids)
        contacts = (pq.card_external_ids(cursor, [item.get('card_id') for item in requests], key_id)
                    if key_id is not None else {})
        admin_url = self.service.admin_url()
        now = self._now()
        documents = []
        for item in requests:
            document = self._document(item, accounts.get(item.get('account_id')), labels.get(item['department_id']),
                                      versions.get(item['id'], 0), updated.get(item['id']), key_id, admin_url, now)
            # Обращение из чата, к которому привязан запрос (PUT /contacts), — его номер у партнёра.
            document['contact_external_id'] = contacts.get(item.get('card_id'))
            documents.append(document)
        return documents

    def _document(self, request, account, labels, version, updated_at, key_id, admin_url, now):
        stage = request.get('stage')
        own = key_id is not None and request.get('partner_key_id') == key_id
        ref = (request.get('source_ref') or {}) if own else {}
        resolve_due = request.get('resolve_due_at')
        if request.get('paused_at'):
            resolve_due = rules.resume_due(resolve_due, request['paused_at'], now)
        overdue = rules.request_overdue(request, now)
        reason_id = request.get('topic_subcategory_id') or request.get('topic_category_id')
        chat = {key: ref[key] for key in ('id', 'message_id', 'title', 'channel', 'url') if ref.get(key)}
        return {
            'id': request['id'],
            'external_id': request.get('external_id') if own else None,
            'source': request.get('source') or rules.SOURCE_CARD,
            'source_label': rules.source_label(request.get('source')),
            'status': partner_status(stage), 'status_label': rules.stage_label(stage, labels),
            'closed': stage in rules.REQUEST_STAGES_CLOSED,
            'answered': bool(request.get('first_reply_at') or request.get('last_inbound_at')),
            'resolution': request.get('resolution'),
            'destination': ({'id': request['destination_id'], 'title': request.get('destination_title')}
                            if request.get('destination_id') else None),
            'type': ({'id': request['type_id'], 'title': request.get('type_title')}
                     if request.get('type_id') else None),
            'reason': ({'id': reason_id, 'title': request.get('topic_title')}
                       if reason_id or request.get('topic_title') else None),
            'fields': [{'key': field.get('key'), 'label': field.get('label'), 'kind': field.get('kind'),
                        'value': field.get('value')} for field in request.get('fields') or [] if field.get('value')],
            'order_number': request.get('order_number'),
            'city': request.get('city'),
            'phone': rules.format_phone(request.get('phone')) or None,
            'account': ({'kind': account['kind'], 'id': account['tez_id'], 'name': account.get('full_name'),
                         'url': rules.account_url(account['kind'], account['tez_id'], admin_url)}
                        if account else None),
            'text': request.get('body') or '',
            'author': {'operator_id': request.get('created_by'), 'name': request.get('created_by_name'),
                       'external_user_id': ref.get('author_external_user_id')},
            'assignee': ({'name': request.get('assignee_name'), 'assigned_at': _iso(request.get('assigned_at'))}
                         if request.get('assignee_id') else None),
            'chat': chat or None,
            'due': {'accept_by': _iso(request.get('accept_due_at')) if not request.get('accepted_at') else None,
                    'resolve_by': _iso(resolve_due), 'paused': bool(request.get('paused_at')),
                    'overdue': overdue},
            'reopen_count': int(request.get('reopen_count') or 0),
            'url': telegram.request_link(request['id']) or None,
            'created_at': _iso(request.get('created_at')),
            'accepted_at': _iso(request.get('accepted_at')),
            'first_reply_at': _iso(request.get('first_reply_at')),
            'resolved_at': _iso(request.get('resolved_at')),
            'updated_at': _iso(updated_at),
            'version': int(version or 0),
        }

    @staticmethod
    def _side(row, author_id):
        """Чья реплика: 'operator' — автор запроса (из чата Тез или из портала), 'department' —
        те, кто запрос ведёт. Направление строки здесь не опора: ответ отдела из портала в запрос с
        Telegram-группой лежит строкой out (он уходит в группу реплаем, как уточнение автора)."""
        if row.get('direction') == 'in':
            return 'department'
        if row.get('via') == rules.VIA_PARTNER or author_id is None:
            return 'operator'
        writer = row.get('author_user_id')
        return 'operator' if writer is not None and int(writer) == int(author_id) else 'department'

    def _message_document(self, row, labels, author_id=None):
        """Строка переписки для партнёра. None — служебная строка, партнёру не нужная."""
        direction = row.get('direction')
        item = {'id': row['id'], 'at': _iso(row.get('created_at')), 'author_name': row.get('author_name'),
                'via_api': row.get('via') == rules.VIA_PARTNER}
        if direction in ('in', 'out'):
            item.update(type='message', side=self._side(row, author_id), text=row.get('body') or '')
            if row.get('file_ref'):
                item['file'] = {'message_id': row['id'], 'name': row.get('file_name'), 'mime': row.get('file_mime'),
                                'size': row.get('file_size'), 'kind': row.get('file_kind')}
            return item
        if direction == rules.MESSAGE_STAGE:
            stage = row.get('body')
            item.update(type='status', status=partner_status(stage), status_label=rules.stage_label(stage, labels),
                        note=row.get('note'))
            return item
        if direction == rules.MESSAGE_EVENT and row.get('body') in _EVENT_ROWS:
            item.update(type='event', event=row.get('body'), label=rules.EVENT_LABELS.get(row.get('body'), ''),
                        note=row.get('note'))
            return item
        return None

    def _with_thread(self, cursor, request, key_id):
        document = self._documents(cursor, [request], key_id)[0]
        labels = queries.department_settings_labels(cursor, [request['department_id']]).get(request['department_id'])
        thread = [self._message_document(row, labels, request.get('created_by'))
                  for row in queries.request_messages(cursor, request['id'])]
        document['messages'] = [item for item in thread if item]
        return document

    def _own_request(self, cursor, key, request_id):
        request = queries.get_request(cursor, request_id)
        if not request or request.get('partner_key_id') != key['id']:
            raise PartnerError('Запрос не найден', 'CC_NOT_FOUND', 404)
        return request

    # ─── Запросы ─────────────────────────────────────────────────────────────

    def _topic(self, index, reason_id, account_kind):
        """Причина запроса из дерева: самый глубокий уровень, видимая, из ветки аккаунта.
        → {category_id, subcategory_id, path}."""
        node = index.get(reason_id)
        if not node or not node.get('is_active'):
            raise PartnerError('Такой причины нет в справочнике — обновите справочник (GET /catalog)', 'CC_INVALID',
                               fields={'reason_id': 'Нет в справочнике'})
        if node.get('has_children'):
            raise PartnerError('У этой причины есть подтемы — выберите самую глубокую', 'CC_INVALID',
                               fields={'reason_id': 'Выберите подтему'})
        path = rules.category_path(index, reason_id)
        if not path or not all(index[item].get('is_active') for item in path):
            raise PartnerError('Такой причины нет в справочнике — обновите справочник (GET /catalog)', 'CC_INVALID',
                               fields={'reason_id': 'Нет в справочнике'})
        root = index[path[0]]
        audiences = rules.account_audiences(account_kind)
        if audiences and root.get('audience') not in audiences:
            raise PartnerError('Причина из ветки «%s» не подходит: в запросе %s'
                               % (rules.AUDIENCE_LABELS.get(root.get('audience'), '?'),
                                  'водитель' if account_kind == rules.KIND_DRIVER else 'клиент'),
                               'CC_INVALID', fields={'reason_id': 'Причина из другой ветки'})
        return {'category_id': path[0], 'subcategory_id': reason_id if len(path) > 1 else None,
                'path': [index[item]['title'] for item in path]}

    def create_request(self, key, payload, uploads=None):
        """Новый запрос из чата Тез. → (документ с перепиской, повтор?, ошибка доставки в группу)."""
        if not isinstance(payload, dict):
            raise PartnerError('Тело запроса — JSON-объект', 'CC_BAD_REQUEST')
        try:
            external_id = rules.clean_external_id(payload.get('external_id'))
        except ValueError as error:
            raise PartnerError(str(error), 'CC_INVALID', fields={'external_id': str(error)})
        author = _author_id(payload)
        try:
            account = rules.partner_account(payload.get('account'))
        except ValueError as error:
            raise PartnerError(str(error), 'CC_INVALID', fields={'account': str(error)})
        try:
            chat = rules.normalize_chat_ref(payload.get('chat'), host_suffixes=self.chat_hosts())
        except ValueError as error:
            raise PartnerError(str(error), 'CC_INVALID', fields={'chat': str(error)})
        phone = None
        if payload.get('phone') not in (None, ''):
            phone = rules.phone_key(payload.get('phone'))
            if not phone:
                raise PartnerError('phone — номер телефона', 'CC_INVALID', fields={'phone': 'Не номер'})
        phone = phone or (account or {}).get('phone')
        city = rules.clean_text(payload.get('city'), 120) or (account or {}).get('city') or None
        reason_id = _int_or_none(payload.get('reason_id'), 'reason_id')
        destination_id = _int_or_none(payload.get('destination_id'), 'destination_id')
        type_id = _int_or_none(payload.get('type_id'), 'type_id')
        field_values = _field_values(payload.get('fields'))
        try:
            contact_external_id = rules.clean_external_id(payload.get('contact_external_id'))
        except ValueError as error:
            raise PartnerError(str(error), 'CC_INVALID', fields={'contact_external_id': str(error)})
        uploads = check_uploads(uploads if uploads is not None else decode_files(payload.get('files')))

        with self.db._get_cursor() as cursor:
            department = self._department(cursor)
            if external_id:
                existing = pq.request_by_external(cursor, key['id'], external_id)
                if existing:
                    return self._with_thread(cursor, existing, key['id']), True, None
            link, ctx = self._author(cursor, key, author, department['id'])
            index = inbound_index(queries.category_index(cursor, department['id']))
            card_id = None
            if contact_external_id:
                contact = pq.card_by_external(cursor, key['id'], contact_external_id)
                if not contact or contact['status'] != rules.STATUS_DONE:
                    raise PartnerError('Обращения с таким contact_external_id нет — сначала PUT /contacts/{id}',
                                       'CC_INVALID', fields={'contact_external_id': 'Нет такого обращения'})
                card_id = contact['id']
            topic = None
            if reason_id is not None:
                topic = self._topic(index, reason_id, (account or {}).get('kind'))
            elif any(node.get('is_active') for node in index.values()):
                raise PartnerError('Выберите причину запроса — reason_id из справочника', 'CC_INVALID',
                                   fields={'reason_id': 'Обязательно'})
            if type_id is not None and destination_id is None:
                request_type = queries.get_request_type(cursor, type_id)
                if request_type:
                    destination_id = request_type['destination_id']
            if destination_id is None and type_id is None and topic is not None:
                destinations = queries.destinations(cursor, department['id'])
                types = queries.request_types(cursor, [item['id'] for item in destinations])
                node = topic['subcategory_id'] or topic['category_id']
                destination, request_type = rules.request_route(index, destinations, types, node)
                if destination:
                    destination_id = destination['id']
                    type_id = request_type['id'] if request_type else None
            if destination_id is None and type_id is None:
                settings = queries.get_settings(cursor, department['id']) or {}
                default_id = settings.get('default_destination_id')
                if default_id and any(item['id'] == default_id for item in queries.destinations(cursor, department['id'])):
                    destination_id = default_id
        source_ref = dict(chat or {})
        source_ref['author_external_user_id'] = author
        if link.get('external_name'):
            source_ref['author_external_name'] = link['external_name']
        try:
            request_id, delivery_error = self.service.create_partner_request(
                ctx, department_id=department['id'], body=payload.get('text'), destination_id=destination_id,
                type_id=type_id, field_values=field_values, order_number=payload.get('order_number'),
                uploads=uploads, account=account, phone=phone, city=city, topic=topic, partner_key_id=key['id'],
                external_id=external_id, source_ref=source_ref, card_id=card_id)
        except CardError as error:
            raise PartnerError.from_card(error)
        except Exception as error:
            # Тот же external_id прислали дважды одновременно: второй упёрся в уникальный индекс.
            if external_id and getattr(error, 'pgcode', None) == '23505':
                with self.db._get_cursor() as cursor:
                    existing = pq.request_by_external(cursor, key['id'], external_id)
                    if existing:
                        return self._with_thread(cursor, existing, key['id']), True, None
            raise
        self.emit_created(request_id)
        with self.db._get_cursor() as cursor:
            request = queries.get_request(cursor, request_id)
            return self._with_thread(cursor, request, key['id']), False, delivery_error

    def get_request(self, key, request_id):
        with self.db._get_cursor() as cursor:
            request = self._own_request(cursor, key, request_id)
            return self._with_thread(cursor, request, key['id'])

    def get_by_external(self, key, external_id):
        try:
            external_id = rules.clean_external_id(external_id)
        except ValueError as error:
            raise PartnerError(str(error), 'CC_INVALID')
        with self.db._get_cursor() as cursor:
            request = pq.request_by_external(cursor, key['id'], external_id) if external_id else None
            if not request:
                raise PartnerError('Запрос не найден', 'CC_NOT_FOUND', 404)
            return self._with_thread(cursor, request, key['id'])

    def list_requests(self, key, *, status=None, author=None, chat_id=None, updated_since=None, cursor_token=None,
                      limit=50):
        """Запросы ключа, сначала недавно изменённые. → {items, next_cursor}."""
        if status not in (None, '', 'open', 'closed') and stage_of(status) is None:
            raise PartnerError('status — open, closed или код статуса из справочника', 'CC_INVALID')
        status_filter = status if status in ('open', 'closed') else (stage_of(status) if status else None)
        before = None
        if cursor_token:
            token = str(cursor_token).strip()
            try:
                raw = base64.urlsafe_b64decode(token + '=' * (-len(token) % 4)).decode('ascii')
                stamp, _sep, last_id = raw.partition('|')
                before = (datetime.fromisoformat(stamp), int(last_id))
            except (ValueError, binascii.Error, UnicodeDecodeError):
                raise PartnerError('cursor — значение next_cursor из прошлого ответа', 'CC_INVALID')
        since = None
        if updated_since:
            try:
                parsed = datetime.fromisoformat(str(updated_since).strip().replace('Z', '+00:00'))
            except ValueError:
                raise PartnerError('updated_since — дата и время ISO 8601', 'CC_INVALID')
            since = parsed.astimezone(rules.ALMATY).replace(tzinfo=None) if parsed.tzinfo else parsed
        limit = max(1, min(int(limit or 50), LIST_LIMIT_MAX))
        with self.db._get_cursor() as cursor:
            author_id = None
            if author:
                link = pq.latest_link(cursor, key['id'], author)
                if not link:
                    return {'items': [], 'next_cursor': None}
                author_id = link['user_id']
            rows, has_more = pq.key_requests(cursor, key['id'], status=status_filter, author_id=author_id,
                                             chat_id=chat_id, updated_since=since, before=before, limit=limit)
            items = self._documents(cursor, rows, key['id'])
        next_cursor = None
        if has_more and rows:
            last = rows[-1]
            token = '%s|%d' % (last['updated_at'].isoformat(), last['id'])
            next_cursor = base64.urlsafe_b64encode(token.encode('ascii')).decode('ascii').rstrip('=')
        return {'items': items, 'next_cursor': next_cursor}

    def account_requests(self, key, kind, tez_id):
        """Открытые запросы отдела по аккаунту Тез — из чата и из звонков (п. 10 ТЗ IC-370:
        дополнить существующий запрос вместо второго по тому же вопросу)."""
        kind = rules.PARTNER_ACCOUNT_KINDS.get(str(kind or '').lower())
        if kind is None:
            raise PartnerError('Вид аккаунта — driver или client (passenger)', 'CC_INVALID')
        with self.db._get_cursor() as cursor:
            department = self._department(cursor)
            account_id = pq.account_by_tez(cursor, kind, tez_id)
            if not account_id:
                return {'items': []}
            rows = pq.account_open_requests(cursor, department['id'], account_id)
            return {'items': self._documents(cursor, rows, key['id'])}

    def post_message(self, key, request_id, payload, uploads=None):
        """Сообщение сотрудника из чата Тез в переписку запроса. → (документ, повтор?, ошибка доставки)."""
        if not isinstance(payload, dict):
            raise PartnerError('Тело запроса — JSON-объект', 'CC_BAD_REQUEST')
        author = _author_id(payload)
        try:
            external_id = rules.clean_external_id(payload.get('external_id'))
        except ValueError as error:
            raise PartnerError(str(error), 'CC_INVALID', fields={'external_id': str(error)})
        text = rules.clean_text(payload.get('text'), MESSAGE_LIMIT)
        uploads = check_uploads(uploads if uploads is not None else decode_files(payload.get('files')))
        if not text and not uploads:
            raise PartnerError('Напишите сообщение или приложите файл', 'CC_INVALID', fields={'text': 'Пусто'})
        now = self._now()
        with self.db._get_cursor() as cursor:
            department = self._department(cursor)
            request = self._own_request(cursor, key, request_id)
            _link, ctx = self._author(cursor, key, author, department['id'])
            if external_id and not pq.claim_post(cursor, key['id'], external_id, request['id'], now=now):
                return self._with_thread(cursor, request, key['id']), True, None
        try:
            _detail, error = self.service.reply(ctx, request_id, body=text, uploads=uploads, via=rules.VIA_PARTNER)
        except CardError as failure:
            self._release_post(key, external_id)
            raise PartnerError.from_card(failure)
        except Exception:
            self._release_post(key, external_id)
            raise
        return self.get_request(key, request_id), False, error

    def _release_post(self, key, external_id):
        if not external_id:
            return
        try:
            with self.db._get_cursor() as cursor:
                pq.release_post(cursor, key['id'], external_id)
        except Exception:  # noqa: BLE001
            log.exception('cc_partner: отметка сообщения %s не снята', external_id)

    def reopen(self, key, request_id, payload):
        """Автор возвращает закрытый запрос в работу (вопрос не решён)."""
        if not isinstance(payload, dict):
            raise PartnerError('Тело запроса — JSON-объект', 'CC_BAD_REQUEST')
        author = _author_id(payload)
        reason = rules.clean_text(payload.get('reason'), REASON_LIMIT) or None
        with self.db._get_cursor() as cursor:
            department = self._department(cursor)
            self._own_request(cursor, key, request_id)
            _link, ctx = self._author(cursor, key, author, department['id'])
        try:
            self.service.reopen_request(ctx, request_id, note=reason, via=rules.VIA_PARTNER)
        except CardError as failure:
            raise PartnerError.from_card(failure)
        return self.get_request(key, request_id)

    def request_file(self, key, request_id, message_id):
        """Вложение переписки: {'url'} — временная ссылка на наш файл; {'data', 'mime', 'name'} —
        файл, присланный в Telegram-группу (его у нас нет — берём у Telegram)."""
        with self.db._get_cursor() as cursor:
            self._own_request(cursor, key, request_id)
            message = queries.get_message(cursor, request_id, message_id)
        if not message or not message.get('file_ref'):
            raise PartnerError('Файл не найден', 'CC_NOT_FOUND', 404)
        if files.is_stored(message['file_ref']):
            url = files.signed_url(self._gcs, message['file_ref'], content_type=message.get('file_mime'),
                                   filename=message.get('file_name'), minutes=10)
            if not url:
                raise PartnerError('Хранилище сейчас не ответило — повторите позже', 'CC_STORAGE_UNAVAILABLE', 503)
            return {'url': url}
        data, error = transport.fetch_file(message['file_ref'])
        if data is None:
            raise PartnerError('Telegram не отдал файл — повторите позже', 'CC_STORAGE_UNAVAILABLE', 502)
        return {'data': data, 'mime': message.get('file_mime'), 'name': message.get('file_name')}

    # ─── Обращения из чата без запроса (v1.1) ────────────────────────────────
    #
    # Разработчик Тез, 18.12.2026: «все обращения из чата и их причины должны попадать в отчётность iCORE,
    # не только те, по которым создан запрос». Обращение — карточка-переписка раздела (direction 'chat',
    # как у WhatsApp «Чатов Тез»), сразу сохранённая: оно в журнале «Обращения» и в отчётах по причинам,
    # с подписью «Чат Тез». Номер обращения у партнёра — ключ: повтор PUT правит то же обращение (чат
    # продолжился, причин стало больше), DELETE убирает ошибочное из отчётов.

    def _contact_documents(self, cursor, cards, key_id):
        accounts = pq.accounts_by_ids(cursor, [card.get('account_id') for card in cards])
        admin_url = self.service.admin_url()
        result = []
        for card in cards:
            ref = card.get('source_ref') or {}
            account = accounts.get(card.get('account_id'))
            requests = pq.card_requests_brief(cursor, card['id'])
            result.append({
                'external_id': card.get('external_id'),
                'id': card['id'],
                'status': 'saved' if card['status'] == rules.STATUS_DONE else 'deleted',
                'reasons': [{'id': topic.get('subcategory_id') or topic['category_id'],
                             'title': rules.topic_path_text(topic.get('path') or [])}
                            for topic in card.get('topics') or []],
                'account': ({'kind': account['kind'], 'id': account['tez_id'], 'name': account.get('full_name'),
                             'url': rules.account_url(account['kind'], account['tez_id'], admin_url)}
                            if account else None),
                'phone': rules.format_phone(card.get('phone')) or None,
                'city': card.get('city'),
                'comment': card.get('comment') or '',
                'author': {'operator_id': card.get('operator_id'), 'name': card.get('operator_name'),
                           'external_user_id': ref.get('author_external_user_id')},
                'chat': {key: ref[key] for key in ('id', 'message_id', 'title', 'channel', 'url') if ref.get(key)}
                        or None,
                'started_at': _iso(card.get('created_at')),
                'closed_at': _iso(card.get('ended_at')),
                'requests': [{'id': item['id'], 'status': partner_status(item['stage'])} for item in requests
                             if item.get('partner_key_id') == key_id],
            })
        return result

    def _moment(self, value, field):
        """Время из тела партнёра (ISO 8601) → наивное время Алматы. None — не прислано."""
        if value in (None, ''):
            return None
        try:
            parsed = datetime.fromisoformat(str(value).strip().replace('Z', '+00:00'))
        except ValueError:
            raise PartnerError('%s — дата и время ISO 8601' % field, 'CC_INVALID', fields={field: 'Не дата и время'})
        moment = parsed.astimezone(rules.ALMATY).replace(tzinfo=None) if parsed.tzinfo else parsed
        if moment > self._now() + timedelta(minutes=5):
            raise PartnerError('%s — в будущем' % field, 'CC_INVALID', fields={field: 'Время в будущем'})
        return moment

    def put_contact(self, key, external_id, payload):
        """Создать или обновить обращение из чата. → (документ, создано?)."""
        if not isinstance(payload, dict):
            raise PartnerError('Тело запроса — JSON-объект', 'CC_BAD_REQUEST')
        try:
            external_id = rules.clean_external_id(external_id)
        except ValueError as error:
            raise PartnerError(str(error), 'CC_INVALID', fields={'external_id': str(error)})
        if not external_id:
            raise PartnerError('Номер обращения в адресе — /contacts/{external_id}', 'CC_INVALID')
        author = _author_id(payload)
        try:
            account = rules.partner_account(payload.get('account'))
        except ValueError as error:
            raise PartnerError(str(error), 'CC_INVALID', fields={'account': str(error)})
        try:
            chat = rules.normalize_chat_ref(payload.get('chat'), host_suffixes=self.chat_hosts())
        except ValueError as error:
            raise PartnerError(str(error), 'CC_INVALID', fields={'chat': str(error)})
        phone = rules.phone_key(payload.get('phone')) if payload.get('phone') not in (None, '') else None
        if payload.get('phone') not in (None, '') and not phone:
            raise PartnerError('phone — номер телефона', 'CC_INVALID', fields={'phone': 'Не номер'})
        phone = phone or (account or {}).get('phone')
        if not phone:
            raise PartnerError('Нужен номер обратившегося — phone или account.phone: по нему iCORE собирает историю '
                               'обращений человека', 'CC_INVALID', fields={'phone': 'Обязательно'})
        raw_reasons = payload.get('reasons')
        if not isinstance(raw_reasons, list) or not raw_reasons:
            raise PartnerError('reasons — список причин из справочника (хотя бы одна)', 'CC_INVALID',
                               fields={'reasons': 'Обязательно'})
        if len(raw_reasons) > rules.TOPICS_LIMIT:
            raise PartnerError('Не больше %d причин в одном обращении' % rules.TOPICS_LIMIT, 'CC_INVALID',
                               fields={'reasons': 'Слишком много причин'})
        reason_ids = [_int_or_none(item, 'reasons') for item in raw_reasons]
        city = rules.clean_text(payload.get('city'), 120) or (account or {}).get('city') or None
        comment = rules.clean_text(payload.get('comment'), rules.COMMENT_LIMIT) or None
        started_at = self._moment(payload.get('started_at'), 'started_at')
        closed_at = self._moment(payload.get('closed_at'), 'closed_at')
        now = self._now()
        with self.db._get_cursor() as cursor:
            department = self._department(cursor)
            link, ctx = self._author(cursor, key, author, department['id'])
            index = inbound_index(queries.category_index(cursor, department['id']))
            topics, seen = [], set()
            for reason_id in reason_ids:
                try:
                    topic = self._topic(index, reason_id, (account or {}).get('kind'))
                except PartnerError as error:
                    raise PartnerError(error.message, error.code, error.status,
                                       fields={'reasons': '%s: %s' % (reason_id, error.message)})
                pair = (topic['category_id'], topic['subcategory_id'])
                if pair not in seen:
                    seen.add(pair)
                    topics.append(pair)
            account_id = (pq.upsert_partner_account(cursor, account, by=ctx['user_id'], now=now) if account else None)
            source_ref = dict(chat or {})
            source_ref['author_external_user_id'] = author
            if link.get('external_name'):
                source_ref['author_external_name'] = link['external_name']
            existing = pq.card_by_external(cursor, key['id'], external_id, for_update=True)
            fields = {'operator_id': ctx['user_id'], 'operator_name': ctx['name'], 'phone': phone,
                      'account_id': account_id, 'account_kind': account['kind'] if account else rules.KIND_NONE,
                      'city': city, 'comment': comment, 'source_ref': source_ref, 'status': rules.STATUS_DONE}
            if existing:
                if closed_at is not None:
                    fields['ended_at'] = closed_at
                pq.update_partner_card(cursor, existing['id'], fields, now=now)
                card_id = existing['id']
            else:
                card_id = pq.insert_partner_card(
                    cursor, department_id=department['id'], operator_id=ctx['user_id'], operator_name=ctx['name'],
                    phone=phone, account_id=account_id, account_kind=fields['account_kind'], city=city,
                    comment=comment, started_at=started_at or now, ended_at=closed_at, partner_key_id=key['id'],
                    external_id=external_id, source_ref=source_ref, now=now)
            queries.set_topics(cursor, card_id, topics)
            card = pq.card_by_external(cursor, key['id'], external_id)
            return self._contact_documents(cursor, [card], key['id'])[0], existing is None

    def get_contact(self, key, external_id):
        with self.db._get_cursor() as cursor:
            card = pq.card_by_external(cursor, key['id'], str(external_id or '').strip())
            if not card:
                raise PartnerError('Обращение не найдено', 'CC_NOT_FOUND', 404)
            return self._contact_documents(cursor, [card], key['id'])[0]

    def delete_contact(self, key, external_id):
        """Обращение заведено по ошибке — из журнала и отчётов оно уходит (как «не состоялось»).
        Запросы, созданные по нему, остаются: у них своя жизнь в отделе."""
        now = self._now()
        with self.db._get_cursor() as cursor:
            card = pq.card_by_external(cursor, key['id'], str(external_id or '').strip(), for_update=True)
            if not card:
                raise PartnerError('Обращение не найдено', 'CC_NOT_FOUND', 404)
            pq.update_partner_card(cursor, card['id'], {'status': rules.STATUS_VOID}, now=now)
            card = pq.card_by_external(cursor, key['id'], card['external_id'])
            return self._contact_documents(cursor, [card], key['id'])[0]

    # ─── Связь аккаунта Тез с учёткой iCORE ──────────────────────────────────

    def link_document(self, link, now=None):
        now = now or self._now()
        state = rules.link_state(link, now)
        document = {
            'id': link['id'], 'external_user_id': link['external_user_id'], 'external_name': link.get('external_name'),
            'email': link['email'], 'status': state,
            'created_at': _iso(link.get('created_at')),
            'expires_at': _iso(link.get('code_expires_at')) if state == rules.LINK_PENDING else None,
            'attempts_left': (max(0, rules.LINK_CODE_ATTEMPTS - int(link.get('attempts') or 0))
                              if state == rules.LINK_PENDING else None),
            'confirmed_at': _iso(link.get('confirmed_at')),
            'closed_at': _iso(link.get('closed_at')), 'close_reason': link.get('close_reason'),
            'operator': None,
        }
        # Кто этот сотрудник iCORE — только после подтверждения: до него партнёр знает лишь почту.
        if link.get('confirmed_at'):
            document['operator'] = {'id': link['user_id'], 'name': link.get('user_name')}
        return document

    def start_link(self, key, payload):
        """Тез просит связь для своего пользователя: код — на почту сотрудника iCORE с этой почтой."""
        if not isinstance(payload, dict):
            raise PartnerError('Тело запроса — JSON-объект', 'CC_BAD_REQUEST')
        try:
            external_user_id = rules.clean_external_id(payload.get('external_user_id'))
        except ValueError as error:
            raise PartnerError(str(error), 'CC_INVALID', fields={'external_user_id': str(error)})
        if not external_user_id:
            raise PartnerError('external_user_id — ID пользователя в Тез', 'CC_INVALID',
                               fields={'external_user_id': 'Обязательно'})
        try:
            email = rules.normalize_email(payload.get('email'))
        except ValueError as error:
            raise PartnerError(str(error), 'CC_INVALID', fields={'email': str(error)})
        name = rules.clean_text(payload.get('name'), 255) or None
        now = self._now()
        with self.db._get_cursor() as cursor:
            department = self._department(cursor)
            active = pq.active_link(cursor, key['id'], external_user_id)
            if active and active['email'] == email:
                person = pq.user_brief(cursor, active['user_id'])
                if person and person['working']:
                    return {'link': self.link_document(active, now), 'already_linked': True,
                            'delivery': {'email': False, 'email_masked': rules.mask_email(email),
                                         'email_error': None, 'portal': False}}
            by_account, by_email = pq.link_starts_since(cursor, key['id'], external_user_id=external_user_id,
                                                        email=email, since=now - timedelta(hours=1))
            if max(by_account, by_email) >= rules.LINK_STARTS_PER_HOUR:
                raise PartnerError('Код уже просили %d раз за час — подождите' % rules.LINK_STARTS_PER_HOUR,
                                   'CC_LINK_TOO_MANY', 429, extra={'retry_after': 3600})
            people = pq.employees_by_email(cursor, email, department['id'])
            if not people:
                raise PartnerError('В отделе «%s» нет работающего сотрудника с такой почтой в карточке iCORE — '
                                   'руководитель вносит почту в карточку сотрудника' % department['name'],
                                   'CC_EMAIL_NOT_FOUND', 404)
            if len(people) > 1:
                raise PartnerError('Эта почта записана у нескольких сотрудников iCORE — по ней связь невозможна, '
                                   'напишите нам', 'CC_EMAIL_AMBIGUOUS', 409)
            person = people[0]
            pq.cancel_pending_links(cursor, key['id'], external_user_id, now=now)
            link_id = pq.insert_link(cursor, key_id=key['id'], department_id=department['id'],
                                     external_user_id=external_user_id, external_name=name, email=email,
                                     user=person, now=now)
            code = rules.generate_link_code()
            expires = now + timedelta(minutes=rules.LINK_CODE_TTL_MIN)
            pq.set_link_code(cursor, link_id, code_hash=rules.link_code_hash(link_id, code), expires_at=expires)
        # Письмо — после записи и без открытого соединения: SMTP думает секундами.
        sent, error = self._send_code(person, email, code, external_user_id, name, expires)
        with self.db._get_cursor() as cursor:
            pq.update_link(cursor, link_id, {'email_sent_at': now if sent else None,
                                             'email_error': None if sent else error})
            link = pq.get_link(cursor, link_id)
        return {'link': self.link_document(link, now), 'already_linked': False,
                'delivery': {'email': bool(sent), 'email_masked': rules.mask_email(email),
                             'email_error': None if sent else error, 'portal': True}}

    def _send_code(self, person, email, code, external_user_id, external_name, expires):
        who = '«%s» (ID %s)' % (external_name, external_user_id) if external_name else 'ID %s' % external_user_id
        pretty = rules.format_link_code(code)
        until = expires.strftime('%H:%M')
        subject = 'Код для связи с Тез: %s' % pretty
        text = (
            'Здравствуйте, %s!\n\n'
            'В Тез попросили связать ваш аккаунт Тез %s с вашей учётной записью iCORE.\n\n'
            'Код: %s\n'
            'Введите его в Тез до %s (по времени Алматы).\n\n'
            'После связи запросы, которые вы создаёте в чате Тез, попадут в «Запросы КЦ» iCORE от вашего имени.\n\n'
            'Если это были не вы — ничего не делайте и скажите руководителю: без кода связь не появится. '
            'Никому не сообщайте этот код.\n\n— iCORE'
        ) % (person['name'], who, pretty, until)
        html = (
            '<div style="font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;font-size:15px;color:#0f172a">'
            '<p>Здравствуйте, %s!</p>'
            '<p>В Тез попросили связать ваш аккаунт Тез %s с вашей учётной записью iCORE.</p>'
            '<p style="font-size:28px;font-weight:600;letter-spacing:4px;margin:18px 0">%s</p>'
            '<p>Введите код в Тез до %s (по времени Алматы).</p>'
            '<p style="color:#475569">Если это были не вы — ничего не делайте и скажите руководителю: без кода связь не '
            'появится. Никому не сообщайте этот код.</p><p style="color:#94a3b8">— iCORE</p></div>'
        ) % (html_module.escape(person['name']), html_module.escape(who), pretty, until)
        try:
            return self._mailer.send(email, subject, text, html)
        except Exception:  # noqa: BLE001 — письмо не должно ронять ручку
            log.exception('cc_partner: письмо с кодом связи не отправлено')
            return False, 'send_failed'

    def confirm_link(self, key, link_id, code):
        """Тез присылает код, который сотрудник ввёл у них. → документ связи."""
        digits = ''.join(ch for ch in str(code or '') if ch.isdigit())
        if len(digits) != rules.LINK_CODE_DIGITS:
            raise PartnerError('code — %d цифр из письма' % rules.LINK_CODE_DIGITS, 'CC_INVALID',
                               fields={'code': 'Нужно %d цифр' % rules.LINK_CODE_DIGITS})
        now = self._now()
        outcome = None
        with self.db._get_cursor() as cursor:
            link = pq.get_link(cursor, link_id, for_update=True)
            if not link or link['key_id'] != key['id']:
                raise PartnerError('Связь не найдена', 'CC_LINK_NOT_FOUND', 404)
            state = rules.link_state(link, now)
            if state == rules.LINK_ACTIVE:
                return self.link_document(link, now)
            if state != rules.LINK_PENDING:
                outcome = ('closed', state)
            elif rules.link_code_hash(link['id'], digits) != link.get('code_hash'):
                attempts = pq.bump_link_attempts(cursor, link['id'])
                left = rules.LINK_CODE_ATTEMPTS - attempts
                if left <= 0:
                    pq.update_link(cursor, link['id'], {'status': rules.LINK_EXPIRED, 'closed_at': now,
                                                        'close_reason': 'attempts', 'code_hash': None})
                outcome = ('wrong', left)
            else:
                link = self._activate(cursor, link, now)
        # Неверная попытка записана (транзакция закрыта) — теперь можно отказать.
        if outcome and outcome[0] == 'wrong':
            if outcome[1] <= 0:
                raise PartnerError('Код неверный, попытки кончились — попросите новый код (POST /links)',
                                   'CC_LINK_ATTEMPTS', 410, extra={'attempts_left': 0})
            raise PartnerError('Код неверный — осталось попыток: %d' % outcome[1], 'CC_LINK_CODE_WRONG', 400,
                               fields={'code': 'Неверный код'}, extra={'attempts_left': outcome[1]})
        if outcome:
            state = outcome[1]
            if state == rules.LINK_DECLINED:
                raise PartnerError('Сотрудник отклонил связь в iCORE («Это не я»)', 'CC_LINK_DECLINED', 409)
            raise PartnerError('Код больше не действует — попросите новый (POST /links)', 'CC_LINK_EXPIRED', 410)
        self._publish_link(link, EVENT_LINK_CONFIRMED)
        return self.link_document(link, now)

    def _activate(self, cursor, link, now, *, by=None):
        """Связь действует. Прежняя действующая связь того же аккаунта Тез (с другой почтой или
        сотрудником) снимается: у аккаунта Тез один автор."""
        old = pq.active_link(cursor, link['key_id'], link['external_user_id'], for_update=True)
        if old and old['id'] != link['id']:
            pq.update_link(cursor, old['id'], {'status': rules.LINK_REVOKED, 'closed_at': now,
                                               'close_reason': 'relinked'})
        person = pq.user_brief(cursor, link['user_id'])
        pq.update_link(cursor, link['id'], {'status': rules.LINK_ACTIVE, 'confirmed_at': now, 'code_hash': None,
                                            'user_name': (person or {}).get('name') or link.get('user_name'),
                                            'confirmed_via': 'portal' if by else 'code'})
        return pq.get_link(cursor, link['id'])

    def links(self, key, external_user_id=None):
        now = self._now()
        with self.db._get_cursor() as cursor:
            if external_user_id:
                link = pq.latest_link(cursor, key['id'], external_user_id)
                if not link:
                    raise PartnerError('Связи у этого аккаунта Тез нет', 'CC_LINK_NOT_FOUND', 404)
                return {'link': self.link_document(link, now)}
            items = pq.links_of_key(cursor, key['id'])
        return {'items': [self.link_document(item, now) for item in items
                          if rules.link_state(item, now) in (rules.LINK_ACTIVE, rules.LINK_PENDING)]}

    def unlink(self, key, external_user_id):
        """Тез снимает связь (пользователь ушёл, аккаунт закрыт)."""
        now = self._now()
        with self.db._get_cursor() as cursor:
            link = pq.active_link(cursor, key['id'], external_user_id, for_update=True)
            pending = None if link else pq.latest_link(cursor, key['id'], external_user_id)
            if link:
                pq.update_link(cursor, link['id'], {'status': rules.LINK_REVOKED, 'closed_at': now,
                                                    'close_reason': 'partner'})
                return {'link': self.link_document(pq.get_link(cursor, link['id']), now)}
            if pending and pending['status'] == rules.LINK_PENDING:
                pq.cancel_pending_links(cursor, key['id'], external_user_id, now=now)
                return {'link': self.link_document(pq.get_link(cursor, pending['id']), now)}
        raise PartnerError('Действующей связи у этого аккаунта Тез нет', 'CC_LINK_NOT_FOUND', 404)

    # Сотрудник и руководитель в портале (routes.py: /partner/links…)

    def portal_links(self, ctx, department_id=None, *, manage=False):
        """Связи для экрана раздела: свои (действующие и ждущие кода) и — тому, кто правит
        настройки отдела, — все действующие связи отдела."""
        now = self._now()
        with self.db._get_cursor() as cursor:
            mine = [self._portal_link(item, now) for item in pq.links_of_user(cursor, ctx['user_id'])
                    if rules.link_state(item, now) in (rules.LINK_ACTIVE, rules.LINK_PENDING)]
            department = (pq.links_of_department(cursor, department_id) if manage and department_id else [])
        return {'mine': mine, 'department': [self._portal_link(item, now) for item in department],
                'email_configured': self.email_configured()}

    @staticmethod
    def _portal_link(link, now):
        state = rules.link_state(link, now)
        return {'id': link['id'], 'status': state, 'external_user_id': link['external_user_id'],
                'external_name': link.get('external_name'), 'email': link['email'],
                'user_id': link['user_id'], 'user_name': link.get('user_name'),
                'created_at': _iso(link.get('created_at')), 'confirmed_at': _iso(link.get('confirmed_at')),
                'expires_at': _iso(link.get('code_expires_at')) if state == rules.LINK_PENDING else None,
                'email_sent': bool(link.get('email_sent_at'))}

    def portal_confirm(self, ctx, link_id):
        """Сотрудник подтверждает связь в разделе — вместо кода (письмо не дошло или почта не настроена)."""
        now = self._now()
        with self.db._get_cursor() as cursor:
            link = pq.get_link(cursor, link_id, for_update=True)
            if not link or int(link['user_id']) != int(ctx['user_id']):
                raise CardError('Связь не найдена', 'LINK_NOT_FOUND', 404)
            state = rules.link_state(link, now)
            if state == rules.LINK_ACTIVE:
                return self._portal_link(link, now)
            if state != rules.LINK_PENDING:
                raise CardError('Срок подтверждения прошёл — попросите связь в Тез ещё раз', 'LINK_EXPIRED', 410)
            link = self._activate(cursor, link, now, by=ctx)
        self._publish_link(link, EVENT_LINK_CONFIRMED)
        return self._portal_link(link, now)

    def portal_decline(self, ctx, link_id):
        """«Это не я» — сотрудник не просил связь: код больше не действует."""
        now = self._now()
        with self.db._get_cursor() as cursor:
            link = pq.get_link(cursor, link_id, for_update=True)
            if not link or int(link['user_id']) != int(ctx['user_id']):
                raise CardError('Связь не найдена', 'LINK_NOT_FOUND', 404)
            if rules.link_state(link, now) == rules.LINK_PENDING:
                pq.update_link(cursor, link['id'], {'status': rules.LINK_DECLINED, 'closed_at': now,
                                                    'closed_by': ctx['user_id'], 'closed_by_name': ctx['name'],
                                                    'close_reason': 'declined', 'code_hash': None})
            log.warning('cc_partner: сотрудник %s отклонил связь %s с аккаунтом Тез %s', ctx['user_id'], link['id'],
                        link['external_user_id'])
            return self._portal_link(pq.get_link(cursor, link['id']), now)

    def portal_revoke(self, ctx, link_id, *, department_ids=()):
        """Снять действующую связь: сам сотрудник или тот, кто правит настройки его отдела."""
        now = self._now()
        with self.db._get_cursor() as cursor:
            link = pq.get_link(cursor, link_id, for_update=True)
            if not link:
                raise CardError('Связь не найдена', 'LINK_NOT_FOUND', 404)
            own = int(link['user_id']) == int(ctx['user_id'])
            if not own and int(link['department_id']) not in {int(x) for x in department_ids or ()}:
                raise CardError('Снять эту связь вам нельзя', 'LINK_FORBIDDEN', 403)
            if link['status'] != rules.LINK_ACTIVE:
                return self._portal_link(link, now)
            pq.update_link(cursor, link['id'], {'status': rules.LINK_REVOKED, 'closed_at': now,
                                                'closed_by': ctx['user_id'], 'closed_by_name': ctx['name'],
                                                'close_reason': 'employee' if own else 'manager'})
            link = pq.get_link(cursor, link['id'])
        self._publish_link(link, EVENT_LINK_REVOKED)
        return self._portal_link(link, now)

    def _publish_link(self, link, event):
        try:
            payload = {'link': self.link_document(link)}
            partner_webhooks.publish(self.db, SCOPE, event, payload, key_id=link['key_id'])
        except Exception:  # noqa: BLE001
            log.exception('cc_partner: событие %s не поставлено', event)

    # ─── События вебхуком ────────────────────────────────────────────────────

    def emit_created(self, request_id):
        """request.created — сразу после создания запроса ключом."""
        try:
            with self.db._get_cursor() as cursor:
                key_id = pq.lock_partner_request(cursor, request_id)
                if key_id is None:
                    return 0
                request = queries.get_request(cursor, request_id)
                document = self._documents(cursor, [request], key_id)[0]
                count = partner_webhooks.publish_with_cursor(cursor, SCOPE, EVENT_CREATED, {'request': document},
                                                             key_id=key_id)
        except Exception:  # noqa: BLE001
            log.exception('cc_partner: request.created для %s не поставлен', request_id)
            return 0
        if count:
            partner_webhooks.wake()
        return count

    def emit_request(self, request_id):
        """Новое в переписке запроса партнёра → события в очередь доставки. Число событий.

        Зовётся после каждой записи изменения (service._changed) и сторожем. Под замком строки
        запроса: два отправителя одного запроса идут по очереди, отправленное отмечается в той же
        транзакции, что и событие, — повторов и потерь нет."""
        now = self._now()
        count = 0
        with self.db._get_cursor() as cursor:
            key_id = pq.lock_partner_request(cursor, request_id)
            if key_id is None:
                return 0
            rows = pq.unemitted_messages(cursor, request_id)
            if not rows:
                return 0
            request = queries.get_request(cursor, request_id)
            document = self._documents(cursor, [request], key_id)[0]
            labels = queries.department_settings_labels(cursor, [request['department_id']]).get(request['department_id'])
            for row in rows:
                event, extra = self._event_of(row, labels, request.get('created_by'))
                if event:
                    payload = {'request': document}
                    payload.update(extra)
                    count += partner_webhooks.publish_with_cursor(cursor, SCOPE, event, payload, key_id=key_id)
            pq.mark_emitted(cursor, request_id, [row['id'] for row in rows], now=now)
        if count:
            partner_webhooks.wake()
        return count

    def _event_of(self, row, labels, author_id=None):
        """Строка переписки → (событие, поля к нему) или (None, None)."""
        direction = row.get('direction')
        by = {'name': row.get('author_name')}
        if direction in ('in', 'out'):
            message = self._message_document(dict(row, via=None), labels, author_id)
            return EVENT_MESSAGE, {'message': message}
        if direction == rules.MESSAGE_STAGE:
            stage = row.get('body')
            return EVENT_STATUS, {'change': {
                'status': partner_status(stage), 'status_label': rules.stage_label(stage, labels),
                'closed': stage in rules.REQUEST_STAGES_CLOSED,
                'resolution': row.get('note') if stage in rules.STAGES_NEED_RESOLUTION else None,
                'by': by, 'at': _iso(row.get('created_at'))}}
        if direction == rules.MESSAGE_EVENT:
            event = _EVENT_ROWS.get(row.get('body'))
            if not event:
                return None, None
            change = {'by': by, 'at': _iso(row.get('created_at'))}
            note = row.get('note')
            if row.get('body') == rules.EVENT_TAKEN:
                change.update(kind='taken', assignee={'name': row.get('author_name')})
            elif row.get('body') == rules.EVENT_ASSIGNED:
                change.update(kind='assigned', assignee={'name': note})
            elif row.get('body') == rules.EVENT_TRANSFERRED:
                route, _sep, comment = str(note or '').partition('\n')
                change.update(route=route or None, comment=comment or None)
            elif row.get('body') == rules.EVENT_REOPENED:
                change.update(reason=note)
            elif row.get('body') == rules.EVENT_TOPIC_CORRECTED:
                change.update(note=note)
            return event, {'change': change}
        return None, None

    def sweep(self):
        """Сторож: добрать события, не ушедшие сразу; раз в час — забыть давно отправленное."""
        now = self._now()
        with self.db._get_cursor() as cursor:
            pending = pq.pending_emit_requests(cursor, since=now - SWEEP_WINDOW, before=now - SWEEP_DELAY)
        sent = 0
        for request_id in pending:
            try:
                sent += self.emit_request(request_id)
            except Exception:  # noqa: BLE001
                log.exception('cc_partner: сторож не отправил события запроса %s', request_id)
        moment = time.monotonic()
        with self._prune_lock:
            prune = moment - self._pruned_at >= 3600
            if prune:
                self._pruned_at = moment
        if prune:
            with self.db._get_cursor() as cursor:
                pq.prune_emitted(cursor, before=now - EMITTED_KEEP)
        return {'requests': len(pending), 'events': sent}

    def watch_catalog(self):
        """Справочник изменился с прошлой отправки — подписанным ключам событие catalog.changed
        со справочником целиком. Первая сверка после подписки шлёт его сразу."""
        now = self._now()
        sent = 0
        with self.db._get_cursor() as cursor:
            keys = pq.subscribed_keys(cursor, SCOPE)
            if not keys:
                return 0
            department = pq.department_by_code(cursor, self.department_code())
            if not department:
                return 0
            document = self._catalog(cursor, department)
            for key_id in keys:
                cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s), %s)", (CATALOG_FEED, int(key_id)))
                if pq.feed_version(cursor, key_id, CATALOG_FEED) == document['version']:
                    pq.touch_feed(cursor, key_id, CATALOG_FEED, version=document['version'], now=now, changed=False)
                    continue
                sent += partner_webhooks.publish_with_cursor(
                    cursor, SCOPE, EVENT_CATALOG, {'version': document['version'], 'catalog': document}, key_id=key_id)
                pq.touch_feed(cursor, key_id, CATALOG_FEED, version=document['version'], now=now, changed=True)
        if sent:
            partner_webhooks.wake()
        return sent

    def forget_catalog(self, key_id):
        """Подписку только что поменяли — следующая сверка пришлёт справочник заново."""
        with self.db._get_cursor() as cursor:
            pq.forget_feed(cursor, key_id, CATALOG_FEED)

    def ping(self, key_id):
        payload = {'note': 'Проверка адреса приёмника вебхука iCORE «Запросы КЦ»', 'events': list(EVENTS)}
        return partner_webhooks.publish(self.db, SCOPE, EVENT_PING, payload, key_id=key_id)
