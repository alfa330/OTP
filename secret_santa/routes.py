"""HTTP-эндпоинты «Тайного Санты» (Flask Blueprint /api/secret_santa).

Blueprint собирается фабрикой и получает зависимости аргументами —
bot_schedule2 сам подключает этот модуль, обратный импорт был бы циклом.

Соглашения портала: методы включают OPTIONS и первым делом отдаётся preflight,
авторизация — общий require_api_key, ошибка — {"error": "...", "code": "..."}.

ВАЖНО ПРО КОДЫ ОТВЕТОВ. `db._get_cursor()` коммитит всё, что записано до
`return … , 4xx` (откат — только по исключению). Поэтому ошибки сервиса —
исключения (service.SantaError), и ловятся они СНАРУЖИ блока курсора.

Ручки:
    GET  ''                                       экран участника: стадия, сроки, пожелание, пара
    POST /join                                    принять условия (подпись) и отправить пожелание
    POST /draw                                    вытянуть имя (replace — подопечный ушёл)
    GET  /settings                                отделы со сроками и счётчиками (супер-админ, глава)
    GET  /settings/departments/<id>/people        сотрудники отдела и их отметки (без пар)
    PUT  /settings/departments/<id>               включить отдел в игру или выключить (супер-админ)
    PUT  /settings/departments/<id>/schedule      сроки отдела (глава своего, супер-админ любого)
    PUT  /settings/departments/<id>/presets/<uid> кому выпадет имя у сотрудника (руководитель группы, владелец портала, Руслан; ещё не тянувшему)
    PUT  /settings/departments/<id>/pairs/<uid>   поменять подопечного вытянувшему (они же; с начала жеребьёвки)
    PUT  /settings/departments/<id>/people/<uid>/late_join  открыть/закрыть вступление после срока (супер-админ)
    PUT  /settings/departments/<id>/people/<uid>/wish       поменять пожелание участника (руководитель группы, владелец портала, Руслан)
    PUT  /settings/departments/<id>/people/<uid>/gift       «Принёс подарок» — отметить или снять (руководитель группы, владелец портала, Руслан)
    PUT  /settings/departments/<id>/people/<uid>/excluded   убрать из игры этого года или вернуть (руководитель группы, владелец портала, Руслан)
    POST /settings/departments/<id>/no_draw                 игра отдела без жеребьёвки: стереть пары, дальше — список участников (владелец портала, Руслан)
    GET  /settings/departments/<id>/export                  учёт отдела в Excel: все из учёта (руководитель, супер-админ)
    GET  /settings/log                                      журнал изменений (владелец портала и Руслан — всех отделов, руководитель — своей группы)

Участник своё пожелание не правит: ручки для этого у него нет (02.12.2026:
«само пожелание потом не меняется»). Поменять его могут только руководитель группы,
владелец портала и Руслан — в учёте отдела (07–08.12.2026).
"""

import logging
from functools import wraps

from flask import Blueprint, jsonify, request, send_file

from . import access, queries, report, rules, schema, service

log = logging.getLogger(__name__)


def _bad(message, code, status=400):
    return jsonify({"error": message, "code": code}), status


def section_open_for(db, user_id, today=None):
    """Флаг профиля secret_santa_access: то же правило, что у ручек раздела."""
    if user_id is None:
        return False
    try:
        season = rules.season_for(today or queries.today_almaty())
        with db._get_cursor() as cursor:
            if not schema.schema_is_ready(cursor):
                return False
            ctx = queries.load_context(cursor, user_id, season)
        return access.can_open_section(ctx)
    except Exception:  # noqa: BLE001 — вход в портал из-за игры не падает
        log.exception('Тайный Санта: не удалось определить доступ пользователя %s', user_id)
        return False


