"""HTTP-эндпоинты экрана «Чаты Syntony» (Flask Blueprint /api/syntony/inbox), IC-358.

    GET  /                      вкладки со счётчиками, чаты вкладки, «Уведомления», мой статус
    GET  /<conversation_id>     карточка диалога и его переписка
    GET  /media/<message_id>    вложение — по подписанной ссылке (её выдаёт переписка)
    GET  /status, POST /status  мой статус чат-менеджера: ставится здесь и уходит в Syntony
                                (status.py, владелец 08.12.2026); с 10.12.2026 — и верификатора ОП:
                                ему эта ручка открыта без пилота экрана (кнопка над окном Syntony)
    POST /assist                черновик: перевод на русский, на казахский, перефраз — тот же
                                ИИ и те же проверки, что в бывших «Чатах ОП» (wazzup/assist.py)

ЧЬИ ЧАТЫ (владелец 07.12.2026): сеть делится на ОП и чат-менеджеров СЗоВ по номеру чата
(rules.directions_for, rules.channel_scope). Сотруднику СЗоВ — только чаты номеров СЗоВ, ОП —
только остальные, супер-админу — оба на выбор (direction в адресе списка). Чужого направления
ручки не отдают ни списком, ни перепиской, ни вложением.

КТО. Тот же круг, что у окна Syntony (syntony_window/access.py): список «Доступ» (ОП и СЗоВ
попадают туда сами, autogrant.py) и супер-админы, — и пока идёт пилот, только учётки
rules.PILOT_USER_IDS (флаг syntony_inbox в профиле; остальным — прежнее окно). Рядовой сотрудник — только в сессии,
подтверждённой обычным QR портала (его подтверждает старший), и не с телефона (постановка:
«чаты Syntony не должны отображаться при входе с телефона или из дома, только в рабочем
пространстве»). Руководителям и админам QR портала не выдаётся — и замка у них нет.

ЧЕГО ЗДЕСЬ НЕТ — отправки. Отправить сообщение, взять чат или завершить его ключом, который есть
у iCORE, нельзя; ответ уходит из окна Syntony этого чата (POST /api/syntony/window, scope phone),
экран открывает его поверх себя. Ничего в Syntony эти ручки не пишут.

В журнал — коды и id, без номеров, имён и текстов: это переписка с водителями.
"""

import logging
import re
import threading
import time
from datetime import datetime, timezone
from functools import wraps

from flask import Blueprint, jsonify, redirect, request

from driver_chats import syntony as media
from syntony_chats import client as history_client
from syntony_chats import szov, thread
from syntony_window import access
from syntony_window import queries as access_queries

from . import queries, rules
from . import status as shift_status

logger = logging.getLogger(__name__)

MEDIA_PATH = '/api/syntony/inbox/media/'
MEDIA_SALT = b'syntony_inbox.media.v1'

FILTERS_TTL_SECONDS = 60
ME_TTL_SECONDS = 600

_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$')
# «Телефон» — мобильный браузер: подсказка Chromium Sec-CH-UA-Mobile или Mobi/iPhone/Android
# в User-Agent. Планшет без «Mobi» сюда не попадает.
_PHONE_UA = re.compile(r'Mobi|iPhone|iPod|Android.+Mobile|Windows Phone', re.IGNORECASE)

QR_MESSAGE = 'Чаты Syntony открываются после подтверждения QR-кода старшим.'
PHONE_MESSAGE = 'Чаты Syntony открываются только на рабочем компьютере, не с телефона.'
NO_ACCESS_MESSAGE = 'Раздел «Чаты Syntony» вам не открыт.'
NOT_ENABLED_MESSAGE = 'Новый экран «Чатов Syntony» пока включён не всем — у вас прежнее окно Syntony.'


def clean_id(value):
    text = str(value or '').strip()
    return text if _ID_RE.match(text) else None


def from_phone(headers):
    if str(headers.get('Sec-CH-UA-Mobile') or '').strip() == '?1':
        return True
    return bool(_PHONE_UA.search(str(headers.get('User-Agent') or '')))


