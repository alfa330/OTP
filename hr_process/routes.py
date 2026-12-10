"""Ручки HR-процесса внутри Blueprint «Воронки найма» (/api/hiring/...).

Заявки на найм живут во вкладке «Заявки» воронки: вход, контекст человека и общая обёртка — те же, что
у остальных ручек раздела (hiring/routes.py: hiring_route). Здесь только разбор запроса и ответ; что можно —
access.py, какие данные годятся — rules.py, SQL — queries.py, порядок шагов — service.py.

    GET    /requests/meta                      справочники вкладки: отделы, должности, компании, договоры, SLA
    GET    /requests/people                    сотрудники для выбора (наблюдатели, руководитель)
    GET    /requests?group=&department_id=&q=  заявки и счётчики плиток (waiting/draft/approval/work/done)
    POST   /requests                           новая заявка на рост (черновик; submit=true — сразу отправить)
    GET    /requests/<id>                      карточка: поля, шаги согласования, план, FTE, журнал
    PUT    /requests/<id>                      правка черновика (submit=true — сохранить и отправить)
    POST   /requests/<id>/submit               отправить на согласование
    POST   /requests/<id>/monitoring           мониторинг ЗП: файл + диапазон (multipart: payload, file)
    POST   /requests/<id>/monitoring/assign    другой ответственный за мониторинг ЗП (HR): {user_id}
    GET    /requests/employees?request_id=&q=&variant=  сотрудники по первым буквам ФИО — тому, кто вправе закрыть FTE заявки
    POST   /requests/<id>/internal             FTE закрыта внутренним ресурсом / бывшим сотрудником (ФТ-47)
    POST   /requests/<id>/internal/<cid>/cancel  отменить ошибочное закрытие (HR, с причиной)
    POST   /requests/<id>/decision             решение согласующего: approve / return / reject + comment
    POST   /requests/<id>/cancel               отменить с причиной
    GET    /requests/<id>/files/<file_id>      файл заявки (итоговый файл мониторинга)
    GET    /requests/settings                  маршрут согласования, согласующие, SLA, срок мониторинга
    PUT    /requests/settings                  сохранить их
    GET    /requests/positions                 должности (вакансии воронки) со всеми полями ФТ-2
    POST   /requests/positions                 новая должность
    PUT    /requests/positions/<id>            правка должности
    GET    /requests/directories               справочники ТЗ 3.1: типы договоров, сроки и причины увольнения (HR)
    POST|PUT /requests/directories/contract_types[/<code>]   тип договора
    POST|PUT /requests/directories/offboarding[/<id>]         шаг увольнения: исполнитель, срок, договоры
    POST|PUT /requests/directories/reasons[/<id>]             причина увольнения и инициатор
    GET    /requests/portraits                 шаблоны портретов, которые ведёт человек (HR — все, глава — своих отделов)
    PUT    /requests/positions/<id>/portrait   шаблон портрета должности (глава отдела должности или HR)
    GET    /plans/<id>/card                    месячная задача: план, структура, факт, заявки, переходы
    POST   /plans/<id>/status                  статус месячной задачи (рекрутер — ход подбора, HR — пауза/отмена)
    POST   /plans/<id>/subtasks                подзадача месячной задачи (ФТ-8): вид, название, срок, исполнитель
    PATCH  /plans/<id>/subtasks/<sid>          выполнена / вернуть / отменить, срок, исполнитель, название
"""

import json
from functools import wraps
from io import BytesIO
from urllib.parse import quote

from flask import jsonify, request, send_file

from . import queries
from .rules import HrpError

MAX_UPLOAD_BYTES = 20 * 1024 * 1024


def _bad(exc):
    body = {'error': exc.message, 'code': exc.code}
    if exc.fields:
        body['fields'] = exc.fields
    if exc.extra:
        body.update(queries.plain(exc.extra))
    return jsonify(body), exc.status


def _ok(payload, status=200):
    return jsonify(queries.plain(payload)), status


def _body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _int_arg(name):
    value = request.args.get(name)
    if value in (None, ''):
        return None
    try:
        return int(value)
    except ValueError as exc:
        raise HrpError('Неверное значение: %s' % name) from exc


