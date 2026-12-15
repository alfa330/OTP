"""«Итоги года»: GET /api/year_review — итоги того, кто спрашивает; GET /api/year_review/music — музыка историй.

Параметры итогов: year (по умолчанию — год открытого сезона, вне сезона — прошлый);
operator_id — чужие итоги, только PREVIEW_ROLES — суперадмины (посмотреть перед показом).
Свои итоги — только тем, кому положены (audience.py: СВ СЗоВ и ОП и операторы их групп), в открытый сезон, когда
админ включил показ и не скрыл итоги этому человеку; иначе 404 YEAR_REVIEW_NOT_AVAILABLE — баннера нет.
«Кому показываются» (только суперадмины, 15.12.2026): GET /api/year_review/audience — список по правилу, показ и скрытые;
POST /api/year_review/audience/settings {"enabled"} — показ сезона; POST /api/year_review/audience/<id> {"show"} —
человек из правила скрыт/возвращён, не из правила — включён вручную или убран ({"hidden"} — прежний вид, только правило);
GET /api/year_review/audience/lookup?q= — люди не из правила по части ФИО с причиной (владелец 15.12.2026).
Музыка — фрагмент трека за авторизацией портала (music_loader: файл стенда или объект бакета);
в репозитории трека нет — музыка чужая, а репозиторий открытый. Кладёт её админ во вкладке: POST /api/year_review/music
(файл m4a или mp3, music_saver) — владелец 15.12.2026: «нужно добавить музыку».
Соглашения портала: OPTIONS отдаёт preflight, авторизация — require_api_key,
ошибка — {"error": "...", "code": "..."}. Ручки только читают.
"""
import io
import logging
import threading
import time

from flask import Blueprint, jsonify, request, send_file

from . import queries, rules, service

log = logging.getLogger(__name__)


def _bad(message, code, status=400):
    return jsonify({'error': message, 'code': code}), status


# Нет музыки — повторная проверка не раньше чем через столько секунд (файл могут положить в бакет без перезапуска).
MUSIC_MISS_TTL_SECONDS = 10 * 60
# Загрузка музыки админом (Ивенты → Итоги года, владелец 15.12.2026: «нужно добавить музыку»): фрагмент трека — пара
# мегабайт; больше — значит, прислали целый альбом или видео.
MUSIC_MIN_BYTES = 16 * 1024
MUSIC_MAX_BYTES = 12 * 1024 * 1024