def build_secret_santa_blueprint(*, db, require_api_key, build_cors_preflight_response,
                                 resolve_requester, avatar_url_for=None, clock=None, rng_factory=None):
    """Собирает Blueprint раздела.

    clock — функция «сейчас по Алматы» (тесты подставляют свою), rng_factory —
    источник случайности жеребьёвки (тесты — с зерном).
    """
    bp = Blueprint('secret_santa', __name__, url_prefix='/api/secret_santa')
    now_fn = clock or queries.now_almaty
    new_rng = rng_factory or service.system_rng

    def santa_route(rule, methods=('GET',), need=None):
        """need: None — участник раздела, 'settings' — шестерёнка (супер-админ или
        глава отдела в игре), 'manage' — включать отделы (супер-админ)."""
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
                    moment = now_fn()
                    season = rules.season_for(moment.date())
                    with db._get_cursor() as cursor:
                        if not schema.schema_is_ready(cursor):
                            return _bad('Раздел ещё разворачивается — попробуйте после перезапуска сервера',
                                        'SANTA_SCHEMA_NOT_READY', 409)
                        ctx = queries.load_context(cursor, requester_id, season)
                    if not ctx:
                        return jsonify({"error": "Пользователь не найден"}), 404
                    if not access.can_open_section(ctx):
                        return _bad('Раздел «Тайный Санта» вам не открыт', 'SANTA_SECTION_CLOSED', 403)
                    if need == 'manage' and not access.can_manage(ctx):
                        return _bad('Отделы игры включает супер-админ', 'SANTA_MANAGE_FORBIDDEN', 403)
                    if need == 'settings' and not access.capabilities(ctx)['can_settings']:
                        return _bad('Настройки игры — у руководителя отдела и супер-админа',
                                    'SANTA_SETTINGS_FORBIDDEN', 403)
                    return handler(*args, ctx=ctx, season=season, today=moment.date(), now=moment, **kwargs)
                except service.SantaError as exc:
                    return _bad(exc.message, exc.code, exc.status)
                except Exception as exc:  # noqa: BLE001
                    log.exception('secret_santa: ошибка в %s', rule)
                    return jsonify({
                        "error": "Внутренняя ошибка раздела «Тайный Санта»",
                        "detail": str(exc)[:200],
                    }), 500

            return wrapper

        return decorator

    def _payload():
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}

    def _screen(cursor, ctx, season, today, now):
        return service.screen(cursor, ctx, season=season, today=today, now=now, avatar_url_for=avatar_url_for)

    @santa_route('')
    def secret_santa_screen(ctx, season, today, now):
        with db._get_cursor() as cursor:
            return jsonify(_screen(cursor, ctx, season, today, now))

    @santa_route('/join', methods=('POST',))
    def secret_santa_join(ctx, season, today, now):
        data = _payload()
        try:
            signature = rules.validate_signature(data.get('signature'))
        except rules.AgreementError as exc:
            return _bad(exc.message, exc.code, 400)
        with db._get_cursor() as cursor:
            service.join(cursor, ctx, season=season, today=today, wish=data.get('wish'), signature_json=signature,
                         now=now)
            return jsonify(_screen(cursor, ctx, season, today, now))

    @santa_route('/draw', methods=('POST',))
    def secret_santa_draw(ctx, season, today, now):
        replace = _payload().get('replace') is True
        with db._get_cursor() as cursor:
            result = service.draw(cursor, ctx, season=season, today=today, replace=replace, rng=new_rng(), now=now)
            payload = _screen(cursor, ctx, season, today, now)
        payload['drawn_now'] = bool(result.get('drawn'))
        return jsonify(payload)

    @santa_route('/settings', need='settings')
    def secret_santa_settings(ctx, season, today, now):
        with db._get_cursor() as cursor:
            return jsonify(service.settings(cursor, ctx, season=season, today=today, now=now))

    @santa_route('/settings/departments/<int:department_id>/people', need='settings')
    def secret_santa_department_people(ctx, season, today, now, department_id):
        with db._get_cursor() as cursor:
            return jsonify(service.department_people(cursor, ctx, season=season, department_id=department_id,
                                                     today=today, now=now))

    # Кому кто попадётся — задаёт глава СЗоВ до дня жеребьёвки (владелец 04.12.2026), а
    # ещё владелец портала и Руслан (04.12 и 08.12.2026).
    # receiver_id: число — подопечный, null — «Случайно». Ответ — учёт отдела заново.
    @santa_route('/settings/departments/<int:department_id>/presets/<int:giver_id>', methods=('PUT',),
                 need='settings')
    def secret_santa_set_preset(ctx, season, today, now, department_id, giver_id):
        data = _payload()
        if 'receiver_id' not in data:
            return _bad('Укажите, кому выпадет имя', 'SANTA_PRESET_INVALID', 400)
        receiver_id = data.get('receiver_id')
        if receiver_id is not None and (isinstance(receiver_id, bool) or not isinstance(receiver_id, int)):
            return _bad('Укажите, кому выпадет имя', 'SANTA_PRESET_INVALID', 400)
        with db._get_cursor() as cursor:
            service.set_preset(cursor, ctx, season=season, today=today, department_id=department_id,
                               giver_id=giver_id, receiver_id=receiver_id, now=now)
            return jsonify(service.department_people(cursor, ctx, season=season, department_id=department_id,
                                                     today=today, now=now))

    # Поменять подопечного тому, кто уже вытянул имя (владелец 08.12.2026: «даже после
    # жеребьёвки можно было поменять людей»): руководитель группы, владелец портала, Руслан.
    # receiver_id — новый подопечный; уже у другого Санты — меняются подопечными. Ответ —
    # учёт отдела заново и changed: кто кому теперь дарит.
    @santa_route('/settings/departments/<int:department_id>/pairs/<int:giver_id>', methods=('PUT',),
                 need='settings')
    def secret_santa_change_pair(ctx, season, today, now, department_id, giver_id):
        receiver_id = _payload().get('receiver_id')
        if isinstance(receiver_id, bool) or not isinstance(receiver_id, int):
            return _bad('Укажите, кому дарит подарок', 'SANTA_PAIR_INVALID', 400)
        with db._get_cursor() as cursor:
            changed = service.change_pair(cursor, ctx, season=season, today=today, department_id=department_id,
                                          giver_id=giver_id, receiver_id=receiver_id, now=now)
            payload = service.department_people(cursor, ctx, season=season, department_id=department_id,
                                                today=today, now=now)
            payload['changed'] = [{'giver_id': giver, 'before_id': was, 'after_id': became}
                                  for giver, (was, became) in sorted(changed.items())]
            return jsonify(payload)

    # Вступление после срока — открывает супер-админ (владелец 07.12.2026). open: true —
    # открыть, false — закрыть. Ответ — учёт отдела заново.
    @santa_route('/settings/departments/<int:department_id>/people/<int:user_id>/late_join', methods=('PUT',),
                 need='manage')
    def secret_santa_set_late_join(ctx, season, today, now, department_id, user_id):
        opened = _payload().get('open')
        if not isinstance(opened, bool):
            return _bad('Укажите, открыть ли вступление', 'SANTA_LATE_INVALID', 400)
        with db._get_cursor() as cursor:
            service.set_late_join(cursor, ctx, season=season, today=today, department_id=department_id,
                                  user_id=user_id, opened=opened, now=now)
            return jsonify(service.department_people(cursor, ctx, season=season, department_id=department_id,
                                                     today=today, now=now))

    # Поменять пожелание участника — владелец портала, Руслан и Ару (владелец 07–08.12.2026).
    # Ответ — учёт отдела заново.
    @santa_route('/settings/departments/<int:department_id>/people/<int:user_id>/wish', methods=('PUT',),
                 need='settings')
    def secret_santa_edit_wish(ctx, season, today, now, department_id, user_id):
        with db._get_cursor() as cursor:
            service.edit_wish(cursor, ctx, season=season, department_id=department_id, user_id=user_id,
                              wish=_payload().get('wish'))
            return jsonify(service.department_people(cursor, ctx, season=season, department_id=department_id,
                                                     today=today, now=now))

    # «Принёс подарок» — галочку ставят руководитель СЗоВ, владелец портала и Руслан (владелец 07.12.2026).
    # brought: true — отметить, false — снять. Ответ — только эта строка: {id, gift}.
    @santa_route('/settings/departments/<int:department_id>/people/<int:user_id>/gift', methods=('PUT',),
                 need='settings')
    def secret_santa_mark_gift(ctx, season, today, now, department_id, user_id):
        brought = _payload().get('brought')
        if not isinstance(brought, bool):
            return _bad('Укажите, принёс ли сотрудник подарок', 'SANTA_GIFT_INVALID', 400)
        with db._get_cursor() as cursor:
            return jsonify(service.mark_gift(cursor, ctx, season=season, department_id=department_id,
                                             user_id=user_id, brought=brought))

    # Убрать сотрудника из игры этого года или вернуть — владелец портала и Руслан (владелец 08.12.2026:
    # «чтобы я и Руслан могли удалять некоторых сотрудников»). excluded: true — убрать, false — вернуть.
    # Ответ — учёт отдела заново.
    @santa_route('/settings/departments/<int:department_id>/people/<int:user_id>/excluded', methods=('PUT',),
                 need='settings')
    def secret_santa_set_excluded(ctx, season, today, now, department_id, user_id):
        excluded = _payload().get('excluded')
        if not isinstance(excluded, bool):
            return _bad('Укажите, убрать ли сотрудника из игры', 'SANTA_EXCLUDE_INVALID', 400)
        with db._get_cursor() as cursor:
            service.set_excluded(cursor, ctx, season=season, today=today, department_id=department_id,
                                 user_id=user_id, excluded=excluded, now=now)
            return jsonify(service.department_people(cursor, ctx, season=season, department_id=department_id,
                                                     today=today, now=now))

    # Журнал изменений (владелец 08.12.2026): ?department_id= — один отдел, ?kind=leaders|players —
    # действия ведущих или участников, ?before=<id> — следующая страница.
    @santa_route('/settings/departments/<int:department_id>/no_draw', methods=('POST',), need='settings')
    def secret_santa_stop_draw(ctx, season, today, now, department_id):
        # Владелец 09.12.2026 (СЗоВ): «сделай так чтобы сейчас у всех сбросились выборы
        # тайной санты»; сброс — «один раз сейчас», кнопки на экране нет.
        with db._get_cursor() as cursor:
            summary = service.stop_draw(cursor, ctx, season=season, department_id=department_id)
        return jsonify(summary)

    @santa_route('/settings/log', need='settings')
    def secret_santa_log(ctx, season, today, now):
        args = request.args
        try:
            department_id = int(args['department_id']) if args.get('department_id') else None
            before = int(args['before']) if args.get('before') else None
        except ValueError:
            return _bad('Неверный фильтр журнала', 'SANTA_LOG_INVALID', 400)
        kind = args.get('kind') or 'all'
        if kind not in service.LOG_KINDS:
            return _bad('Неверный фильтр журнала', 'SANTA_LOG_INVALID', 400)
        with db._get_cursor() as cursor:
            return jsonify(service.change_log(cursor, ctx, season=season, department_id=department_id, kind=kind,
                                              before=before))

    # Учёт СЗоВ в Excel — все из учёта, вступили они или нет (владелец 07.12.2026: «кнопку выгрузки для сзов»,
    # затем «чтобы в выгрузке были все вне зависимости участвует он или нет»).
    @santa_route('/settings/departments/<int:department_id>/export', need='settings')
    def secret_santa_export(ctx, season, today, now, department_id):
        with db._get_cursor() as cursor:
            data = service.export_people(cursor, ctx, season=season, department_id=department_id)
        workbook = report.build_workbook(data['people'], no_draw=data.get('no_draw', False))
        log.info('Тайный Санта: выгрузка учёта отдела %s (%d в учёте), собрал %s',
                 department_id, len(data['people']), ctx.get('user_id'))
        return send_file(workbook, mimetype=report.XLSX_MIME, as_attachment=True,
                         download_name=report.report_filename(season, data['department']['name'], today))

    # Подписанные условия сотрудника — контроль игры: супер-админ и глава группы (03.12.2026).
    @santa_route('/settings/departments/<int:department_id>/people/<int:user_id>/agreement', need='settings')
    def secret_santa_member_agreement(ctx, season, today, now, department_id, user_id):
        with db._get_cursor() as cursor:
            return jsonify(service.member_agreement(cursor, ctx, season=season, department_id=department_id,
                                                    user_id=user_id))

    @santa_route('/settings/departments/<int:department_id>', methods=('PUT',), need='manage')
    def secret_santa_set_department(ctx, season, today, now, department_id):
        enabled = _payload().get('enabled')
        if not isinstance(enabled, bool):
            return _bad('Укажите, участвует ли отдел', 'SANTA_ENABLED_REQUIRED', 400)
        with db._get_cursor() as cursor:
            service.set_department(cursor, ctx, season=season, department_id=department_id, enabled=enabled)
            return jsonify(service.settings(cursor, ctx, season=season, today=today, now=now))

    @santa_route('/settings/departments/<int:department_id>/schedule', methods=('PUT',), need='settings')
    def secret_santa_set_schedule(ctx, season, today, now, department_id):
        with db._get_cursor() as cursor:
            service.set_schedule(cursor, ctx, season=season, today=today, department_id=department_id,
                                 raw=_payload(), now=now)
            return jsonify(service.settings(cursor, ctx, season=season, today=today, now=now))

    return bp
