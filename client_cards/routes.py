# -*- coding: utf-8 -*-
"""HTTP-эндпоинты раздела «Запросы КЦ» (до 07.12.2026 — «Карточка клиента»; Flask Blueprint
/api/client_cards).

Blueprint собирается фабрикой и получает зависимости аргументами — bot_schedule2 сам
подключает этот модуль, обратный импорт был бы циклом (как у «Аренды авто»).

Соглашения портала: методы включают OPTIONS и первым делом отдаётся preflight, авторизация
— общий require_api_key, ошибка — {"error": "...", "code": "..."}.

Замок QR. В карточке — аккаунты, телефоны и переписка по живым водителям и клиентам.
Рядовому сотруднику (оператор, стажёр) раздел открывается после подтверждения сессии QR-кодом
у руководителя — тем же ключом, что вики, «Обращения» и телефон автообзвона Тез
(владелец 06.11.2026: данные водителей — только подтверждённой сессии). Отказ —
403 SENSITIVE_ACCESS_REQUIRED: страница телефона сама показывает QR (src/embed).

Карточка в телефоне (страница client_card.html):
    GET    /phone/state                      что нужно странице: причины, адресаты, незаполненные
                                             (?chat=1 — панель карточки «Чатов Тез»)
    POST   /phone/calls                      звонок начался → его карточка и привязанные аккаунты
    POST   /phone/chats                      «Чаты Тез»: открыт чат → карточка обращения по переписке
    POST   /cards/<id>/event                 answered | ended
    POST   /cards/<id>/lookup                спросить TEZ APP о номере
    POST   /cards/<id>/account               выбрать аккаунт {account_id} или приложить {link}
    DELETE /cards/<id>/links/<link_id>       снять ошибочную привязку
    PATCH  /cards/<id>                       причины, комментарий, продолжение, город
    POST   /cards/<id>/complete              «Сохранить»
    GET    /cards/<id>                       карточка целиком (история, журнал)
    GET    /history                          обращения человека / отдела с поиском

Запросы в другие отделы (вкладка «Запросы» — список строками со стадиями):
    GET    /requests                         список: оператору — свои, ведущим доску — все;
                                             фильтры, порядок, ?counts=1 — счётчики стадий
    POST   /requests                         создать из карточки (multipart: текст и файлы)
    GET    /requests/<id>                    запрос с перепиской
    POST   /requests/<id>/reply              написать в нить (multipart)
    POST   /requests/<id>/stage              перенести по доске {stage}
    POST   /requests/<id>/retry              отправить ещё раз
    GET    /requests/<id>/files/<message>    вложение переписки

Связь аккаунтов Тез с учётками (18.12.2026; внешний вход для чата Тез — partner_routes.py):
    GET    /partner/links                    свои связи и просьбы Тез; руководителю — связи отдела
    POST   /partner/links/<id>/confirm       подтвердить просьбу Тез вместо кода из письма
    POST   /partner/links/<id>/decline       «Это не я»
    POST   /partner/links/<id>/revoke        снять связь (сам или кто правит настройки отдела)

Раздел портала (руководитель; настройки — и выданным поимённо):
    GET    ''                                экран: права, отделы, настройки, справочники
    PUT    /settings                         настройки отдела
    POST   /departments                      выдать раздел отделу (глобальный админ)
    POST   /categories, PATCH|DELETE /categories/<id>, POST /categories/reorder
    POST   /destinations, PATCH|DELETE /destinations/<id>
    POST   /alerts/test                      проверочное сообщение по адресам алертов
    GET    /journal                          журнал обращений
    GET    /report, /report/export           отчёт за период и его выгрузка
"""

import json
import logging
import os
from datetime import date, datetime, timedelta
from functools import wraps
from io import BytesIO

from flask import Blueprint, jsonify, request, send_file

from . import access, exports, queries, report as report_xlsx, rules
from .service import PENDING_DAYS, CardError

XLSX_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
# Отчёт дольше года одним запросом не считаем: это уже не «рост обращений», а архив.
REPORT_MAX_DAYS = 366
TITLE_LIMIT = 160
# Сколько причин можно завести одним вставленным списком.
BULK_TITLES_LIMIT = 100
# Сколько сотрудников отдаём выбору людей отдела-получателя: весь штат портала с запасом.
PEOPLE_LIMIT = 5000