def music_type(data):
    """Тип звука по первым байтам: 'audio/mp4' (m4a — контейнер MP4, «ftyp» с 4-го байта), 'audio/mpeg' (mp3 — тег ID3
    или кадр MPEG) или None — не звук, который играют браузеры."""
    head = bytes(data[:12] or b'')
    if len(head) >= 8 and head[4:8] == b'ftyp':
        return 'audio/mp4'
    if head[:3] == b'ID3' or (len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        return 'audio/mpeg'
    return None


def build_year_review_blueprint(*, db, require_api_key, build_cors_preflight_response, resolve_requester,
                                quality_loader=None, music_loader=None, music_saver=None, today=None, clock=time.monotonic):
    """quality_loader(start, end) — оценки журнала по операторам (db.get_average_scores_for_period);
    music_loader() — байты фрагмента трека или None; music_saver(байты, тип) — положить фрагмент туда же (файл стенда
    или объект бакета); today — «сегодня по Алматы» (тесты подставляют свою дату)."""
    bp = Blueprint('year_review', __name__, url_prefix='/api/year_review')
    today_fn = today or service.today_almaty
    music_state = {'data': None, 'checked_at': None}
    music_lock = threading.Lock()

    def _music():
        with music_lock:
            if music_state['data'] is not None:
                return music_state['data']
            checked_at = music_state['checked_at']
            if checked_at is not None and clock() - checked_at < MUSIC_MISS_TTL_SECONDS:
                return None
        data = None
        if music_loader is not None:
            try:
                data = music_loader() or None
            except Exception:  # noqa: BLE001
                log.exception('year_review: музыка не загрузилась')
        with music_lock:
            music_state['data'] = data
            music_state['checked_at'] = clock()
        return data

    @bp.route('', methods=['GET', 'OPTIONS'])
    @require_api_key
    def year_review_screen():
        if request.method == 'OPTIONS':
            return build_cors_preflight_response()
        try:
            requester_id, _requester, error = resolve_requester()
            if error:
                message, status = error
                return jsonify({'error': message}), status
            current = today_fn()
            year = rules.parse_year(request.args.get('year'), current)
            if year is None:
                return _bad('Итоги есть с {} года по текущий'.format(rules.FIRST_YEAR), 'YEAR_REVIEW_BAD_YEAR')
            target_id = int(requester_id)
            raw_target = request.args.get('operator_id')
            if raw_target not in (None, ''):
                try:
                    wanted = int(raw_target)
                except (TypeError, ValueError):
                    return _bad('operator_id — число', 'YEAR_REVIEW_BAD_OPERATOR')
                if wanted != target_id:
                    if not _is_admin(target_id):
                        return _bad('Чужие итоги смотрят только суперадмины', 'YEAR_REVIEW_FORBIDDEN', 403)
                    target_id = wanted
            if target_id == int(requester_id):
                entry, refusal = service.availability(db, target_id, current)
                if refusal:
                    return _bad('Итогов года для вас нет', 'YEAR_REVIEW_NOT_AVAILABLE', 404)
            else:
                with db._get_cursor() as cursor:
                    entry = service.audience_entry(cursor, target_id, current)
            review = service.build_review(db, person_id=target_id, year=year, today=current,
                                          quality_loader=quality_loader,
                                          department=entry['department'] if entry else None)
            review['season_year'] = rules.season_year(current)
            review['preview'] = target_id != int(requester_id)
            return jsonify(review)
        except service.YearReviewError as exc:
            return _bad(exc.message, exc.code, exc.status)
        except Exception as exc:  # noqa: BLE001
            log.exception('year_review: ошибка ручки')
            return jsonify({'error': 'Не удалось собрать итоги года', 'detail': str(exc)[:200]}), 500

    def _is_admin(user_id):
        with db._get_cursor() as cursor:
            me = queries.load_person(cursor, user_id)
        return bool(me) and me['role'] in rules.PREVIEW_ROLES

    def _admin_requester():
        """(id админа, None) или (None, ответ с ошибкой)."""
        requester_id, _requester, error = resolve_requester()
        if error:
            message, status = error
            return None, (jsonify({'error': message}), status)
        if not _is_admin(int(requester_id)):
            return None, _bad('Настройки итогов года — только суперадминам', 'YEAR_REVIEW_FORBIDDEN', 403)
        return int(requester_id), None

    @bp.route('/audience', methods=['GET', 'OPTIONS'])
    @require_api_key
    def year_review_audience():
        if request.method == 'OPTIONS':
            return build_cors_preflight_response()
        try:
            _admin_id, refusal = _admin_requester()
            if refusal:
                return refusal
            listing = service.load_audience(db, today_fn())
            listing['music'] = bool(_music())
            return jsonify(listing)
        except Exception as exc:  # noqa: BLE001
            log.exception('year_review: список «Кому показываются»')
            return jsonify({'error': 'Не удалось собрать список', 'detail': str(exc)[:200]}), 500

    @bp.route('/audience/settings', methods=['POST', 'OPTIONS'])
    @require_api_key
    def year_review_audience_settings():
        if request.method == 'OPTIONS':
            return build_cors_preflight_response()
        admin_id, refusal = _admin_requester()
        if refusal:
            return refusal
        enabled = (request.get_json(silent=True) or {}).get('enabled')
        if not isinstance(enabled, bool):
            return _bad('enabled — true или false', 'YEAR_REVIEW_BAD_ENABLED')
        current = today_fn()
        year = rules.season_year(current) or rules.default_year(current)
        with db._get_cursor() as cursor:
            queries.save_enabled(cursor, year, enabled, admin_id)
        log.info('year_review: показ %s сезона %s — админ %s', 'включён' if enabled else 'выключен', year, admin_id)
        return jsonify({'year': year, 'enabled': enabled})

    @bp.route('/audience/<int:user_id>', methods=['POST', 'OPTIONS'])
    @require_api_key
    def year_review_audience_person(user_id):
        if request.method == 'OPTIONS':
            return build_cors_preflight_response()
        admin_id, refusal = _admin_requester()
        if refusal:
            return refusal
        body = request.get_json(silent=True) or {}
        show = body.get('show')
        hidden = body.get('hidden')
        if not isinstance(show, bool) and not isinstance(hidden, bool):
            return _bad('show — true или false', 'YEAR_REVIEW_BAD_HIDDEN')
        current = today_fn()
        year = rules.season_year(current) or rules.default_year(current)
        with db._get_cursor() as cursor:
            if not queries.load_person(cursor, user_id):
                return _bad('Сотрудник не найден', 'YEAR_REVIEW_NOT_FOUND', 404)
            if not isinstance(show, bool):
                # Прежний вид запроса (фронт до 15.12): только скрыть/вернуть человека из правила.
                queries.save_hidden(cursor, year, user_id, hidden, admin_id)
                return jsonify({'year': year, 'id': user_id, 'hidden': hidden})
        return jsonify(service.set_person_show(db, current, user_id, show, admin_id))

    @bp.route('/audience/lookup', methods=['GET', 'OPTIONS'])
    @require_api_key
    def year_review_audience_lookup():
        if request.method == 'OPTIONS':
            return build_cors_preflight_response()
        try:
            _admin_id, refusal = _admin_requester()
            if refusal:
                return refusal
            query = str(request.args.get('q') or '')[:80]
            return jsonify({'people': service.lookup(db, today_fn(), query)})
        except Exception as exc:  # noqa: BLE001
            log.exception('year_review: поиск во вкладке «Итоги года»')
            return jsonify({'error': 'Не удалось найти сотрудника', 'detail': str(exc)[:200]}), 500

    @bp.route('/music', methods=['GET', 'POST', 'OPTIONS'])
    @require_api_key
    def year_review_music():
        if request.method == 'OPTIONS':
            return build_cors_preflight_response()
        if request.method == 'POST':
            return _upload_music()
        _requester_id, _requester, error = resolve_requester()
        if error:
            message, status = error
            return jsonify({'error': message}), status
        data = _music()
        if not data:
            return _bad('Музыки для итогов нет', 'YEAR_REVIEW_NO_MUSIC', 404)
        kind = music_type(data) or 'audio/mp4'
        name = 'year-review.mp3' if kind == 'audio/mpeg' else 'year-review.m4a'
        response = send_file(io.BytesIO(data), mimetype=kind, download_name=name, conditional=False)
        response.headers['Cache-Control'] = 'private, max-age=86400'
        return response

    def _upload_music():
        """Админ кладёт фрагмент трека (m4a или mp3): сервер пишет его в своё хранилище (music_saver) и сразу отдаёт
        новым открывшим истории. Другие процессы найдут файл после MUSIC_MISS_TTL_SECONDS — так же, как положенный в
        бакет руками."""
        admin_id, refusal = _admin_requester()
        if refusal:
            return refusal
        upload = request.files.get('file')
        data = upload.read(MUSIC_MAX_BYTES + 1) if upload else b''
        if len(data) > MUSIC_MAX_BYTES:
            return _bad('Файл больше 12 МБ — нужен фрагмент трека, а не целый альбом', 'YEAR_REVIEW_MUSIC_TOO_BIG', 413)
        if len(data) < MUSIC_MIN_BYTES:
            return _bad('Пришёл пустой или слишком короткий файл', 'YEAR_REVIEW_MUSIC_EMPTY')
        kind = music_type(data)
        if not kind:
            return _bad('Нужен звук в m4a или mp3', 'YEAR_REVIEW_MUSIC_TYPE')
        if music_saver is None:
            return _bad('Хранилище для музыки не настроено', 'YEAR_REVIEW_MUSIC_NO_STORAGE', 503)
        try:
            music_saver(data, kind)
        except Exception:  # noqa: BLE001
            log.exception('year_review: музыку не удалось сохранить')
            return _bad('Не удалось сохранить музыку — попробуйте ещё раз', 'YEAR_REVIEW_MUSIC_SAVE_FAILED', 500)
        with music_lock:
            music_state['data'] = data
            music_state['checked_at'] = clock()
        log.info('year_review: музыка загружена админом %s (%s байт, %s)', admin_id, len(data), kind)
        return jsonify({'music': True, 'size': len(data), 'type': kind})

    return bp
