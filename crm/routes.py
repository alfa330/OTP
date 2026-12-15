"""HTTP-эндпоинты раздела «Обращения» (Flask Blueprint).

Blueprint собирается фабрикой и получает зависимости аргументами, а не
импортирует bot_schedule2: тот сам подключает этот модуль, и обратный импорт
был бы циклом (ровно как в wiki/routes.py).

Соглашения те же, что у остальных роутов портала: методы всегда включают
OPTIONS и первым делом отдаётся preflight, авторизация — общий require_api_key,
ошибка — {"error": "..."} с осмысленным кодом (глобального errorhandler в
проекте нет).

Разделение обязанностей внутри раздела:
    queries.py  — SQL
    access.py   — кто что может
    service.py  — сценарии, где база встречается с Telegram
    routes.py   — только разбор запроса и коды ответов
"""

import json
import logging
from datetime import date
from functools import wraps
from io import BytesIO

from flask import Blueprint, jsonify, request, send_file

from . import (access, files, queries, report, sapar, scenarios, schema, service, telegram,
               transport)

# Вложение к обращению. Предел Telegram для загрузки ботом — 20 МБ, больше не
# примет ни при каких условиях, поэтому отсекаем на входе с понятным текстом.
ATTACHMENT_MAX_BYTES = 20 * 1024 * 1024