class _TtlCache:
    """Маленький кэш процесса: подписи фильтров и «я в Syntony» не меняются каждые 15 секунд."""

    def __init__(self, ttl, clock=time.monotonic, size=256):
        self._ttl, self._clock, self._size = ttl, clock, size
        self._items = {}
        self._lock = threading.Lock()

    def get(self, key, build):
        now = self._clock()
        with self._lock:
            hit = self._items.get(key)
            if hit and now - hit[0] < self._ttl:
                return hit[1]
        value = build()
        with self._lock:
            if len(self._items) >= self._size:
                self._items.clear()
            self._items[key] = (now, value)
        return value


def _chat_item(row):
    handoff = row.get('handoff') if isinstance(row.get('handoff'), dict) else None
    kind = str(row.get('assigned_kind') or '').lower() or 'none'
    direction = str(row.get('last_direction') or '').lower()
    sender = str(row.get('last_sender_type') or '').lower()
    if sender == 'system':
        last_from = 'system'
    elif direction == 'inbound':
        last_from = 'driver'
    elif sender == 'ai':
        last_from = 'ai'
    elif direction == 'outbound':
        last_from = 'operator'
    else:
        last_from = ''
    return {
        'id': row['id'],
        'name': rules.display_name(row.get('contact_name'), row.get('contact_phone'),
                                   row.get('contact_external_id')),
        'phone': row.get('contact_phone') or '',
        'park': row.get('park_name') or '',
        'park_id': row.get('park_id') or '',
        'channel_type': row.get('channel_type') or '',
        'status': row.get('status') or '',
        'kind': kind,
        'operator': row.get('assigned_user_name') or '' if kind == 'user' else '',
        'operator_id': row.get('assigned_user_id') or '' if kind == 'user' else '',
        'handoff': rules.handoff_state(handoff),
        'last_at': rules.local_iso(row.get('last_message_at')),
        'closed_at': rules.local_iso(row.get('closed_at')),
        'closed_reason': rules.closed_reason_label(row.get('closed_reason')),
        'preview': rules.preview_text(row.get('last_text'), row.get('last_content_type'),
                                      row.get('last_delete_scope')),
        'preview_from': last_from,
        'unanswered': int(row.get('unanswered') or 0),
    }


def _conversation_card(row):
    handoff = row.get('handoff') if isinstance(row.get('handoff'), dict) else None
    kind = str(row.get('assigned_kind') or '').lower() or 'none'
    card = {
        'id': row['id'],
        'name': rules.display_name(row.get('contact_name'), row.get('contact_phone'),
                                   row.get('contact_external_id')),
        'phone': row.get('contact_phone') or '',
        'park': row.get('park_name') or '',
        'channel_type': row.get('channel_type') or '',
        'channel_name': row.get('channel_name') or '',
        'status': row.get('status') or '',
        'kind': kind,
        'operator': row.get('assigned_user_name') or '' if kind == 'user' else '',
        'operator_id': row.get('assigned_user_id') or '' if kind == 'user' else '',
        'created_at': rules.local_iso(row.get('created_at')),
        'last_at': rules.local_iso(row.get('last_message_at')),
        'closed_at': rules.local_iso(row.get('closed_at')),
        'closed_reason': rules.closed_reason_label(row.get('closed_reason')),
        'lead_id': row.get('lead_id') or '',
        'handoff': None,
    }
    if handoff and handoff.get('requestedAt'):
        card['handoff'] = {
            'state': rules.handoff_state(handoff),
            'reason': rules.handoff_reason_label(handoff.get('reason')),
            'summary': ' '.join(str(handoff.get('summary') or '').split())[:1200],
            'requested_at': rules.local_iso(handoff.get('requestedAt')),
            'resolved_at': rules.local_iso(handoff.get('resolvedAt')),
        }
    return card


def _system(item_id, text, created, conversation_id):
    return {'id': item_id, 'type': 'system', 'text': text, 'created': created,
            'photo': None, 'video': None, 'audio': None, 'pdf': None, 'attachments': [],
            'status': None, 'requestId': None, 'dialogId': conversation_id, 'channelId': None}


