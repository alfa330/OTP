# -*- coding: utf-8 -*-
"""Ручки вкладки «Нелинейные вакансии» (hiring/nonlinear.py) — в Blueprint раздела /api/hiring.

    GET    /nl                                 вакансии по отбору (q, group: in_work|paused|closed|overdue, department_id,
                                               recruiter_id) и числа плиток
    GET    /nl/meta                            справочники форм, ответственные, вакансии hh моста, может ли открывать доступ
    GET    /nl/people                          сотрудники для выбора (работающие и недавно уволенные — для «Замены»)
    GET    /nl/export                          все вакансии по отбору — xlsx в колонках отчёта рекрутера
    POST   /nl/vacancies                       новая вакансия (с закреплением за вакансией hh — hh_vacancy_id)
    GET    /nl/vacancies/<id>                  вакансия: поля, статистика, резюме, история
    PATCH  /nl/vacancies/<id>                  правка (и смена / снятие вакансии hh)
    POST   /nl/vacancies/<id>/status           {action: pause|resume|close|reopen, closed_at, comment}
    POST   /nl/vacancies/<id>/hh-backlog       прежние отклики вакансии hh: {action: import|skip|recount} — перенести
                                               (только после подтверждения), не переносить, посчитать заново
    GET    /nl/vacancies/<id>/export           одна вакансия — xlsx: строка статистики, кандидаты, описание
    POST   /nl/vacancies/<id>/candidates       резюме вручную (JSON или multipart: payload + file)
    GET    /nl/candidates/<id>                 резюме целиком (письмо и резюме hh, история); гасит «новое»
    PATCH  /nl/candidates/<id>                 правка полей резюме
    POST   /nl/candidates/<id>/step            {action: advance|back|offer_accepted|offer_declined|reject|restore|
                                               probation_passed|probation_failed|probation_reset, …}
    PUT    /nl/candidates/<id>/probation       {probation_end}
    POST|DELETE|GET /nl/candidates/<id>/file   файл резюме: заменить, убрать, скачать
    GET    /nl/access, POST /nl/access, DELETE /nl/access/<user_id>   кому открыта вкладка (HRD и суперадмин)

Вкладку видит тот, кому её открыли, и без других ролей воронки: ручки зарегистрированы с nonlinear=True — обёртка
пускает к ним по access.can_nonlinear, а к остальным ручкам раздела такого человека не пускает.
"""

import json
from urllib.parse import quote

from flask import Response, jsonify, request

from . import nonlinear as nl
from .nonlinear import NlError


def _filters(args):
    out = {}
    q = str(args.get('q') or '').strip()
    if q:
        out['q'] = q[:100]
    group = str(args.get('group') or '').strip()
    if group in nl.STATUSES + ('overdue',):
        out['group'] = group
    for key in ('department_id', 'recruiter_id'):
        value = str(args.get(key) or '').strip()
        if value.isdigit() and len(value) < 10:
            out[key] = int(value)
    return out


def _file_from_request():
    """(байты, имя) из multipart или None. Читается не больше предела + 1 байт: большой файл не ложится в память."""
    upload = request.files.get('file')
    if upload is None:
        return None
    raw = upload.read(nl.FILE_MAX_BYTES + 1)
    return raw, upload.filename or 'resume'


def _payload_from_request():
    if request.files or (request.content_type or '').startswith('multipart/'):
        try:
            data = json.loads(request.form.get('payload') or '{}')
        except ValueError:
            raise NlError('Не разобрать форму') from None
        return data if isinstance(data, dict) else {}
    return request.get_json(silent=True) or {}


