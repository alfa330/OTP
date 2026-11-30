# -*- coding: utf-8 -*-
"""HR-процесс, очередь 1 (заявки на найм) на настоящем Postgres: HR_PROCESS_TEST_PORT — порт локального кластера.

Весь серверный путь через настоящий Blueprint «Воронки найма» (вкладка «Заявки» живёт в нём): справочник
должностей, заявка на рост с умолчаниями должности (ФТ-2), условная обязательность (ФТ-38), мониторинг ЗП
(ФТ-41), маршрут согласования по отделу и «Индивидуальные условия» (ФТ-3, ФТ-37), утверждение с SLA и месяцем
плана (ФТ-5), штатные единицы, месячная задача по ключу «должность + отдел + месяц» (ФТ-6), назначение
рекрутера → «В работе», отмена, перенос остатка (ФТ-7), просрочка SLA (А-4), неизменяемый журнал (8.2).

Ни боевых учёток, ни импорта приложения: только 127.0.0.1, своя схема со случайным именем, в конце она
удаляется. Люди выдуманы; id 214 и 242 — те, что засев схемы берёт согласующими по умолчанию.

    HR_PROCESS_TEST_PORT=55517 python -m pytest tests/test_hr_process_postgres.py
"""

import contextlib
import io
import json
import os
import uuid
from datetime import date, datetime, timedelta

import pytest
from flask import Flask, jsonify

from hiring import schema as hiring_schema
from hiring.routes import build_hiring_blueprint
from hiring.service import HiringService
from hr_process import access, schema
from hr_process.service import HrProcessService

PORT = os.environ.get('HR_PROCESS_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (HR_PROCESS_TEST_PORT)')

SUPER, FOUNDER, DEV_DIR = 1, 214, 242
HR_HEAD, HR_MGR = 2, 3
OP_HEAD, IT_HEAD, REC, STRANGER = 30, 40, 10, 50
OP, IT, HR, SZOV = 367, 1933, 1499, 1

BASE_DDL = '''
    CREATE TABLE departments (id integer PRIMARY KEY, code text UNIQUE, name text NOT NULL,
                              head_user_id integer, is_active boolean NOT NULL DEFAULT TRUE);
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, role text NOT NULL,
                        status text NOT NULL DEFAULT 'working', department_id integer, phone text, telegram_id bigint);
    CREATE TABLE daily_hours (id serial PRIMARY KEY, operator_id integer NOT NULL, day date NOT NULL,
                              work_time double precision NOT NULL DEFAULT 0, UNIQUE (operator_id, day));
    CREATE TABLE hr_companies (id serial PRIMARY KEY, name text NOT NULL, is_active boolean NOT NULL DEFAULT TRUE);
    INSERT INTO hr_companies (name) VALUES ('Eazy Go Rent'), ('GaBa');
    INSERT INTO departments (id, code, name, head_user_id) VALUES
        (1499, 'hr', 'HR', 2), (367, 'op', 'Отдел продаж', 30), (1933, 'it', 'IT', 40), (1, 'szov', 'СЗоВ', NULL),
        (1041, 'marketing', 'Маркетинг', NULL);
    INSERT INTO users (id, name, role, status, department_id, telegram_id) VALUES
        (1, 'Супер Админов', 'super_admin', 'working', 1, NULL),
        (214, 'Учредитель Учредителева', 'super_admin', 'working', 1, 777214),
        (242, 'Директор Развитиева', 'super_admin', 'working', 1, NULL),
        (2, 'Глава Кадрова', 'admin', 'working', 1499, 777002),
        (3, 'Кадровик Кадровиков', 'hr_manager', 'working', 1499, NULL),
        (30, 'Глава Продаж', 'admin', 'working', 367, NULL),
        (40, 'Глава Айтишников', 'admin', 'working', 1933, NULL),
        (10, 'Первый Рекрутер', 'operator', 'working', 1, 777010),
        (50, 'Чужой Оператор', 'operator', 'working', 1, NULL);
'''


