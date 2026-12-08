# -*- coding: utf-8 -*-
"""Ручки «Процессов»: /api/task_flows. Пускает тот же гард, что раздел «Задачи»
(_task_route_guard) — с той же ролью в разделе (g.effective_task_role)."""

import logging

from flask import Blueprint, g, jsonify, request

from database import db

from . import rules, service

log = logging.getLogger(__name__)

_CONFLICT_CODES = {'FLOW_REVISION_CONFLICT', 'FLOW_RUN_CLOSED', 'FLOW_STEP_NOT_BLOCKED', 'FLOW_STEP_LOCKED'}


def _error_response(error):
    code = str(error)
    message = rules.error_message(code) or 'Не удалось выполнить действие'
    if isinstance(error, LookupError):
        status = 404
    elif isinstance(error, PermissionError):
        status = 403
    elif code in _CONFLICT_CODES:
        status = 409
    else:
        status = 400
    return jsonify({'error': message, 'code': code}), status


def build_task_flows_blueprint(*, require_api_key, _task_route_guard):
    bp = Blueprint('task_flows', __name__, url_prefix='/api')

    def _viewer():
        requester_id, requester, guard_response, guard_status = _task_route_guard()
        if guard_response is not None:
            return None, (guard_response, guard_status)
        role = getattr(g, 'effective_task_role', requester[3])
        return service.load_viewer(db, requester_id, role), None

    def _task_visible(viewer, task_id):
        """Видит ли смотрящий саму задачу — по правилам раздела (участник, доска, наблюдатель)."""
        with db._get_cursor() as cursor:
            cursor.execute("SELECT created_by, requested_by_id FROM tasks WHERE id = %s", (int(task_id),))
            row = cursor.fetchone()
            if not row:
                return False
            scope = db._task_assignee_scope_tx(cursor, task_id)
            if db._task_visible_for_requester(viewer.role, viewer.user_id, row[0], scope, row[1]):
                return True
            return db._task_observable_tx(cursor, viewer.role, viewer.user_id, task_id, row[0])

    def _run(handler):
        viewer, failure = _viewer()
        if failure is not None:
            return failure
        try:
            return handler(viewer)
        except (LookupError, PermissionError, ValueError) as error:
            return _error_response(error)
        except Exception:  # noqa: BLE001
            log.exception("Процессы: ручка %s упала", request.path)
            return jsonify({'error': 'Внутренняя ошибка — попробуйте ещё раз'}), 500

    @bp.route('/task_flows', methods=['GET', 'OPTIONS'])
    @require_api_key
    def task_flows_overview():
        status = (request.args.get('status') or rules.RUN_ACTIVE).strip().lower()
        return _run(lambda viewer: (jsonify(service.overview(db, viewer, status=status)), 200))

    @bp.route('/task_flows/options', methods=['GET', 'OPTIONS'])
    @require_api_key
    def task_flows_options():
        return _run(lambda viewer: (jsonify(service.editor_options(db, viewer)), 200))

    @bp.route('/task_flows/templates', methods=['POST', 'OPTIONS'])
    @require_api_key
    def task_flows_create_template():
        payload = request.get_json(silent=True) or {}
        return _run(lambda viewer: (jsonify(service.save_template(db, viewer, payload)), 201))

    @bp.route('/task_flows/templates/<int:template_id>', methods=['PUT', 'OPTIONS'])
    @require_api_key
    def task_flows_update_template(template_id):
        payload = request.get_json(silent=True) or {}
        return _run(lambda viewer: (jsonify(service.save_template(db, viewer, payload, template_id)), 200))

    @bp.route('/task_flows/templates/<int:template_id>/archive', methods=['POST', 'OPTIONS'])
    @require_api_key
    def task_flows_archive_template(template_id):
        payload = request.get_json(silent=True) or {}
        archived = bool(payload.get('archived', True))
        return _run(lambda viewer: (jsonify(service.archive_template(db, viewer, template_id, archived)), 200))

    @bp.route('/task_flows/runs', methods=['POST', 'OPTIONS'])
    @require_api_key
    def task_flows_launch():
        payload = request.get_json(silent=True) or {}

        def handler(viewer):
            try:
                template_id = int(payload.get('template_id') or 0)
            except (TypeError, ValueError):
                template_id = 0
            run_id = service.launch(db, viewer, template_id, payload.get('title'), payload.get('values'))
            return jsonify(service.run_detail(db, viewer, run_id)), 201

        return _run(handler)

    @bp.route('/task_flows/runs/<int:run_id>', methods=['GET', 'OPTIONS'])
    @require_api_key
    def task_flows_run(run_id):
        return _run(lambda viewer: (jsonify(service.run_detail(db, viewer, run_id)), 200))

    @bp.route('/task_flows/runs/<int:run_id>/cancel', methods=['POST', 'OPTIONS'])
    @require_api_key
    def task_flows_cancel(run_id):
        def handler(viewer):
            service.cancel_run(db, viewer, run_id)
            return jsonify(service.run_detail(db, viewer, run_id)), 200

        return _run(handler)

    @bp.route('/task_flows/runs/<int:run_id>/steps/<int:step_id>/retry', methods=['POST', 'OPTIONS'])
    @require_api_key
    def task_flows_retry(run_id, step_id):
        def handler(viewer):
            service.retry_step(db, viewer, run_id, step_id)
            return jsonify(service.run_detail(db, viewer, run_id)), 200

        return _run(handler)

    @bp.route('/task_flows/tasks/<int:task_id>', methods=['GET', 'OPTIONS'])
    @require_api_key
    def task_flows_task_block(task_id):
        def handler(viewer):
            block = service.task_block(db, viewer, task_id, _task_visible(viewer, task_id))
            if block is None:
                return jsonify({'error': rules.error_message('FLOW_STEP_NOT_FOUND'),
                                'code': 'FLOW_STEP_NOT_FOUND'}), 404
            return jsonify(block), 200

        return _run(handler)

    @bp.route('/task_flows/steps/<int:step_id>', methods=['PATCH', 'OPTIONS'])
    @require_api_key
    def task_flows_update_step(step_id):
        payload = request.get_json(silent=True) or {}

        def handler(viewer):
            service.update_step(db, viewer, step_id, checks=payload.get('checks'), values=payload.get('values'))
            with db._get_cursor() as cursor:
                cursor.execute("SELECT task_id FROM task_flow_run_steps WHERE id = %s", (int(step_id),))
                task_id = cursor.fetchone()[0]
            return jsonify(service.task_block(db, viewer, task_id, True)), 200

        return _run(handler)

    @bp.route('/task_flows/steps/<int:step_id>/secrets', methods=['GET', 'OPTIONS'])
    @require_api_key
    def task_flows_secrets(step_id):
        def handler(viewer):
            response = jsonify({'secrets': service.reveal_secrets(db, viewer, step_id)})
            # Пароль не должен оседать ни в чьём кеше.
            response.headers['Cache-Control'] = 'no-store'
            return response, 200

        return _run(handler)

    return bp