def register(route, *, service, to_json, xlsx):
    """route — фабрика ручек раздела (hiring_route) с флагом nonlinear; service — HiringService (его .nonlinear);
    to_json — приведение дат и Decimal к JSON; xlsx — ответ-файл Excel."""

    def nonlinear():
        return service.nonlinear

    @route('/nl', nonlinear=True)
    def hiring_nl_list(ctx):
        return jsonify(to_json(nonlinear().list(ctx, _filters(request.args))))

    @route('/nl/meta', nonlinear=True)
    def hiring_nl_meta(ctx):
        return jsonify(to_json(nonlinear().meta(ctx)))

    @route('/nl/people', nonlinear=True)
    def hiring_nl_people(ctx):
        return jsonify({'items': to_json(nonlinear().people(ctx))})

    @route('/nl/export', nonlinear=True)
    def hiring_nl_export(ctx):
        content = nonlinear().export_all(ctx, _filters(request.args))
        return xlsx(content, 'Нелинейные вакансии %s.xlsx' % service._now().strftime('%Y-%m-%d'))

    @route('/nl/vacancies', methods=('POST',), nonlinear=True)
    def hiring_nl_create(ctx):
        return jsonify(to_json(nonlinear().create(ctx, request.get_json(silent=True) or {}))), 201

    @route('/nl/vacancies/<int:vacancy_id>', nonlinear=True)
    def hiring_nl_vacancy(ctx, vacancy_id):
        return jsonify(to_json(nonlinear().get(ctx, vacancy_id)))

    @route('/nl/vacancies/<int:vacancy_id>', methods=('PATCH',), nonlinear=True)
    def hiring_nl_update(ctx, vacancy_id):
        return jsonify(to_json(nonlinear().update(ctx, vacancy_id, request.get_json(silent=True) or {})))

    @route('/nl/vacancies/<int:vacancy_id>/status', methods=('POST',), nonlinear=True)
    def hiring_nl_status(ctx, vacancy_id):
        body = request.get_json(silent=True) or {}
        return jsonify(to_json(nonlinear().set_status(ctx, vacancy_id, body.get('action'), body)))

    @route('/nl/vacancies/<int:vacancy_id>/hh-backlog', methods=('POST',), nonlinear=True)
    def hiring_nl_backlog(ctx, vacancy_id):
        body = request.get_json(silent=True) or {}
        return jsonify(to_json(nonlinear().backlog_action(ctx, vacancy_id, str(body.get('action') or ''))))

    @route('/nl/vacancies/<int:vacancy_id>/export', nonlinear=True)
    def hiring_nl_vacancy_export(ctx, vacancy_id):
        content, title = nonlinear().export_one(ctx, vacancy_id)
        safe = ''.join(ch for ch in str(title or '') if ch not in '\\/:*?"<>|')[:80].strip() or 'Вакансия'
        return xlsx(content, '%s %s.xlsx' % (safe, service._now().strftime('%Y-%m-%d')))

    @route('/nl/vacancies/<int:vacancy_id>/candidates', methods=('POST',), nonlinear=True)
    def hiring_nl_add_candidate(ctx, vacancy_id):
        payload = _payload_from_request()
        return jsonify(to_json(nonlinear().add_candidate(ctx, vacancy_id, payload, _file_from_request()))), 201

    @route('/nl/candidates/<int:candidate_id>', nonlinear=True)
    def hiring_nl_candidate(ctx, candidate_id):
        return jsonify(to_json(nonlinear().candidate(ctx, candidate_id)))

    @route('/nl/candidates/<int:candidate_id>', methods=('PATCH',), nonlinear=True)
    def hiring_nl_update_candidate(ctx, candidate_id):
        return jsonify(to_json(nonlinear().update_candidate(ctx, candidate_id, request.get_json(silent=True) or {})))

    @route('/nl/candidates/<int:candidate_id>/step', methods=('POST',), nonlinear=True)
    def hiring_nl_step(ctx, candidate_id):
        body = request.get_json(silent=True) or {}
        return jsonify(to_json(nonlinear().step(ctx, candidate_id, body.get('action'), body)))

    @route('/nl/candidates/<int:candidate_id>/probation', methods=('PUT',), nonlinear=True)
    def hiring_nl_probation(ctx, candidate_id):
        body = request.get_json(silent=True) or {}
        return jsonify(to_json(nonlinear().set_probation_end(ctx, candidate_id, body.get('probation_end'))))

    @route('/nl/candidates/<int:candidate_id>/file', methods=('GET', 'POST', 'DELETE'), nonlinear=True)
    def hiring_nl_file(ctx, candidate_id):
        if request.method == 'POST':
            upload = _file_from_request()
            if upload is None:
                raise NlError('Выберите файл', 'HIRING_NL_NEED_FILE', fields={'file': 'Выберите файл'})
            return jsonify(to_json(nonlinear().attach_file(ctx, candidate_id, upload)))
        if request.method == 'DELETE':
            return jsonify(to_json(nonlinear().remove_file(ctx, candidate_id)))
        content, name, ctype = nonlinear().file(ctx, candidate_id)
        return Response(content, mimetype=ctype or 'application/octet-stream', headers={
            'Content-Disposition': "attachment; filename*=UTF-8''%s" % quote(name),
            'Access-Control-Expose-Headers': 'Content-Disposition',
            'Cache-Control': 'private, no-store',
        })

    @route('/nl/access', methods=('GET', 'POST'), nonlinear=True)
    def hiring_nl_access(ctx):
        if request.method == 'POST':
            body = request.get_json(silent=True) or {}
            user_id = nl.clean_int(body.get('user_id'), label='Сотрудник', minimum=1, maximum=2 ** 31 - 1,
                                   required=True, field='user_id')
            return jsonify(to_json(nonlinear().grant(ctx, user_id)))
        return jsonify(to_json(nonlinear().access_list(ctx)))

    @route('/nl/access/<int:user_id>', methods=('DELETE',), nonlinear=True)
    def hiring_nl_revoke(ctx, user_id):
        return jsonify(to_json(nonlinear().revoke(ctx, user_id)))