class _Db:
    def __init__(self, name):
        self.name = name

    def connect(self):
        import psycopg2
        conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres', connect_timeout=3)
        with conn.cursor() as cur:
            cur.execute('SET search_path TO ' + self.name)
            cur.execute("SET statement_timeout TO '20s'")
        conn.commit()
        return conn

    @contextlib.contextmanager
    def _get_cursor(self):
        conn = self.connect()
        cur = conn.cursor()
        try:
            yield cur
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()
            conn.close()

    def one(self, sql, params=()):
        with self._get_cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchone()

    def all(self, sql, params=()):
        with self._get_cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()


class _Storage:
    def __init__(self):
        self.blobs = {}

    def available(self):
        return True

    def upload(self, path, data, ctype):
        self.blobs[path] = (data, ctype)

    def download(self, path):
        return self.blobs[path][0]

    def delete(self, path):
        self.blobs.pop(path, None)


class _Clock:
    def __init__(self, moment):
        self.moment = moment

    def __call__(self):
        return self.moment


@pytest.fixture(autouse=True)
def pilot_off(monkeypatch):
    """Права для всех ролей; пилот проверяет отдельный тест."""
    monkeypatch.setattr(access, 'PILOT', False)


@pytest.fixture
def db():
    name = 't_hrp_' + uuid.uuid4().hex
    base = _Db(name)
    admin = base.connect()
    try:
        with admin.cursor() as cur:
            cur.execute('CREATE SCHEMA ' + name)
            cur.execute('SET search_path TO ' + name)
            cur.execute(BASE_DDL)
            hiring_schema.init_hiring_schema(cur)
            schema.init_hr_process_schema(cur)
            schema.init_hr_process_schema(cur)       # повторный разворот ничего не ломает и не дублирует
            cur.execute("INSERT INTO hiring_people (user_id, kind, is_active, granted_at, updated_at) "
                        "VALUES (10, 'staff', TRUE, now(), now())")
        admin.commit()
        yield base
    finally:
        admin.rollback()
        with admin.cursor() as cur:
            cur.execute('DROP SCHEMA ' + name + ' CASCADE')
        admin.commit()
        admin.close()


class Api:
    def __init__(self, db, clock):
        self.user = SUPER
        self.storage = _Storage()
        self.telegram = []
        self.hr = HrProcessService(db._get_cursor, storage=self.storage, now=clock,
                                   send_telegram=lambda chat, text, markup: self.telegram.append((chat, text)) or _Ok(),
                                   web_app_base_url='https://icore.example')
        app = Flask(__name__)
        app.register_blueprint(build_hiring_blueprint(
            db=db,
            require_api_key=lambda handler: handler,
            build_cors_preflight_response=lambda: (jsonify({}), 200),
            resolve_requester=lambda: (self.user, None, None),
            service=HiringService(db._get_cursor),
            hr_service=self.hr,
        ))
        self.client = app.test_client()

    def as_(self, user):
        self.user = user
        return self

    def get(self, path, **params):
        return self.client.get('/api/hiring' + path, query_string=params)

    def post(self, path, body=None):
        return self.client.post('/api/hiring' + path, json=body or {})

    def put(self, path, body=None):
        return self.client.put('/api/hiring' + path, json=body or {})

    def patch(self, path, body=None):
        return self.client.patch('/api/hiring' + path, json=body or {})

    def delete(self, path):
        return self.client.delete('/api/hiring' + path)

    def upload(self, path, payload, file_name='monitoring.xlsx', content=b'PK\x03\x04 rows'):
        data = {'payload': json.dumps(payload, ensure_ascii=False)}
        if file_name:
            data['file'] = (io.BytesIO(content), file_name)
        return self.client.post('/api/hiring' + path, data=data, content_type='multipart/form-data')


class _Ok:
    status_code = 200


NOW = datetime(2026, 12, 3, 10, 0)


@pytest.fixture
def clock():
    return _Clock(NOW)


@pytest.fixture
def api(db, clock):
    return Api(db, clock)


def _ok(response, status=200):
    assert response.status_code == status, response.get_json()
    return response.get_json()