def thread_messages(rows, card, build_media=None):
    """Строки сообщений → лента ChatThread: сообщения + отметки передачи, закрытия и
    недоставки (их Syntony в историю не кладёт: «оператор взял», «вернули ИИ» у неё —
    разделители, а не сообщения, §7)."""
    items = []
    for row in rows:
        item = thread.message_from_row(row, build_media)
        if item is None:
            continue
        items.append(item)
        status = str(row[10] or '').lower()
        if status == 'failed' and str(row[2] or '').lower() == 'outbound':
            reason = rules.delivery_error_text(row[12] if len(row) > 12 else None,
                                               row[13] if len(row) > 13 else None)
            items.append(_system('failed-%s' % row[0], 'Не доставлено: %s' % reason,
                                 item['created'], row[1]))
    handoff = card.get('handoff')
    if handoff and handoff.get('requested_at'):
        text = 'ИИ передал чат оператору'
        if handoff.get('reason'):
            text += ' — ' + handoff['reason']
        items.append(_system('handoff-requested', text, handoff['requested_at'], card['id']))
        if handoff.get('resolved_at'):
            items.append(_system('handoff-resolved', 'Сотрудник взял чат', handoff['resolved_at'],
                                 card['id']))
    if card.get('status') == 'closed' and card.get('closed_at'):
        text = 'Чат завершён'
        if card.get('closed_reason'):
            text += ' — ' + card['closed_reason']
        items.append(_system('closed', text, card['closed_at'], card['id']))
    # Стабильная сортировка по времени: отметки встают между сообщениями своего момента.
    items.sort(key=lambda item: item.get('created') or '')
    return items