def _iso(value):
    """Наивное время Алматы → ISO со смещением +05:00: браузер в другом поясе не сдвинет его."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=rules.ALMATY).isoformat(timespec='seconds')
    return value.isoformat()


def _int(value):
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _bad(message, code, status=400, fields=None):
    payload = {"error": message, "code": code}
    if fields:
        payload['fields'] = fields
    return jsonify(payload), status


def _day(value):
    try:
        return date.fromisoformat(str(value or ''))
    except ValueError:
        return None


# ─── Что уходит экрану ───────────────────────────────────────────────────────

def public_account(account, admin_url, *, ctx=None, department_id=None):
    if not account:
        return None
    item = {
        'id': account['id'], 'kind': account['kind'],
        'kind_label': rules.KIND_LABELS.get(account['kind'], 'Аккаунт'),
        'tez_id': account['tez_id'], 'full_name': account.get('full_name'),
        'phone': account.get('phone'), 'phone_text': rules.format_phone(account.get('phone')),
        'city': account.get('city'), 'status': account.get('status'),
        # Город отдал сам Тез — поля «Город» у оператора нет; иначе город указывает оператор.
        'city_from_tez': bool(account.get('city_from_tez')),
        # Подпись статуса — как в админке Тез; тон — что оператору надо заметить сразу.
        'status_text': rules.account_status_label(account.get('status'), account.get('status_text')),
        'status_tone': rules.account_status_tone(account.get('status')),
        'registered_at': _iso(account.get('registered_at')),
        'last_order_at': _iso(account.get('last_order_at')),
        'deleted_at': _iso(account.get('deleted_at')),
        # Профиль пришёл из TEZ APP; иначе известны только вид и ID из ссылки оператора.
        'known': account.get('fetched_at') is not None,
        'url': rules.account_url(account['kind'], account['tez_id'], admin_url),
    }
    link = account.get('link')
    if link:
        item['link'] = {
            'id': link['id'], 'origin': link['origin'], 'created_by_name': link.get('created_by_name'),
            'created_at': _iso(link.get('created_at')),
            'can_unlink': bool(ctx) and access.can_unlink(ctx, link, department_id),
        }
        item['last_used_at'] = _iso(account.get('last_used_at'))
    return item


def public_card(card, now):
    state = rules.card_state(card, now)
    left = None
    if state == rules.STATE_WRAPUP:
        left = max(0, int((rules.wrapup_deadline(card) - now).total_seconds()))
    late = bool(card.get('completed_at') and card.get('ended_at')
                and card['completed_at'] > rules.wrapup_deadline(card))
    return {
        'id': card['id'], 'department_id': card['department_id'],
        'operator_id': card['operator_id'], 'operator_name': card.get('operator_name'),
        'phone': card['phone'], 'phone_text': rules.format_phone(card['phone']),
        'direction': card['direction'],
        # Обращение из внутреннего чата Тез (API партнёра) — «Чат Тез»: журнал и окно обращения
        # отличают его от переписки WhatsApp «Чатов Тез» и от звонка.
        'direction_label': (rules.source_label(card.get('source'))
                            if (card.get('source') or rules.SOURCE_CARD) != rules.SOURCE_CARD
                            else rules.DIRECTION_LABELS.get(card['direction'])),
        'source': card.get('source') or rules.SOURCE_CARD,
        'status': card['status'], 'state': state, 'state_label': rules.STATE_LABELS[state],
        'account_id': card.get('account_id'), 'account_kind': card.get('account_kind'),
        # Оператор отметил «Аккаунта нет»: экран показывает это вместо пустого места.
        'no_account': rules.has_no_account(card),
        'city': card.get('city'), 'comment': card.get('comment') or '',
        'parent_id': card.get('parent_id'), 'topics': card.get('topics') or [],
        'wrapup_sec': int(card.get('wrapup_sec') or 0),
        # Сколько секунд постобработки осталось НА МОМЕНТ ОТВЕТА: страница ведёт отсчёт от
        # получения, а не по часам компьютера оператора.
        'wrapup_left_sec': left, 'late': late,
        'created_at': _iso(card.get('created_at')), 'answered_at': _iso(card.get('answered_at')),
        'ended_at': _iso(card.get('ended_at')), 'completed_at': _iso(card.get('completed_at')),
        # Статус аккаунта в Тез на момент сохранения карточки (снимок): окно обращения
        # показывает его, а не нынешний.
        'account_status': card.get('account_status'),
        'account_status_text': rules.account_status_label(card.get('account_status'), card.get('account_status_text')),
        'account_status_tone': rules.account_status_tone(card.get('account_status')),
        'account_deleted_at': _iso(card.get('account_deleted_at')),
    }


def public_card_request(item, labels=None):
    return {'id': item['id'], 'destination_title': item.get('destination_title'), 'status': item['status'],
            'status_label': rules.REQUEST_STATUS_LABELS.get(item['status'], item['status']),
            'stage': item.get('stage'), 'stage_label': rules.stage_label(item.get('stage'), labels),
            'delivery_status': item.get('delivery_status'), 'created_at': _iso(item.get('created_at')),
            'last_inbound_at': _iso(item.get('last_inbound_at')),
            'type_title': item.get('type_title'), 'assignee_name': item.get('assignee_name'),
            # По какой причине карточки ушёл запрос: карточка не предлагает второй по той же
            # (18.12.2026, запрос прямо в карточке звонка).
            'topic_category_id': item.get('topic_category_id'), 'topic_subcategory_id': item.get('topic_subcategory_id')}


def _due_view(item, now):
    """Сроки запроса для экрана (IC-370, п. 7): до какого момента принять и решить, просрочен
    ли он сейчас и на паузе ли срок решения. Срок решения на паузе показываем сдвинутым на
    уже прошедшую паузу — так он и наступит, если пауза кончится сейчас."""
    resolve_due = item.get('resolve_due_at')
    if item.get('paused_at'):
        resolve_due = rules.resume_due(resolve_due, item['paused_at'], now)
    overdue = rules.request_overdue(item, now)
    return {
        'accept_due_at': _iso(item.get('accept_due_at')) if not item.get('accepted_at') else None,
        'resolve_due_at': _iso(resolve_due),
        'paused': bool(item.get('paused_at')),
        'overdue': overdue,
        'overdue_label': rules.OVERDUE_LABELS.get(overdue) if overdue else None,
    }


def _source_chat(item):
    """Чат Тез, из которого пришёл запрос (18.12.2026): название и ссылка — только на домен Тез."""
    if (item.get('source') or rules.SOURCE_CARD) == rules.SOURCE_CARD:
        return None
    ref = item.get('source_ref') or {}
    title = ref.get('title') or ref.get('channel') or ''
    url = rules.chat_link(ref, host_suffixes=rules.chat_host_suffixes(os.environ.get('CC_REQUESTS_CHAT_HOSTS')))
    author = ref.get('author_external_name') or ''
    if not (title or url or author):
        return None
    return {'title': title or None, 'url': url, 'author': author or None}


def public_request(item, accounts=None, admin_url=None, labels=None, viewer_id=None, now=None):
    account = (accounts or {}).get(item.get('account_id'))
    now = now or rules.now_almaty()
    own = viewer_id is not None and item.get('created_by') is not None and int(item['created_by']) == int(viewer_id)
    return {
        # Откуда запрос (18.12.2026): из карточки звонка или из чата Тез через API партнёра.
        'source': item.get('source') or rules.SOURCE_CARD,
        'source_label': rules.source_label(item.get('source')),
        'source_chat': _source_chat(item),
        'id': item['id'], 'department_id': item['department_id'], 'card_id': item.get('card_id'),
        'destination_id': item.get('destination_id'), 'destination_title': item.get('destination_title'),
        'body': item.get('body') or '', 'status': item['status'],
        'status_label': rules.REQUEST_STATUS_LABELS.get(item['status'], item['status']),
        'stage': item.get('stage'), 'stage_label': rules.stage_label(item.get('stage'), labels),
        'closed': item.get('stage') in rules.REQUEST_STAGES_CLOSED,
        'stage_changed_at': _iso(item.get('stage_changed_at')),
        'stage_changed_by_name': item.get('stage_changed_by_name'),
        'phone': item.get('phone'), 'phone_text': rules.format_phone(item.get('phone')),
        'topic_title': item.get('topic_title'),
        'account': ({'kind': account['kind'], 'kind_label': rules.KIND_LABELS.get(account['kind']),
                     'tez_id': account['tez_id'], 'full_name': account.get('full_name'),
                     'city': account.get('city'),
                     'url': rules.account_url(account['kind'], account['tez_id'], admin_url)}
                    if account else None),
        'created_by': item.get('created_by'), 'created_by_name': item.get('created_by_name'),
        'chat_title': item.get('tg_chat_title'),
        'delivery_status': item.get('delivery_status'), 'delivery_error': item.get('delivery_error'),
        'unread': int(item.get('author_unread_count') or 0),
        'first_reply_at': _iso(item.get('first_reply_at')), 'last_message_at': _iso(item.get('last_message_at')),
        'last_inbound_at': _iso(item.get('last_inbound_at')),
        'resolved_at': _iso(item.get('resolved_at')), 'resolved_by_name': item.get('resolved_by_name'),
        'created_at': _iso(item.get('created_at')),
        # IC-370: тип и его поля, заказ, город, ответственный, сроки, итог, возвраты.
        'type_id': item.get('type_id'), 'type_title': item.get('type_title'),
        'fields': [{'label': field.get('label'), 'value': field.get('value'), 'kind': field.get('kind')}
                   for field in item.get('fields') or [] if field.get('value')],
        'order_number': item.get('order_number'), 'city': item.get('city'),
        'assignee_id': item.get('assignee_id'), 'assignee_name': item.get('assignee_name'),
        'assigned_at': _iso(item.get('assigned_at')), 'accepted_at': _iso(item.get('accepted_at')),
        'resolution': item.get('resolution'), 'reopen_count': int(item.get('reopen_count') or 0),
        # Своя причина запроса (17.12.2026) — по ней исправление категории и отчёты.
        'topic_category_id': item.get('topic_category_id'), 'topic_subcategory_id': item.get('topic_subcategory_id'),
        # Присоединившиеся (17.12.2026): сколько их и среди них ли смотрящий.
        'participants_count': len(item.get('participant_ids') or ()),
        # Направление звонка карточки (18.12.2026): у ведущих одна доска, у исходящих — пометка «Исход».
        'direction': item.get('direction') or rules.DIRECTION_IN,
        'joined': viewer_id is not None and int(viewer_id) in {int(x) for x in item.get('participant_ids') or ()},
        # «Есть новое» для смотрящего: автору — ответ или статус, получателю — его уведомление.
        'fresh': bool((own and int(item.get('author_unread_count') or 0) > 0) or item.get('notice')),
        **_due_view(item, now),
    }


def public_message(item, delivered=True, labels=None, url=None):
    """delivered — запрос ходит через Telegram-группу (иначе «не дошло до группы» не бывает). url — временная
    ссылка на наше фото (service.photo_urls): переписка показывает его сразу; width/height — место под него."""
    return {
        'id': item['id'], 'direction': item['direction'], 'body': item.get('body') or '',
        'author_name': item.get('author_name'), 'author_user_id': item.get('author_user_id'),
        'tg_from_id': item.get('tg_from_id'), 'tg_username': item.get('tg_username'),
        'tg_message_id': item.get('tg_message_id'),
        'reply_to_tg_message_id': item.get('reply_to_tg_message_id'),
        'file': ({'name': item.get('file_name'), 'mime': item.get('file_mime'), 'size': item.get('file_size'),
                  'kind': item.get('file_kind'), 'width': item.get('file_width'), 'height': item.get('file_height'),
                  'url': url} if item.get('file_ref') else None),
        # Наш файл, который ещё не дошёл до группы: оператор видит, что его надо дослать.
        # У запроса без группы в Telegram не уходит ничего — там «недосланных» нет.
        'pending': bool(item['direction'] == 'out' and item.get('file_ref') and not item.get('tg_message_id')
                        and delivered),
        # Строка переноса по доске: body — код стадии, подпись — словами отдела или доски.
        'stage_label': (rules.stage_label(item.get('body'), labels) if item['direction'] == rules.MESSAGE_STAGE
                        else None),
        # Строка истории (IC-370): что сделали — словами; note — итог, кому назначен, куда передан.
        'event_label': (rules.EVENT_LABELS.get(item.get('body'), '') if item['direction'] == rules.MESSAGE_EVENT
                        else None),
        'note': item.get('note'),
        # Написано из чата Тез через API партнёра (18.12.2026): экран подписывает «из чата Тез».
        'via': item.get('via'),
        'created_at': _iso(item.get('created_at')),
    }


def public_type(item):
    return {'id': item['id'], 'destination_id': item['destination_id'], 'title': item['title'],
            'fields': item.get('fields') or [], 'order_required': bool(item.get('order_required')),
            'files_required': bool(item.get('files_required')), 'accept_min': item.get('accept_min'),
            'resolve_min': item.get('resolve_min'), 'is_active': bool(item.get('is_active')),
            # Ветки причин: окно запроса подставляет тип по причине карточки.
            'category_ids': list(item.get('category_ids') or [])}


def public_destination(item, *, manage, members=None, types=None):
    """Отдел-получатель для экрана. types — его типы запросов (нужны оператору для формы);
    members — люди отдела (только тем, кто настраивает: состав — не дело оператора)."""
    result = {'id': item['id'], 'title': item['title'], 'is_active': bool(item['is_active']),
              'is_ready': bool(item['is_ready']), 'chat_title': item.get('chat_title'),
              'accept_min': item.get('accept_min'), 'resolve_min': item.get('resolve_min'),
              'pause_on_info': bool(item.get('pause_on_info')),
              # Ветки причин: окно запроса подставляет отдел по причине карточки.
              'category_ids': list(item.get('category_ids') or []),
              'types': [public_type(row) for row in types or [] if row['destination_id'] == item['id']]}
    if manage:
        result['members'] = list((members or {}).get(item['id'], []))
        # chat_id — служебный идентификатор чужого чата: только тем, кто настраивает адресатов.
        result['chat_id'] = item.get('chat_id')
        # Кого бот отмечает в группе при каждом запросе — ники без «@».
        from wiki import offices as wiki_offices

        result['mention_usernames'] = wiki_offices.split_telegram_usernames(item.get('mention_usernames'))
    return result


def public_settings(settings):
    return {
        'department_id': settings['department_id'], 'enabled': bool(settings['enabled']),
        'group_ids': settings['group_ids'], 'wrapup_sec': settings['wrapup_sec'],
        'alerts': settings['alerts'], 'alert_head': bool(settings['alert_head']),
        'alert_chat_id': settings.get('alert_chat_id'), 'alert_chat_title': settings.get('alert_chat_title'),
        'updated_by_name': settings.get('updated_by_name'), 'updated_at': _iso(settings.get('updated_at')),
        'destination_required': bool(settings.get('destination_required')),
        'default_destination_id': settings.get('default_destination_id'),
        'see_all_roles': settings.get('see_all_roles') or [],
        'stage_labels': settings.get('stage_labels') or {}, 'stages_hidden': settings.get('stages_hidden') or [],
    }


def build_client_cards_blueprint(*, db, require_api_key, build_cors_preflight_response, resolve_requester,
                                 service, qr_locked=None, partner=None):
    """qr_locked(user_id) — закрыта ли сессия запроса замком QR (bot_schedule2). Без него
    замка нет: так раздел собирают тесты. partner — client_cards.partner.PartnerRequests: связи
    аккаунтов Тез с учётками в портале (/partner/links); без него эти ручки отвечают 503."""
    bp = Blueprint('client_cards', __name__, url_prefix='/api/client_cards')
    # Имя бота портала для ссылки «Открыть бота» — с памятью, тот же помощник, что у «Воронки найма».
    from hiring.routes import BotName, bot_username_from_env

    bot_name = BotName(bot_username_from_env)

    def cards_route(rule, methods=('GET',)):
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
                    if not access.can_open_section(ctx):
                        return _bad('Раздел «Запросы КЦ» вам не открыт', 'CLIENT_CARDS_CLOSED', 403)
                    if qr_locked is not None and qr_locked(requester_id):
                        return _bad('Покажите QR-код руководителю — карточка откроется после подтверждения',
                                    'SENSITIVE_ACCESS_REQUIRED', 403)
                    return handler(*args, ctx=ctx, **kwargs)
                except CardError as exc:
                    return _bad(exc.message, exc.code, exc.status, exc.fields)
                except Exception as exc:  # noqa: BLE001
                    logging.exception('client_cards: ошибка в %s', rule)
                    return jsonify({"error": "Внутренняя ошибка раздела «Запросы КЦ»",
                                    "detail": type(exc).__name__}), 500

            return wrapper

        return decorator

    def _json():
        return request.get_json(silent=True) or {}

    def _uploads():
        """Файлы multipart-запроса: [{'name', 'data', 'mime'}]. Пустые пропускаем."""
        result = []
        for item in request.files.getlist('files'):
            if item is None or not str(item.filename or '').strip():
                continue
            data = item.read()
            if not data:
                continue
            result.append({'name': item.filename, 'data': data, 'mime': item.mimetype})
        return result

    def _bundle(ctx, bundle):
        """Карточка с аккаунтами и запросами — один вид ответа у всех действий над карточкой."""
        now = rules.now_almaty()
        card = bundle['card']
        admin_url = service.admin_url()
        payload = {
            'card': public_card(card, now),
            'accounts': [public_account(item, admin_url, ctx=ctx, department_id=card['department_id'])
                         for item in bundle['accounts']],
            'account': public_account(bundle['account'], admin_url, ctx=ctx,
                                      department_id=card['department_id']),
            'requests': [public_card_request(item) for item in bundle['requests']],
            'completion_error': (rules.completion_error(card)
                                 if card['status'] == rules.STATUS_OPEN else None),
        }
        if 'tez' in bundle:
            tez = bundle['tez']
            hint = tez.get('driver_hint')
            payload['tez'] = {
                'source': tez['source'], 'ok': bool(tez['ok']), 'error': tez.get('error'),
                'driver_hint': ({'exists': bool(hint.get('exists')),
                                 'registered_at': _iso(hint.get('registered_at')),
                                 'last_order_at': _iso(hint.get('last_order_at'))} if hint else None),
            }
        return payload

    def _named_or_only(allowed, raw, message):
        """Отдел из разрешённых: названный в запросе или единственный."""
        department_id = _int(raw)
        if department_id is None and len(allowed) == 1:
            department_id = allowed[0]
        if department_id is None or department_id not in allowed:
            raise CardError(message, 'CLIENT_CARDS_FORBIDDEN', 403)
        return department_id

    def _managed_department(ctx, raw):
        """Отдел, которым человек руководит, — для отчёта."""
        return _named_or_only(access.managed_department_ids(ctx), raw, 'Отчёт отдела вам не открыт')

    def _settings_department(ctx, raw):
        """Отдел, настройки которого человек правит: руководитель и выданные поимённо."""
        return _named_or_only(access.settings_department_ids(ctx), raw, 'Настройки раздела вам не открыты')

    def _categories_department(ctx, raw):
        """Отдел, причины которого человек правит: кто правит настройки, и ООЗ поимённо."""
        return _named_or_only(access.category_department_ids(ctx), raw, 'Причины обращений вам не открыты')

    def _section_department(ctx, raw):
        """Отдел, данные которого человек смотрит: названный или первый из открытых."""
        ids = access.section_department_ids(ctx)
        department_id = _int(raw)
        if department_id is None and ids:
            department_id = access.card_department_id(ctx) if access.card_department_id(ctx) in ids else ids[0]
        if department_id is None or department_id not in ids:
            raise CardError('Этот отдел вам не открыт', 'CLIENT_CARDS_FORBIDDEN', 403)
        return department_id

    # ─── Экран раздела ───────────────────────────────────────────────────────

    @cards_route('')
    def client_cards_screen(ctx):
        """Экран раздела: права, отделы, настройки и справочники выбранного отдела."""
        department_id = _section_department(ctx, request.args.get('department_id'))
        manage = access.can_manage(ctx, department_id)
        # Вкладка «Настройки» — руководителю и тем, кому её выдали поимённо: им нужны полные
        # настройки, скрытые причины, адресаты и их люди, группы, чаты и журнал алертов.
        edit_settings = access.can_edit_settings(ctx, department_id)
        # Причины обращений правят и ООЗ (17.12.2026): им — скрытые причины и предел глубины дерева.
        edit_categories = access.can_edit_categories(ctx, department_id)
        my_queues = [queue_id for queue_id in access.queue_ids(ctx)
                     if int(ctx['queues'][queue_id]['department_id']) == int(department_id)]
        # Выгрузка запросов и «Реестр запросов» (для главы ООЗ): кто ведёт все запросы отдела или руководит
        # отделом-получателем — так же решает сервер (service.export_requests).
        registry = bool(access.works_board(ctx, department_id) or access.lead_queue_ids(ctx))
        with db._get_cursor() as cursor:
            settings = queries.get_settings(cursor, department_id)
            destinations = queries.destinations(cursor, department_id,
                                                include_inactive=edit_settings or bool(my_queues))
            destination_ids = [item['id'] for item in destinations]
            types = queries.request_types(cursor, destination_ids, include_inactive=edit_settings)
            members = queries.destination_members(cursor, destination_ids) if edit_settings else {}
            payload = {
                'capabilities': access.capabilities(ctx),
                'departments': queries.departments(cursor, access.section_department_ids(ctx)),
                'department_id': department_id,
                'user_id': ctx['user_id'],
                # «Отчёт» — руководителю; «Настройки» — по can_settings.
                'can_manage': manage,
                'can_settings': edit_settings,
                'can_categories': edit_categories,
                # Меняют статус любого запроса те, кто ведёт все запросы отдела; вкладка «Обращения» —
                # руководителю и оператору с карточкой (ведущему доску своих обращений нет).
                'can_move': access.works_board(ctx, department_id),
                # Видит чужие запросы (колонки «Автор», фильтры по людям): ведущие все запросы, операторы
                # линии (видят все запросы отдела) и люди отделов-получателей (IC-370).
                'staff': access.sees_department_requests(ctx, department_id) or bool(my_queues),
                # Видит все запросы отдела, а не только своих отделов-получателей: от этого — отделы
                # в фильтре списка (человеку L2 «Финансы» в фильтре — шум, их запросов ему не видно).
                'sees_all_requests': access.sees_department_requests(ctx, department_id),
                'my_queue_ids': my_queues,
                'can_analytics': access.can_see_analytics(ctx, department_id),
                'can_export': registry,
                # Отчёты вкладки «Отчёт» (18.12.2026): руководителю — все; кто ведёт запросы, но не
                # руководит, — один «Реестр запросов» (отчёт для главы ООЗ). Пусто — вкладки нет.
                'report_views': rules.report_views(manage, registry),
                'can_journal': access.has_journal(ctx, department_id),
                'request_stages': rules.request_stages(settings['stage_labels'], settings['stages_hidden']),
                'settings': public_settings(settings) if edit_settings else {
                    'enabled': bool(settings['enabled']), 'destination_required': settings['destination_required']},
                'categories': queries.categories(cursor, department_id, include_inactive=edit_categories),
                'destinations': [public_destination(item, manage=edit_settings, members=members, types=types)
                                 for item in destinations],
                'unread_requests': (queries.unread_total(cursor, ctx['user_id'])
                                    + queries.notices_total(cursor, ctx['user_id'])),
                'tez': {'source': service.tez_source(), 'admin_url': service.admin_url()},
                'server_time': _iso(rules.now_almaty()),
                # Связь аккаунтов Тез с учётками (18.12.2026): у отдела, из чата которого приходят
                # запросы, — сотруднику его связи, руководителю — связи отдела (/partner/links).
                'tez_links': bool(partner is not None
                                  and queries.department_code(cursor, department_id) == partner.department_code()),
                # Входящие и исходящие звонки (18.12.2026): по этому полю сайт показывает фильтр
                # «Входящие / Исходящие» и причины исходящих. Сайт выходит раньше сервера: старый
                # сервер пропустил бы фильтр молча, а исходящую причину записал бы во входящие.
                'directions': list(rules.DIRECTIONS),
                # Линия и чаты (18.12.2026): по этому полю сайт показывает фильтр отчёта «Линия / Чаты» и плитки
                # по водителям, клиентам и третьим лицам — старый сервер фильтр пропустил бы молча.
                'channels': list(rules.CHANNELS),
                # Источники фильтра «Источник» (18.12.2026): «WhatsApp» — запросы из карточек переписки «Чатов
                # Тез». Сайт показывает пункт только у сервера, который его понимает: прежний пропустил бы
                # фильтр молча и показал бы под ним все запросы.
                'request_sources': list(rules.SOURCE_FILTERS),
            }
            if edit_categories and not edit_settings:
                payload['limits'] = {'category_depth': rules.CATEGORY_MAX_DEPTH}
            if edit_settings:
                payload['groups'] = queries.department_groups(cursor, department_id)
                payload['chats'] = queries.bot_chats(cursor)
                payload['head'] = queries.department_head(cursor, department_id)
                payload['alerts_log'] = [dict(item, sent_at=_iso(item['sent_at']))
                                         for item in queries.alerts_log(cursor, department_id)]
                payload['limits'] = {'wrapup_max_sec': rules.WRAPUP_MAX_SEC,
                                     'category_depth': rules.CATEGORY_MAX_DEPTH,
                                     'sla_max_min': rules.SLA_MAX_MIN, 'type_fields': rules.TYPE_FIELDS_LIMIT,
                                     'field_options': rules.FIELD_OPTIONS_LIMIT}
                payload['stage_defaults'] = [{'value': stage, 'label': rules.REQUEST_STAGE_LABELS[stage],
                                              'hideable': stage in rules.STAGES_HIDEABLE}
                                             for stage in rules.REQUEST_STAGES]
                payload['field_kinds'] = [{'value': kind, 'label': rules.FIELD_KIND_LABELS[kind]}
                                          for kind in rules.FIELD_KINDS]
            if access.is_global_admin(ctx):
                payload['all_departments'] = queries.all_departments(cursor)
        return jsonify(payload)

    # ─── Карточка в телефоне ─────────────────────────────────────────────────

    @cards_route('/phone/state')
    def client_cards_phone_state(ctx):
        """Что нужно странице карточки при открытии: причины, адресаты, незаполненные карточки.

        ?chat=1 — карточка «Чатов Тез»: причины и адресаты отдела переписки (Тез КЦ), и пускает
        access.chat_card_enabled — в том числе супер-админа и главу отдела, у которых по правилу
        телефона карточки нет."""
        if str(request.args.get('chat') or '').strip().lower() in ('1', 'true'):
            department_id = access.chat_department_id(ctx)
            if not access.chat_card_enabled(ctx, department_id):
                return jsonify({'enabled': False})
        else:
            if not access.phone_card_enabled(ctx):
                return jsonify({'enabled': False})
            department_id = access.card_department_id(ctx)
        cards, names = service.pending(ctx)
        now = rules.now_almaty()
        admin_url = service.admin_url()
        with db._get_cursor() as cursor:
            settings = queries.get_settings(cursor, department_id)
            categories = queries.categories(cursor, department_id)
            destinations = queries.destinations(cursor, department_id)
            types = queries.request_types(cursor, [item['id'] for item in destinations])
            unread = queries.unread_total(cursor, ctx['user_id']) + queries.notices_total(cursor, ctx['user_id'])
            records_on = service.has_records(queries.department_code(cursor, department_id))
        pending = []
        for card in cards:
            item = public_card(card, now)
            account = names.get(card.get('account_id'))
            item['account'] = ({'kind_label': rules.KIND_LABELS.get(account['kind']), 'tez_id': account['tez_id'],
                                'full_name': account.get('full_name')} if account else None)
            pending.append(item)
        return jsonify({
            'enabled': True,
            'wrapup_sec': settings['wrapup_sec'],
            'categories': categories,
            'destinations': [public_destination(item, manage=False, types=types) for item in destinations],
            # Отдел-получатель обязателен (IC-370, п. 1) — так решил руководитель в настройках.
            'destination_required': bool(settings['destination_required']),
            # Отдел, уже выбранный в окне запроса: «запросы в L2 сразу составлялись там же».
            'default_destination_id': (settings['default_destination_id']
                                       if any(item['id'] == settings['default_destination_id'] for item in destinations)
                                       else None),
            'pending': pending,
            # Подключены ли отделу записи разговоров: карточка тогда предлагает прослушать звонок.
            'records': records_on,
            # За сколько дней показаны черновики — экран говорит это оператору.
            'pending_days': PENDING_DAYS,
            'unread_requests': unread,
            'request_stages': rules.request_stages(settings['stage_labels'], settings['stages_hidden']),
            'user': {'id': ctx['user_id'], 'name': ctx['name']},
            'tez': {'source': service.tez_source(), 'admin_url': admin_url},
            'link_example': rules.LINK_EXAMPLE,
            'limits': {'topics': rules.TOPICS_LIMIT, 'comment': rules.COMMENT_LIMIT,
                       'request_body': rules.REQUEST_BODY_LIMIT, 'request_files': rules.REQUEST_FILES_LIMIT,
                       'request_file_bytes': rules.REQUEST_FILE_MAX_BYTES,
                       'order_number': rules.ORDER_NUMBER_LIMIT, 'field_value': rules.FIELD_VALUE_LIMIT},
        })

    @cards_route('/phone/calls', methods=('POST',))
    def client_cards_phone_call(ctx):
        data = _json()
        bundle = service.open_call(ctx, phone=data.get('phone'), direction=data.get('direction'),
                                   call_key=data.get('call_key'))
        return jsonify(_bundle(ctx, bundle))

    @cards_route('/phone/chats', methods=('POST',))
    def client_cards_phone_chat(ctx):
        """«Чаты Тез»: оператор открыл чат — карточка обращения по переписке (rules.DIRECTION_CHAT)."""
        data = _json()
        bundle = service.open_chat(ctx, phone=data.get('phone'), chat_key=data.get('chat_key'))
        return jsonify(_bundle(ctx, bundle))

    @cards_route('/cards/<int:card_id>/event', methods=('POST',))
    def client_cards_card_event(card_id, ctx):
        return jsonify(_bundle(ctx, service.call_event(ctx, card_id, _json().get('event'))))

    @cards_route('/cards/<int:card_id>/lookup', methods=('POST',))
    def client_cards_card_lookup(card_id, ctx):
        return jsonify(_bundle(ctx, service.lookup(ctx, card_id)))

    @cards_route('/cards/<int:card_id>/account', methods=('POST',))
    def client_cards_card_account(card_id, ctx):
        data = _json()
        if str(data.get('link') or '').strip():
            return jsonify(_bundle(ctx, service.attach_link(ctx, card_id, data.get('link'))))
        # {"none": true} — «Аккаунта нет»: звонивший не зарегистрирован в Тез.
        if data.get('none') is True:
            return jsonify(_bundle(ctx, service.mark_no_account(ctx, card_id)))
        account_id = _int(data.get('account_id'))
        if account_id is None and data.get('account_id') is not None:
            return _bad('Аккаунт указан неверно', 'CARD_BAD_ACCOUNT')
        # {"auto": true} — единственный аккаунт подставила страница: выбор оператора не перебивает.
        return jsonify(_bundle(ctx, service.choose_account(ctx, card_id, account_id,
                                                           auto=data.get('auto') is True)))

    @cards_route('/cards/<int:card_id>/links/<int:link_id>', methods=('DELETE',))
    def client_cards_card_unlink(card_id, link_id, ctx):
        return jsonify(_bundle(ctx, service.unlink(ctx, card_id, link_id)))

    @cards_route('/cards/<int:card_id>', methods=('GET', 'PATCH'))
    def client_cards_card(card_id, ctx):
        if request.method == 'PATCH':
            return jsonify(_bundle(ctx, service.save_card(ctx, card_id, _json())))
        # ?bundle=1 — карточка для работы (с аккаунтами номера): так оператор открывает
        # свою незаполненную карточку. Без него — обращение для чтения из истории и журнала.
        if request.args.get('bundle') in ('1', 'true'):
            return jsonify(_bundle(ctx, service.bundle(ctx, card_id)))
        detail = service.card_detail(ctx, card_id)
        now = rules.now_almaty()
        card = detail['card']
        return jsonify({
            'card': public_card(card, now),
            'account': public_account(detail['account'], service.admin_url()),
            'requests': [public_card_request(item) for item in detail['requests']],
            'parent': public_card(detail['parent'], now) if detail['parent'] else None,
            'can_edit': detail['can_edit'], 'can_listen': detail['can_listen'],
        })

    @cards_route('/cards/<int:card_id>/open_requests')
    def client_cards_card_open_requests(card_id, ctx):
        """Открытые запросы по человеку из карточки (IC-370, п. 10) — для окна «Запрос в другой отдел»."""
        rows, names, labels = service.open_requests_for_card(ctx, card_id)
        admin_url = service.admin_url()
        now = rules.now_almaty()
        return jsonify({'items': [public_request(row, names, admin_url, labels=labels.get(row['department_id']),
                                                 viewer_id=ctx['user_id'], now=now) for row in rows]})

    @cards_route('/cards/<int:card_id>/record')
    def client_cards_card_record(card_id, ctx):
        """Запись разговора карточки: ссылка для проигрывателя."""
        return jsonify(service.card_record(ctx, card_id))

    @cards_route('/cards/<int:card_id>/complete', methods=('POST',))
    def client_cards_card_complete(card_id, ctx):
        return jsonify(_bundle(ctx, service.complete_card(ctx, card_id)))

    @cards_route('/history')
    def client_cards_history(ctx):
        cards, has_more, names, requests = service.history(
            ctx, card_id=_int(request.args.get('card_id')), account_id=_int(request.args.get('account_id')),
            phone=request.args.get('phone'), search=request.args.get('q'),
            scope='all' if request.args.get('scope') == 'all' else 'person',
            before_id=_int(request.args.get('before')))
        now = rules.now_almaty()
        items = []
        for card in cards:
            item = public_card(card, now)
            account = names.get(card.get('account_id'))
            item['account'] = ({'kind': account['kind'], 'kind_label': rules.KIND_LABELS.get(account['kind']),
                                'tez_id': account['tez_id'], 'full_name': account.get('full_name')}
                               if account else None)
            item['requests'] = [public_card_request(row) for row in requests.get(card['id'], [])]
            items.append(item)
        return jsonify({'items': items, 'has_more': has_more})

    def _assignee_filter(raw):
        if raw in ('me', rules.ASSIGNEE_NONE):
            return raw
        return _int(raw)

    # ─── Запросы в другие отделы ─────────────────────────────────────────────

    @cards_route('/requests', methods=('GET', 'POST'))
    def client_cards_requests(ctx):
        if request.method == 'POST':
            form = request.form if (request.files or request.form) else _json()
            # Поля типа приходят объектом {ключ: значение}; в multipart — строкой JSON.
            values = form.get('fields')
            if isinstance(values, str):
                try:
                    values = json.loads(values or '{}')
                except ValueError:
                    values = {}
            # Причина карточки, о которой этот запрос (17.12.2026: запрос на каждую причину).
            topic = form.get('topic')
            if isinstance(topic, str):
                try:
                    topic = json.loads(topic or 'null')
                except ValueError:
                    topic = None
            detail, error = service.create_request(
                ctx, card_id=_int(form.get('card_id')), destination_id=_int(form.get('destination_id')),
                body=form.get('body'), uploads=_uploads(), type_id=_int(form.get('type_id')),
                field_values=values if isinstance(values, dict) else {}, order_number=form.get('order_number'),
                topic=topic if isinstance(topic, dict) else None)
            return jsonify(_request_detail(detail, error)), 201
        sort = request.args.get('sort')
        sort = sort if sort in rules.REQUEST_SORTS else rules.REQUEST_SORT_UPDATED
        page = service.requests_page(
            ctx, department_id=_int(request.args.get('department_id')),
            mine=request.args.get('mine') in ('1', 'true'), status=request.args.get('status') or None,
            stage=request.args.get('stage') or None, search=request.args.get('q'),
            before=_list_cursor(sort), filters=_list_filters(), sort=sort,
            summary=request.args.get('counts') in ('1', 'true'))
        admin_url = service.admin_url()
        with db._get_cursor() as cursor:
            unread = queries.unread_total(cursor, ctx['user_id']) + queries.notices_total(cursor, ctx['user_id'])
        now = rules.now_almaty()
        items = []
        for row in page['rows']:
            item = public_request(row, page['names'], admin_url, labels=page['labels'].get(row['department_id']),
                                  viewer_id=ctx['user_id'], now=now)
            # Что можно сделать прямо из строки (IC-370): «Принять» и меню статуса — по правам на этот запрос.
            item['can_take'] = access.can_take(ctx, row)
            item['can_move'] = access.can_move_request(ctx, row)
            items.append(item)
        payload = {'items': items, 'has_more': page['has_more'], 'unread_requests': unread}
        if 'counts' in page:
            # По сводке экран узнаёт сервер со списком строками: старый сервер её не присылает,
            # и экран тогда не показывает фильтров, которых тот не понимает.
            payload['counts'] = page['counts']
            payload['authors'] = page['authors']
            # IC-370: варианты фильтров «Исполнитель» и «Город».
            payload['assignees'] = page['assignees']
            payload['cities'] = page['cities']
        return jsonify(payload)

    def _list_cursor(sort):
        """Последняя строка прошлой порции: (last_message_at, id) при порядке по свежести,
        (None, id) — при порядке по номеру. Нет или не разобралась — первая порция."""
        before_id = _int(request.args.get('before_id'))
        if not before_id:
            return None
        if sort != rules.REQUEST_SORT_UPDATED:
            return None, before_id
        try:
            return datetime.fromisoformat(request.args.get('before_at') or '').replace(tzinfo=None), before_id
        except ValueError:
            return None

    def _direction():
        """Направление раздела из адреса (18.12.2026): in | out; нет — оба вместе."""
        return rules.normalize_direction(request.args.get('direction'))

    def _channel():
        """Канал отчёта из адреса (18.12.2026): line | chat; нет — линия и чаты вместе."""
        return rules.normalize_channel(request.args.get('channel'))

    def _with_direction(name):
        """Название отдела в выгрузке — с направлением и каналом, если она только по ним: «Тез КЦ · исходящие»,
        «Тез КЦ · чаты»."""
        if not name:
            return name
        direction, channel = _direction(), _channel()
        parts = [name] + ([rules.DIRECTION_TITLES[direction].lower()] if direction else []) \
            + ([rules.CHANNEL_LABELS[channel].lower()] if channel else [])
        return ' · '.join(parts)

    def _list_filters():
        """Фильтры списка «Запросы» из адреса. Неизвестное значение — фильтра нет."""
        date_from, date_to = _day(request.args.get('from')), _day(request.args.get('to'))
        time_from, time_to = rules.parse_clock(request.args.get('from_time')), rules.parse_clock(request.args.get('to_time'))
        if date_from and date_to and date_to < date_from:
            date_from, date_to = date_to, date_from
            time_from, time_to = time_to, time_from
        # 18.12.2026: день и точное время — «с 09:00 18 дек по 13:00 18 дек» (rules.request_period).
        start, end = rules.request_period(date_from, date_to, time_from, time_to)
        kind = request.args.get('kind')
        destination = request.args.get('destination_id')
        return {
            'date_from': start,
            'date_to': end,
            'created_by': _int(request.args.get('author_id')),
            'kind': kind if kind in rules.KINDS + (rules.KIND_NONE,) else None,
            'destination': (rules.DESTINATION_NONE if destination == rules.DESTINATION_NONE
                            else _int(destination)),
            'category_id': _int(request.args.get('category_id')),
            # IC-370, п. 8: тип, исполнитель («me» — мои, «none» — не приняты), город, просрочка.
            'type_id': _int(request.args.get('type_id')),
            'assignee': _assignee_filter(request.args.get('assignee')),
            'city': (request.args.get('city') or '').strip()[:120] or None,
            'overdue': request.args.get('overdue') in ('1', 'true'),
            # 18.12.2026: источник — «Звонок» (карточка) или «Чат Тез» (API партнёра).
            'source': request.args.get('source') if request.args.get('source') in rules.SOURCE_FILTERS else None,
            # 18.12.2026: фильтр «Входящие / Исходящие» — направление звонка карточки.
            'direction': _direction(),
        }

    def _request_detail(detail, delivery_error=None):
        admin_url = service.admin_url()
        account = detail.get('account')
        names = {account['id']: account} if account else {}
        delivered = detail['request'].get('delivery_status') != rules.DELIVERY_NONE
        labels = detail.get('labels') or {}
        urls = service.photo_urls(detail['messages'])
        return {
            'request': public_request(detail['request'], names, admin_url, labels=labels,
                                      viewer_id=None, now=rules.now_almaty()),
            'messages': [public_message(item, delivered, labels, url=urls.get(item['id']))
                         for item in detail['messages']],
            'can_act': bool(detail['can_act']),
            'can_move': bool(detail.get('can_move')),
            # IC-370: принять в работу, назначить, передать, вернуть в работу — и из кого выбирать.
            'can_take': bool(detail.get('can_take')),
            'can_assign': bool(detail.get('can_assign')),
            'can_transfer': bool(detail.get('can_transfer')),
            'can_reopen': bool(detail.get('can_reopen')),
            # 17.12.2026: присоединиться к запросу, его участники; исправить причину.
            'can_join': bool(detail.get('can_join')), 'joined': bool(detail.get('joined')),
            'participants': [{'user_id': item['user_id'], 'name': item['name']}
                             for item in detail.get('participants') or []],
            'can_correct_topic': bool(detail.get('can_correct_topic')),
            # Внутренние комментарии (18.12.2026): видит и пишет суперадмин, глава отдела и ООЗ.
            'can_note': bool(detail.get('can_note')),
            'members': [{'user_id': item['user_id'], 'name': item['name'], 'role': item['role']}
                        for item in detail.get('members') or []],
            'targets': [{'id': item['id'], 'title': item['title']} for item in detail.get('targets') or []],
            'stages': rules.request_stages(labels, detail.get('hidden') or ()),
            # Запрос ушёл туда, где смотрящему его больше не видно (передал в чужой отдел).
            'left': bool(detail.get('left')),
            'delivery_error': delivery_error,
        }

    @cards_route('/requests/<int:request_id>')
    def client_cards_request(request_id, ctx):
        return jsonify(_request_detail(service.request_detail(ctx, request_id)))

    @cards_route('/requests/<int:request_id>/reply', methods=('POST',))
    def client_cards_request_reply(request_id, ctx):
        form = request.form if (request.files or request.form) else _json()
        detail, error = service.reply(ctx, request_id, body=form.get('body'), uploads=_uploads(),
                                      reply_to=_int(form.get('reply_to')))
        return jsonify(_request_detail(detail, error))

    @cards_route('/requests/<int:request_id>/stage', methods=('POST',))
    def client_cards_request_stage(request_id, ctx):
        data = _json()
        return jsonify(_request_detail(service.set_request_stage(ctx, request_id, data.get('stage'),
                                                                 resolution=data.get('resolution'))))

    @cards_route('/requests/<int:request_id>/note', methods=('POST',))
    def client_cards_request_note(request_id, ctx):
        """Внутренний комментарий — его видят суперадмины, руководитель и ООЗ, оператор нет (18.12.2026)."""
        return jsonify(_request_detail(service.add_note(ctx, request_id, body=_json().get('body'))))

    @cards_route('/requests/<int:request_id>/join', methods=('POST', 'DELETE'))
    def client_cards_request_join(request_id, ctx):
        """Присоединиться к запросу (POST) или перестать следить (DELETE)."""
        if request.method == 'DELETE':
            return jsonify(_request_detail(service.leave_request(ctx, request_id)))
        return jsonify(_request_detail(service.join_request(ctx, request_id)))

    @cards_route('/requests/<int:request_id>/topic', methods=('POST',))
    def client_cards_request_topic(request_id, ctx):
        """Исправить причину (категорию) запроса — ООЗ и те, кто запрос ведёт."""
        data = _json()
        return jsonify(_request_detail(service.correct_topic(
            ctx, request_id, category_id=_int(data.get('category_id')),
            subcategory_id=_int(data.get('subcategory_id')))))

    @cards_route('/requests/export')
    def client_cards_requests_export(ctx):
        """Список «Запросы» в xlsx с фильтрами экрана — в колонках «Реестра запросов» (для главы ООЗ)."""
        department_id = _section_department(ctx, request.args.get('department_id'))
        sort = request.args.get('sort')
        items, truncated = service.requests_registry(
            ctx, department_id, search=request.args.get('q'), stage=request.args.get('stage') or None,
            status=request.args.get('status') or None, filters=_list_filters(),
            sort=sort if sort in rules.REQUEST_SORTS else rules.REQUEST_SORT_CREATED)
        with db._get_cursor() as cursor:
            found = queries.departments(cursor, [department_id])
        name = _with_direction(found[0]['name'] if found else '')
        stream = exports.build_registry_workbook(items, department_name=name, truncated=truncated,
                                                 generated_by=ctx['name'], generated_at=rules.now_almaty())
        logging.info('client_cards: выгрузка запросов (%d) — %s', len(items), ctx.get('name'))
        return send_file(stream, mimetype=XLSX_MIME, as_attachment=True,
                         download_name=exports.export_filename('Запросы', name))

    @cards_route('/requests/<int:request_id>/take', methods=('POST',))
    def client_cards_request_take(request_id, ctx):
        """«Принять в работу» (IC-370, п. 4)."""
        return jsonify(_request_detail(service.take_request(ctx, request_id)))

    @cards_route('/requests/<int:request_id>/assign', methods=('POST',))
    def client_cards_request_assign(request_id, ctx):
        """Назначить ответственного или передать коллеге (IC-370, п. 4)."""
        return jsonify(_request_detail(service.assign_request(ctx, request_id, _json().get('user_id'))))

    @cards_route('/requests/<int:request_id>/transfer', methods=('POST',))
    def client_cards_request_transfer(request_id, ctx):
        """Передать в другой отдел (IC-370, п. 4)."""
        data = _json()
        detail, error = service.transfer_request(ctx, request_id, _int(data.get('destination_id')),
                                                 note=data.get('note'))
        return jsonify(_request_detail(detail, error))

    @cards_route('/requests/<int:request_id>/reopen', methods=('POST',))
    def client_cards_request_reopen(request_id, ctx):
        """Вернуть закрытый запрос в работу — автору (IC-370, п. 5)."""
        return jsonify(_request_detail(service.reopen_request(ctx, request_id, note=_json().get('note'))))

    @cards_route('/requests/<int:request_id>/retry', methods=('POST',))
    def client_cards_request_retry(request_id, ctx):
        detail, error = service.retry_delivery(ctx, request_id)
        return jsonify(_request_detail(detail, error))

    @cards_route('/requests/<int:request_id>/files/<int:message_id>')
    def client_cards_request_file(request_id, message_id, ctx):
        """Вложение переписки. Наш файл — JSON со ссылкой на хранилище (видео с перемоткой);
        файл из Telegram — самим содержимым."""
        found = service.request_file(ctx, request_id, message_id, download=request.args.get('download') == '1')
        if 'url' in found:
            return jsonify({'url': found['url']})
        mime = found.get('mime') or 'application/octet-stream'
        return send_file(BytesIO(found['data']), mimetype=mime,
                         download_name=found.get('name') or ('file-%s' % message_id),
                         as_attachment=not (mime.startswith('image/') or mime.startswith('video/')))

    # ─── Связь аккаунтов Тез с учётками (18.12.2026, client_cards/partner.py) ──
    #
    # Сотрудник видит свои связи и ждущие подтверждения просьбы Тез: подтвердить вместо кода из
    # письма, «Это не я», отвязать. Кто правит настройки отдела — ещё и все действующие связи
    # отдела, и снимает любую.

    def _partner():
        if partner is None:
            raise CardError('Связь с Тез на сервере не подключена', 'PARTNER_UNAVAILABLE', 503)
        return partner

    @cards_route('/partner/links')
    def client_cards_partner_links(ctx):
        department_id = _int(request.args.get('department_id')) or access.card_department_id(ctx)
        manage = department_id is not None and access.can_edit_settings(ctx, department_id)
        return jsonify(_partner().portal_links(ctx, department_id, manage=manage))

    @cards_route('/partner/links/<int:link_id>/confirm', methods=('POST',))
    def client_cards_partner_link_confirm(link_id, ctx):
        return jsonify({'link': _partner().portal_confirm(ctx, link_id)})

    @cards_route('/partner/links/<int:link_id>/decline', methods=('POST',))
    def client_cards_partner_link_decline(link_id, ctx):
        return jsonify({'link': _partner().portal_decline(ctx, link_id)})

    @cards_route('/partner/links/<int:link_id>/revoke', methods=('POST',))
    def client_cards_partner_link_revoke(link_id, ctx):
        return jsonify({'link': _partner().portal_revoke(ctx, link_id,
                                                          department_ids=access.settings_department_ids(ctx))})

    # ─── Настройки (руководитель и выданные поимённо) ────────────────────────

    @cards_route('/settings', methods=('PUT',))
    def client_cards_settings(ctx):
        data = _json()
        department_id = _settings_department(ctx, data.get('department_id'))
        fields = {}
        if 'enabled' in data:
            fields['enabled'] = bool(data.get('enabled'))
        if 'wrapup_sec' in data:
            fields['wrapup_sec'] = rules.normalize_wrapup(data.get('wrapup_sec'))
        if 'alerts' in data:
            fields['alerts'] = rules.normalize_alerts(data.get('alerts'))
        if 'alert_head' in data:
            fields['alert_head'] = bool(data.get('alert_head'))
        # IC-370: отдел-получатель обязателен, кто видит все запросы, свои названия статусов.
        if 'destination_required' in data:
            fields['destination_required'] = bool(data.get('destination_required'))
        if 'see_all_roles' in data:
            fields['see_all_roles'] = rules.normalize_see_all(data.get('see_all_roles'))
        if 'stage_labels' in data:
            fields['stage_labels'] = rules.normalize_stage_labels(data.get('stage_labels'))
        if 'stages_hidden' in data:
            fields['stages_hidden'] = rules.normalize_hidden_stages(data.get('stages_hidden'))
        now = rules.now_almaty()
        with db._get_cursor() as cursor:
            if 'default_destination_id' in data:
                # Отдел по умолчанию — только свой и не скрытый; пусто — окно запроса открывается без выбора.
                default_id = _int(data.get('default_destination_id'))
                if default_id is not None:
                    target = queries.get_destination(cursor, default_id)
                    if not target or target['department_id'] != department_id or not target['is_active']:
                        return _bad('Такого отдела для запросов нет — выберите другой', 'CLIENT_CARDS_BAD_DESTINATION')
                fields['default_destination_id'] = default_id
            if 'group_ids' in data:
                allowed = {group['id'] for group in queries.department_groups(cursor, department_id)}
                fields['group_ids'] = sorted({_int(x) for x in (data.get('group_ids') or [])} & allowed)
            if 'alert_chat_id' in data:
                chat_id = _int(data.get('alert_chat_id'))
                title = queries.chat_title(cursor, chat_id) if chat_id is not None else None
                if chat_id is not None and title is None:
                    return _bad('Бот не состоит в этой группе — добавьте его и выберите группу заново',
                                'CLIENT_CARDS_BAD_CHAT')
                fields['alert_chat_id'], fields['alert_chat_title'] = chat_id, title
            settings = queries.save_settings(cursor, department_id, fields, by=ctx['user_id'],
                                             by_name=ctx['name'], now=now)
        return jsonify({'settings': public_settings(settings),
                        'request_stages': rules.request_stages(settings['stage_labels'], settings['stages_hidden'])})

    @cards_route('/departments', methods=('POST',))
    def client_cards_provide(ctx):
        """Выдать раздел отделу — только администратору компании: это решение не отдела."""
        if not access.is_global_admin(ctx):
            return _bad('Выдать раздел отделу может администратор компании', 'CLIENT_CARDS_FORBIDDEN', 403)
        department_id = _int(_json().get('department_id'))
        with db._get_cursor() as cursor:
            known = {item['id'] for item in queries.all_departments(cursor)}
            if department_id not in known:
                return _bad('Отдел не найден', 'CLIENT_CARDS_NOT_FOUND', 404)
            queries.provide_department(cursor, department_id)
        return jsonify({'department_id': department_id}), 201

    # ─── Причины обращения ───────────────────────────────────────────────────

    def _category_for(cursor, ctx, category_id):
        category = queries.get_category(cursor, category_id)
        if not category or not access.can_edit_categories(ctx, category['department_id']):
            raise CardError('Причина не найдена', 'CLIENT_CARDS_NOT_FOUND', 404)
        return category

    def _categories_payload(cursor, department_id):
        return {'categories': queries.categories(cursor, department_id, include_inactive=True)}

    @cards_route('/categories', methods=('POST',))
    def client_cards_category_create(ctx):
        """Новая причина; titles — сразу несколько (вставленный список, по строке на причину)."""
        data = _json()
        department_id = _categories_department(ctx, data.get('department_id'))
        raw = data.get('titles') if isinstance(data.get('titles'), list) else [data.get('title')]
        titles = [title for title in (rules.clean_text(item, TITLE_LIMIT) for item in raw) if title]
        if not titles:
            return _bad('Напишите название причины', 'CLIENT_CARDS_EMPTY_TITLE')
        if len(titles) > BULK_TITLES_LIMIT:
            return _bad('За один раз — не больше %d причин' % BULK_TITLES_LIMIT, 'CLIENT_CARDS_TOO_MANY')
        parent_id = _int(data.get('parent_id'))
        # Чья причина — водителя, клиента или третьего лица. Нужна основной причине;
        # подтема берёт ветку у причины над собой.
        try:
            audience = rules.normalize_audience(data.get('audience'))
        except ValueError as error:
            return _bad(str(error), 'CLIENT_CARDS_BAD_AUDIENCE')
        # Дерево входящих или исходящих звонков (18.12.2026); подтема берёт его у причины над собой.
        direction = rules.normalize_direction(data.get('direction')) or rules.DIRECTION_IN
        now = rules.now_almaty()
        with db._get_cursor() as cursor:
            if parent_id is not None:
                # Подтема встаёт под причину любого уровня — до потолка глубины дерева.
                branch = rules.category_path(queries.category_index(cursor, department_id), parent_id)
                if not branch:
                    return _bad('Причина для подтемы не найдена', 'CLIENT_CARDS_NOT_FOUND', 404)
                if len(branch) >= rules.CATEGORY_MAX_DEPTH:
                    return _bad('Глубже %d уровней причины не вкладываются' % rules.CATEGORY_MAX_DEPTH,
                                'CLIENT_CARDS_TOO_DEEP')
            for title in titles:
                queries.create_category(cursor, department_id, title=title, parent_id=parent_id,
                                        audience=audience, direction=direction, by=ctx['user_id'], now=now)
            return jsonify(_categories_payload(cursor, department_id)), 201

    @cards_route('/categories/<int:category_id>', methods=('PATCH', 'DELETE'))
    def client_cards_category(category_id, ctx):
        now = rules.now_almaty()
        with db._get_cursor() as cursor:
            category = _category_for(cursor, ctx, category_id)
            if request.method == 'DELETE':
                # Причину, по которой уже есть обращения, удалить нельзя: отчёт за прошлые
                # месяцы потерял бы строки. Её скрывают — оператору она больше не предлагается.
                if queries.category_in_use(cursor, category_id):
                    return _bad('По этой причине уже есть обращения — её можно только скрыть',
                                'CLIENT_CARDS_CATEGORY_IN_USE', 409)
                queries.delete_category(cursor, category_id)
            else:
                data = _json()
                fields = {}
                if 'title' in data:
                    title = rules.clean_text(data.get('title'), TITLE_LIMIT)
                    if not title:
                        return _bad('Напишите название причины', 'CLIENT_CARDS_EMPTY_TITLE')
                    fields['title'] = title
                if 'is_active' in data:
                    fields['is_active'] = bool(data.get('is_active'))
                queries.update_category(cursor, category_id, fields, now=now)
            return jsonify(_categories_payload(cursor, category['department_id']))

    @cards_route('/categories/reorder', methods=('POST',))
    def client_cards_category_reorder(ctx):
        data = _json()
        department_id = _categories_department(ctx, data.get('department_id'))
        ids = [value for value in (_int(x) for x in (data.get('ids') or [])) if value is not None]
        with db._get_cursor() as cursor:
            queries.reorder_categories(cursor, department_id, _int(data.get('parent_id')), ids,
                                       now=rules.now_almaty())
            return jsonify(_categories_payload(cursor, department_id))

    # ─── Адресаты запросов ───────────────────────────────────────────────────

    def _category_links(cursor, data, department_id, fields):
        """Ветки причин отдела или типа (17.12.2026): окно запроса подставляет по ним отдел и тип."""
        if 'category_ids' not in data:
            return
        try:
            fields['category_ids'] = rules.normalize_category_ids(
                data.get('category_ids'), queries.category_index(cursor, department_id))
        except ValueError as error:
            raise CardError(str(error), 'CLIENT_CARDS_BAD_CATEGORIES', fields={'category_ids': str(error)})

    def _destination_fields(cursor, data, *, creating, department_id):
        fields = {}
        if creating or 'title' in data:
            title = rules.clean_text(data.get('title'), TITLE_LIMIT)
            if not title:
                raise CardError('Напишите название отдела', 'CLIENT_CARDS_EMPTY_TITLE')
            fields['title'] = title
        if 'chat_id' in data:
            chat_id = _int(data.get('chat_id'))
            title = queries.chat_title(cursor, chat_id) if chat_id is not None else None
            if chat_id is not None and title is None:
                raise CardError('Бот не состоит в этой группе — добавьте его и выберите группу заново',
                                'CLIENT_CARDS_BAD_CHAT')
            fields['chat_id'], fields['chat_title'] = chat_id, title
        if 'mention_usernames' in data:
            # Разбор и проверка — те же, что у ников офисов вики и очередей «Обращений»:
            # «@a, t.me/b» и список равноправны, а опечатку в нике лучше отбить сразу, чем
            # узнать о ней по молчанию группы.
            from wiki import offices as wiki_offices

            names, problem = wiki_offices.clean_telegram_usernames(data.get('mention_usernames'))
            if problem:
                raise CardError(problem, 'CLIENT_CARDS_BAD_USERNAME')
            fields['mention_usernames'] = wiki_offices.join_telegram_usernames(names)
        if 'is_active' in data:
            fields['is_active'] = bool(data.get('is_active'))
        # IC-370, п. 7: сроки принятия и решения (минуты; пусто — без срока) и пауза срока
        # на «Требуется информация».
        for key in ('accept_min', 'resolve_min'):
            if key in data:
                try:
                    fields[key] = rules.normalize_sla_minutes(data.get(key))
                except ValueError as error:
                    raise CardError(str(error), 'CLIENT_CARDS_BAD_SLA')
        if 'pause_on_info' in data:
            fields['pause_on_info'] = bool(data.get('pause_on_info'))
        _category_links(cursor, data, department_id, fields)
        return fields

    def _save_members(cursor, ctx, destination_id, raw):
        """Люди отдела-получателя полным списком (IC-370, п. 2): только работающие учётки."""
        try:
            members = rules.normalize_members(raw)
        except ValueError as error:
            raise CardError(str(error), 'CLIENT_CARDS_BAD_MEMBERS')
        known = queries.existing_user_ids(cursor, [user_id for user_id, _role in members])
        members = [(user_id, role) for user_id, role in members if user_id in known]
        queries.set_destination_members(cursor, destination_id, members, by=ctx['user_id'], now=rules.now_almaty())

    def _destinations_payload(cursor, department_id):
        destinations = queries.destinations(cursor, department_id, include_inactive=True)
        ids = [item['id'] for item in destinations]
        types = queries.request_types(cursor, ids, include_inactive=True)
        members = queries.destination_members(cursor, ids)
        return {'destinations': [public_destination(item, manage=True, members=members, types=types)
                                 for item in destinations]}

    @cards_route('/destinations', methods=('POST',))
    def client_cards_destination_create(ctx):
        data = _json()
        department_id = _settings_department(ctx, data.get('department_id'))
        with db._get_cursor() as cursor:
            fields = _destination_fields(cursor, data, creating=True, department_id=department_id)
            destination_id = queries.create_destination(cursor, department_id, fields, by=ctx['user_id'],
                                                        now=rules.now_almaty())
            if 'members' in data:
                _save_members(cursor, ctx, destination_id, data.get('members'))
            return jsonify(_destinations_payload(cursor, department_id)), 201

    @cards_route('/destinations/<int:destination_id>', methods=('PATCH', 'DELETE'))
    def client_cards_destination(destination_id, ctx):
        with db._get_cursor() as cursor:
            destination = queries.get_destination(cursor, destination_id)
            if not destination or not access.can_edit_settings(ctx, destination['department_id']):
                return _bad('Адресат не найден', 'CLIENT_CARDS_NOT_FOUND', 404)
            if request.method == 'DELETE':
                # С адресатом, которому уже писали, остаётся переписка — его скрывают.
                if queries.destination_in_use(cursor, destination_id):
                    return _bad('В этот отдел уже уходили запросы — его можно только скрыть',
                                'CLIENT_CARDS_DESTINATION_IN_USE', 409)
                queries.delete_destination(cursor, destination_id)
            else:
                data = _json()
                fields = _destination_fields(cursor, data, creating=False,
                                             department_id=destination['department_id'])
                queries.update_destination(cursor, destination_id, fields, now=rules.now_almaty())
                if 'members' in data:
                    _save_members(cursor, ctx, destination_id, data.get('members'))
            return jsonify(_destinations_payload(cursor, destination['department_id']))

    @cards_route('/people')
    def client_cards_people(ctx):
        """Работающие сотрудники для выбора в отдел-получатель — тому, кто настраивает раздел.
        Список целиком, одним запросом: выбор — селектор с поиском на месте, как в остальном портале."""
        if not access.settings_department_ids(ctx):
            return _bad('Выбирать сотрудников могут те, кто настраивает раздел', 'CLIENT_CARDS_FORBIDDEN', 403)
        with db._get_cursor() as cursor:
            people = queries.people_search(cursor, request.args.get('q'), limit=PEOPLE_LIMIT)
        return jsonify({'items': people})

    # ─── Типы запросов (IC-370, п. 1) ────────────────────────────────────────

    def _type_fields(cursor, data, *, creating, department_id):
        fields = {}
        if creating or 'title' in data:
            title = rules.clean_text(data.get('title'), TITLE_LIMIT)
            if not title:
                raise CardError('Напишите название типа запроса', 'CLIENT_CARDS_EMPTY_TITLE',
                                fields={'title': 'Напишите название'})
            fields['title'] = title
        if creating or 'fields' in data:
            try:
                fields['fields'] = rules.normalize_type_fields(data.get('fields') or [])
            except ValueError as error:
                raise CardError(str(error), 'CLIENT_CARDS_BAD_FIELDS', fields={'fields': str(error)})
        for key in ('order_required', 'files_required', 'is_active'):
            if key in data:
                fields[key] = bool(data.get(key))
        for key in ('accept_min', 'resolve_min'):
            if key in data:
                try:
                    fields[key] = rules.normalize_sla_minutes(data.get(key))
                except ValueError as error:
                    raise CardError(str(error), 'CLIENT_CARDS_BAD_SLA', fields={key: str(error)})
        _category_links(cursor, data, department_id, fields)
        return fields

    def _settings_destination(cursor, ctx, destination_id):
        """Отдел-получатель, типы которого человек правит: тот, кто правит настройки раздела."""
        destination = queries.get_destination(cursor, destination_id) if destination_id else None
        if not destination or not access.can_edit_settings(ctx, destination['department_id']):
            raise CardError('Отдел не найден', 'CLIENT_CARDS_NOT_FOUND', 404)
        return destination

    @cards_route('/types', methods=('POST',))
    def client_cards_type_create(ctx):
        data = _json()
        with db._get_cursor() as cursor:
            destination = _settings_destination(cursor, ctx, _int(data.get('destination_id')))
            queries.create_request_type(cursor, destination['id'],
                                        _type_fields(cursor, data, creating=True,
                                                     department_id=destination['department_id']),
                                        by=ctx['user_id'], now=rules.now_almaty())
            return jsonify(_destinations_payload(cursor, destination['department_id'])), 201

    @cards_route('/types/<int:type_id>', methods=('PATCH', 'DELETE'))
    def client_cards_type(type_id, ctx):
        with db._get_cursor() as cursor:
            request_type = queries.get_request_type(cursor, type_id)
            if not request_type:
                return _bad('Тип запроса не найден', 'CLIENT_CARDS_NOT_FOUND', 404)
            destination = _settings_destination(cursor, ctx, request_type['destination_id'])
            if request.method == 'DELETE':
                # По типу уже есть запросы — удалить нельзя: аналитика по типам потеряла бы строки.
                if queries.request_type_in_use(cursor, type_id):
                    return _bad('По этому типу уже есть запросы — его можно только скрыть',
                                'CLIENT_CARDS_TYPE_IN_USE', 409)
                queries.delete_request_type(cursor, type_id)
            else:
                queries.update_request_type(cursor, type_id,
                                            _type_fields(cursor, _json(), creating=False,
                                                         department_id=destination['department_id']),
                                            now=rules.now_almaty())
            return jsonify(_destinations_payload(cursor, destination['department_id']))

    @cards_route('/types/reorder', methods=('POST',))
    def client_cards_type_reorder(ctx):
        data = _json()
        ids = [value for value in (_int(x) for x in (data.get('ids') or [])) if value is not None]
        with db._get_cursor() as cursor:
            destination = _settings_destination(cursor, ctx, _int(data.get('destination_id')))
            queries.reorder_request_types(cursor, destination['id'], ids, now=rules.now_almaty())
            return jsonify(_destinations_payload(cursor, destination['department_id']))

    # ─── Уведомления в Telegram (IC-370, п. 6) ───────────────────────────────

    @cards_route('/notify', methods=('GET', 'PUT'))
    def client_cards_notify(ctx):
        """Что человек получает в Telegram — каждый включает себе сам. Имя бота — для ссылки
        «Открыть бота», если Telegram ещё не привязан (как в «Воронке найма»)."""
        if request.method == 'PUT':
            body = _json()
            data = service.save_notify_settings(
                ctx, kinds=body.get('kinds') if 'kinds' in body else None,
                sound=body.get('sound') if isinstance(body.get('sound'), dict) else None)
        else:
            data = service.notify_settings(ctx)
        return jsonify(dict(data, bot_username=bot_name.get()))

    # ─── Аналитика запросов (IC-370, п. 9) ───────────────────────────────────

    @cards_route('/analytics')
    def client_cards_analytics(ctx):
        department_id = _section_department(ctx, request.args.get('department_id'))
        if not access.can_see_analytics(ctx, department_id):
            return _bad('Аналитика по запросам вам не открыта', 'CLIENT_CARDS_FORBIDDEN', 403)
        date_from, date_to = _period()
        start, end = _bounds(date_from, date_to)
        data = service.analytics(ctx, department_id, date_from=start, date_to=end, direction=_direction())
        return jsonify(dict(data, **{'from': date_from.isoformat(), 'to': date_to.isoformat()}))

    @cards_route('/alerts/test', methods=('POST',))
    def client_cards_alert_test(ctx):
        department_id = _settings_department(ctx, _json().get('department_id'))
        return jsonify(service.send_test_alert(ctx, department_id))

    # ─── Журнал и отчёт ──────────────────────────────────────────────────────

    def _period():
        """Период из ?from=&to= (дни включительно). По умолчанию — текущий месяц по сегодня."""
        today = rules.now_almaty().date()
        date_from = _day(request.args.get('from')) or today.replace(day=1)
        date_to = _day(request.args.get('to')) or today
        if date_to < date_from:
            date_from, date_to = date_to, date_from
        if (date_to - date_from).days > REPORT_MAX_DAYS:
            raise CardError('Период — не больше года', 'CLIENT_CARDS_PERIOD_TOO_LONG')
        return date_from, date_to

    def _bounds(date_from, date_to):
        start = datetime.combine(date_from, datetime.min.time())
        return start, datetime.combine(date_to, datetime.min.time()) + timedelta(days=1)

    @cards_route('/journal')
    def client_cards_journal(ctx):
        """Журнал обращений: руководителю — отдела, остальным — свои."""
        department_id = _section_department(ctx, request.args.get('department_id'))
        date_from, date_to = _period()
        start, end = _bounds(date_from, date_to)
        own_only = not access.sees_all(ctx, department_id)
        operator_id = ctx['user_id'] if own_only else _int(request.args.get('operator_id'))
        state = request.args.get('state') if request.args.get('state') in ('done', 'pending') else None
        now = rules.now_almaty()
        with db._get_cursor() as cursor:
            cards, has_more = queries.journal(
                cursor, department_id, operator_id=operator_id, date_from=start, date_to=end,
                category_id=_int(request.args.get('category_id')), state=state,
                search=request.args.get('q'), before_id=_int(request.args.get('before')), direction=_direction())
            names = queries.account_names(cursor, [card['account_id'] for card in cards])
            requests = queries.card_requests(cursor, [card['id'] for card in cards])
        admin_url = service.admin_url()
        items = []
        for card in cards:
            item = public_card(card, now)
            account = names.get(card.get('account_id'))
            item['account'] = ({'kind': account['kind'], 'kind_label': rules.KIND_LABELS.get(account['kind']),
                                'tez_id': account['tez_id'], 'full_name': account.get('full_name'),
                                'url': rules.account_url(account['kind'], account['tez_id'], admin_url)}
                               if account else None)
            item['requests'] = [public_card_request(row) for row in requests.get(card['id'], [])]
            items.append(item)
        return jsonify({'items': items, 'has_more': has_more, 'own_only': own_only,
                        'from': date_from.isoformat(), 'to': date_to.isoformat()})

    def _report(ctx, export=False):
        """export — ещё и листы выгрузки (18.12.2026): «Темы по городам» и «Список обращений» с номерами,
        а без фильтра «Линия / Чаты» — «Сводка» и сводные по линии и по чатам отдельно."""
        department_id = _managed_department(ctx, request.args.get('department_id'))
        date_from, date_to = _period()
        start, end = _bounds(date_from, date_to)
        direction, channel = _direction(), _channel()
        with db._get_cursor() as cursor:
            data = queries.report(cursor, department_id, date_from=start, date_to=end, direction=direction,
                                  channel=channel)
            if export:
                channels = [channel] if channel else list(rules.CHANNELS)
                data['channels'] = {
                    item: queries.report(cursor, department_id, date_from=start, date_to=end, direction=direction,
                                         channel=item) for item in channels} if not channel else {}
                data['pivots'] = {
                    item: queries.city_pivots(cursor, department_id, date_from=start, date_to=end,
                                              direction=direction, channel=item) for item in channels}
                data['card_list'] = queries.report_card_list(cursor, department_id, date_from=start, date_to=end,
                                                             direction=direction, channel=channel)
                data['reason_phones'] = queries.reason_phones(cursor, department_id, date_from=start, date_to=end,
                                                              direction=direction, channel=channel)
            names = queries.departments(cursor, [department_id])
        return department_id, date_from, date_to, data, _with_direction(names[0]['name'] if names else '')

    @cards_route('/report')
    def client_cards_report(ctx):
        """Отчёт по причинам, подтемам, городам, дням и операторам (п. 11) — руководителю."""
        _department_id, date_from, date_to, data, _name = _report(ctx)
        data['days'] = [dict(day, date=day['date'].isoformat()) for day in data['days']]
        return jsonify(dict(data, **{'from': date_from.isoformat(), 'to': date_to.isoformat()}))

    def _report_period(ctx):
        department_id = _managed_department(ctx, request.args.get('department_id'))
        date_from, date_to = _period()
        start, end = _bounds(date_from, date_to)
        with db._get_cursor() as cursor:
            names = queries.departments(cursor, [department_id])
        return department_id, date_from, date_to, start, end, _with_direction(names[0]['name'] if names else '')

    @cards_route('/report/cities')
    def client_cards_report_cities(ctx):
        """«Тематика по городам» (17.12.2026, для главы Тез КЦ): обращения и запросы, причина × город."""
        department_id, date_from, date_to, start, end, _name = _report_period(ctx)
        data = service.topics_by_city(ctx, department_id, date_from=start, date_to=end, direction=_direction(),
                                      channel=_channel())
        return jsonify(dict(data, **{'from': date_from.isoformat(), 'to': date_to.isoformat()}))

    @cards_route('/report/cities/export')
    def client_cards_report_cities_export(ctx):
        department_id, date_from, date_to, start, end, name = _report_period(ctx)
        data = service.topics_by_city(ctx, department_id, date_from=start, date_to=end, direction=_direction(),
                                      channel=_channel())
        stream = exports.build_cities_workbook(data, department_name=name, date_from=date_from, date_to=date_to,
                                               generated_by=ctx['name'], generated_at=rules.now_almaty())
        return send_file(stream, mimetype=XLSX_MIME, as_attachment=True,
                         download_name=exports.export_filename('Тематика по городам', name, date_from, date_to))

    @cards_route('/report/corrections')
    def client_cards_report_corrections(ctx):
        """«Ошибки в категориях» (17.12.2026): что ООЗ исправила за операторами — для тренинга."""
        department_id, date_from, date_to, start, end, _name = _report_period(ctx)
        data = service.corrections(ctx, department_id, date_from=start, date_to=end, direction=_direction(),
                                   channel=_channel())
        data['items'] = [dict(item, corrected_at=_iso(item['corrected_at'])) for item in data['items']]
        return jsonify(dict(data, **{'from': date_from.isoformat(), 'to': date_to.isoformat()}))

    @cards_route('/report/corrections/export')
    def client_cards_report_corrections_export(ctx):
        department_id, date_from, date_to, start, end, name = _report_period(ctx)
        data = service.corrections(ctx, department_id, date_from=start, date_to=end, direction=_direction(),
                                   channel=_channel())
        stream = exports.build_corrections_workbook(data, department_name=name, date_from=date_from,
                                                    date_to=date_to, generated_by=ctx['name'],
                                                    generated_at=rules.now_almaty())
        return send_file(stream, mimetype=XLSX_MIME, as_attachment=True,
                         download_name=exports.export_filename('Ошибки в категориях', name, date_from, date_to))

    def _registry(ctx):
        """«Реестр запросов» за период (владелец, 18.12.2026, для главы ООЗ): тем, кто ведёт все
        запросы отдела, и руководителям отделов-получателей — как выгрузка списка «Запросы»."""
        department_id = _section_department(ctx, request.args.get('department_id'))
        date_from, date_to = _period()
        start, end = _bounds(date_from, date_to)
        items, truncated = service.requests_registry(
            ctx, department_id, filters={'date_from': start, 'date_to': end, 'direction': _direction(),
                                         'channel': _channel()},
            sort=rules.REQUEST_SORT_CREATED)
        return department_id, date_from, date_to, items, truncated

    @cards_route('/report/requests')
    def client_cards_report_requests(ctx):
        _department_id, date_from, date_to, items, truncated = _registry(ctx)
        public = [dict(item, created_at=_iso(item['created_at']),
                       date=item['date'].isoformat() if item['date'] else None,
                       time=item['time'].strftime('%H:%M') if item['time'] else None,
                       closed_date=item['closed_date'].isoformat() if item['closed_date'] else None,
                       closed_time=item['closed_time'].strftime('%H:%M') if item['closed_time'] else None)
                  for item in items]
        return jsonify({'items': public, 'truncated': truncated, 'limit': rules.REGISTRY_LIMIT,
                        'from': date_from.isoformat(), 'to': date_to.isoformat()})

    @cards_route('/report/requests/export')
    def client_cards_report_requests_export(ctx):
        department_id, date_from, date_to, items, truncated = _registry(ctx)
        with db._get_cursor() as cursor:
            found = queries.departments(cursor, [department_id])
        name = _with_direction(found[0]['name'] if found else '')
        stream = exports.build_registry_workbook(items, department_name=name, date_from=date_from, date_to=date_to,
                                                 truncated=truncated, generated_by=ctx['name'],
                                                 generated_at=rules.now_almaty())
        logging.info('client_cards: реестр запросов %s..%s (%d) — %s', date_from, date_to, len(items), ctx.get('name'))
        return send_file(stream, mimetype=XLSX_MIME, as_attachment=True,
                         download_name=exports.export_filename('Реестр запросов', name, date_from, date_to))

    @cards_route('/report/export')
    def client_cards_report_export(ctx):
        _department_id, date_from, date_to, data, name = _report(ctx, export=True)
        stream = report_xlsx.build_workbook(
            data, department_name=name, date_from=date_from, date_to=date_to,
            generated_by=ctx['name'], generated_at=rules.now_almaty(),
            pivots=data.pop('pivots'), card_list=data.pop('card_list'), channels=data.pop('channels'),
            reason_phones=data.pop('reason_phones'))
        logging.info('client_cards: выгрузка отчёта %s..%s — %s', date_from, date_to, ctx.get('name'))
        return send_file(stream, mimetype=XLSX_MIME, as_attachment=True,
                         download_name=report_xlsx.report_filename(name, date_from, date_to))

    return bp