LINEAR_POSITION = {
    'name': 'Менеджер по продажам', 'department_id': OP, 'staff_type': 'linear', 'salary': 300000,
    'contract_type': 'gph', 'schedule': '5/2, 09:00–18:00', 'work_format': 'office', 'probation': True,
    'probation_days': 30, 'motivation': 'Оклад + % с продаж',
    'portrait': {'experience': 'Продажи от полугода', 'stop_factors': 'Нет опыта общения с клиентами'},
    'selection': {'phone_screening': True, 'manager_interview': True, 'training': True, 'training_days': 3},
}

NONLINEAR_POSITION = {
    'name': 'Backend-разработчик', 'department_id': IT, 'staff_type': 'nonlinear', 'contract_type': 'of',
    'salary_min': 600000, 'salary_max': 900000, 'schedule': '5/2', 'work_format': 'hybrid', 'probation': True,
    'probation_days': 90,
}


def _position(api, data):
    return _ok(api.as_(HR_MGR).post('/requests/positions', data), 201)['id']


def _linear_request(api, position_id, **extra):
    body = {'department_id': OP, 'vacancy_id': position_id, 'company_id': 1, 'city': 'Алматы', 'fte_count': 2,
            'desired_start': '2026-12-15', 'work_address': 'Алматы, ул. Абая 1'}
    body.update(extra)
    return _ok(api.as_(OP_HEAD).post('/requests', body), 201)


# ─── Пилот и права ───────────────────────────────────────────────────────────

def test_pilot_keeps_tab_for_super_and_hr_only(api, monkeypatch):
    monkeypatch.setattr(access, 'PILOT', True)
    assert _ok(api.as_(SUPER).get(''))['capabilities']['requests'] is True
    assert _ok(api.as_(HR_MGR).get(''))['capabilities']['requests'] is True
    # Глава отдела с вакансией входит в воронку, но заявок у него на пилоте нет — ни вкладки, ни ручек.
    _position(api, LINEAR_POSITION)
    screen = _ok(api.as_(OP_HEAD).get(''))
    assert screen['capabilities']['requests'] is False
    assert api.as_(OP_HEAD).get('/requests').status_code == 403
    assert api.as_(OP_HEAD).post('/requests', {'department_id': OP}).status_code == 403
    # Глава отдела без вакансии в раздел на пилоте не попадает вовсе.
    assert api.as_(IT_HEAD).get('').status_code == 403


def test_after_pilot_any_department_head_opens_requests(api):
    screen = _ok(api.as_(IT_HEAD).get(''))
    assert screen['capabilities']['requests'] is True and screen['capabilities']['requests_create'] is True
    meta = _ok(api.as_(IT_HEAD).get('/requests/meta'))
    creatable = {d['id'] for d in meta['departments'] if d['can_create']}
    assert creatable == {IT}
    assert {c['code'] for c in meta['contract_types']} == {'of', 'gph', 'smz'}
    assert meta['sla_days'] == {'linear': 14, 'nonlinear': 30}
    assert api.as_(STRANGER).get('').status_code == 403


def test_seed_routes_and_defaults_once(db):
    rows = dict(db.all("SELECT key, value FROM hrp_settings"))
    assert rows['default_approver_id'] == FOUNDER and rows['individual_approver_id'] == FOUNDER
    assert rows['sla_days'] == {'linear': 14, 'nonlinear': 30}
    routes = dict(db.all("SELECT department_id, approver_id FROM hrp_routes"))
    assert routes == {IT: DEV_DIR, 1041: DEV_DIR}
    # HR убрал маршрут — новый старт пода его не возвращает.
    with db._get_cursor() as cur:
        cur.execute("DELETE FROM hrp_routes WHERE department_id = %s", (IT,))
        schema.init_hr_process_schema(cur)
    assert dict(db.all("SELECT department_id, approver_id FROM hrp_routes")) == {1041: DEV_DIR}