def build_syntony_inbox_blueprint(*, db, require_api_key, build_cors_preflight_response,
                                  resolve_requester, sensitive_access_granted, media_secret,
                                  store=queries, now=None, load_history_config=history_client.load_config,
                                  file_link=history_client.file_link, stale_minutes=media.stale_minutes,
                                  szov_channels=szov.channel_ids, shift=shift_status, is_verifier=None):
    """Собирает Blueprint. sensitive_access_granted и media_secret — обязательные: забытая
    зависимость роняет сборку на старте, а не открывает экран без QR или вложения без подписи.
    store, now, load_history_config, file_link, stale_minutes, szov_channels, shift — швы для тестов.
    is_verifier(cursor, user_id) — верификатор ли ОП (status.is_verifier): кнопка статуса ему — и без
    пилота экрана (10.12.2026). Не передан — верификаторов нет (тесты экрана)."""
    bp = Blueprint('syntony_inbox', __name__, url_prefix='/api/syntony/inbox')
    clock = now or (lambda: datetime.now(timezone.utc))
    media_key = media.media_key(media_secret, salt=MEDIA_SALT)
    filters_cache = _TtlCache(FILTERS_TTL_SECONDS)
    me_cache = _TtlCache(ME_TTL_SECONDS)
    # Отдел человека меняется редко — направления помним, как «я в Syntony». Группу (верификатор
    # ли) — так же: кнопка статуса опрашивает ручку раз в 30 секунд.
    directions_cache = _TtlCache(ME_TTL_SECONDS)
    verifier_cache = _TtlCache(ME_TTL_SECONDS)

    def _directions(cursor, ctx):
        return directions_cache.get(('directions', ctx['user_id']), lambda: rules.directions_for(
            ctx.get('role'), store.department_codes(cursor, ctx['user_id'])))

    def _verifier(cursor, ctx):
        if is_verifier is None:
            return False
        return verifier_cache.get(('verifier', ctx['user_id']),
                                  lambda: bool(is_verifier(cursor, ctx['user_id'])))

    def _status_button(ctx):
        """Кнопка статуса этой учётке: чат-менеджеры пилота (status.enabled_for) и верификаторы ОП."""
        return bool(shift.enabled_for(ctx['user_id']) or ctx.get('verifier'))

    def _refusal(message, code, status):
        return jsonify({"error": message, "code": code}), status

    def _gate(ctx, status_route=False):
        """None — пускаем; иначе ответ-отказ. status_route — ручка статуса: её кнопка не зависит от
        пилота экрана (верификаторам — над окном Syntony, 10.12.2026), остальные замки те же."""
        if not ctx:
            return _refusal('Пользователь не найден', 'SYNTONY_INBOX_NO_USER', 404)
        # Раздел «Чаты Syntony» — по правилу разделов окна: оператору СЗоВ, кроме чат-менеджеров, закрыт.
        if not access.is_working(ctx) or not access.can_open_chats(ctx):
            return _refusal(NO_ACCESS_MESSAGE, 'SYNTONY_INBOX_NO_ACCESS', 403)
        if not rules.enabled_for(ctx['user_id']) and not (status_route and _status_button(ctx)):
            return _refusal(NOT_ENABLED_MESSAGE, 'SYNTONY_INBOX_NOT_ENABLED', 403)
        if access.requires_qr(ctx):
            if from_phone(request.headers):
                return _refusal(PHONE_MESSAGE, 'SYNTONY_INBOX_PHONE', 403)
            if not sensitive_access_granted(ctx['user_id']):
                return _refusal(QR_MESSAGE, 'SYNTONY_INBOX_QR_REQUIRED', 403)
        return None

    def _context(status_route=False):
        """(ctx, отказ): человек из сессии и все гейты раздела."""
        requester_id, _requester, error = resolve_requester()
        if error:
            message, status = error
            return None, (jsonify({"error": message}), status)
        with db._get_cursor() as cursor:
            ctx = access_queries.load_access_context(cursor, requester_id)
            if ctx:
                ctx = dict(ctx, directions=_directions(cursor, ctx))
                if status_route:
                    ctx['verifier'] = _verifier(cursor, ctx)
        refusal = _gate(ctx, status_route=status_route)
        return (None, refusal) if refusal else (ctx, None)

    def inbox_route(rule, methods=('GET',), status_route=False):
        all_methods = tuple(methods) + ('OPTIONS',)

        def decorator(handler):
            @bp.route(rule, methods=list(all_methods), endpoint=handler.__name__)
            @require_api_key
            @wraps(handler)
            def wrapper(*args, **kwargs):
                if request.method == 'OPTIONS':
                    return build_cors_preflight_response()
                try:
                    ctx, refusal = _context(status_route)
                    if refusal:
                        return refusal
                    return handler(*args, ctx=ctx, **kwargs)
                except Exception:  # noqa: BLE001
                    logger.exception('syntony_inbox: ошибка в %s %s', request.method, rule)
                    return jsonify({"error": "Чаты Syntony сейчас недоступны"}), 500

            return wrapper

        return decorator

    def _me(cursor, ctx, since):
        return me_cache.get(('me', ctx['user_id']), lambda: queries_me(cursor, ctx, since))

    def queries_me(cursor, ctx, since):
        return store.my_syntony_ids(cursor, ctx['user_id'], ctx.get('name') or '', since=since)

    @inbox_route('')
    def syntony_inbox_list(ctx):
        moment = clock()
        since, day_start = rules.window_bounds(moment)
        tab = rules.clean_tab(request.args.get('tab'))
        park = clean_id(request.args.get('park'))
        operator = clean_id(request.args.get('operator'))
        search = rules.clean_search(request.args.get('q'))
        seen = rules.parse_time(request.args.get('seen'))
        direction = rules.clean_direction(request.args.get('direction'), ctx['directions'])
        scope = rules.channel_scope(direction, szov_channels())
        with db._get_cursor() as cursor:
            me_ids = _me(cursor, ctx, since)
            counts = store.tab_counts(cursor, since=since, day_start=day_start, me_ids=me_ids,
                                      park=park, operator=operator, scope=scope)
            notices = store.notifications(cursor, since=since, park=park, scope=scope)
            chats, truncated = [], False
            if tab != rules.TAB_NOTIFICATIONS:
                rows, truncated = store.list_chats(
                    cursor, tab, since=since, day_start=day_start, me_ids=me_ids, park=park,
                    operator=operator, search=search, scope=scope)
                chats = [_chat_item(row) for row in rows]
            status = store.my_status(cursor, me_ids)
            filters = None
            if request.args.get('filters') == '1':
                filters = filters_cache.get(
                    ('filters', day_start.isoformat(), direction),
                    lambda: store.filter_options(cursor, since=since, day_start=day_start, scope=scope))
            stale = stale_minutes(cursor)
        counts[rules.TAB_NOTIFICATIONS] = rules.count_after(notices, seen)
        payload = {
            'status': 'success',
            'tab': tab,
            'direction': direction,
            'directions': list(ctx['directions']),
            'counts': counts,
            'notifications_total': len(notices),
            'chats': chats,
            'truncated': truncated,
            'me': {'linked': bool(me_ids), 'syntony_ids': me_ids, 'status': status},
            'stale_minutes': stale,
            'generated_at': rules.local_iso(moment),
        }
        if tab == rules.TAB_NOTIFICATIONS:
            payload['notifications'] = rules.merge_notifications(notices, [], since)
        if filters is not None:
            payload['filters'] = filters
        return jsonify(payload), 200

    @inbox_route('/<conversation_id>')
    def syntony_inbox_thread(conversation_id, ctx):
        clean = clean_id(conversation_id)
        if not clean:
            return _refusal('Чат не найден', 'SYNTONY_INBOX_NOT_FOUND', 404)
        with db._get_cursor() as cursor:
            row = store.conversation(cursor, clean)
            # Чат чужого направления — как будто его нет: номер и переписку не отдаём.
            if not row or rules.direction_of(row.get('channel_id'), szov_channels()) not in ctx['directions']:
                return _refusal('Чат не найден', 'SYNTONY_INBOX_NOT_FOUND', 404)
            rows, truncated = store.thread_rows(cursor, clean)
        card = _conversation_card(row)
        build_media = media.media_url_builder(media_key, ctx['user_id'], path=MEDIA_PATH)
        return jsonify({'status': 'success', 'conversation': card,
                        'messages': thread_messages(rows, card, build_media),
                        'truncated': truncated}), 200

    # Вложение. Ручка БЕЗ require_api_key: её зовут <img>, <audio> и ссылка, а они не несут
    # заголовок с токеном портала. Пропуск — подпись в адресе, которую выдаёт только переписка,
    # прошедшая все гейты; на каждом открытии заново проверяем человека и сообщение и только
    # потом берём у Syntony ссылку на 5 минут (её хранить нельзя, §3.5).
    def _media_refusal(message, code, status, retry_after=None):
        response = jsonify({"error": message, "code": code})
        response.status_code = status
        response.headers['Cache-Control'] = 'no-store'
        if retry_after:
            response.headers['Retry-After'] = str(int(retry_after))
        return response

    @bp.route('/media/<message_id>', methods=['GET'])
    def syntony_inbox_media(message_id):
        user_id = media.check_media_link(media_key, message_id, request.args)
        if user_id is None:
            return _media_refusal('Ссылка на файл устарела — откройте чат заново',
                                  'MEDIA_LINK_INVALID', 403)
        try:
            with db._get_cursor() as cursor:
                ctx = access_queries.load_access_context(cursor, user_id)
                person_ok = (bool(ctx) and access.is_working(ctx) and access.can_open_chats(ctx)
                             and rules.enabled_for(user_id))
                if person_ok:
                    directions, ids = _directions(cursor, ctx), szov_channels()
                    file_ok = store.media_allowed(
                        cursor, message_id,
                        channel_ok=lambda channel_id: rules.direction_of(channel_id, ids) in directions)
                else:
                    file_ok = False
        except Exception:  # noqa: BLE001
            logger.exception('syntony_inbox: вложение — ошибка базы')
            return _media_refusal('Файл сейчас недоступен', 'MEDIA_ERROR', 500)
        if not person_ok:
            return _media_refusal(NO_ACCESS_MESSAGE, 'SYNTONY_INBOX_NO_ACCESS', 403)
        if not file_ok:
            return _media_refusal('Файл не найден', 'MEDIA_NOT_FOUND', 404)
        config = load_history_config()
        if config is None:
            return _media_refusal('Syntony не подключена: на сервере нет ключа',
                                  'SYNTONY_NOT_CONFIGURED', 503)
        try:
            link = file_link(config, message_id)
        except history_client.SyntonyHistoryError as exc:
            logger.warning('syntony_inbox: вложение — отказ Syntony %s', exc.code)
            if exc.status in (409, 429, 503):
                return _media_refusal('Файл ещё загружается — откройте через минуту',
                                      'MEDIA_NOT_READY', 503, exc.retry_after or 30)
            if exc.status in (404, 410):
                return _media_refusal('Файл недоступен: у Syntony его больше нет', 'MEDIA_GONE', 410)
            return _media_refusal('Syntony не отдала файл', 'MEDIA_UPSTREAM', 502)
        response = redirect(link['url'], code=302)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
        return response

    # Статус чат-менеджера (владелец 08.12.2026): ставится здесь, на сайте, а не в окне Syntony, и
    # уходит в Syntony (status.py). Итог Syntony — словами для человека: не связан, нет связи.
    def _status_payload(ctx, row, outcome, labels=None):
        return {
            'status': 'success',
            'enabled': True,
            'statuses': [dict(item, label=(labels or {}).get(item['key'], item['label']))
                         for item in shift.STATUSES],
            'start': shift.START,
            'offline': shift.OFFLINE,
            'current': shift.view(row, clock(), labels=labels),
            'linked': str(ctx.get('link_state') or '') == 'linked',
            'problem': shift.problem(row, outcome),
        }

    @inbox_route('/status', methods=('GET', 'POST'), status_route=True)
    def syntony_inbox_status(ctx):
        # Кнопка статуса — у отмеченных владельцем чат-менеджеров (status.enabled_for) и с 10.12.2026 у
        # верификаторов ОП: остальным GET говорит «не нужна», а сменить статус нельзя — их Syntony мы
        # не трогаем.
        if not _status_button(ctx):
            if request.method == 'POST':
                return _refusal('Статус здесь пока ставят только чат-менеджеры пилота и верификаторы',
                                'SYNTONY_STATUS_NOT_ENABLED', 403)
            return jsonify({'status': 'success', 'enabled': False}), 200
        # «Занят» у верификатора — «Занят», а не «Закрытие чатов» чатников СЗоВ.
        labels = shift_status.VERIFIER_LABELS if ctx.get('verifier') else None
        if request.method == 'POST':
            body = request.get_json(silent=True) or {}
            key = shift.clean_status(body.get('status') if isinstance(body, dict) else None)
            if not key:
                return _refusal('Такого статуса нет', 'SYNTONY_STATUS_UNKNOWN', 400)
            row, outcome = shift.set_status(db, ctx['user_id'], key, now=clock())
            logger.info('syntony_inbox: статус %s учётки %s → %s', key, ctx['user_id'],
                        (row or {}).get('result') or 'в очереди')
            return jsonify(_status_payload(ctx, row, outcome, labels)), 200
        moment = clock()
        since, _day_start = rules.window_bounds(moment)
        with db._get_cursor() as cursor:
            row = shift.current(cursor, ctx['user_id'])
            # Статус в самой Syntony. С 10.12.2026 на экране раздела её окно (свой экран выключен), и
            # статус меняют и там: поменяли позже — кнопка показывает тот (inboxRules.shiftView), как
            # раньше по «я» из списка чатов.
            mine = store.my_status(cursor, _me(cursor, ctx, since))
        payload = _status_payload(ctx, row, None if not row or row.get('sent_at') else shift.Outcome(retry_after=1),
                                  labels)
        payload.update(syntony=mine, generated_at=rules.local_iso(moment))
        return jsonify(payload), 200

    # Перевод и перефраз черновика — те же ручка и проверки, что у «Чатов ОП»: ИИ только правит
    # текст в поле, ничего не отправляет (числа, телефоны и ссылки обязаны остаться как были).
    def _assist_actor():
        try:
            ctx, refusal = _context()
        except Exception:  # noqa: BLE001
            logger.exception('syntony_inbox: перевод черновика — ошибка доступа')
            return None, (jsonify({"error": "Чаты Syntony сейчас недоступны"}), 500)
        if refusal:
            return None, refusal
        return (ctx['user_id'],), None

    from wazzup.assist import register_assist_routes
    register_assist_routes(bp, _assist_actor, require_api_key, build_cors_preflight_response)

    return bp