def _flag(value):
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on') if value is not None else False


def register_routes(route, *, hr_service):
    """Подключить ручки к Blueprint воронки. route — hiring_route (вход в раздел, контекст)."""

    def guarded(handler):
        @wraps(handler)
        def wrapper(*args, **kwargs):
            try:
                return handler(*args, **kwargs)
            except HrpError as exc:
                return _bad(exc)
        return wrapper

    @route('/requests/meta')
    @guarded
    def hrp_meta(ctx):
        return _ok(hr_service.meta(ctx))

    @route('/requests/people')
    @guarded
    def hrp_people(ctx):
        return _ok({'items': hr_service.people(ctx)})

    @route('/requests')
    @guarded
    def hrp_list(ctx):
        return _ok(hr_service.list(ctx, group=request.args.get('group') or None,
                                   department_id=_int_arg('department_id'),
                                   search=(request.args.get('q') or '').strip()[:80] or None))

    @route('/requests', methods=('POST',))
    @guarded
    def hrp_create(ctx):
        body = _body()
        return _ok(hr_service.create(ctx, body, submit=_flag(body.get('submit'))), 201)

    @route('/requests/<int:request_id>')
    @guarded
    def hrp_card(request_id, ctx):
        return _ok(hr_service.card(ctx, request_id))

    @route('/requests/<int:request_id>', methods=('PUT',))
    @guarded
    def hrp_save(request_id, ctx):
        body = _body()
        return _ok(hr_service.save(ctx, request_id, body, submit=_flag(body.get('submit'))))

    @route('/requests/<int:request_id>/submit', methods=('POST',))
    @guarded
    def hrp_submit(request_id, ctx):
        return _ok(hr_service.submit(ctx, request_id))

    @route('/requests/<int:request_id>/monitoring', methods=('POST',))
    @guarded
    def hrp_monitoring(request_id, ctx):
        if request.content_length and request.content_length > MAX_UPLOAD_BYTES + 512 * 1024:
            raise HrpError('Файл больше 20 МБ', code='HRP_FILE_TOO_BIG', status=413)
        raw = request.form.get('payload') or '{}'
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise HrpError('Неверные данные формы') from exc
        upload = request.files.get('file')
        file_tuple = None
        if upload is not None and upload.filename:
            file_tuple = (upload.filename, upload.read(MAX_UPLOAD_BYTES + 1), upload.mimetype)
        return _ok(hr_service.attach_monitoring(ctx, request_id, data if isinstance(data, dict) else {}, file_tuple))

    @route('/requests/<int:request_id>/monitoring/assign', methods=('POST',))
    @guarded
    def hrp_monitoring_assign(request_id, ctx):
        return _ok(hr_service.assign_monitoring(ctx, request_id, _body().get('user_id')))

    @route('/requests/employees')
    @guarded
    def hrp_employees(ctx):
        return _ok({'items': hr_service.employees(ctx, (request.args.get('q') or '')[:80], request.args.get('variant'),
                                                  _int_arg('request_id'))})

    @route('/requests/<int:request_id>/internal', methods=('POST',))
    @guarded
    def hrp_close_internal(request_id, ctx):
        return _ok(hr_service.close_internally(ctx, request_id, _body()))

    @route('/requests/<int:request_id>/internal/<int:closure_id>/cancel', methods=('POST',))
    @guarded
    def hrp_undo_internal(request_id, closure_id, ctx):
        return _ok(hr_service.undo_internal(ctx, request_id, closure_id, _body().get('reason')))

    @route('/requests/<int:request_id>/decision', methods=('POST',))
    @guarded
    def hrp_decision(request_id, ctx):
        body = _body()
        return _ok(hr_service.decide(ctx, request_id, str(body.get('decision') or ''), body.get('comment')))

    @route('/requests/<int:request_id>/cancel', methods=('POST',))
    @guarded
    def hrp_cancel(request_id, ctx):
        return _ok(hr_service.cancel(ctx, request_id, _body().get('reason')))

    @route('/requests/<int:request_id>/files/<int:file_id>')
    @guarded
    def hrp_file(request_id, file_id, ctx):
        content, name, ctype = hr_service.file(ctx, request_id, file_id)
        response = send_file(BytesIO(content), mimetype=ctype or 'application/octet-stream', as_attachment=True,
                             download_name=name)
        response.headers['Content-Disposition'] = "attachment; filename*=UTF-8''%s" % quote(name)
        return response

    @route('/requests/settings')
    @guarded
    def hrp_settings(ctx):
        return _ok(hr_service.settings(ctx))

    @route('/requests/settings', methods=('PUT',))
    @guarded
    def hrp_settings_save(ctx):
        return _ok(hr_service.save_settings(ctx, _body()))

    @route('/requests/positions')
    @guarded
    def hrp_positions(ctx):
        return _ok({'items': hr_service.positions(ctx)})

    @route('/requests/positions', methods=('POST',))
    @guarded
    def hrp_position_add(ctx):
        return _ok(hr_service.save_position(ctx, None, _body()), 201)

    @route('/requests/positions/<int:vacancy_id>', methods=('PUT',))
    @guarded
    def hrp_position_save(vacancy_id, ctx):
        return _ok(hr_service.save_position(ctx, vacancy_id, _body()))

    @route('/requests/directories')
    @guarded
    def hrp_directories(ctx):
        return _ok(hr_service.directories(ctx))

    @route('/requests/directories/contract_types', methods=('POST',))
    @guarded
    def hrp_contract_add(ctx):
        return _ok(hr_service.save_contract_type(ctx, None, _body()), 201)

    @route('/requests/directories/contract_types/<code>', methods=('PUT',))
    @guarded
    def hrp_contract_save(code, ctx):
        return _ok(hr_service.save_contract_type(ctx, code, _body()))

    @route('/requests/directories/offboarding', methods=('POST',))
    @guarded
    def hrp_offboarding_add(ctx):
        return _ok(hr_service.save_offboarding_step(ctx, None, _body()), 201)

    @route('/requests/directories/offboarding/<int:step_id>', methods=('PUT',))
    @guarded
    def hrp_offboarding_save(step_id, ctx):
        return _ok(hr_service.save_offboarding_step(ctx, step_id, _body()))

    @route('/requests/directories/reasons', methods=('POST',))
    @guarded
    def hrp_reason_add(ctx):
        return _ok(hr_service.save_dismissal_reason(ctx, None, _body()), 201)

    @route('/requests/directories/reasons/<int:reason_id>', methods=('PUT',))
    @guarded
    def hrp_reason_save(reason_id, ctx):
        return _ok(hr_service.save_dismissal_reason(ctx, reason_id, _body()))

    @route('/requests/portraits')
    @guarded
    def hrp_portraits(ctx):
        return _ok({'items': hr_service.portraits(ctx)})

    @route('/requests/positions/<int:vacancy_id>/portrait', methods=('PUT',))
    @guarded
    def hrp_portrait_save(vacancy_id, ctx):
        return _ok(hr_service.save_portrait(ctx, vacancy_id, _body()))

    @route('/plans/<int:plan_id>/card')
    @guarded
    def hrp_plan_card(plan_id, ctx):
        return _ok(hr_service.plan_card(ctx, plan_id))

    @route('/plans/<int:plan_id>/status', methods=('POST',))
    @guarded
    def hrp_plan_status(plan_id, ctx):
        body = _body()
        return _ok(hr_service.move_plan(ctx, plan_id, str(body.get('status') or ''), body.get('reason')))

    @route('/plans/<int:plan_id>/subtasks', methods=('POST',))
    @guarded
    def hrp_subtask_add(plan_id, ctx):
        return _ok(hr_service.add_subtask(ctx, plan_id, _body()), 201)

    @route('/plans/<int:plan_id>/subtasks/<int:subtask_id>', methods=('PATCH',))
    @guarded
    def hrp_subtask_save(plan_id, subtask_id, ctx):
        return _ok(hr_service.update_subtask(ctx, plan_id, subtask_id, _body()))