def test_positions_are_hr_directory(api):
    assert api.as_(OP_HEAD).post('/requests/positions', LINEAR_POSITION).status_code == 403
    bad = api.as_(HR_MGR).post('/requests/positions', dict(LINEAR_POSITION, staff_type=None))
    assert bad.status_code == 400 and 'staff_type' in bad.get_json()['fields']
    position_id = _position(api, LINEAR_POSITION)
    saved = _ok(api.as_(HR_MGR).put('/requests/positions/%s' % position_id, dict(LINEAR_POSITION, salary=320000)))
    assert saved['salary'] == 320000 and saved['portrait']['experience'] == 'Продажи от полугода'
    # Должность — это вакансия воронки: её видят настройки воронки и выбор вакансии кандидата.
    vacancies = _ok(api.as_(HR_MGR).get(''))['dictionaries']['vacancies']
    assert any(v['id'] == position_id and v['name'] == 'Менеджер по продажам' for v in vacancies)


# ─── Заявка на рост: умолчания, проверки, маршрут ────────────────────────────

def test_create_fills_from_position_and_org_structure(api):
    position_id = _position(api, LINEAR_POSITION)
    card = _linear_request(api, position_id)
    assert card['status'] == 'draft' and card['reason'] == 'growth'
    # ФТ-2: из должности — тип персонала, оклад, договор, ИС, портрет, отбор.
    assert card['staff_type'] == 'linear' and card['salary'] == 300000 and card['contract_type'] == 'gph'
    assert card['probation'] is True and card['probation_days'] == 30
    assert card['portrait']['stop_factors'] == 'Нет опыта общения с клиентами'
    assert card['selection']['training_days'] == 3
    # Руководитель — из оргструктуры, HRD — в наблюдателях сам.
    assert card['manager_id'] == OP_HEAD and HR_HEAD in card['observer_ids']
    assert card['actions'] == ['edit', 'submit', 'cancel']
    assert [e['kind'] for e in card['events']] == ['request_created']


def test_head_creates_only_for_own_department(api):
    position_id = _position(api, NONLINEAR_POSITION)
    response = api.as_(OP_HEAD).post('/requests', {'department_id': IT, 'vacancy_id': position_id})
    assert response.status_code == 403
    # Должность чужого отдела в заявку своего не встаёт.
    other_position = _position(api, LINEAR_POSITION)
    response = api.as_(IT_HEAD).post('/requests', {'department_id': IT, 'vacancy_id': other_position})
    assert response.status_code == 400 and 'vacancy_id' in response.get_json()['fields']


def test_submit_highlights_missing_fields(api):
    position_id = _position(api, LINEAR_POSITION)
    card = _ok(api.as_(OP_HEAD).post('/requests', {'department_id': OP, 'vacancy_id': position_id}), 201)
    response = api.as_(OP_HEAD).post('/requests/%s/submit' % card['id'])
    body = response.get_json()
    assert response.status_code == 400 and body['code'] == 'HRP_INCOMPLETE'
    assert {'company_id', 'city', 'fte_count', 'desired_start', 'work_address'} <= set(body['fields'])
    assert 'salary' not in body['fields']                    # оклад пришёл из должности
    # Индивидуальные условия снимают требование оклада, «Офис» без адреса — нет.
    card = _ok(api.as_(OP_HEAD).put('/requests/%s' % card['id'], {
        'department_id': OP, 'vacancy_id': position_id, 'company_id': 1, 'city': 'Алматы', 'fte_count': 1,
        'desired_start': '2026-12-20', 'salary': None, 'individual_conditions': True, 'contract_type': 'gph',
        'schedule': '2/2', 'work_format': 'office', 'probation': False, 'portrait': {'experience': 'любой'}}))
    assert set(card['problems']) == {'work_address'}


