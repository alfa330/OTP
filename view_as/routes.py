"""Ручки режима «Посмотреть как». Устройство — __init__.py, правила сеанса — scope.py.

    POST /api/admin/view_as {user_id}       суперадмин из обычного входа: одноразовый код ссылки на вкладку
    POST /api/auth/view_as/exchange {code}  вкладка просмотра: код → сеанс сотрудника (без авторизации)
    POST /api/auth/view_as/end              вкладка просмотра: закрыть свой сеанс

Сессию с токенами выдаёт монолит (issue_session в bot_schedule2.py), как у окна «Чатов ОП» в CRM и у MCP
«Видеоролики»: токены, хеш и куки живут там.
"""
import hashlib
import logging
import re
import secrets

from flask import Blueprint, g, jsonify, request

from . import schema, scope

log = logging.getLogger(__name__)

DISMISSED = ('fired', 'dismissal')
CODE_RE = re.compile(r'^[A-Za-z0-9_-]{32,100}$')
LINK_GONE = 'Ссылка просмотра недействительна или уже открыта — откройте просмотр заново в «Сессиях»'


def code_hash(code):
    return hashlib.sha256(str(code or '').encode('utf-8')).hexdigest()


def _status(user):
    return str(user[11] or '').strip().lower() if user and len(user) > 11 else ''


def admin_refusal(admin, is_super_admin_role):
    """Текст отказа тому, кто хочет смотреть, или None: смотреть может только действующий суперадмин."""
    if not admin or not is_super_admin_role(admin[3]) or _status(admin) in DISMISSED:
        return 'Смотреть портал глазами сотрудника может только суперадмин'
    return None


def target_refusal(admin, target, is_super_admin_role):
    """(текст, код) — почему портал этого человека не открыть, или None."""
    if not target:
        return 'Сотрудник не найден', 404
    if _status(target) in DISMISSED:
        return 'Сотрудник уволен — его портала больше нет', 400
    if int(target[0]) == int(admin[0]):
        return 'Свой портал вы и так видите', 400
    if is_super_admin_role(target[3]):
        return 'Суперадмин видит всё — смотреть его глазами незачем', 400
    return None


def build_view_as_blueprint(*, db, require_api_key, preflight, load_user, is_super_admin_role,
                            issue_session, client_ip):
    """load_user(id) → кортеж учётки (как db.get_user); is_super_admin_role(role) → bool;
    issue_session(admin, target) → (session_id, ответ Flask с токенами сеанса просмотра)."""
    bp = Blueprint('view_as', __name__, url_prefix='/api')

    def fail(message, status, code):
        return jsonify({'error': message, 'code': code}), status

    def body():
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}

    def guarded(handler):
        """Предзапрос, схема, ошибки — общий каркас ручки."""
        def wrapper(*args, **kwargs):
            if request.method == 'OPTIONS':
                return preflight()
            if not schema.ensure_schema(db):
                return fail('Режим просмотра временно недоступен', 503, 'VIEW_AS_UNAVAILABLE')
            try:
                return handler(*args, **kwargs)
            except Exception:  # noqa: BLE001
                log.exception('«Посмотреть как»: ошибка в %s', request.path)
                return fail('Внутренняя ошибка режима просмотра', 500, 'VIEW_AS_INTERNAL')
        wrapper.__name__ = handler.__name__
        return wrapper

    @bp.route('/admin/view_as', methods=['POST', 'OPTIONS'])
    @require_api_key
    @guarded
    def start_view_as():
        # Только из обычного входа в портал: не из сеанса просмотра, не из окна CRM и не из MCP.
        if getattr(g, 'auth_scope', None):
            return fail('Это делается только в самом портале', 403, 'VIEW_AS_SCOPE')
        admin = load_user(int(g.user_id))
        refusal = admin_refusal(admin, is_super_admin_role)
        if refusal:
            return fail(refusal, 403, 'VIEW_AS_FORBIDDEN')
        try:
            target_id = int(body().get('user_id'))
        except (TypeError, ValueError):
            return fail('Не указан сотрудник', 400, 'VIEW_AS_TARGET')
        target = load_user(target_id)
        refused = target_refusal(admin, target, is_super_admin_role)
        if refused:
            return fail(refused[0], refused[1], 'VIEW_AS_TARGET')
        code = secrets.token_urlsafe(32)
        with db._get_cursor() as cursor:
            cursor.execute(
                "INSERT INTO view_as_sessions (code_hash, admin_id, target_id, client_ip, launch_expires_at) "
                "VALUES (%s, %s, %s, %s, NOW() + make_interval(secs => %s))",
                (code_hash(code), int(admin[0]), int(target[0]), client_ip(), scope.LAUNCH_SECONDS))
        log.info('«Посмотреть как»: суперадмин %s берёт ссылку на портал %s', admin[0], target[0])
        return jsonify({'code': code, 'expires_in': scope.LAUNCH_SECONDS,
                        'user': {'id': int(target[0]), 'name': target[2]}})

    @bp.route('/auth/view_as/exchange', methods=['POST', 'OPTIONS'])
    @guarded
    def exchange_view_as():
        code = str(body().get('code') or '').strip()
        if not CODE_RE.match(code):
            return fail(LINK_GONE, 410, 'VIEW_AS_LINK')
        with db._get_cursor() as cursor:
            # Одноразовость — одним UPDATE: второй обмен того же кода строку уже не найдёт.
            cursor.execute(
                "UPDATE view_as_sessions SET launched_at = NOW() "
                "WHERE code_hash = %s AND launched_at IS NULL AND launch_expires_at > NOW() "
                "RETURNING id, admin_id, target_id",
                (code_hash(code),))
            row = cursor.fetchone()
        if not row:
            return fail(LINK_GONE, 410, 'VIEW_AS_LINK')
        record_id, admin_id, target_id = row
        admin = load_user(int(admin_id))
        target = load_user(int(target_id))
        # За две минуты ссылки суперадмина могли разжаловать, а сотрудника уволить — проверка ещё раз.
        refusal = admin_refusal(admin, is_super_admin_role)
        if refusal:
            return fail(refusal, 403, 'VIEW_AS_FORBIDDEN')
        refused = target_refusal(admin, target, is_super_admin_role)
        if refused:
            return fail(refused[0], refused[1], 'VIEW_AS_TARGET')
        session_id, response = issue_session(admin, target)
        with db._get_cursor() as cursor:
            cursor.execute("UPDATE view_as_sessions SET session_id = %s::uuid WHERE id = %s",
                           (session_id, record_id))
        log.info('«Посмотреть как»: суперадмин %s открыл портал %s (сессия %s)', admin[0], target[0], session_id)
        return response

    @bp.route('/auth/view_as/end', methods=['POST', 'OPTIONS'])
    @require_api_key
    @guarded
    def end_view_as():
        if getattr(g, 'auth_scope', None) != scope.SCOPE:
            return fail('Это не сеанс просмотра', 400, 'VIEW_AS_SCOPE')
        session_id = str(getattr(g, 'auth_session_id', '') or '')
        db.revoke_user_session(session_id=session_id, user_id=int(g.user_id))
        with db._get_cursor() as cursor:
            cursor.execute("UPDATE view_as_sessions SET ended_at = NOW() "
                           "WHERE session_id = %s::uuid AND ended_at IS NULL", (session_id,))
        return jsonify({'status': 'ended'})

    return bp