def build_crm_blueprint(*, db, require_api_key, build_cors_preflight_response,
                        resolve_requester, sensitive_access_granted, excel_text_warning=None,
                        gcs=None):
    """Собирает Blueprint раздела.

    sensitive_access_granted — (user_id) -> bool: подтверждена ли ТЕКУЩАЯ
    сессия QR-кодом. Приходит аргументом, а не импортом: сам ключ живёт в
    bot_schedule2 (там сессии, токены и подтверждение админом), а обратный
    импорт оттуда был бы циклом. Аргумент обязательный, без значения по
    умолчанию: забытая зависимость должна уронить сборку блюпринта на старте
    (раздел тогда просто не поднимется), а не тихо открыть раздел всем.

    gcs — {'bucket_name': fn, 'client': fn}: хранилище для файла обращения,
    которое ждёт проверки супервайзера и в Telegram ещё не ушло (crm/files.py).
    Без него раздел работает, но файл к такому обращению приложить нельзя —
    сервер откажет до создания, а не потеряет файл молча.
    """
    bp = Blueprint('crm', __name__, url_prefix='/api/crm')

    def crm_route(rule, methods=('GET',), manage=False):
        """Общий каркас роута: preflight, авторизация, контекст, ошибки.

        manage=True — роут настройки очередей: доступен только глобальному
        админу, проверка здесь, чтобы не повторять её в каждом обработчике.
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
                    requester_id, _requester, error = resolve_requester()
                    if error:
                        message, status = error
                        return jsonify({"error": message}), status

                    with db._get_cursor() as cursor:
                        ctx = queries.load_access_context(cursor, requester_id)
                    if not ctx:
                        return jsonify({"error": "Пользователь не найден"}), 404
                    # Гейт раздела — здесь, до любого обработчика: спрятанный
                    # пункт меню доступом не является, раздел открывается и
                    # прямым адресом.
                    if not access.can_open_section(ctx):
                        return jsonify({
                            "error": "Раздел «Обращения» вам не открыт",
                            "code": "CRM_SECTION_CLOSED",
                        }), 403
                    # Второй гейт — QR-подтверждение сессии оператора. Стоит
                    # здесь, а не во фронте: экран с замком — это удобство, а
                    # доступом является ответ сервера.
                    if (access.requires_sensitive_qr(ctx)
                            and not sensitive_access_granted(ctx['user_id'])):
                        return jsonify({
                            "error": "Раздел «Обращения» откроется после "
                                     "QR-подтверждения доступа",
                            "code": "SENSITIVE_ACCESS_REQUIRED",
                        }), 403
                    if manage and not access.can_manage_queues(ctx):
                        return jsonify({
                            "error": "Настраивать очереди вам не разрешено",
                            "code": "CRM_FORBIDDEN",
                        }), 403
                    return handler(*args, ctx=ctx, **kwargs)
                except Exception as exc:  # noqa: BLE001
                    logging.exception('crm: ошибка в %s', rule)
                    return jsonify({
                        "error": "Внутренняя ошибка раздела «Обращения»",
                        "detail": str(exc)[:200],
                    }), 500

            return wrapper

        return decorator

    def _payload():
        """Тело запроса: JSON или multipart (когда приложили файл)."""
        if request.files or request.form:
            data = dict(request.form)
            if 'fields' in data:
                try:
                    data['fields'] = json.loads(data['fields'] or '{}')
                except (TypeError, ValueError):
                    data['fields'] = {}
            return data
        return request.get_json(silent=True) or {}

    def _attachment():
        """Файл из запроса в виде, который понимает service. None, если файла нет."""
        item = request.files.get('attachment')
        if item is None or not str(item.filename or '').strip():
            return None, None
        item.stream.seek(0, 2)
        size = item.stream.tell()
        item.stream.seek(0)
        if size == 0:
            return None, None
        if size > ATTACHMENT_MAX_BYTES:
            return None, 'Файл больше 20 МБ — Telegram его не примет'
        return {
            'filename': item.filename,
            'stream': item.stream,
            'mimetype': item.mimetype,
        }, None

    def _decorate_route(item, context, manage=False):
        """Проставляет теме её адрес: в какой чат уйдёт и из какой она тематики.

        Две разные вещи, и в интерфейсе у них разные роли: home_queue_* —
        тематика, по которой тема стоит в картотеке оператора, chat_* — группа
        в Telegram, куда обращение уйдёт на самом деле. У неуведённой темы
        чат — это чат её тематики.

        chat_id отдаётся только настройщику: обычному сотруднику служебный
        номер чужого чата ни к чему (то же правило, что у очередей), а
        название нужно всем — оператор обязан видеть, кого побеспокоит.
        """
        route = queries.resolve_route(context, item['key'], item['queue_code'])
        home = route['home']
        item['home_queue_id'] = (home or {}).get('id')
        item['home_queue_title'] = (home or {}).get('title')
        # Тематика у обращения остаётся прежней, чем бы ни кончился маршрут:
        # очередь — это «о чём вопрос», чат — «кому он уходит».
        item['queue_id'] = (home or {}).get('id')
        item['queue_title'] = (home or {}).get('title')
        item['chat_title'] = route['chat_title']
        item['is_ready'] = route['is_ready']
        item['routed'] = route['routed']
        item['chat_known'] = route['chat_known']
        if manage:
            item['chat_id'] = route['chat_id']
            if route['route']:
                # Кто и когда увёл тему — вопрос настройщика, а не оператора.
                item['routed_by'] = route['route'].get('updated_by_name')
                item['routed_at'] = route['route'].get('updated_at')
        return route

    # ── Диагностика и сводка ─────────────────────────────────────────────
    @crm_route('/ping')
    def crm_ping(ctx):
        """Живость раздела + периметр текущего пользователя.

        schema_ready отличает «раздел ещё разворачивается» от «раздел сломан»:
        без этого первый запуск на чистой базе выглядит как отказ.
        """
        with db._get_cursor() as cursor:
            ready = schema.schema_is_ready(cursor)
            payload = {
                "ok": True,
                "schema_ready": ready,
                "capabilities": access.capabilities(ctx),
                "user_id": ctx['user_id'],
            }
            if ready:
                payload['counters'] = queries.counters(cursor, ctx)
        return jsonify(payload)

    # ── Очереди и тематики ───────────────────────────────────────────────
    @crm_route('/queues')
    def crm_queues(ctx):
        manage = access.can_manage_queues(ctx)
        include_inactive = manage and request.args.get('all') in ('1', 'true', 'yes')
        with db._get_cursor() as cursor:
            items = queries.list_queues(cursor, include_inactive=include_inactive,
                                        expose_chat_id=manage)
        # Гостю раздела (ОП, фронт-офисы) — только очереди его тематик: фильтр
        # ленты по очереди иначе предлагал бы ему «iTaxi Sapar» и «Посылки», где
        # его обращений нет и быть не может.
        allowed = access.allowed_scenarios(ctx)
        if allowed is not None:
            codes = {item['queue_code'] for item in scenarios.SCENARIOS if item['key'] in allowed}
            items = [item for item in items if item.get('code') in codes]
        return jsonify({"items": items})

    def _mention_changes(data):
        """Ники ответственных из тела запроса → ({'mention_usernames': …}, ошибка).

        Разбор и проверка — те же, что у ников офисов в вики: «@a, t.me/b» и
        список равноправны, а опечатку в нике лучше отбить сразу, чем узнать о
        ней по молчанию группы (ТЗ #297: ответственного бот отмечает сам).
        """
        if 'mention_usernames' not in data:
            return {}, None
        from wiki import offices as wiki_offices

        names, problem = wiki_offices.clean_telegram_usernames(data.get('mention_usernames'))
        if problem:
            return None, problem
        return {'mention_usernames': wiki_offices.join_telegram_usernames(names)}, None

    @crm_route('/queues', methods=('POST',), manage=True)
    def crm_queue_create(ctx):
        data = _payload()
        title = str(data.get('title') or '').strip()
        if not title:
            return jsonify({"error": "Укажите название очереди"}), 400
        mentions, problem = _mention_changes(data)
        if problem:
            return jsonify({"error": problem}), 400
        chat_id = data.get('chat_id')
        with db._get_cursor() as cursor:
            if chat_id:
                # Название группы берём из реестра чатов бота, а не из запроса:
                # так в карточке очереди всегда стоит то же имя, что в Telegram.
                known = {c['chat_id']: c for c in queries.bot_chats(cursor)}
                chat = known.get(int(chat_id))
                if not chat:
                    return jsonify({"error": "Бот не состоит в этой группе"}), 400
                if chat.get('used_by_queue'):
                    return jsonify({
                        "error": "Группа уже занята очередью «%s»" % chat['used_by_queue'],
                    }), 409
                data['chat_title'] = chat['title']
            item = queries.create_queue(
                cursor, title=title,
                description=(data.get('description') or None),
                chat_id=int(chat_id) if chat_id else None,
                chat_title=data.get('chat_title'),
                department_id=_int_or_none(data.get('department_id')),
                sla_minutes=_int_or_none(data.get('sla_minutes')),
                sort_order=_int_or_none(data.get('sort_order')) or 100,
                created_by=ctx['user_id'],
            )
            if mentions:
                item = queries.update_queue(cursor, item['id'], mentions)
        return jsonify({"item": item}), 201

    @crm_route('/queues/<int:queue_id>', methods=('PATCH', 'DELETE'), manage=True)
    def crm_queue_modify(queue_id, ctx):
        with db._get_cursor() as cursor:
            if request.method == 'DELETE':
                removed = queries.delete_queue(cursor, queue_id)
                if not removed:
                    return jsonify({
                        "error": "По очереди уже есть обращения — её можно только выключить",
                        "code": "CRM_QUEUE_IN_USE",
                    }), 409
                return jsonify({"status": "deleted"})

            data = _payload()
            changes = {}
            for field in ('title', 'description', 'chat_title'):
                if field in data:
                    changes[field] = (str(data[field]).strip() or None)
            for field in ('sla_minutes', 'sort_order', 'department_id'):
                if field in data:
                    changes[field] = _int_or_none(data[field])
            if 'is_active' in data:
                changes['is_active'] = _bool(data['is_active'])
            mentions, problem = _mention_changes(data)
            if problem:
                return jsonify({"error": problem}), 400
            changes.update(mentions)
            if 'chat_id' in data:
                chat_id = _int_or_none(data['chat_id'])
                if chat_id is not None:
                    known = {c['chat_id']: c for c in queries.bot_chats(cursor)}
                    chat = known.get(chat_id)
                    if not chat:
                        return jsonify({"error": "Бот не состоит в этой группе"}), 400
                    existing = queries.get_queue(cursor, queue_id) or {}
                    if chat.get('used_by_queue') and existing.get('chat_id') != chat_id:
                        return jsonify({
                            "error": "Группа уже занята очередью «%s»" % chat['used_by_queue'],
                        }), 409
                    changes['chat_title'] = chat['title']
                changes['chat_id'] = chat_id
            item = queries.update_queue(cursor, queue_id, changes)
        return jsonify({"item": item})

    @crm_route('/queues/<int:queue_id>/topics', methods=('POST',), manage=True)
    def crm_topic_create(queue_id, ctx):
        data = _payload()
        title = str(data.get('title') or '').strip()
        if not title:
            return jsonify({"error": "Укажите название тематики"}), 400
        with db._get_cursor() as cursor:
            topic_id = queries.create_topic(
                cursor, queue_id=queue_id, title=title,
                sort_order=_int_or_none(data.get('sort_order')) or 100,
            )
        return jsonify({"id": topic_id}), 201

    @crm_route('/topics/<int:topic_id>', methods=('PATCH', 'DELETE'), manage=True)
    def crm_topic_modify(topic_id, ctx):
        with db._get_cursor() as cursor:
            if request.method == 'DELETE':
                removed = queries.delete_topic(cursor, topic_id)
                # Тематику с историей не стираем, а выключаем: на неё ссылаются
                # обращения, и отчёт «по тематикам» иначе потерял бы прошлое.
                return jsonify({"status": "deleted" if removed else "deactivated"})
            data = _payload()
            changes = {}
            if 'title' in data:
                changes['title'] = str(data['title']).strip()
            if 'sort_order' in data:
                changes['sort_order'] = _int_or_none(data['sort_order'])
            if 'is_active' in data:
                changes['is_active'] = _bool(data['is_active'])
            queries.update_topic(cursor, topic_id, changes)
        return jsonify({"status": "ok"})

    @crm_route('/routes/<key>', methods=('PUT',), manage=True)
    def crm_topic_route_set(key, ctx):
        """В какой Telegram-чат уходит одна тема. chat_id=null — в чат тематики.

        PUT, а не POST: у темы ровно один адрес, и запрос задаёт его целиком.
        Повтор того же запроса ничего не меняет — это важнее, чем кажется:
        настройщик тыкает в выпадающий список, и второй клик по тому же
        значению не должен заводить второй маршрут.
        """
        scenario = scenarios.get(key)
        if not scenario:
            return jsonify({"error": "Тема не найдена"}), 404
        if scenario.get('final_outcome'):
            # Тема, из которой в группу ничего не уходит, адреса не имеет.
            # Молча принять для неё маршрут значило бы показать настройку,
            # которая ни на что не влияет.
            return jsonify({
                "error": "Тема «%s» не отправляется в группу — адрес ей не нужен"
                         % scenario['title'],
                "code": "CRM_TOPIC_NOT_ROUTABLE",
            }), 400

        data = _payload()
        chat_id = _int_or_none(data.get('chat_id'))
        with db._get_cursor() as cursor:
            context = queries.routing_context(cursor)
            home = context['by_code'].get(scenario['queue_code'])
            chat_title = None
            if chat_id is not None:
                chat = context['chats'].get(chat_id)
                if not chat:
                    # Выбрать можно только из групп, где бот УЖЕ состоит: в
                    # чужой чат он всё равно не напишет, и обращение легло бы
                    # с ошибкой доставки вместо внятного отказа сейчас.
                    return jsonify({
                        "error": "Бот не состоит в этой группе",
                        "code": "CRM_CHAT_UNKNOWN",
                    }), 400
                chat_title = chat['title']
                # Выбрали чат своей тематики — это возврат к умолчанию, а не
                # маршрут. Иначе в базе осталась бы строка, которая ничего не
                # меняет, но переживёт смену чата у тематики и начнёт менять.
                if home and home.get('chat_id') == chat_id:
                    chat_id, chat_title = None, None
            queries.set_topic_route(cursor, scenario_key=scenario['key'],
                                    chat_id=chat_id, chat_title=chat_title,
                                    actor_user_id=ctx['user_id'], actor_name=ctx['name'])
            context = queries.routing_context(cursor)

        item = {'key': scenario['key'], 'title': scenario['title'],
                'queue_code': scenario['queue_code']}
        _decorate_route(item, context, manage=True)
        return jsonify({"item": item})

    @crm_route('/chats', manage=True)
    def crm_chats(ctx):
        """Группы, куда добавлен бот, — для привязки очереди."""
        with db._get_cursor() as cursor:
            return jsonify({"items": queries.bot_chats(cursor)})

    # ── Обращения ────────────────────────────────────────────────────────
    @crm_route('/tickets')
    def crm_tickets(ctx):
        """Список обращений в периметре.

        Здесь НЕТ ни точного «всего N», ни агрегатов по статусам, и это
        осознанно. Оба стоят полного прохода по периметру (для админа — по всей
        таблице) и считались бы на каждый фильтр, каждую догрузку и каждую букву
        в поиске. Вместо счётчика — признак has_more, который берётся из лишней
        запрошенной строки, то есть бесплатно. Числа для шапки отдаёт /ping один
        раз при открытии раздела.

        capabilities возвращаются здесь же: они уже посчитаны в декораторе, а
        разделу иначе пришлось бы дёргать /ping ради них при каждом входе.
        """
        args = request.args
        statuses = [s for s in (args.get('status') or '').split(',') if s]
        with db._get_cursor() as cursor:
            items, has_more = queries.list_tickets(
                cursor, ctx,
                status=statuses or None,
                queue_id=_int_or_none(args.get('queue_id')),
                mine=args.get('mine') in ('1', 'true', 'yes'),
                unread_only=args.get('unread') in ('1', 'true', 'yes'),
                search=(args.get('q') or '').strip() or None,
                limit=_int_or_none(args.get('limit')) or 50,
                offset=_int_or_none(args.get('offset')) or 0,
                # «На проверку»: обращения, которые ждут решения зрителя.
                review_only=args.get('review') in ('1', 'true', 'yes'),
            )
        return jsonify({
            "items": items,
            "has_more": has_more,
            "capabilities": access.capabilities(ctx),
        })

    # ── Сценарии обращений ───────────────────────────────────────────────
    @crm_route('/scenarios')
    def crm_scenarios(ctx):
        """Каталог тематик с вопросами, проверками и правилами.

        Сюда же — готова ли очередь сценария: если Telegram-группа к ней не
        привязана, тематику нельзя предлагать оператору, иначе он пройдёт
        шестнадцать вопросов и упрётся в «отправлять некуда».

        И справочники, из которых мастер даёт выбирать (сейчас — таксопарки).
        Отдельным запросом их брать незачем: каталог запрашивается один раз при
        открытии раздела, ровно тогда же, когда нужны и справочники, а второй
        запрос за пятнадцатью названиями — плата за ничего. Города лежат в
        интерфейсе (src/utils/kazakhstanCities.js) и с сервера не едут: это
        справочник Казахстана, он не меняется от нашей базы.
        """
        # Гостю раздела — только его тематики (access.allowed_scenarios), и вход
        # по ИИН — только если открыто всё, куда он ведёт.
        allowed = access.allowed_scenarios(ctx)
        catalog = [item for item in scenarios.public_catalog()
                   if allowed is None or item['key'] in allowed]
        entries = [entry for entry in scenarios.public_entries()
                   if access.can_use_entry(ctx, entry)]
        manage = access.can_manage_queues(ctx)
        with db._get_cursor() as cursor:
            context = queries.routing_context(cursor)
            parks = queries.taxi_parks(cursor, space_ids=queries.section_space_ids(cursor))
        for item in catalog:
            _decorate_route(item, context, manage=manage)

        # Вход в тематику сам в группу ничего не отправляет — обращение уходит
        # из выбранной КАТЕГОРИИ. Поэтому готовность входа считается по
        # категориям, а не по его очереди: тему могли увести в чужую группу, и
        # тогда вход рабочий даже при неготовой родной очереди. И наоборот —
        # уведи все категории в выключенную группу, и вход честно закроется.
        ready_keys = {item['key'] for item in catalog if item['is_ready']}
        for entry in entries:
            home = context['by_code'].get(entry['queue_code'])
            entry['queue_id'] = (home or {}).get('id')
            entry['queue_title'] = (home or {}).get('title')
            entry['home_queue_title'] = (home or {}).get('title')
            entry['is_ready'] = any(key in ready_keys for key in entry['categories'])
        return jsonify({"items": catalog, "entries": entries,
                        "reference": {"taxi_parks": parks}})

    def _topic_closed(ctx, key):
        """403 на тематику, которую этому человеку заводить не положено, иначе None.

        Каталог гостю раздела чужих тематик не отдаёт, но спрятанная в каталоге
        тематика — не запрет: её проверки (Sapar по ИИН, реестр посылок,
        справочник офисов) отвечают данными водителей, а запрос к ним
        собирается руками.
        """
        if access.can_use_scenario(ctx, key):
            return None
        return jsonify({
            "error": "Эта тематика вам не открыта",
            "code": "CRM_TOPIC_CLOSED",
        }), 403

    @crm_route('/scenarios/<key>/evaluate', methods=('POST',))
    def crm_scenario_evaluate(key, ctx):
        """Что будет с обращением при текущих ответах — решает СЕРВЕР.

        Клиент подсвечивает последствия сам, но право сказать «отправляем» есть
        только здесь: проверка, которую можно обойти, отключив JavaScript, — не
        проверка, а весь смысл ТЗ в том, что без выполненных проверок обращение
        в группу не уходит.
        """
        closed = _topic_closed(ctx, key)
        if closed:
            return closed
        data = _payload()
        answers = data.get('answers') if isinstance(data.get('answers'), dict) else {}
        # Ответы скрытой ветки — не ответы: их оператор оставил, уйдя в другую.
        answers = scenarios.visible_answers(key, answers)
        # Снимок справочника берём свой: присланному верить нельзя, иначе
        # достаточно было бы дописать «офис открыт», чтобы пройти проверку,
        # которой не было.
        answers = _with_lookup_snapshot(key, answers)
        verdict = scenarios.evaluate(
            key, answers,
            has_attachment=_bool(data.get('has_attachment')),
            checks_confirmed=_bool(data.get('checks_confirmed')),
            checks_done=_int_list(data.get('checks_done')),
        )
        # Предпросмотр показываем только когда отправлять действительно можно:
        # иначе оператор редактирует в голове текст, который никуда не пойдёт.
        if verdict['outcome'] == scenarios.READY:
            verdict['preview'] = {
                'subject': scenarios.render_subject(key, answers),
                'body': scenarios.render_body(key, answers, flags=verdict.get('flags', [])),
            }
            # Куда обращение пойдёт: в группу или на проверку супервайзеру.
            # Мастер по этому признаку называет предпросмотр и кнопку —
            # оператор подтверждает то, что произойдёт на самом деле.
            verdict['review'] = scenarios.needs_review(key, answers)
        return jsonify(verdict)

    def _with_lookup_snapshot(scenario_key, answers):
        """Ответы со СВЕЖИМ снимком справочника вместо присланного клиентом.

        Снимок офисов участвует в решении «отправлять или нет», поэтому его
        нельзя брать из запроса: проверка, которую можно переписать в консоли
        браузера, проверкой не является. У посылок снимок в решение не входит
        (совпадение оценивает оператор), и подменять там нечего.
        """
        if scenarios.lookup_kind(scenario_key) != scenarios.LOOKUP_OFFICES:
            return answers
        with db._get_cursor() as cursor:
            snapshot = _lookup_snapshot(cursor, scenarios.LOOKUP_OFFICES, answers)
        answers = dict(answers)
        answers[scenarios.OFFICES_ANSWER_KEY] = snapshot
        return answers

    @crm_route('/scenarios/<key>/sapar', methods=('POST',))
    def crm_scenario_sapar(key, ctx):
        """Что Sapar знает про водителя за период — до всех вопросов оператору.

        Половина интервью существует только потому, что раньше эти данные
        приходилось узнавать у водителя. Теперь: ввели ИИН и период — и сразу
        видно, сформированы ли документы по парку, есть ли они у водителя и
        подписаны ли. Часть обращений на этом и заканчивается, не доходя до
        рабочей группы.

        Sapar молчит — не беда: вердикт «продолжаем», оператор идёт по вопросам
        как раньше. Считать молчание сервиса за «документов нет» нельзя, по
        такому выводу обращение закрыли бы зря.
        """
        closed = _topic_closed(ctx, key)
        if closed:
            return closed
        data = _payload()
        iin = str(data.get('iin') or '').strip()
        period = str(data.get('period') or '').strip()
        if not scenarios.sapar_needed(key):
            return jsonify({"skipped": True, "verdict": {"outcome": scenarios.PASS}})
        if not scenarios._IIN_RE.match(iin):
            return jsonify({"error": "ИИН должен состоять ровно из 12 цифр"}), 400
        if not scenarios._PERIOD_RE.match(period):
            return jsonify({"error": "Укажите месяц и год отчётного периода"}), 400

        year, month = period.split('-')
        snapshot = sapar.driver_snapshot(iin, int(month), int(year))
        verdict = scenarios.sapar_verdict(key, snapshot)
        return jsonify({"snapshot": snapshot, "verdict": verdict})

    @crm_route('/entry/<code>/sapar', methods=('POST',))
    def crm_entry_sapar(code, ctx):
        """Проверка по ИИН ДО выбора категории (инструкция #230, §2–§3).

        Оператор выбрал тематику «iTaxi Sapar», ввёл ИИН, период, парк и город —
        и до всякого выбора категории система отвечает, есть ли за этот период
        документы. Есть — открываются категории; нет — оператор идёт по
        консультации про провайдера; месяц ещё не закрыт — обращение не нужно.

        Вердикты категорий считаются здесь же, по тому же снимку: иначе выбор
        категории стоил бы второго запроса в Sapar за теми же самыми данными.
        """
        entry = scenarios.entry_for_queue(code)
        if not entry:
            return jsonify({"error": "Неизвестная тематика"}), 404
        # Проверка по ИИН отвечает документами водителя — гостю раздела, которому
        # её категории закрыты, её не делаем.
        if not access.can_use_entry(ctx, entry):
            return jsonify({
                "error": "Эта тематика вам не открыта",
                "code": "CRM_TOPIC_CLOSED",
            }), 403
        data = _payload()
        iin = str(data.get('iin') or '').strip()
        period = str(data.get('period') or '').strip()
        if not scenarios._IIN_RE.match(iin):
            return jsonify({"error": "ИИН должен состоять ровно из 12 цифр"}), 400
        if not scenarios._PERIOD_RE.match(period):
            return jsonify({"error": "Укажите месяц и год отчётного периода"}), 400

        year, month = period.split('-')
        snapshot = sapar.driver_snapshot(iin, int(month), int(year))
        return jsonify({
            "snapshot": snapshot,
            "verdict": scenarios.sapar_entry_verdict(code, snapshot),
            "categories": scenarios.entry_category_verdicts(code, snapshot),
        })

    def _lookup_snapshot(cursor, kind, answers):
        """Снимок справочника по ответам мастера.

        Один вход на обе проверки: тематика объявляет, по какому справочнику её
        проверяют, а роут не знает названий тематик. Третья такая проверка
        появится правкой сценария, а не правкой роутов.
        """
        def value(key):
            return str(scenarios._value(answers, key) or '').strip()

        if kind == scenarios.LOOKUP_PARCELS:
            return {
                'available': True,
                'items': queries.parcel_matches(
                    cursor,
                    phone=value('contact_number'),
                    licence=value('driver_licence'),
                    name=value('driver_name'),
                ),
            }
        if kind == scenarios.LOOKUP_OFFICES:
            city = value('office_city')
            if not city:
                # Города нет — спрашивать справочник не о чем. Это не «офис
                # закрыт»: недоступный снимок никого не блокирует.
                return {'available': False, 'city': city, 'offices': []}
            spaces = queries.section_space_ids(cursor)
            if not spaces:
                # Отделу раздела не выдано ни одного пространства вики — значит
                # справочника у раздела нет вовсе. Это НЕ «офиса в городе нет»:
                # по пустому списку office_verdict закрыл бы обращение и велел
                # оператору ответить водителю по таблице, которой он не читал.
                # Недоступный снимок никого не блокирует — так же ведёт себя
                # проверка при незаполненном городе.
                return {'available': False, 'city': city, 'offices': []}
            day = queries.today(cursor)
            return {
                'available': True,
                'city': city,
                'day': day.isoformat(),
                'offices': queries.city_offices(cursor, city, day, space_ids=spaces),
            }
        return {'available': False}

    def _lookup_verdict(kind, snapshot, answers):
        if kind == scenarios.LOOKUP_OFFICES:
            return scenarios.office_verdict(snapshot, scenarios._value(answers, 'office'))
        return scenarios.parcel_registry_verdict(snapshot)

    @crm_route('/scenarios/<key>/lookup', methods=('POST',))
    def crm_scenario_lookup(key, ctx):
        """Обязательная проверка тематики по справочнику компании (ТЗ #201).

        Обе проверки ТЗ звучат как «оператор открывает таблицу и смотрит», и обе
        таблицы уже лежат в портале: реестр невостребованных посылок в разделе
        «Посылки», статусы офисов на вкладке «Офисы» в вики. Смотрит в них
        система — оператор видит готовый ответ и не переписывает в обращение то,
        что у нас и так есть.

        Ответ не «да/нет», а снимок плюс вердикт: у офисов снимок ещё и рисует
        сам вопрос (список офисов города со статусами), а у посылок показывает
        найденное — решить, та ли это посылка, может только человек.
        """
        closed = _topic_closed(ctx, key)
        if closed:
            return closed
        kind = scenarios.lookup_kind(key)
        if not kind:
            return jsonify({"skipped": True, "verdict": {"outcome": scenarios.PASS}})
        data = _payload()
        answers = data.get('answers') if isinstance(data.get('answers'), dict) else {}
        with db._get_cursor() as cursor:
            snapshot = _lookup_snapshot(cursor, kind, answers)
        return jsonify({
            "snapshot": snapshot,
            "verdict": _lookup_verdict(kind, snapshot, answers),
        })

    @crm_route('/scenarios/<key>/driver', methods=('POST',))
    def crm_scenario_driver(key, ctx):
        """driver_id (или ссылка на водителя во Флите) → данные водителя для формы.

        Карточка та же, что у «Реестра посылок» и жалоб (parcels/drivers.py):
        оператор вставляет ID, а ФИО, ВУ, машину, таксопарк и телефон система
        берёт сама. Решения здесь никакого нет — это заполнение формы, поэтому
        ручка своя, а не проверка тематики (/lookup): поля остаются обычными
        ответами, их правит оператор, а отправку решает evaluate.

        Отвечает данными водителя — поэтому гейт тематики, как у проверок: гость
        раздела, которому тематика закрыта, водителя по ID не получит.
        """
        closed = _topic_closed(ctx, key)
        if closed:
            return closed
        if not scenarios.driver_step(key):
            return jsonify({"skipped": True, "answers": {}, "unmatched": {}})
        from parcels import drivers

        raw = _payload().get('driver_id')
        # Сеть — без открытого курсора: пул делят потоки колокола и аукциона.
        try:
            found = drivers.lookup(raw)
        except drivers.DriverLookupError as exc:
            return jsonify({"error": exc.message, "code": exc.code}), exc.status
        with db._get_cursor() as cursor:
            parks = queries.taxi_parks(cursor, space_ids=queries.section_space_ids(cursor))
        answers, unmatched = scenarios.driver_fill(key, found, parks)
        return jsonify({
            # ID — разобранный из того, что вставили: ссылку мастер заменит им.
            "driver_id": drivers.extract_account_id(raw),
            "answers": answers,
            "unmatched": unmatched,
        })

    @crm_route('/reports/scenarios')
    def crm_scenario_report(ctx):
        """Разбивка обращений по тематикам (ТЗ #29)."""
        days = _int_or_none(request.args.get('days')) or 30
        with db._get_cursor() as cursor:
            rows = queries.scenario_breakdown(cursor, ctx, days=max(1, min(days, 365)))
        titles = {s['key']: s['title'] for s in scenarios.SCENARIOS}
        for row in rows:
            row['title'] = titles.get(row['scenario_key'], row['scenario_key'])
        return jsonify({"items": rows, "days": days})

    @crm_route('/tickets', methods=('POST',))
    def crm_ticket_create(ctx):
        """Создание обращения — ТОЛЬКО через пройденный сценарий.

        Свободного «напишите текст сами» здесь нет и не должно быть: первый же
        пункт ТЗ #160 требует, чтобы оператор выбирал готовую тематику, а не
        сочинял сообщение. Текст в группу собирает сервер (render_body) —
        поэтому его нельзя ни подменить с клиента, ни отредактировать руками.
        """
        if not access.can_create_ticket(ctx):
            return jsonify({"error": "Недостаточно прав"}), 403
        data = _payload()

        scenario_key = str(data.get('scenario_key') or '').strip()
        scenario = scenarios.get(scenario_key)
        if not scenario:
            return jsonify({"error": "Выберите тематику обращения"}), 400
        closed = _topic_closed(ctx, scenario_key)
        if closed:
            return closed

        answers = data.get('answers')
        if isinstance(answers, str):
            try:
                answers = json.loads(answers or '{}')
            except (TypeError, ValueError):
                answers = {}
        if not isinstance(answers, dict):
            answers = {}

        attachment, attach_error = _attachment()
        if attach_error:
            return jsonify({"error": attach_error}), 400

        # Статус офиса перечитываем сами — по той же причине, по которой сами
        # спрашиваем Sapar. Заодно снимок остаётся в обращении: через месяц по
        # нему видно, на каком основании обращение вообще отправили.
        answers = _with_lookup_snapshot(scenario_key, answers)
        # Ответы скрытой ветки отбрасываем до всего остального — проверки,
        # сохранения и подписи «Клиент» (#297: компания из ветки «С
        # таксопарками» уходила в группу, когда тип переключили на «С Яндексом»).
        answers = scenarios.visible_answers(scenario_key, answers)

        # Спрашиваем Sapar САМИ, а не верим снимку с клиента: иначе достаточно
        # было бы прислать «документы есть», чтобы пройти проверку, которой на
        # самом деле не было. Сеть — до курсора: пул делят SSE колокола и
        # аукциона, держать на нём соединение нельзя.
        sapar_verdict = None
        if scenarios.sapar_needed(scenario_key):
            snapshot = _sapar_snapshot(answers)
            if snapshot is not None:
                answers[scenarios.SAPAR_ANSWER_KEY] = snapshot
                sapar_verdict = scenarios.sapar_verdict(scenario_key, snapshot)
                if sapar_verdict['outcome'] != scenarios.PASS:
                    return jsonify({
                        "error": sapar_verdict.get('message')
                                 or 'Обращение не нужно отправлять в группу',
                        "code": 'CRM_SAPAR_' + sapar_verdict['outcome'].upper(),
                        "verdict": sapar_verdict,
                        "snapshot": snapshot,
                    }), 409

        # Пересчитываем вердикт на сервере по тем же правилам, что показывал
        # предпросмотр: между предпросмотром и отправкой ответы могли измениться.
        verdict = scenarios.evaluate(
            scenario_key, answers,
            has_attachment=attachment is not None,
            checks_confirmed=_bool(data.get('checks_confirmed')),
            checks_done=_int_list(data.get('checks_done')),
        )
        if verdict['outcome'] != scenarios.READY:
            return jsonify({
                "error": verdict.get('message') or 'Обращение пока нельзя отправить',
                "code": 'CRM_SCENARIO_' + verdict['outcome'].upper(),
                "verdict": verdict,
            }), 409

        # Обращение, которое сначала проверяет супервайзер (сейчас это
        # «Сотрудничество с Яндексом» — scenarios.needs_review), в группу само
        # не уходит: ни адреса, ни срока ответа группы у него при создании нет.
        review = scenarios.needs_review(scenario_key, answers)

        # Файл к обращению на проверке в Telegram не уйдёт — кладём его к себе
        # (crm/files.py). Сеть — до курсора, как и у Sapar. И ДО создания: не
        # сохранился файл — не заводим и обращение, иначе оператор считал бы,
        # что приложил его.
        stored = None
        if review and attachment is not None:
            stored, problem = _store_attachment(attachment)
            if problem:
                return jsonify({"error": problem, "code": 'CRM_FILE_NOT_STORED'}), 503

        flags = verdict.get('flags', [])
        created = False
        try:
            with db._get_cursor() as cursor:
                # Адрес берём у ТЕМЫ, а не у тематики: её могли увести в другой чат.
                route = queries.resolve_route(queries.routing_context(cursor),
                                              scenario_key, scenario['queue_code'])
                queue = route['home']
                if not queue:
                    return jsonify({
                        "error": "Тематика «%s» не настроена — обратитесь к администратору"
                                 % scenario['queue_code'],
                    }), 400
                # Группа нужна и обращению на проверке: супервайзер вправе его
                # туда отправить, а мастер тему без группы и не предлагает.
                if not route['is_ready']:
                    # Недоступный чат маршрута НЕ подменяем чатом тематики: тему
                    # уводили ровно для того, чтобы её там больше не получали.
                    return jsonify({
                        "error": ("Тема «%s» отправляется в группу «%s», но бот в ней "
                                  "больше не состоит — обратитесь к администратору"
                                  % (scenario['title'], route['chat_title'] or '—'))
                        if route['routed'] else
                        ("К тематике «%s» не привязана Telegram-группа" % queue['title']),
                    }), 400
                ticket_id = queries.create_ticket(
                    cursor,
                    queue_id=queue['id'], topic_id=None,
                    # Адрес фиксируется в обращении: маршрут потом поменяют, а
                    # нить этого обращения останется в том чате, куда ушла. У
                    # обращения на проверке его ещё нет — оно никуда не ушло.
                    tg_chat_id=None if review else route['chat_id'],
                    tg_chat_title=None if review else route['chat_title'],
                    subject=scenarios.render_subject(scenario_key, answers)[:300],
                    body=scenarios.render_body(scenario_key, answers, flags=flags),
                    priority='normal', source='manual',
                    # ФИО и телефон водителя — то, чем обращение ищут. У тематик
                    # регионов ИИН не спрашивают (его нет в ТЗ), и без этих двух
                    # полей обращение находилось бы только по своему номеру.
                    #
                    # У «Сотрудничества» водителя нет, зато есть компания и номер
                    # для обратного звонка — ими такое обращение и ищут.
                    client_name=_answer_text(answers, 'driver_name', 'coop_company'),
                    client_phone=_answer_text(answers, 'contact_number', 'driver_phone',
                                              'coop_phone'),
                    created_by=ctx['user_id'], created_by_name=ctx['name'],
                    department_id=ctx.get('department_id'),
                    # Срок ответа — срок ГРУППЫ. Пока обращение у супервайзера,
                    # считать его не от чего; он ставится при отправке.
                    due_at=None if review else service.compute_due_at(queue.get('sla_minutes')),
                    scenario_key=scenario_key, answers=answers, flags=flags,
                    review_state=schema.REVIEW_PENDING if review else None,
                )
                if stored:
                    # Файл встаёт в переписку строкой автора — супервайзер
                    # открывает его из карточки, как любое вложение.
                    queries.add_message(
                        cursor, ticket_id=ticket_id, direction='out',
                        author_user_id=ctx['user_id'], author_name=ctx['name'],
                        attachment=stored)
                queries.add_event(
                    cursor, ticket_id=ticket_id, kind='created',
                    actor_user_id=ctx['user_id'], actor_name=ctx['name'],
                    payload={'queue': queue['title'], 'scenario': scenario['title'],
                             'flags': flags,
                             # Чат пишем в историю всегда: через месяц по одному
                             # названию тематики уже не понять, куда обращение на
                             # самом деле ушло и почему ответ пришёл оттуда. У
                             # обращения на проверке чата нет — есть сама проверка.
                             'chat': None if review else route['chat_title'],
                             'routed': route['routed'],
                             'review': review})
            created = True
        finally:
            # Обращение не завелось (отказ выше или сбой базы) — файл, уже
            # лежащий в хранилище, при нём не нужен.
            if stored and not created:
                files.drop(gcs, [stored['file_id']])

        if review:
            sent, send_error = False, None
        else:
            # Отправка — уже вне транзакции: сеть не должна держать соединение
            # пула. Обращение существует в любом случае, отказ Telegram лишь
            # помечает доставку как неудачную и оставляет кнопку «Отправить
            # ещё раз».
            sent, send_error = service.deliver_ticket(db, ticket_id, attachment=attachment)

        with db._get_cursor() as cursor:
            ticket = queries.get_ticket(cursor, ticket_id, ctx['user_id'])
        return jsonify({
            "item": ticket,
            "delivered": sent,
            "delivery_error": None if sent else send_error,
            # Обращение ушло не в группу, а на проверку супервайзеру: мастер
            # говорит оператору именно это, а не «не ушло в Telegram».
            "review": review,
        }), 201

    def _store_attachment(attachment):
        """Файл обращения на проверке → наше хранилище.

        Возвращает (описание вложения для строки переписки, ошибка). Вид
        («фото» или «файл») берём по типу: Telegram, который решает это у
        остальных вложений, этот файл ещё не видел.
        """
        try:
            data = attachment['stream'].read()
            ref = files.store(gcs, data=data, filename=attachment.get('filename'),
                              content_type=attachment.get('mimetype'))
        except files.StorageError as error:
            return None, ('%s. Отправьте обращение без файла или попробуйте ещё раз'
                          % error)
        mimetype = str(attachment.get('mimetype') or '')
        return {
            'kind': 'photo' if mimetype.startswith('image/') else 'document',
            'file_id': ref,
            'name': files.safe_name(attachment.get('filename')),
            'mime': mimetype or None,
            'size': len(data),
        }, None

    def _answer_text(answers, *keys):
        """Первый непустой ответ из перечисленных ключей. None — ни одного.

        Телефон водителя тематики называют по-разному: в «Уточнении посылки» это
        номер аккаунта, в «Статусе работы офиса» — личный номер, по которому
        регион перезвонит. Обращение ищут по телефону, и второе правило поиска
        ради второго названия заводить незачем.
        """
        for key in keys:
            value = str(scenarios._value(answers, key) or '').strip()
            if value:
                return value
        return None

    def _sapar_snapshot(answers):
        """Снимок Sapar по ответам мастера. None — спрашивать не по чему."""
        iin = str(scenarios._value(answers, 'iin') or '').strip()
        period = str(scenarios._value(answers, 'period') or '').strip()
        if not (scenarios._IIN_RE.match(iin) and scenarios._PERIOD_RE.match(period)):
            return None
        year, month = period.split('-')
        return sapar.driver_snapshot(iin, int(month), int(year))

    @crm_route('/tickets/<int:ticket_id>')
    def crm_ticket_show(ticket_id, ctx):
        """Карточка обращения: сама запись, переписка и история.

        Открытие карточки автором ГАСИТ его «непрочитано»: уведомление «вам
        ответили» снимается прочтением ответа, а не просмотром колокола.
        """
        with db._get_cursor() as cursor:
            ticket = queries.get_ticket(cursor, ticket_id, ctx['user_id'])
            if not ticket:
                return jsonify({"error": "Обращение не найдено"}), 404
            if not access.can_view_ticket(ctx, ticket):
                return jsonify({"error": "Обращение вне вашего доступа"}), 403
            messages = queries.list_messages(cursor, ticket_id)
            if queries.mark_seen_by_author(cursor, ticket_id, ctx['user_id']):
                ticket['unread'] = False
                ticket['unread_kind'] = None
                ticket['unread_count'] = 0
        # Историю действий карточка не тянет: она нужна изредка и почти вся
        # повторяет то, что и так видно в переписке. Открывается отдельно
        # (GET /tickets/<id>/events) — один запрос по кнопке вместо лишнего
        # запроса на каждое открытие карточки.
        return jsonify({
            "item": ticket,
            "messages": messages,
            "permissions": _permissions(ctx, ticket),
        })

    def _permissions(ctx, ticket):
        """Что зритель может сделать с обращением — карточка рисует кнопки по
        этому ответу, а не по роли."""
        return {
            "can_reply": access.can_reply(ctx, ticket),
            "can_change_status": access.can_change_status(ctx, ticket),
            "can_delete": access.can_delete_ticket(ctx, ticket),
            # Решить по обращению на проверке: «Решено» или «в группу».
            "can_review": access.can_review(ctx, ticket),
        }

    @crm_route('/tickets/<int:ticket_id>/review', methods=('POST',))
    def crm_ticket_review(ticket_id, ctx):
        """Решение супервайзера по обращению на проверке: «Отправить в группу»
        или «Решено» с итогом (возврат задачи #297; владелец, 07.10.2026).

        Отвечает тем же, чем карточка: обращение, переписка и права — после
        решения у обращения меняется всё сразу, и второй запрос за карточкой
        был бы платой за то, что уже на руках.
        """
        data = _payload()
        with db._get_cursor() as cursor:
            ticket = queries.get_ticket(cursor, ticket_id, ctx['user_id'])
            if not ticket:
                return jsonify({"error": "Обращение не найдено"}), 404
            if not access.can_view_ticket(ctx, ticket):
                return jsonify({"error": "Обращение вне вашего доступа"}), 403
        if ticket.get('review_state') != schema.REVIEW_PENDING:
            return jsonify({"error": "Обращение уже не ждёт проверки — обновите карточку"}), 409
        if not access.can_review(ctx, ticket):
            return jsonify({"error": "Проверяет обращение супервайзер отдела"}), 403

        decision = str(data.get('decision') or '')
        delivered, delivery_error = None, None
        try:
            if decision == 'send':
                delivered, delivery_error = service.review_send(db, ticket_id, ctx=ctx, gcs=gcs)
            elif decision == 'resolve':
                service.review_resolve(db, ticket_id, data.get('note'), ctx=ctx)
            else:
                return jsonify({"error": "Выберите: в группу или «Решено»"}), 400
        except service.ReviewError as error:
            return jsonify({"error": str(error)}), error.status

        with db._get_cursor() as cursor:
            ticket = queries.get_ticket(cursor, ticket_id, ctx['user_id'])
            messages = queries.list_messages(cursor, ticket_id)
        return jsonify({
            "item": ticket,
            "messages": messages,
            "permissions": _permissions(ctx, ticket),
            # Только у «в группу»: решение принято в любом случае, а дошло ли
            # сообщение до Telegram — отдельный вопрос с кнопкой повтора.
            "delivered": delivered,
            "delivery_error": None if delivered else delivery_error,
        })

    @crm_route('/tickets/<int:ticket_id>/events')
    def crm_ticket_events(ticket_id, ctx):
        """История действий по обращению — по запросу из карточки."""
        with db._get_cursor() as cursor:
            ticket = queries.get_ticket(cursor, ticket_id, ctx['user_id'])
            if not ticket:
                return jsonify({"error": "Обращение не найдено"}), 404
            if not access.can_view_ticket(ctx, ticket):
                return jsonify({"error": "Обращение вне вашего доступа"}), 403
            return jsonify({"events": queries.list_events(cursor, ticket_id)})

    @crm_route('/tickets/<int:ticket_id>/messages', methods=('POST',))
    def crm_ticket_reply(ticket_id, ctx):
        data = _payload()
        body = str(data.get('body') or '').strip()
        attachment, attach_error = _attachment()
        if attach_error:
            return jsonify({"error": attach_error}), 400
        if not body and attachment is None:
            return jsonify({"error": "Пустое сообщение"}), 400

        with db._get_cursor() as cursor:
            ticket = queries.get_ticket(cursor, ticket_id, ctx['user_id'])
            if not ticket:
                return jsonify({"error": "Обращение не найдено"}), 404
            if not access.can_reply(ctx, ticket):
                return jsonify({"error": "Писать в это обращение нельзя"}), 403

        ok, error = service.post_operator_reply(
            db, ticket_id, body or '📎 Вложение',
            author_user_id=ctx['user_id'], author_name=ctx['name'],
            attachment=attachment,
            reply_to=_int_or_none(data.get('reply_to')),
        )
        if not ok:
            return jsonify({"error": "Сообщение не ушло в Telegram: %s" % error}), 502

        with db._get_cursor() as cursor:
            return jsonify({"messages": queries.list_messages(cursor, ticket_id)})

    @crm_route('/tickets/<int:ticket_id>/status', methods=('POST',))
    def crm_ticket_status(ticket_id, ctx):
        data = _payload()
        status = str(data.get('status') or '').strip().lower()
        if status not in schema.TICKET_STATUSES:
            return jsonify({"error": "Неизвестный статус"}), 400

        with db._get_cursor() as cursor:
            ticket = queries.get_ticket(cursor, ticket_id, ctx['user_id'])
            if not ticket:
                return jsonify({"error": "Обращение не найдено"}), 404
            if not access.can_change_status(ctx, ticket):
                return jsonify({"error": "Менять статус этого обращения нельзя"}), 403

        ok, error = service.change_status_from_system(
            db, ticket_id, status,
            actor_user_id=ctx['user_id'], actor_name=ctx['name'],
        )
        if not ok:
            return jsonify({"error": error}), 400
        with db._get_cursor() as cursor:
            return jsonify({"item": queries.get_ticket(cursor, ticket_id, ctx['user_id'])})

    @crm_route('/tickets/<int:ticket_id>/resend', methods=('POST',))
    def crm_ticket_resend(ticket_id, ctx):
        """Повторная отправка обращения, которое не ушло в Telegram."""
        with db._get_cursor() as cursor:
            ticket = queries.get_ticket(cursor, ticket_id, ctx['user_id'])
            if not ticket:
                return jsonify({"error": "Обращение не найдено"}), 404
            if not access.can_change_status(ctx, ticket):
                return jsonify({"error": "Недостаточно прав"}), 403
            if ticket['delivery_status'] == 'sent':
                return jsonify({"error": "Обращение уже доставлено"}), 409

        # gcs — на случай обращения, отправленного супервайзером после проверки:
        # файл, ждавший у нас, уйдёт в группу вместе с повтором.
        ok, error = service.deliver_ticket(db, ticket_id, gcs=gcs)
        if not ok:
            return jsonify({"error": error}), 502
        with db._get_cursor() as cursor:
            return jsonify({"item": queries.get_ticket(cursor, ticket_id, ctx['user_id'])})

    @crm_route('/tickets/<int:ticket_id>/attachments/<int:message_id>')
    def crm_ticket_attachment(ticket_id, message_id, ctx):
        """Отдаёт вложение из переписки.

        Файл не хранится у нас: Telegram отдаёт его по file_id, и ссылка
        короткоживущая — поэтому прокси, а не сохранённый адрес в базе.

        Исключение — файл обращения на проверке у супервайзера: в Telegram оно
        не уходило, и файл лежит в нашем хранилище (crm/files.py). Откуда
        доставать, видно по самой ссылке.
        """
        with db._get_cursor() as cursor:
            ticket = queries.get_ticket(cursor, ticket_id, ctx['user_id'])
            if not ticket:
                return jsonify({"error": "Обращение не найдено"}), 404
            if not access.can_view_ticket(ctx, ticket):
                return jsonify({"error": "Обращение вне вашего доступа"}), 403
            found = queries.find_message_attachment(cursor, ticket_id, message_id)
        if not found:
            return jsonify({"error": "Вложение не найдено"}), 404

        if files.is_stored(found['file_id']):
            content = files.load(gcs, found['file_id'])
            if content is None:
                return jsonify({"error": "Файл не найден в хранилище"}), 502
        else:
            content, error = transport.fetch_file(found['file_id'])
            if content is None:
                return jsonify({"error": "Telegram не отдал файл: %s" % error}), 502
        return send_file(
            BytesIO(content),
            mimetype=found.get('mime') or 'application/octet-stream',
            download_name=found.get('name') or ('attachment-%s' % message_id),
            as_attachment=not str(found.get('mime') or '').startswith('image/'),
        )

    @crm_route('/tickets/<int:ticket_id>', methods=('DELETE',))
    def crm_ticket_delete(ticket_id, ctx):
        """Удалить обращение вместе с перепиской и историей.

        Удаление НАСТОЯЩЕЕ, а не флаг «скрыто». Раздел выкатили 17.08.2026, и
        первые три дня в нём копились прогоны на выдуманных ИИН и номерах —
        такие записи не «архивные», их не должно быть ни в списке, ни в поиске
        по ИИН, ни в разбивке по тематикам. Скрытая строка всё это продолжала бы
        засорять, а фильтр «кроме скрытых» пришлось бы дописать в каждый запрос
        раздела.

        Что переживает удаление и почему это правильно:
        * сообщения и события уезжают каскадом (ON DELETE CASCADE в схеме) —
          переписка без обращения смысла не имеет;
        * нить в самой Telegram-группе ОСТАЁТСЯ. Стирать чужую переписку в
          рабочем чате мы не вправе, и бот там не всегда админ; в интерфейсе об
          этом сказано прямо, чтобы удаление не выглядело обещанием, которого
          никто не давал.

        Единственный след — эта запись в логе: crm_ticket_events уезжает вместе
        с обращением, и «кто убрал обращение №14» больше спросить негде.
        """
        with db._get_cursor() as cursor:
            ticket = queries.get_ticket(cursor, ticket_id, ctx['user_id'])
            if not ticket:
                return jsonify({"error": "Обращение не найдено"}), 404
            if not access.can_delete_ticket(ctx, ticket):
                return jsonify({"error": "Удалять обращения может только администратор"}), 403
            # Файлы, которые лежат у нас (обращение ждало проверки и в Telegram
            # не уходило), каскад не сотрёт: в базе от них только ссылка.
            stored = [item['ref'] for item in queries.stored_attachments(cursor, ticket_id)]
            cursor.execute('DELETE FROM crm_tickets WHERE id = %s', (ticket_id,))
        # После коммита и вне курсора: сеть, и стирать файл обращения, которое
        # из-за сбоя осталось в базе, нельзя.
        files.drop(gcs, stored)
        logging.info(
            'crm: обращение №%s удалено (%s, автор %s, тема %r) — %s [id %s]',
            ticket_id, ticket.get('status'), ticket.get('created_by_name') or '—',
            ticket.get('subject'), ctx.get('name') or '—', ctx.get('user_id'),
        )
        return jsonify({"status": "deleted", "id": ticket_id})

    @crm_route('/meta')
    def crm_meta(ctx):
        """Справочники раздела: статусы и приоритеты одним ответом.

        Подписи живут на сервере, чтобы Telegram и интерфейс называли вещи
        одинаково: «Решено» в чате и «Решено» в карточке — это одно слово.
        """
        return jsonify({
            "statuses": [{"code": code, "label": telegram.STATUS_LABELS[code]}
                         for code in schema.TICKET_STATUSES],
            "priorities": [{"code": code, "label": telegram.PRIORITY_LABELS[code]}
                           for code in schema.TICKET_PRIORITIES],
        })

    @crm_route('/export')
    def crm_export(ctx):
        """Обращения за период одним xlsx (владелец, 30.09.2026). Период —
        по дате создания, обе даты включительно; в выгрузку идёт ровно то, что
        зрителю видно в разделе (queries.visibility_sql)."""
        if not access.can_export(ctx):
            return jsonify({"error": "Выгрузка открыта супервайзерам и руководителям",
                            "code": "CRM_FORBIDDEN"}), 403
        date_from, date_to, problem = _period(request.args.get('date_from'),
                                              request.args.get('date_to'))
        if problem:
            return jsonify({"error": problem}), 400
        with db._get_cursor() as cursor:
            items, truncated = queries.export_tickets(cursor, ctx, date_from=date_from,
                                                      date_to=date_to)
        stream = report.build_workbook(items, date_from=date_from, date_to=date_to,
                                       generated_by=ctx.get('name'), truncated=truncated,
                                       text_warning_patch=excel_text_warning)
        logging.info('crm: выгрузка %d обращений за %s..%s — %s', len(items), date_from,
                     date_to, ctx.get('name'))
        return send_file(stream, mimetype=report.XLSX_MIME, as_attachment=True,
                         download_name=report.filename(date_from, date_to))

    return bp


# Больше года одним файлом не выгружаем: столько обращений человек глазами не
# разберёт, а процесс waitress держал бы их все в памяти.
EXPORT_MAX_DAYS = 366


def _period(raw_from, raw_to):
    """Период выгрузки → (с, по, ошибка). Даты ISO; «по» не раньше «с»."""
    try:
        start = date.fromisoformat(str(raw_from or '').strip())
        end = date.fromisoformat(str(raw_to or '').strip())
    except ValueError:
        return None, None, 'Укажите период: дату начала и дату окончания'
    if end < start:
        return None, None, 'Дата окончания раньше даты начала'
    if (end - start).days + 1 > EXPORT_MAX_DAYS:
        return None, None, 'Период длиннее года — выгрузите по частям'
    return start.isoformat(), end.isoformat(), None


def _int_or_none(value):
    if value in (None, '', 'null'):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _bool(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def _int_list(value):
    """Список номеров из тела запроса.

    Приезжает либо массивом (JSON), либо строкой «0,1,2» — при multipart тело
    везёт форма, и списка в ней нет. Разбираем оба вида здесь, чтобы обработчики
    об этом не думали: тот же приём уже применён к answers.
    """
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        if text.startswith('['):
            try:
                value = json.loads(text)
            except (TypeError, ValueError):
                return []
        else:
            value = [part for part in text.replace(' ', '').split(',') if part]
    if not isinstance(value, (list, tuple, set)):
        return []
    result = []
    for item in value:
        try:
            result.append(int(item))
        except (TypeError, ValueError):
            continue
    return result