def test_linear_growth_full_route(api, db, clock):
    position_id = _position(api, LINEAR_POSITION)
    card = _linear_request(api, position_id)
    card = _ok(api.as_(OP_HEAD).post('/requests/%s/submit' % card['id']))
    # Отдел без своего маршрута → согласующий по умолчанию (учредитель).
    assert card['status'] == 'approval' and card['approval_step'] == 'department'
    assert card['current_approver_id'] == FOUNDER and card['actions'] == []
    bell = db.all("SELECT user_id, kind, request_id FROM hiring_notifications WHERE request_id = %s", (card['id'],))
    assert (FOUNDER, 'hrp_approval', card['id']) in bell
    # Заявитель не решает за согласующего; согласующий видит «Ждут вас».
    assert api.as_(OP_HEAD).post('/requests/%s/decision' % card['id'], {'decision': 'approve'}).status_code == 409
    listing = _ok(api.as_(FOUNDER).get('/requests', group='waiting'))
    assert [item['id'] for item in listing['items']] == [card['id']] and listing['counts']['waiting'] == 1
    assert _ok(api.as_(FOUNDER).get(''))['capabilities']['requests_waiting'] == 1
    # Вернуть без комментария нельзя; с комментарием — черновик, все шаги заново.
    assert api.as_(FOUNDER).post('/requests/%s/decision' % card['id'], {'decision': 'return'}).status_code == 400
    card = _ok(api.as_(FOUNDER).post('/requests/%s/decision' % card['id'],
                                     {'decision': 'return', 'comment': 'Уточните график'}))
    assert card['status'] == 'draft' and card['approval_step'] is None
    card = _ok(api.as_(OP_HEAD).post('/requests/%s/submit' % card['id']))
    card = _ok(api.as_(FOUNDER).post('/requests/%s/decision' % card['id'], {'decision': 'approve'}))
    # ФТ-5: SLA линейного — 14 календарных дней от создания, месяц плана — месяц этой даты.
    assert card['status'] == 'approved'
    assert card['sla_days'] == 14 and card['plan_date'] == '2026-12-17' and card['plan_month'] == '2026-12-01'
    assert [f['status'] for f in card['fte']] == ['open', 'open']
    plan = card['plan']
    assert plan['month'] == '2026-12-01' and plan['plan_fte'] == 2 and plan['structure']['growth'] == 2
    assert plan['recruiter_id'] is None and plan['status'] == 'open'
    kinds = [e['kind'] for e in card['events']]
    assert kinds[-4:] == ['step_approved', 'request_approved', 'fte_created', 'monthly_created']
    # ФТ-4: до утверждения в плане найма заявки нет, после — месячная задача по ключу.
    plans = _ok(api.as_(HR_MGR).get('/plans', month='2026-12'))['items']
    assert len(plans) == 1 and plans[0]['from_requests'] is True and plans[0]['requests'] == 1
    # HR назначает рекрутера — заявка «В работе», рекрутеру колокол.
    _ok(api.as_(HR_MGR).patch('/plans/%s' % plan['id'], {'recruiter_id': REC}))
    card = _ok(api.as_(OP_HEAD).get('/requests/%s' % card['id']))
    assert card['status'] == 'in_work' and card['plan']['recruiter_id'] == REC
    assert db.one("SELECT COUNT(*) FROM hiring_notifications WHERE user_id = %s AND kind = 'hrp_recruiter'", (REC,))[0] == 1
    # Вторая заявка того же ключа и месяца — в ту же задачу; срок — самая ранняя плановая дата.
    clock.moment = NOW + timedelta(days=2)
    second = _linear_request(api, position_id, fte_count=1)
    _ok(api.as_(OP_HEAD).post('/requests/%s/submit' % second['id']))
    second = _ok(api.as_(FOUNDER).post('/requests/%s/decision' % second['id'], {'decision': 'approve'}))
    assert second['plan']['id'] == plan['id'] and second['status'] == 'in_work'
    row = db.one("SELECT plan_fte, planned_date FROM hiring_plans WHERE id = %s", (plan['id'],))
    assert float(row[0]) == 3 and row[1] == date(2026, 12, 17)


def test_nonlinear_monitoring_then_department_then_individual(api, db):
    position_id = _position(api, NONLINEAR_POSITION)
    body = {
        'department_id': IT, 'vacancy_id': position_id, 'company_id': 2, 'city': 'Удаленно', 'fte_count': 1,
        'desired_start': '2027-01-10', 'individual_conditions': True,
        'portrait': {'goal': 'Платёжный модуль', 'experience': '3+ года Python', 'skills_hard': 'Flask, Postgres',
                     'skills_soft': 'Самостоятельность', 'stop_factors': 'Нет опыта прод-поддержки'},
        'selection': {'interview_stages': '2 этапа: техническое и с руководителем, ЛПР — глава IT'},
    }
    card = _ok(api.as_(IT_HEAD).post('/requests', dict(body, submit=True)), 201)
    # ФТ-41: нелинейный — сначала мониторинг ЗП у HR; ответственный — HRD, ему колокол.
    assert card['status'] == 'approval' and card['approval_step'] == 'monitoring'
    assert card['monitoring_hr_id'] == HR_HEAD and card['monitoring_due'] == '2026-12-06'
    assert db.one("SELECT COUNT(*) FROM hiring_notifications WHERE user_id = %s AND kind = 'hrp_monitoring'",
                  (HR_HEAD,))[0] == 1
    # Мониторинг прикладывает HR и только с файлом; заявитель — нет.
    assert api.as_(IT_HEAD).upload('/requests/%s/monitoring' % card['id'],
                                   {'monitoring_min': 650000, 'monitoring_max': 850000}).status_code == 409
    no_file = api.as_(HR_MGR).upload('/requests/%s/monitoring' % card['id'],
                                     {'monitoring_min': 650000, 'monitoring_max': 850000}, file_name=None)
    assert no_file.status_code == 400 and 'monitoring_file' in no_file.get_json()['fields']
    card = _ok(api.as_(HR_MGR).upload('/requests/%s/monitoring' % card['id'],
                                      {'monitoring_min': 650000, 'monitoring_max': 850000, 'monitoring_comment': 'hh, Хабр'}))
    assert card['approval_step'] == 'department' and card['current_approver_id'] == DEV_DIR
    assert card['monitoring_file']['file_name'] == 'monitoring.xlsx' and card['salary_check'] == 'below'
    downloaded = api.as_(IT_HEAD).get('/requests/%s/files/%s' % (card['id'], card['monitoring_file']['id']))
    assert downloaded.status_code == 200 and downloaded.data == b'PK\x03\x04 rows'
    # Маршрут IT — директор по развитию, затем «Индивидуальные условия» — учредитель.
    assert api.as_(FOUNDER).post('/requests/%s/decision' % card['id'], {'decision': 'approve'}).status_code == 409
    card = _ok(api.as_(DEV_DIR).post('/requests/%s/decision' % card['id'], {'decision': 'approve'}))
    assert card['status'] == 'approval' and card['approval_step'] == 'individual' and card['current_approver_id'] == FOUNDER
    card = _ok(api.as_(FOUNDER).post('/requests/%s/decision' % card['id'], {'decision': 'approve'}))
    assert card['status'] == 'approved' and card['sla_days'] == 30 and card['plan_date'] == '2027-01-02'
    assert card['plan']['month'] == '2027-01-01'
    assert [step['done'] for step in card['steps']] == [True, True, True]


def test_individual_step_is_not_repeated_by_same_person(api):
    position_id = _position(api, LINEAR_POSITION)
    card = _linear_request(api, position_id, individual_conditions=True)
    card = _ok(api.as_(OP_HEAD).post('/requests/%s/submit' % card['id']))
    assert [step['code'] for step in card['steps']] == ['department', 'individual']
    # Отдел продаж согласует учредитель — он же «Индивидуальные условия»: второй раз подряд не спрашиваем.
    card = _ok(api.as_(FOUNDER).post('/requests/%s/decision' % card['id'], {'decision': 'approve'}))
    assert card['status'] == 'approved'


def test_reject_and_cancel_keep_history(api, db):
    position_id = _position(api, LINEAR_POSITION)
    rejected = _linear_request(api, position_id)
    _ok(api.as_(OP_HEAD).post('/requests/%s/submit' % rejected['id']))
    rejected = _ok(api.as_(FOUNDER).post('/requests/%s/decision' % rejected['id'],
                                         {'decision': 'reject', 'comment': 'Нет бюджета'}))
    assert rejected['status'] == 'cancelled' and rejected['cancel_reason'] == 'Нет бюджета'
    assert [step['state'] for step in rejected['track']][:2] == ['done', 'stopped']
    # Утверждённую отменяет HR с причиной: FTE закрываются, план уменьшается, история остаётся.
    approved = _linear_request(api, position_id, fte_count=3)
    _ok(api.as_(OP_HEAD).post('/requests/%s/submit' % approved['id']))
    approved = _ok(api.as_(FOUNDER).post('/requests/%s/decision' % approved['id'], {'decision': 'approve'}))
    plan_id = approved['plan']['id']
    assert api.as_(OP_HEAD).post('/requests/%s/cancel' % approved['id'], {'reason': 'x'}).status_code == 409
    assert api.as_(HR_MGR).post('/requests/%s/cancel' % approved['id'], {}).status_code == 400
    cancelled = _ok(api.as_(HR_MGR).post('/requests/%s/cancel' % approved['id'], {'reason': 'Сократили план'}))
    assert cancelled['status'] == 'cancelled' and {f['status'] for f in cancelled['fte']} == {'closed'}
    assert float(db.one("SELECT plan_fte FROM hiring_plans WHERE id = %s", (plan_id,))[0]) == 0
    assert db.one("SELECT COUNT(*) FROM hiring_plan_items WHERE request_id = %s AND cancelled_at IS NOT NULL",
                  (approved['id'],))[0] == 1
    # Журнал не правится и не удаляется (ТЗ 8.2).
    import psycopg2
    with pytest.raises(psycopg2.Error):
        with db._get_cursor() as cur:
            cur.execute("UPDATE hrp_request_events SET comment = 'x' WHERE request_id = %s", (approved['id'],))
    with pytest.raises(psycopg2.Error):
        with db._get_cursor() as cur:
            cur.execute("DELETE FROM hrp_request_events WHERE request_id = %s", (approved['id'],))


def test_visibility_follows_roles(api):
    position_id = _position(api, LINEAR_POSITION)
    card = _linear_request(api, position_id)
    assert api.as_(STRANGER).get('/requests/%s' % card['id']).status_code == 403   # раздела нет вовсе
    assert api.as_(IT_HEAD).get('/requests/%s' % card['id']).status_code == 404    # чужой отдел
    assert _ok(api.as_(HR_MGR).get('/requests/%s' % card['id']))['id'] == card['id']
    # Рекрутер видит заявку, только когда она утверждена — это его план найма.
    assert api.as_(REC).get('/requests/%s' % card['id']).status_code == 404
    _ok(api.as_(OP_HEAD).post('/requests/%s/submit' % card['id']))
    _ok(api.as_(FOUNDER).post('/requests/%s/decision' % card['id'], {'decision': 'approve'}))
    assert _ok(api.as_(REC).get('/requests/%s' % card['id']))['status'] == 'approved'
    assert [item['id'] for item in _ok(api.as_(REC).get('/requests'))['items']] == [card['id']]


# ─── Месячная задача ─────────────────────────────────────────────────────────

def _approved(api, position_id, **extra):
    card = _linear_request(api, position_id, **extra)
    _ok(api.as_(OP_HEAD).post('/requests/%s/submit' % card['id']))
    return _ok(api.as_(FOUNDER).post('/requests/%s/decision' % card['id'], {'decision': 'approve'}))


def test_plan_guard_and_statuses(api):
    position_id = _position(api, LINEAR_POSITION)
    card = _approved(api, position_id)
    plan_id = card['plan']['id']
    assert api.as_(HR_MGR).delete('/plans/%s' % plan_id).status_code == 409
    assert api.as_(HR_MGR).patch('/plans/%s' % plan_id, {'plan_fte': 1}).status_code == 409
    assert api.as_(HR_MGR).patch('/plans/%s' % plan_id, {'department_id': IT}).status_code == 409
    _ok(api.as_(HR_MGR).patch('/plans/%s' % plan_id, {'plan_fte': 4, 'recruiter_id': REC}))
    # Рекрутер ведёт подбор; паузу и отмену ставит HR с причиной; приостановленную можно возобновить.
    assert _ok(api.as_(REC).post('/plans/%s/status' % plan_id, {'status': 'selection'}))['status'] == 'selection'
    assert api.as_(REC).post('/plans/%s/status' % plan_id, {'status': 'paused', 'reason': 'x'}).status_code == 409
    assert api.as_(HR_MGR).post('/plans/%s/status' % plan_id, {'status': 'paused'}).status_code == 400
    plan = _ok(api.as_(HR_MGR).post('/plans/%s/status' % plan_id, {'status': 'paused', 'reason': 'Ждём бюджет'}))
    assert plan['status'] == 'paused' and plan['status_reason'] == 'Ждём бюджет' and 'open' in plan['moves']
    assert _ok(api.as_(HR_MGR).post('/plans/%s/status' % plan_id, {'status': 'open'}))['status'] == 'open'
    # Ручной план без заявок удаляется, как и раньше.
    manual = _ok(api.as_(HR_MGR).post('/plans', {'month': '2026-12', 'plan_fte': 1}), 201)['items']
    manual_id = [p['id'] for p in manual if not p.get('from_requests')][0]
    assert api.as_(HR_MGR).delete('/plans/%s' % manual_id).status_code == 200


def test_carry_over_moves_remainder_once(api, db, clock):
    position_id = _position(api, LINEAR_POSITION)
    card = _approved(api, position_id)
    plan_id = card['plan']['id']
    # Месяц кончился, никто не вышел: 2 FTE переносятся в январь с пометкой «Перенос».
    clock.moment = datetime(2027, 1, 1, 0, 30)
    carried = api.hr.carry_over()
    assert len(carried) == 1 and carried[0]['fte'] == 2
    old = db.one("SELECT status, carried_to FROM hiring_plans WHERE id = %s", (plan_id,))
    assert old[0] == 'closed' and old[1]
    new = db.one("SELECT month, plan_fte, planned_date FROM hiring_plans WHERE id = %s", (old[1],))
    assert new[0] == date(2027, 1, 1) and float(new[1]) == 2 and new[2] == date(2026, 12, 17)
    assert db.one("SELECT kind, from_plan_id FROM hiring_plan_items WHERE plan_id = %s", (old[1],)) == ('carry', plan_id)
    card = _ok(api.as_(OP_HEAD).get('/requests/%s' % card['id']))
    assert card['plan']['id'] == old[1] and card['plan']['structure']['carry'] == 2
    assert card['events'][-1]['kind'] == 'monthly_carried'
    # Повторный прогон ничего не переносит второй раз.
    assert api.hr.carry_over() == []


def test_sla_overdue_notifies_recruiter_and_hrd_once(api, db, clock):
    position_id = _position(api, LINEAR_POSITION)
    card = _approved(api, position_id)
    _ok(api.as_(HR_MGR).patch('/plans/%s' % card['plan']['id'], {'recruiter_id': REC}))
    clock.moment = datetime(2026, 12, 18, 9, 10)
    assert api.hr.sla_overdue() == 2                   # Telegram у рекрутера и HRD
    assert {chat for chat, _text in api.telegram} == {777010, 777002}
    bell = db.all("SELECT user_id FROM hiring_notifications WHERE kind = 'hrp_sla'")
    assert sorted(row[0] for row in bell) == [HR_HEAD, REC]
    assert api.hr.sla_overdue() == 0


def test_settings_route_changes_next_approver(api):
    position_id = _position(api, LINEAR_POSITION)
    assert api.as_(OP_HEAD).get('/requests/settings').status_code == 403
    settings = _ok(api.as_(HR_MGR).put('/requests/settings', {
        'routes': [{'department_id': OP, 'approver_id': DEV_DIR}], 'sla_days': {'linear': 10, 'nonlinear': 20}}))
    assert any(r['department_id'] == OP and r['approver_id'] == DEV_DIR for r in settings['routes'])
    card = _linear_request(api, position_id)
    card = _ok(api.as_(OP_HEAD).post('/requests/%s/submit' % card['id']))
    assert card['current_approver_id'] == DEV_DIR
    card = _ok(api.as_(DEV_DIR).post('/requests/%s/decision' % card['id'], {'decision': 'approve'}))
    assert card['sla_days'] == 10 and card['plan_date'] == '2026-12-13'
    # Уволенного согласующим поставить нельзя.
    response = api.as_(HR_MGR).put('/requests/settings', {'default_approver_id': STRANGER + 1000})
    assert response.status_code == 400
