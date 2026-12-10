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
                                   send_telegram=self._send_telegram,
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

    def _send_telegram(self, chat_id, text, parse_mode='HTML', reply_markup=None):
        """Подпись отправки прода (bot_schedule2._send_telegram_text_message): кнопка — только в reply_markup."""
        assert parse_mode == 'HTML', parse_mode
        assert reply_markup is None or 'inline_keyboard' in reply_markup, reply_markup
        self.telegram.append((chat_id, text, reply_markup))
        return _Ok()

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
    # FTE и срок задачи из заявок считаются по заявкам: руками — ни больше, ни другой срок.
    locked = api.as_(HR_MGR).patch('/plans/%s' % plan_id, {'plan_fte': 4, 'recruiter_id': REC})
    assert locked.status_code == 409 and locked.get_json()['code'] == 'HRP_PLAN_FTE_LOCKED'
    assert api.as_(HR_MGR).patch('/plans/%s' % plan_id, {'planned_date': '2026-12-31'}).status_code == 409
    # Те же значения (форма прислала всё) и рекрутер с комментарием — можно.
    _ok(api.as_(HR_MGR).patch('/plans/%s' % plan_id, {'plan_fte': 2, 'planned_date': '2026-12-17',
                                                      'recruiter_id': REC, 'comment': 'Срочно'}))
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
    assert {chat for chat, _text, _markup in api.telegram} == {777010, 777002}
    assert all('hr_request=' in markup['inline_keyboard'][0][0]['url'] for _chat, _text, markup in api.telegram)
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


# ─── Разбор очереди 1: возврат, участники, пилот, справочники ────────────────

APPROVER = 60            # согласующий маршрута без ролей воронки и без своего отдела


def _add_user(db, user_id, name, role='operator', department_id=SZOV, telegram_id=None):
    with db._get_cursor() as cur:
        cur.execute("INSERT INTO users (id, name, role, status, department_id, telegram_id) "
                    "VALUES (%s, %s, %s, 'working', %s, %s)", (user_id, name, role, department_id, telegram_id))


def _hire(db, vacancy_id, when, recruiter_id=None):
    """Кандидат «Отработал 7 дней» — так факт месячной задачи считает рабочий стол воронки."""
    with db._get_cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM hiring_cards")
        phone = '7701%07d' % (int(cur.fetchone()[0]) + 1)
        cur.execute("""
            INSERT INTO hiring_cards (kind, phone, received_at, stage, vacancy_id, recruiter_id, hired_at, is_closed,
                                      created_at, updated_at)
            VALUES ('response', %s, %s, 'hired', %s, %s, %s, TRUE, %s, %s)
        """, (phone, when, vacancy_id, recruiter_id, when, when, when))


NONLINEAR_BODY = {
    'department_id': IT, 'company_id': 2, 'city': 'Удаленно', 'fte_count': 1, 'desired_start': '2027-01-10',
    'salary': 700000,
    'portrait': {'goal': 'Платёжный модуль', 'experience': '3+ года', 'skills_hard': 'Python',
                 'skills_soft': 'Самостоятельность', 'stop_factors': 'Нет'},
    'selection': {'interview_stages': '2 этапа'}, 'submit': True,
}


def test_returned_draft_waits_for_author_until_resubmit(api):
    position_id = _position(api, LINEAR_POSITION)
    card = _linear_request(api, position_id)
    _ok(api.as_(OP_HEAD).post('/requests/%s/submit' % card['id']))
    card = _ok(api.as_(FOUNDER).post('/requests/%s/decision' % card['id'],
                                     {'decision': 'return', 'comment': 'Уточните график'}))
    # Кто вернул и зачем — в карточке; заявителю — «Вернули вам» в «Ждут вас».
    assert card['returned_comment'] == 'Уточните график' and card['returned_by_name'] == 'Учредитель Учредителева'
    listing = _ok(api.as_(OP_HEAD).get('/requests', group='waiting'))
    assert [(item['id'], item['returned']) for item in listing['items']] == [(card['id'], True)]
    assert listing['counts']['waiting'] == 1
    # Отправил заново — отметка снята, ждёт уже согласующего.
    card = _ok(api.as_(OP_HEAD).post('/requests/%s/submit' % card['id']))
    assert card['returned_comment'] is None and card['returned_at'] is None
    assert _ok(api.as_(OP_HEAD).get('/requests', group='waiting'))['counts']['waiting'] == 0


def test_participants_open_section_and_keep_seeing_request(api, db):
    _add_user(db, APPROVER, 'Согласующий Простой')
    position_id = _position(api, LINEAR_POSITION)
    # Без ролей воронки и без заявок — раздела нет.
    assert api.as_(APPROVER).get('').status_code == 403
    _ok(api.as_(HR_MGR).put('/requests/settings', {'routes': [{'department_id': OP, 'approver_id': APPROVER}]}))
    # Согласующий маршрута входит в раздел: вкладка «Заявки» есть, заводить заявки — нет.
    screen = _ok(api.as_(APPROVER).get(''))
    assert screen['capabilities']['requests'] is True and screen['capabilities']['requests_create'] is False
    card = _linear_request(api, position_id, observer_ids=[STRANGER])
    card = _ok(api.as_(OP_HEAD).post('/requests/%s/submit' % card['id']))
    assert card['current_approver_id'] == APPROVER
    card = _ok(api.as_(APPROVER).post('/requests/%s/decision' % card['id'],
                                      {'decision': 'return', 'comment': 'Добавьте адрес офиса'}))
    assert APPROVER in card['participant_ids']
    # Маршрут сменили — вернувший по-прежнему видит заявку: он в ней участвовал.
    _ok(api.as_(HR_MGR).put('/requests/settings', {'routes': [{'department_id': OP, 'approver_id': None}]}))
    assert _ok(api.as_(APPROVER).get('/requests/%s' % card['id']))['id'] == card['id']
    assert [item['id'] for item in _ok(api.as_(APPROVER).get('/requests'))['items']] == [card['id']]
    # Наблюдатель без ролей тоже входит и видит заявку, где он наблюдатель, — но не чужие.
    assert _ok(api.as_(STRANGER).get('/requests/%s' % card['id']))['id'] == card['id']
    other = _linear_request(api, position_id)
    assert api.as_(STRANGER).get('/requests/%s' % other['id']).status_code == 404


def test_pilot_bell_reaches_only_super_and_hr(api, db, monkeypatch):
    position_id = _position(api, LINEAR_POSITION)
    monkeypatch.setattr(access, 'PILOT', True)
    # Суперадмин заводит заявку за отдел продаж — руководителем встаёт глава отдела, вкладки у которого нет.
    card = _ok(api.as_(SUPER).post('/requests', {
        'department_id': OP, 'vacancy_id': position_id, 'company_id': 1, 'city': 'Алматы', 'fte_count': 1,
        'desired_start': '2026-12-15', 'work_address': 'Алматы, ул. Абая 1', 'submit': True}), 201)
    assert card['manager_id'] == OP_HEAD
    _ok(api.as_(FOUNDER).post('/requests/%s/decision' % card['id'], {'decision': 'approve'}))
    recipients = {row[0] for row in db.all("SELECT user_id FROM hiring_notifications WHERE request_id = %s", (card['id'],))}
    assert OP_HEAD not in recipients and {SUPER, HR_HEAD} <= recipients


def test_staff_type_and_positions_come_from_directory(api):
    linear_id = _position(api, LINEAR_POSITION)
    _position(api, NONLINEAR_POSITION)
    _position(api, dict(LINEAR_POSITION, name='Курьер', department_id=None))
    # Тип персонала — из должности, а не из формы: от него SLA и мониторинг ЗП.
    card = _linear_request(api, linear_id, staff_type='nonlinear')
    assert card['staff_type'] == 'linear'
    # Справочник формы: руководителю — должности своего отдела и общие, HR — все.
    names = {p['name'] for p in _ok(api.as_(OP_HEAD).get('/requests/meta'))['positions']}
    assert names == {'Менеджер по продажам', 'Курьер'}
    assert len(_ok(api.as_(HR_MGR).get('/requests/meta'))['positions']) == 3
    # Должность сменила тип после черновика — отправка идёт по должности (нелинейному нужны этапы интервью).
    _ok(api.as_(HR_MGR).put('/requests/positions/%s' % linear_id, dict(LINEAR_POSITION, staff_type='nonlinear')))
    response = api.as_(OP_HEAD).post('/requests/%s/submit' % card['id'])
    assert response.status_code == 400 and 'selection.interview_stages' in response.get_json()['fields']


def test_directory_changes_are_journaled_and_new_approver_is_told(api, db):
    position_id = _position(api, LINEAR_POSITION)
    _ok(api.as_(HR_MGR).put('/requests/positions/%s' % position_id, dict(LINEAR_POSITION, salary=320000)))
    audit = db.all("SELECT entity, entity_id, kind, actor_id, payload FROM hrp_audit WHERE entity = 'position' ORDER BY id")
    assert [row[:4] for row in audit] == [('position', position_id, 'created', HR_MGR),
                                          ('position', position_id, 'saved', HR_MGR)]
    assert audit[1][4]['changes'] == [{'field': 'salary', 'old': 300000, 'new': 320000}]
    # Заявка ждёт учредителя; HR ставит отделу продаж директора по развитию — тот узнаёт колоколом.
    card = _linear_request(api, position_id)
    _ok(api.as_(OP_HEAD).post('/requests/%s/submit' % card['id']))
    _ok(api.as_(HR_MGR).put('/requests/settings', {'routes': [{'department_id': OP, 'approver_id': DEV_DIR}]}))
    assert db.one("SELECT COUNT(*) FROM hiring_notifications WHERE user_id = %s AND request_id = %s "
                  "AND kind = 'hrp_approval'", (DEV_DIR, card['id']))[0] == 1
    card = _ok(api.as_(DEV_DIR).get('/requests/%s' % card['id']))
    assert card['current_approver_id'] == DEV_DIR and card['events'][-1]['kind'] == 'approver_changed'
    route = db.one("SELECT entity_id, payload FROM hrp_audit WHERE entity = 'route'")
    assert route[0] == OP and route[1] == {'old': None, 'new': DEV_DIR}
    # Журнал справочников не правится и не удаляется.
    import psycopg2
    with pytest.raises(psycopg2.Error):
        with db._get_cursor() as cur:
            cur.execute("UPDATE hrp_audit SET kind = 'x'")
    with pytest.raises(psycopg2.Error):
        with db._get_cursor() as cur:
            cur.execute("DELETE FROM hrp_audit")


def test_monitoring_file_belongs_to_its_request(api):
    position_id = _position(api, NONLINEAR_POSITION)
    first = _ok(api.as_(IT_HEAD).post('/requests', dict(NONLINEAR_BODY, vacancy_id=position_id)), 201)
    second = _ok(api.as_(IT_HEAD).post('/requests', dict(NONLINEAR_BODY, vacancy_id=position_id)), 201)
    first = _ok(api.as_(HR_MGR).upload('/requests/%s/monitoring' % first['id'],
                                       {'monitoring_min': 650000, 'monitoring_max': 850000}))
    file_id = first['monitoring_file']['id']
    # Файл одной заявки по ссылке другой не отдаётся.
    assert api.as_(IT_HEAD).get('/requests/%s/files/%s' % (second['id'], file_id)).status_code == 404
    assert HR_MGR in first['participant_ids']


def test_monitoring_overdue_is_told_once(api, db, clock):
    position_id = _position(api, NONLINEAR_POSITION)
    card = _ok(api.as_(IT_HEAD).post('/requests', dict(NONLINEAR_BODY, vacancy_id=position_id)), 201)
    assert card['monitoring_due'] == '2026-12-06'
    clock.moment = datetime(2026, 12, 6, 9, 10)
    assert api.hr.sla_overdue() == 0                      # в последний день срока — ещё не просрочка
    clock.moment = datetime(2026, 12, 7, 9, 10)
    assert api.hr.sla_overdue() == 1                      # ответственный HR он же HRD — одно сообщение
    assert [chat for chat, _text, _markup in api.telegram] == [777002]
    assert db.one("SELECT COUNT(*) FROM hiring_notifications WHERE kind = 'hrp_monitoring_overdue'")[0] == 1
    assert _ok(api.as_(HR_MGR).get('/requests/%s' % card['id']))['events'][-1]['kind'] == 'monitoring_overdue'
    assert api.hr.sla_overdue() == 0


# ─── Разбор очереди 1: месячная задача ───────────────────────────────────────

def test_late_approval_goes_to_current_month(api, clock):
    position_id = _position(api, LINEAR_POSITION)
    card = _linear_request(api, position_id)
    _ok(api.as_(OP_HEAD).post('/requests/%s/submit' % card['id']))
    clock.moment = datetime(2027, 1, 5, 11, 0)
    card = _ok(api.as_(FOUNDER).post('/requests/%s/decision' % card['id'], {'decision': 'approve'}))
    # SLA считается от создания (срок уже прошёл), но задача — текущего месяца, не прошедшего.
    assert card['plan_date'] == '2026-12-17' and card['plan_month'] == '2027-01-01'
    assert card['plan']['month'] == '2027-01-01'


def test_cancel_recomputes_live_plan_and_reopens_by_key(api, db, clock):
    position_id = _position(api, LINEAR_POSITION)
    first = _approved(api, position_id, fte_count=1)
    clock.moment = NOW + timedelta(days=2)
    second = _approved(api, position_id, fte_count=2)
    plan_id = first['plan']['id']
    assert second['plan']['id'] == plan_id
    assert db.one("SELECT plan_fte, planned_date FROM hiring_plans WHERE id = %s", (plan_id,)) == (3, date(2026, 12, 17))
    # Отменили заявку с ранним сроком — срок задачи по оставшейся.
    _ok(api.as_(HR_MGR).post('/requests/%s/cancel' % first['id'], {'reason': 'Передумали'}))
    assert db.one("SELECT plan_fte, planned_date FROM hiring_plans WHERE id = %s", (plan_id,)) == (2, date(2026, 12, 19))
    # Отменили последнюю — задача «Отменена»: искать больше не под что.
    _ok(api.as_(HR_MGR).post('/requests/%s/cancel' % second['id'], {'reason': 'Передумали'}))
    assert db.one("SELECT status, status_reason FROM hiring_plans WHERE id = %s", (plan_id,)) == (
        'cancelled', 'Все заявки задачи отменены')
    # Новая заявка того же ключа и месяца — в ту же задачу, задача снова открыта.
    third = _approved(api, position_id, fte_count=1)
    assert third['plan']['id'] == plan_id and third['plan']['status'] == 'open'
    # Удалить задачу, у которой были заявки, нельзя.
    assert api.as_(HR_MGR).delete('/plans/%s' % plan_id).status_code == 409


def test_manual_plan_does_not_duplicate_request_plan(api):
    position_id = _position(api, LINEAR_POSITION)
    other_id = _position(api, dict(LINEAR_POSITION, name='Оператор'))
    _approved(api, position_id)
    duplicate = api.as_(HR_MGR).post('/plans', {'month': '2026-12', 'vacancy_id': position_id, 'department_id': OP,
                                                'plan_fte': 1})
    assert duplicate.status_code == 409 and duplicate.get_json()['code'] == 'HRP_PLAN_EXISTS'
    items = _ok(api.as_(HR_MGR).post('/plans', {'month': '2026-12', 'vacancy_id': other_id, 'department_id': OP,
                                                'plan_fte': 1}), 201)['items']
    manual_id = [row['id'] for row in items if row['vacancy_id'] == other_id][0]
    moved = api.as_(HR_MGR).patch('/plans/%s' % manual_id, {'vacancy_id': position_id})
    assert moved.status_code == 409 and moved.get_json()['code'] == 'HRP_PLAN_EXISTS'


def test_resume_puts_approved_requests_to_work(api, db):
    position_id = _position(api, LINEAR_POSITION)
    card = _approved(api, position_id)
    plan_id = card['plan']['id']
    _ok(api.as_(HR_MGR).post('/plans/%s/status' % plan_id, {'status': 'paused', 'reason': 'Ждём бюджет'}))
    # Рекрутера назначили на приостановленную задачу — заявка ждёт, но смена рекрутера уже в журнале.
    _ok(api.as_(HR_MGR).patch('/plans/%s' % plan_id, {'recruiter_id': REC}))
    card = _ok(api.as_(OP_HEAD).get('/requests/%s' % card['id']))
    assert card['status'] == 'approved' and card['events'][-1]['kind'] == 'recruiter_set'
    # Тот же рекрутер второй раз — без новой записи.
    _ok(api.as_(HR_MGR).patch('/plans/%s' % plan_id, {'recruiter_id': REC}))
    assert db.one("SELECT COUNT(*) FROM hrp_request_events WHERE request_id = %s AND kind = 'recruiter_set'",
                  (card['id'],))[0] == 1
    # Возобновили — заявка «В работе».
    _ok(api.as_(HR_MGR).post('/plans/%s/status' % plan_id, {'status': 'open'}))
    assert _ok(api.as_(OP_HEAD).get('/requests/%s' % card['id']))['status'] == 'in_work'


def test_settle_closes_delivered_request_and_plan(api, db, clock):
    position_id = _position(api, LINEAR_POSITION)
    card = _approved(api, position_id, fte_count=1)
    plan_id = card['plan']['id']
    assert api.hr.settle_plans() == 0                     # факта нет — закрывать нечего
    _hire(db, position_id, datetime(2026, 12, 10, 12, 0))
    clock.moment = datetime(2026, 12, 11, 0, 25)
    assert api.hr.settle_plans() == 1
    card = _ok(api.as_(OP_HEAD).get('/requests/%s' % card['id']))
    assert card['status'] == 'closed' and [f['status'] for f in card['fte']] == ['occupied']
    assert db.one("SELECT status, status_reason FROM hiring_plans WHERE id = %s", (plan_id,)) == ('closed', 'План выполнен')
    assert db.one("SELECT COUNT(*) FROM hiring_notifications WHERE user_id = %s AND kind = 'hrp_closed'", (OP_HEAD,))[0] == 1
    assert api.hr.settle_plans() == 0


def test_carry_moves_each_request_with_its_own_remainder(api, db, clock):
    position_id = _position(api, LINEAR_POSITION)
    first = _approved(api, position_id, fte_count=1)              # срок 17.12
    clock.moment = NOW + timedelta(days=2)
    second = _approved(api, position_id, fte_count=2)             # срок 19.12
    plan_id = first['plan']['id']
    # За декабрь вышел один человек — он закрывает заявку с ранним сроком; сверки не было — сразу перенос.
    _hire(db, position_id, datetime(2026, 12, 20, 12, 0))
    clock.moment = datetime(2027, 1, 1, 0, 30)
    carried = api.hr.carry_over()
    assert [(row['plan_id'], row['fte']) for row in carried] == [(plan_id, 2)]
    new_plan = db.one("SELECT carried_to FROM hiring_plans WHERE id = %s", (plan_id,))[0]
    assert db.all("SELECT request_id, kind, fte, due_date, from_plan_id FROM hiring_plan_items WHERE plan_id = %s",
                  (new_plan,)) == [(second['id'], 'carry', 2, date(2026, 12, 19), plan_id)]
    first = _ok(api.as_(OP_HEAD).get('/requests/%s' % first['id']))
    assert first['status'] == 'closed' and [f['status'] for f in first['fte']] == ['occupied']
    second = _ok(api.as_(OP_HEAD).get('/requests/%s' % second['id']))
    assert second['status'] == 'approved' and second['plan']['id'] == new_plan and second['plan']['plan_fte'] == 2
    assert second['events'][-1]['payload']['fte'] == 2
    # Отмена перенесённой заявки гасит строку живой задачи, декабрь остаётся историей.
    _ok(api.as_(HR_MGR).post('/requests/%s/cancel' % second['id'], {'reason': 'Закрыли направление'}))
    assert float(db.one("SELECT plan_fte FROM hiring_plans WHERE id = %s", (plan_id,))[0]) == 3
    assert db.one("SELECT plan_fte, status FROM hiring_plans WHERE id = %s", (new_plan,)) == (0, 'cancelled')


# ─── Разбор 2: факт, отмена, перенос, доступ стороны заявителя ───────────────

def test_closed_request_keeps_its_hire_when_earlier_request_comes_late(api, db, clock):
    position_id = _position(api, LINEAR_POSITION)
    clock.moment = datetime(2026, 12, 1, 10, 0)
    early = _linear_request(api, position_id, fte_count=1)          # создана 01.12 — срок 15.12
    _ok(api.as_(OP_HEAD).post('/requests/%s/submit' % early['id']))
    clock.moment = NOW
    late = _approved(api, position_id, fte_count=1)                 # 03.12 — срок 17.12
    plan_id = late['plan']['id']
    _hire(db, position_id, datetime(2026, 12, 8, 12, 0))
    clock.moment = datetime(2026, 12, 9, 0, 25)
    assert api.hr.settle_plans() == 1
    assert db.one("SELECT status FROM hiring_plans WHERE id = %s", (plan_id,))[0] == 'closed'
    # Заявку с более ранним сроком утвердили позже: задача открыта снова, но вышедший уже занят прежней заявкой.
    clock.moment = datetime(2026, 12, 12, 11, 0)
    early = _ok(api.as_(FOUNDER).post('/requests/%s/decision' % early['id'], {'decision': 'approve'}))
    assert early['plan']['id'] == plan_id and early['plan']['status'] == 'open'
    clock.moment = datetime(2026, 12, 13, 0, 25)
    assert api.hr.settle_plans() == 0
    assert _ok(api.as_(OP_HEAD).get('/requests/%s' % early['id']))['status'] == 'approved'
    # В январь едет только она — без строки «ничьего» остатка.
    clock.moment = datetime(2027, 1, 1, 0, 30)
    api.hr.carry_over()
    new_plan = db.one("SELECT carried_to FROM hiring_plans WHERE id = %s", (plan_id,))[0]
    assert db.all("SELECT request_id, fte FROM hiring_plan_items WHERE plan_id = %s", (new_plan,)) == [(early['id'], 1)]


def test_reopened_plan_takes_the_new_deadline(api, db, clock):
    position_id = _position(api, LINEAR_POSITION)
    first = _approved(api, position_id, fte_count=1)                # срок 17.12
    plan_id = first['plan']['id']
    _ok(api.as_(HR_MGR).post('/requests/%s/cancel' % first['id'], {'reason': 'Передумали'}))
    with db._get_cursor() as cur:                                   # о просрочке прежнего срока уже сообщали
        cur.execute("UPDATE hiring_plans SET sla_notified_at = %s WHERE id = %s", (datetime(2026, 12, 18, 9, 10), plan_id))
    clock.moment = datetime(2026, 12, 10, 10, 0)
    second = _approved(api, position_id, fte_count=1)               # срок 24.12
    assert second['plan']['id'] == plan_id
    assert db.one("SELECT planned_date, sla_notified_at, status FROM hiring_plans WHERE id = %s", (plan_id,)) == (
        date(2026, 12, 24), None, 'open')
    clock.moment = datetime(2026, 12, 18, 9, 10)
    assert api.hr.sla_overdue() == 0                                # по чужому сроку тревоги нет
    clock.moment = datetime(2026, 12, 25, 9, 10)
    assert api.hr.sla_overdue() == 1                                # по своему — есть (HRD)


def test_cancel_keeps_the_hire_of_a_partly_filled_request(api, db, clock):
    position_id = _position(api, LINEAR_POSITION)
    first = _approved(api, position_id, fte_count=2)                # срок 17.12
    clock.moment = NOW + timedelta(days=2)
    second = _approved(api, position_id, fte_count=1)               # срок 19.12
    plan_id = first['plan']['id']
    _hire(db, position_id, datetime(2026, 12, 5, 12, 0))
    clock.moment = datetime(2026, 12, 8, 11, 0)
    first = _ok(api.as_(HR_MGR).post('/requests/%s/cancel' % first['id'], {'reason': 'Сократили план'}))
    # Вышедший остаётся на штатной единице отменённой заявки и в плане задачи; гаснет только незанятое.
    assert sorted(f['status'] for f in first['fte']) == ['closed', 'occupied']
    assert db.one("SELECT fte, cancelled_at FROM hiring_plan_items WHERE request_id = %s", (first['id'],)) == (1, None)
    assert db.one("SELECT plan_fte, planned_date FROM hiring_plans WHERE id = %s", (plan_id,)) == (2, date(2026, 12, 19))
    # Его найм не достаётся второй заявке.
    clock.moment = datetime(2026, 12, 9, 0, 25)
    assert api.hr.settle_plans() == 0
    assert _ok(api.as_(OP_HEAD).get('/requests/%s' % second['id']))['status'] == 'approved'


def test_late_carry_lands_in_the_current_month(api, db, clock):
    position_id = _position(api, LINEAR_POSITION)
    clock.moment = datetime(2026, 11, 3, 10, 0)
    card = _approved(api, position_id, fte_count=1)
    plan_id = card['plan']['id']
    assert card['plan']['month'] == '2026-11-01'
    _ok(api.as_(HR_MGR).post('/plans/%s/status' % plan_id, {'status': 'paused', 'reason': 'Ждём бюджет'}))
    clock.moment = datetime(2026, 12, 1, 0, 25)
    assert api.hr.carry_over() == []                                # на паузе не переносится
    clock.moment = datetime(2027, 1, 10, 12, 0)
    _ok(api.as_(HR_MGR).post('/plans/%s/status' % plan_id, {'status': 'open'}))
    clock.moment = datetime(2027, 1, 11, 0, 25)
    assert [row['fte'] for row in api.hr.carry_over()] == [1]
    target = db.one("SELECT carried_to FROM hiring_plans WHERE id = %s", (plan_id,))[0]
    # Остаток — в январь, а не в уже подведённый декабрь.
    assert db.one("SELECT month FROM hiring_plans WHERE id = %s", (target,))[0] == date(2027, 1, 1)


def test_author_side_and_observers_keep_access(api, db):
    _add_user(db, APPROVER, 'Руководитель Назначенный')
    position_id = _position(api, LINEAR_POSITION)
    # Суперадмин заводит заявку и ставит руководителем не главу отдела (право HR и суперадмина).
    card = _ok(api.as_(SUPER).post('/requests', {
        'department_id': OP, 'vacancy_id': position_id, 'company_id': 1, 'city': 'Алматы', 'fte_count': 1,
        'desired_start': '2026-12-15', 'work_address': 'Алматы, ул. Абая 1', 'manager_id': APPROVER, 'submit': True}), 201)
    assert card['manager_id'] == APPROVER
    _ok(api.as_(FOUNDER).post('/requests/%s/decision' % card['id'], {'decision': 'return', 'comment': 'Добавьте график'}))
    # Вернули — ждёт и его: он входит в раздел, видит «Вернули вам» и открывает заявку.
    assert api.as_(APPROVER).get('').status_code == 200
    listing = _ok(api.as_(APPROVER).get('/requests', group='waiting'))
    assert [(item['id'], item['returned']) for item in listing['items']] == [(card['id'], True)]
    assert _ok(api.as_(APPROVER).get('/requests/%s' % card['id']))['actions'][:2] == ['edit', 'submit']
    # Наблюдатель открывает заявку и после её отмены — колокол об отмене ведёт в неё.
    observed = _linear_request(api, position_id, observer_ids=[STRANGER])
    _ok(api.as_(HR_MGR).post('/requests/%s/cancel' % observed['id'], {'reason': 'Не нужна'}))
    assert api.as_(STRANGER).get('').status_code == 200
    assert _ok(api.as_(STRANGER).get('/requests/%s' % observed['id']))['status'] == 'cancelled'


def test_cancelled_manual_plan_is_not_revived(api, db):
    position_id = _position(api, LINEAR_POSITION)
    items = _ok(api.as_(HR_MGR).post('/plans', {'month': '2026-12', 'vacancy_id': position_id, 'department_id': OP,
                                                'plan_fte': 5}), 201)['items']
    manual_id = [row['id'] for row in items if row['vacancy_id'] == position_id][0]
    _ok(api.as_(HR_MGR).post('/plans/%s/status' % manual_id, {'status': 'cancelled', 'reason': 'Набор отменили'}))
    card = _approved(api, position_id)
    assert card['plan']['id'] != manual_id and card['plan']['plan_fte'] == 2
    assert db.one("SELECT status, status_reason, plan_fte FROM hiring_plans WHERE id = %s", (manual_id,)) == (
        'cancelled', 'Набор отменили', 5)


def test_absorbed_manual_plan_can_drop_its_manual_part(api, db):
    position_id = _position(api, LINEAR_POSITION)
    items = _ok(api.as_(HR_MGR).post('/plans', {'month': '2026-12', 'vacancy_id': position_id, 'department_id': OP,
                                                'plan_fte': 5}), 201)['items']
    manual_id = [row['id'] for row in items if row['vacancy_id'] == position_id][0]
    card = _approved(api, position_id)                              # заявка легла в ту же задачу: 5 + 2
    assert card['plan']['id'] == manual_id and card['plan']['plan_fte'] == 7
    raised = api.as_(HR_MGR).patch('/plans/%s' % manual_id, {'plan_fte': 8})
    assert raised.status_code == 409 and raised.get_json()['code'] == 'HRP_PLAN_FTE_LOCKED'
    below = api.as_(HR_MGR).patch('/plans/%s' % manual_id, {'plan_fte': 1})
    assert below.status_code == 409 and below.get_json()['code'] == 'HRP_PLAN_BELOW_REQUESTS'
    _ok(api.as_(HR_MGR).patch('/plans/%s' % manual_id, {'plan_fte': 2}))
    assert float(db.one("SELECT plan_fte FROM hiring_plans WHERE id = %s", (manual_id,))[0]) == 2


# ─── Доделки очереди 1 (10.12.2026) ──────────────────────────────────────────

def test_heads_keep_portrait_templates_of_own_positions(api, db, monkeypatch):
    linear = _position(api, LINEAR_POSITION)                                       # отдел продаж
    general = _position(api, dict(LINEAR_POSITION, name='Курьер', department_id=None))
    _position(api, NONLINEAR_POSITION)                                              # IT, нелинейная
    # ТЗ 3.1: глава отдела видит и ведёт шаблоны только линейных должностей своего отдела.
    assert _ok(api.as_(OP_HEAD).get(''))['capabilities']['requests_portraits'] is True
    assert [item['id'] for item in _ok(api.as_(OP_HEAD).get('/requests/portraits'))['items']] == [linear]
    template = {'experience': 'Год в продажах', 'stop_factors': 'Грубость с клиентом'}
    saved = _ok(api.as_(OP_HEAD).put('/requests/positions/%s/portrait' % linear, {'portrait': template}))
    assert saved['portrait'] == template and saved['department_name'] == 'Отдел продаж'
    # Условия должности шаблон не трогает: оклад, договор и отбор — за HR.
    row = db.one("SELECT salary, contract_type, selection FROM hiring_vacancies WHERE id = %s", (linear,))
    assert float(row[0]) == 300000 and row[1] == 'gph' and row[2]['training_days'] == 3
    # Чужая и общая должности — не его; рекрутер шаблонов не ведёт.
    assert api.as_(IT_HEAD).put('/requests/positions/%s/portrait' % linear, {'portrait': {}}).status_code == 403
    assert api.as_(OP_HEAD).put('/requests/positions/%s/portrait' % general, {'portrait': {}}).status_code == 403
    assert api.as_(REC).get('/requests/portraits').status_code == 403
    assert api.as_(REC).put('/requests/positions/%s/portrait' % linear, {'portrait': {}}).status_code == 403
    # HR ведёт все линейные и общие; нелинейной в списке нет — её портрет пишет руководитель в заявке.
    assert {item['id'] for item in _ok(api.as_(HR_MGR).get('/requests/portraits'))['items']} == {linear, general}
    # ФТ-2: новая заявка берёт обновлённый шаблон.
    assert _linear_request(api, linear)['portrait'] == template
    # ТЗ 8.2: журнал справочника — кто и что поменял.
    audit = db.all("SELECT kind, actor_id FROM hrp_audit WHERE entity = 'position' AND entity_id = %s ORDER BY id", (linear,))
    assert audit[-1] == ('portrait_saved', OP_HEAD)
    # HR сохраняет условия должности из окна, открытого до правки главы: портрет в нём прежний и не тронут
    # (portrait_changed = false) — шаблон главы остаётся; без поля портрета — тоже.
    stale = dict(LINEAR_POSITION, salary=320000, portrait_changed=False)
    _ok(api.as_(HR_MGR).put('/requests/positions/%s' % linear, stale))
    row = db.one("SELECT salary, portrait FROM hiring_vacancies WHERE id = %s", (linear,))
    assert float(row[0]) == 320000 and row[1] == template
    conditions = {key: value for key, value in LINEAR_POSITION.items() if key != 'portrait'}
    _ok(api.as_(HR_MGR).put('/requests/positions/%s' % linear, dict(conditions, salary=330000)))
    assert db.one("SELECT portrait FROM hiring_vacancies WHERE id = %s", (linear,))[0] == template
    # Портрет правили в этом окне — пишется он.
    own = {'experience': 'Полгода в продажах'}
    _ok(api.as_(HR_MGR).put('/requests/positions/%s' % linear, dict(LINEAR_POSITION, portrait=own, portrait_changed=True)))
    assert db.one("SELECT portrait FROM hiring_vacancies WHERE id = %s", (linear,))[0] == own
    # Пилот: главам отделов шаблоны не открыты, как и сама вкладка.
    monkeypatch.setattr(access, 'PILOT', True)
    assert api.as_(OP_HEAD).get('/requests/portraits').status_code == 403
    assert _ok(api.as_(HR_MGR).get('/requests/portraits'))['items']


def test_hr_assigns_the_monitoring_responsible(api, db):
    # Ответственный по умолчанию — из «Настроек» и только сотрудник HR (ТЗ 3.3); пусто — HRD.
    assert api.as_(HR_MGR).put('/requests/settings', {'monitoring_hr_id': OP_HEAD}).status_code == 400
    settings = _ok(api.as_(HR_MGR).put('/requests/settings', {'monitoring_hr_id': HR_MGR}))
    assert settings['settings']['monitoring_hr_id'] == HR_MGR and settings['monitoring_hr_name'] == 'Кадровик Кадровиков'
    assert {person['id'] for person in settings['hr_people']} == {HR_HEAD, HR_MGR}
    position_id = _position(api, NONLINEAR_POSITION)
    card = _ok(api.as_(IT_HEAD).post('/requests', dict(NONLINEAR_BODY, vacancy_id=position_id)), 201)
    assert card['approval_step'] == 'monitoring' and card['monitoring_hr_id'] == HR_MGR
    # Заявитель ответственного не меняет; HR — меняет, и только на сотрудника HR.
    assert api.as_(IT_HEAD).post('/requests/%s/monitoring/assign' % card['id'], {'user_id': HR_HEAD}).status_code == 409
    hr_card = _ok(api.as_(HR_MGR).get('/requests/%s' % card['id']))
    assert 'assign_monitoring' in hr_card['actions']
    assert {person['id'] for person in hr_card['monitoring_people']} == {HR_HEAD, HR_MGR}
    assert _ok(api.as_(IT_HEAD).get('/requests/%s' % card['id']))['monitoring_people'] == []
    assert api.as_(HR_MGR).post('/requests/%s/monitoring/assign' % card['id'], {'user_id': REC}).status_code == 400
    card = _ok(api.as_(HR_MGR).post('/requests/%s/monitoring/assign' % card['id'], {'user_id': HR_HEAD}))
    assert card['monitoring_hr_id'] == HR_HEAD and card['monitoring_hr_name'] == 'Глава Кадрова'
    event = card['events'][-1]
    assert event['kind'] == 'monitoring_assigned' and event['payload']['to_name'] == 'Глава Кадрова'
    assert event['payload']['from'] == HR_MGR
    bell = db.one("SELECT COUNT(*) FROM hiring_notifications WHERE user_id = %s AND kind = 'hrp_monitoring' AND request_id = %s",
                  (HR_HEAD, card['id']))[0]
    assert bell == 1
    # «Ждут вас» — у нового ответственного, у прежнего — нет.
    assert _ok(api.as_(HR_HEAD).get('/requests', group='waiting'))['counts']['waiting'] == 1
    assert _ok(api.as_(HR_MGR).get('/requests', group='waiting'))['counts']['waiting'] == 0
    # Мониторинг приложен — шаг у согласующего, назначать больше некого.
    card = _ok(api.as_(HR_HEAD).upload('/requests/%s/monitoring' % card['id'],
                                       {'monitoring_min': 650000, 'monitoring_max': 850000}))
    assert card['approval_step'] == 'department' and 'assign_monitoring' not in card['actions']
    assert api.as_(HR_MGR).post('/requests/%s/monitoring/assign' % card['id'], {'user_id': HR_MGR}).status_code == 409


def test_slow_approval_is_told_once_per_step(api, db, clock):
    settings = _ok(api.as_(HR_MGR).put('/requests/settings', {
        'approval_days': 2, 'routes': [{'department_id': OP, 'approver_id': DEV_DIR}]}))
    assert settings['settings']['approval_days'] == 2
    assert api.as_(HR_MGR).put('/requests/settings', {'approval_days': 0}).status_code == 400
    position_id = _position(api, LINEAR_POSITION)
    card = _linear_request(api, position_id, individual_conditions=True)
    card = _ok(api.as_(OP_HEAD).post('/requests/%s/submit' % card['id']))                  # 03.12, 10:00
    assert card['approval_step'] == 'department' and card['approval_since'] == '2026-12-03'
    assert card['approval_due'] == '2026-12-05' and card['approval_overdue'] is False
    # Срок ещё идёт — тишина.
    clock.moment = datetime(2026, 12, 5, 9, 10)
    assert api.hr.sla_overdue() == 0
    # Срок вышел — согласующему и HRD колокол, Telegram — у кого он есть (HRD); второй раз о том же шаге — нет.
    clock.moment = datetime(2026, 12, 6, 9, 10)
    assert api.hr.sla_overdue() == 1
    assert [chat for chat, _text, _markup in api.telegram] == [777002]
    assert 'Затянулось согласование' in api.telegram[0][1] and 'hr_request=' in api.telegram[0][2]['inline_keyboard'][0][0]['url']
    bell = sorted(row[0] for row in db.all("SELECT user_id FROM hiring_notifications WHERE kind = 'hrp_approval_overdue'"))
    assert bell == [HR_HEAD, DEV_DIR]
    assert api.hr.sla_overdue() == 0
    card = _ok(api.as_(OP_HEAD).get('/requests/%s' % card['id']))
    assert card['approval_overdue'] is True and card['events'][-1]['kind'] == 'approval_overdue'
    # Следующий шаг — свой отсчёт: директор утвердил 06.12, «Индивидуальные условия» у учредителя до 08.12.
    card = _ok(api.as_(DEV_DIR).post('/requests/%s/decision' % card['id'], {'decision': 'approve'}))
    assert card['approval_step'] == 'individual' and card['approval_since'] == '2026-12-06'
    assert card['approval_overdue'] is False
    api.telegram.clear()
    clock.moment = datetime(2026, 12, 9, 9, 10)
    assert api.hr.sla_overdue() == 2
    assert sorted(chat for chat, _text, _markup in api.telegram) == [777002, 777214]
    # Заявка, отправленная до этой доработки (без начала шага), считается от отправки.
    second = _linear_request(api, position_id)
    _ok(api.as_(OP_HEAD).post('/requests/%s/submit' % second['id']))                      # 09.12
    with db._get_cursor() as cur:
        cur.execute("UPDATE hrp_requests SET step_at = NULL, submitted_at = %s WHERE id = %s",
                    (datetime(2026, 12, 1, 12, 0), second['id']))
    api.telegram.clear()
    assert api.hr.sla_overdue() == 1 and 'ждёт решения с 01.12.2026' in api.telegram[0][1]


def _former_employee(db, user_id, name):
    with db._get_cursor() as cur:
        cur.execute("INSERT INTO users (id, name, role, status, department_id) VALUES (%s, %s, 'operator', 'fired', %s)",
                    (user_id, name, OP))


def test_internal_or_former_employee_closes_fte(api, db):
    position_id = _position(api, LINEAR_POSITION)
    card = _approved(api, position_id)                                  # 2 FTE, задача декабря, рекрутера нет
    plan_id = card['plan']['id']
    _add_user(db, 70, 'Иванова Айгерим Сериковна', department_id=OP)
    _former_employee(db, 71, 'Петров Ербол Нурланович')
    rid = card['id']
    # ТЗ 3.3: сотрудник — поиск по первым буквам ФИО; внутренний ресурс — работающие, бывший — и уволенные.
    found = _ok(api.as_(HR_MGR).get('/requests/employees', q='иван айг', variant='internal', request_id=rid))['items']
    assert [person['id'] for person in found] == [70]
    assert _ok(api.as_(HR_MGR).get('/requests/employees', q='Пет', variant='internal', request_id=rid))['items'] == []
    former = _ok(api.as_(HR_MGR).get('/requests/employees', q='ербол', variant='former', request_id=rid))['items']
    assert [(person['id'], person['fired']) for person in former] == [(71, True)]
    assert _ok(api.as_(HR_MGR).get('/requests/employees', q='и', variant='internal', request_id=rid))['items'] == []
    # Знаки шаблона LIKE — буквально: «___» не «любые три буквы», «%ан» не «содержит ан».
    for pattern in ('___', '%ан', 'ив%'):
        assert _ok(api.as_(HR_MGR).get('/requests/employees', q=pattern, variant='former', request_id=rid))['items'] == []
    # Список штата и уволенных — только под закрытие FTE конкретной заявки и только тем, кто вправе её закрыть.
    assert api.as_(HR_MGR).get('/requests/employees', q='иван').status_code == 400
    assert api.as_(OP_HEAD).get('/requests/employees', q='иван', request_id=rid).status_code == 403
    # Заявитель FTE не закрывает; уволенного внутренним ресурсом не отметить; без варианта — нельзя.
    assert 'close_internal' not in _ok(api.as_(OP_HEAD).get('/requests/%s' % card['id']))['actions']
    assert api.as_(OP_HEAD).post('/requests/%s/internal' % card['id'],
                                 {'variant': 'internal', 'employee_id': 70}).status_code == 409
    bad = api.as_(HR_MGR).post('/requests/%s/internal' % card['id'], {'variant': 'internal', 'employee_id': 71})
    assert bad.status_code == 400 and 'employee_id' in bad.get_json()['fields']
    no_variant = api.as_(HR_MGR).post('/requests/%s/internal' % card['id'], {'employee_id': 70})
    assert no_variant.status_code == 400 and 'variant' in no_variant.get_json()['fields']
    # HR закрывает одну FTE внутренним ресурсом: штатная единица занята им, факт задачи 1, заявка ещё в плане.
    card = _ok(api.as_(HR_MGR).post('/requests/%s/internal' % card['id'],
                                    {'variant': 'internal', 'employee_id': 70, 'comment': 'Перевод из СЗоВ'}))
    assert card['status'] == 'approved' and card['plan']['fact'] == 1
    assert sorted((f['status'], f['employee_name'] or '') for f in card['fte']) == [
        ('occupied', 'Иванова Айгерим Сериковна'), ('open', '')]
    assert card['closures'][0]['variant_label'] == 'Внутренний ресурс' and card['closures'][0]['comment'] == 'Перевод из СЗоВ'
    assert card['events'][-1]['kind'] == 'internal_closed' and card['events'][-1]['payload']['employee_name']
    assert api.as_(HR_MGR).post('/requests/%s/internal' % card['id'],
                                {'variant': 'internal', 'employee_id': 70}).status_code == 409
    # Рекрутер задачи закрывает вторую FTE бывшим сотрудником — заявка и задача закрываются сразу, без ночной сверки.
    _ok(api.as_(HR_MGR).patch('/plans/%s' % plan_id, {'recruiter_id': REC}))
    assert 'close_internal' in _ok(api.as_(REC).get('/requests/%s' % card['id']))['actions']
    assert _ok(api.as_(REC).get('/requests/employees', q='ербол', variant='former', request_id=rid))['items']
    # Другой рекрутер заявку видит (она в плане найма), но искать по ней сотрудников не может.
    _add_user(db, 11, 'Второй Рекрутер')
    with db._get_cursor() as cur:
        cur.execute("INSERT INTO hiring_people (user_id, kind, is_active, granted_at, updated_at) "
                    "VALUES (11, 'staff', TRUE, now(), now())")
    assert api.as_(11).get('/requests/%s' % rid).status_code == 200
    assert api.as_(11).get('/requests/employees', q='ербол', variant='former', request_id=rid).status_code == 403
    card = _ok(api.as_(REC).post('/requests/%s/internal' % card['id'], {'variant': 'former', 'employee_id': 71}))
    assert card['status'] == 'closed' and {f['status'] for f in card['fte']} == {'occupied'}
    assert db.one("SELECT status, status_reason FROM hiring_plans WHERE id = %s", (plan_id,)) == ('closed', 'План выполнен')
    plan = _ok(api.as_(HR_MGR).get('/plans/%s/card' % plan_id))
    assert plan['fact'] == 2 and plan['internal_closed'] == 2 and plan['remainder'] == 0
    assert 'close_internal' not in card['actions'] and 'undo_internal' not in card['actions']
    # Рабочий стол рекрутера считает их в факте задачи.
    desk_plan = [row for row in _ok(api.as_(REC).get('/desk', month='2026-12'))['plans'] if row['id'] == plan_id][0]
    assert desk_plan['fact'] == 2 and desk_plan['remaining'] == 0


def test_internal_closure_counts_for_its_own_request(api, db, clock):
    position_id = _position(api, LINEAR_POSITION)
    first = _approved(api, position_id, fte_count=1)                    # срок 17.12
    clock.moment = NOW + timedelta(days=2)
    second = _approved(api, position_id, fte_count=1)                   # та же задача, срок 19.12
    assert first['plan']['id'] == second['plan']['id']
    _add_user(db, 70, 'Иванова Айгерим Сериковна', department_id=OP)
    second = _ok(api.as_(HR_MGR).post('/requests/%s/internal' % second['id'], {'variant': 'internal', 'employee_id': 70}))
    # Закрыта именно вторая заявка (её сотрудник); первая, хоть срок у неё раньше, ждёт найма.
    assert second['status'] == 'closed'
    assert _ok(api.as_(HR_MGR).get('/requests/%s' % first['id']))['status'] == 'approved'
    _hire(db, position_id, datetime(2026, 12, 6, 12, 0))
    api.hr.settle_plans(datetime(2026, 12, 6, 23, 0))
    assert _ok(api.as_(HR_MGR).get('/requests/%s' % first['id']))['status'] == 'closed'


def test_hr_undoes_a_mistaken_internal_closure_of_this_month_only(api, db, clock):
    position_id = _position(api, LINEAR_POSITION)
    card = _approved(api, position_id, fte_count=3)
    _add_user(db, 70, 'Иванова Айгерим Сериковна', department_id=OP)
    _add_user(db, 72, 'Сидорова Мария', department_id=OP)
    card = _ok(api.as_(HR_MGR).post('/requests/%s/internal' % card['id'], {'variant': 'internal', 'employee_id': 70}))
    closure_id = card['closures'][0]['id']
    assert 'undo_internal' in card['actions'] and card['closures'][0]['undoable'] is True
    assert 'undo_internal' not in _ok(api.as_(OP_HEAD).get('/requests/%s' % card['id']))['actions']
    path = '/requests/%s/internal/%s/cancel' % (card['id'], closure_id)
    assert api.as_(HR_MGR).post(path, {}).status_code == 400
    card = _ok(api.as_(HR_MGR).post(path, {'reason': 'Не тот сотрудник'}))
    assert {f['status'] for f in card['fte']} == {'open'} and card['plan']['fact'] == 0
    assert card['closures'][0]['cancelled_at'] and card['closures'][0]['undoable'] is False
    assert card['events'][-1]['kind'] == 'internal_undone' and card['events'][-1]['comment'] == 'Не тот сотрудник'
    assert api.as_(HR_MGR).post(path, {'reason': 'ещё раз'}).status_code == 404
    # Закрытие декабря после переноса остатка — уже в итогах месяца: отменить нельзя, в январь едут 2 FTE.
    card = _ok(api.as_(HR_MGR).post('/requests/%s/internal' % card['id'], {'variant': 'internal', 'employee_id': 72}))
    december = card['closures'][-1]['id']
    clock.moment = datetime(2027, 1, 1, 0, 30)
    assert api.hr.carry_over()[0]['fte'] == 2
    card = _ok(api.as_(HR_MGR).get('/requests/%s' % card['id']))
    assert card['plan']['month'] == '2027-01-01' and card['plan']['plan_fte'] == 2
    assert 'undo_internal' not in card['actions'] and card['closures'][-1]['undoable'] is False
    assert api.as_(HR_MGR).post('/requests/%s/internal/%s/cancel' % (card['id'], december),
                                {'reason': 'x'}).status_code == 409


def test_recruiter_keeps_subtasks_of_the_monthly_task(api, db, clock):
    position_id = _position(api, LINEAR_POSITION)
    card = _approved(api, position_id)                                  # срок задачи 17.12
    plan_id = card['plan']['id']
    _ok(api.as_(HR_MGR).patch('/plans/%s' % plan_id, {'recruiter_id': REC}))
    assert api.as_(OP_HEAD).post('/plans/%s/subtasks' % plan_id, {'kind': 'search'}).status_code == 403
    # ФТ-8: рекрутер заводит «Поиск» — название по виду, срок — срок задачи, исполнитель — он сам.
    plan = _ok(api.as_(REC).post('/plans/%s/subtasks' % plan_id, {'kind': 'search'}), 201)
    search = plan['subtasks'][0]
    assert (search['title'], search['due_date'], search['assignee_id'], search['status']) == (
        'Поиск кандидатов', '2026-12-17', REC, 'open')
    assert plan['can_manage_subtasks'] is True and {p['id'] for p in plan['subtask_people']} >= {REC, HR_HEAD, HR_MGR}
    # «Другое» без названия и срок в прошлом — нельзя.
    assert api.as_(REC).post('/plans/%s/subtasks' % plan_id, {'kind': 'other'}).status_code == 400
    assert api.as_(REC).post('/plans/%s/subtasks' % plan_id, {'kind': 'offer', 'due_date': '2026-12-01'}).status_code == 400
    # Поручить можно рекрутеру задачи и HR — у них задача открывается; чужому рекрутеру — нет.
    _add_user(db, 11, 'Второй Рекрутер')
    with db._get_cursor() as cur:
        cur.execute("INSERT INTO hiring_people (user_id, kind, is_active, granted_at, updated_at) "
                    "VALUES (11, 'staff', TRUE, now(), now())")
    assert api.as_(HR_MGR).post('/plans/%s/subtasks' % plan_id, {'kind': 'offer', 'assignee_id': 11}).status_code == 400
    assert api.as_(11).get('/plans/%s/card' % plan_id).status_code == 403
    plan = _ok(api.as_(REC).post('/plans/%s/subtasks' % plan_id,
                                 {'kind': 'offer', 'due_date': '2026-12-10', 'assignee_id': HR_HEAD}), 201)
    offer = plan['subtasks'][1]
    assert db.one("SELECT COUNT(*) FROM hiring_notifications WHERE user_id = %s AND kind = 'hrp_subtask'",
                  (HR_HEAD,))[0] == 1
    # Чужой подзадачу не отмечает; HR — отмечает; срок меняют только рекрутер задачи и HR.
    assert api.as_(11).patch('/plans/%s/subtasks/%s' % (plan_id, offer['id']), {'status': 'done'}).status_code == 403
    plan = _ok(api.as_(HR_HEAD).patch('/plans/%s/subtasks/%s' % (plan_id, offer['id']), {'status': 'done'}))
    assert plan['subtasks'][1]['status'] == 'done' and plan['subtasks'][1]['done_by_name'] == 'Глава Кадрова'
    assert api.as_(11).patch('/plans/%s/subtasks/%s' % (plan_id, search['id']), {'due_date': '2026-12-20'}).status_code == 403
    # Просрочка «Поиска» — исполнителю колокол и Telegram, один раз; новый срок снимает отметку.
    clock.moment = datetime(2026, 12, 18, 9, 10)
    api.telegram.clear()
    api.hr.sla_overdue()
    assert any(chat == 777010 and 'Просрочена подзадача найма' in text for chat, text, _m in api.telegram)
    assert db.one("SELECT COUNT(*) FROM hiring_notifications WHERE user_id = %s AND kind = 'hrp_subtask_overdue'",
                  (REC,))[0] == 1
    api.telegram.clear()
    api.hr.sla_overdue()
    assert not any('Просрочена подзадача' in text for _chat, text, _m in api.telegram)
    plan = _ok(api.as_(REC).patch('/plans/%s/subtasks/%s' % (plan_id, search['id']), {'due_date': '2026-12-22'}))
    assert plan['subtasks'][0]['overdue'] is False
    assert db.one("SELECT overdue_notified_at FROM hrp_plan_subtasks WHERE id = %s", (search['id'],))[0] is None
    # Отменённая подзадача назад не открывается; журнал справочников — кто и что делал.
    _ok(api.as_(REC).patch('/plans/%s/subtasks/%s' % (plan_id, search['id']), {'status': 'cancelled'}))
    assert api.as_(REC).patch('/plans/%s/subtasks/%s' % (plan_id, search['id']), {'status': 'open'}).status_code == 409
    kinds = [row[0] for row in db.all("SELECT kind FROM hrp_audit WHERE entity = 'plan_subtask' ORDER BY id")]
    assert kinds == ['created', 'created', 'done', 'saved', 'cancelled']
    # В закрытую задачу подзадачи не добавить.
    _ok(api.as_(HR_MGR).post('/plans/%s/status' % plan_id, {'status': 'cancelled', 'reason': 'Набор отменили'}))
    assert api.as_(HR_MGR).post('/plans/%s/subtasks' % plan_id, {'kind': 'search'}).status_code == 409


def test_hr_keeps_directories_of_hiring_and_dismissal(api, db):
    # Засев ТЗ 3.1 и 5.6: договоры ТД/ГПХ/СМЗ, семь шагов увольнения (IT — отдел по коду), две причины увольнения.
    data = _ok(api.as_(HR_MGR).get('/requests/directories'))
    assert [row['short'] for row in data['contract_types']] == ['ТД', 'ГПХ', 'СМЗ']
    steps = data['offboarding_steps']
    assert len(steps) == 7 and steps[0]['department_id'] == IT and steps[0]['offset_text'] == 'в день события'
    handover = [step for step in steps if step['executor'] == 'manager'][0]
    assert handover['title'] == 'Передача дел' and handover['offset_text'] == 'за 1 дн. до'
    assert {row['code'] for row in data['dismissal_reasons']} == {'own_wish', 'probation_failed'}
    assert api.as_(OP_HEAD).get('/requests/directories').status_code == 403
    # «Иной» тип договора заводит HR (код — латиницей); выключенный в новую заявку не попадёт.
    assert api.as_(HR_MGR).post('/requests/directories/contract_types',
                                {'code': 'Подряд', 'short_name': 'ДП', 'name': 'Договор подряда'}).status_code == 400
    data = _ok(api.as_(HR_MGR).post('/requests/directories/contract_types',
                                    {'code': 'podryad', 'short_name': 'ДП', 'name': 'Договор подряда'}), 201)
    assert 'podryad' in {row['code'] for row in data['contract_types']}
    assert 'podryad' in {row['code'] for row in _ok(api.as_(OP_HEAD).get('/requests/meta'))['contract_types']}
    _ok(api.as_(HR_MGR).put('/requests/directories/contract_types/gph',
                            {'short_name': 'ГПХ', 'name': 'Договор ГПХ', 'is_active': False}))
    position_id = _position(api, LINEAR_POSITION)                       # у должности договор ГПХ
    card = _linear_request(api, position_id)
    refused = api.as_(OP_HEAD).post('/requests/%s/submit' % card['id'])
    assert refused.status_code == 400 and 'contract_type' in refused.get_json()['fields']
    # Шаг увольнения: исполнитель, срок относительно последнего дня, договоры (без договора — нельзя).
    assert api.as_(HR_MGR).post('/requests/directories/offboarding',
                                {'title': 'Сдать пропуск', 'executor': 'hr', 'contract_types': []}).status_code == 400
    data = _ok(api.as_(HR_MGR).post('/requests/directories/offboarding', {
        'title': 'Сдать пропуск', 'executor': 'department', 'department_id': HR, 'offset_days': -2,
        'contract_types': ['podryad', 'of']}), 201)
    step = data['offboarding_steps'][-1]
    assert step['offset_text'] == 'за 2 дн. до' and step['contract_types'] == ['of', 'podryad'] and step['department_id'] == HR
    # Причина увольнения: инициатор обязателен.
    assert api.as_(HR_MGR).post('/requests/directories/reasons', {'name': 'Переезд'}).status_code == 400
    data = _ok(api.as_(HR_MGR).post('/requests/directories/reasons', {'name': 'Переезд', 'initiator': 'employee'}), 201)
    assert data['dismissal_reasons'][-1]['name'] == 'Переезд'
    # Ролевой чек-лист должности (ТЗ 3.1): пустые строки отбрасываются; в заявке — чек-лист приёма из должности.
    position = _ok(api.as_(HR_MGR).put('/requests/positions/%s' % position_id, dict(LINEAR_POSITION, checklists={
        'hire': [{'department_id': IT, 'text': 'Учётки и доступы', 'offset_days': -1}, {'text': '   '}],
        'dismissal': [{'department_id': IT, 'text': 'Забрать технику', 'offset_days': 0, 'required': False}]})))
    assert [item['text'] for item in position['checklists']['hire']] == ['Учётки и доступы']
    assert position['checklists']['dismissal'][0]['required'] is False
    card = _ok(api.as_(OP_HEAD).get('/requests/%s' % card['id']))
    assert card['hire_checklist'][0]['offset_text'] == 'за 1 дн. до' and card['hire_checklist'][0]['department_name'] == 'IT'
    # Правка должности без чек-листа его не стирает.
    _ok(api.as_(HR_MGR).put('/requests/positions/%s' % position_id, dict(LINEAR_POSITION, salary=310000)))
    assert len(_ok(api.as_(OP_HEAD).get('/requests/%s' % card['id']))['hire_checklist']) == 1
    # ТЗ 8.2: журнал справочников; повторный разворот схемы засев не повторяет.
    kinds = {(row[0], row[1]) for row in db.all("SELECT entity, kind FROM hrp_audit")}
    assert {('contract_type', 'created'), ('contract_type', 'saved'), ('offboarding_step', 'created'),
            ('dismissal_reason', 'created')} <= kinds
    assert db.one("SELECT COUNT(*) FROM hrp_audit WHERE entity = 'position' AND strpos(payload::text, 'checklists') > 0")[0] == 1
    with db._get_cursor() as cur:
        schema.init_hr_process_schema(cur)
    assert len(_ok(api.as_(HR_MGR).get('/requests/directories'))['offboarding_steps']) == 8


def test_offboarding_contract_order_is_not_a_change(api, db):
    # Договоры шага — множество: засев пишет их по порядку, а пересохранение в другом порядке — не правка для журнала.
    steps = _ok(api.as_(HR_MGR).get('/requests/directories'))['offboarding_steps']
    assert all(step['contract_types'] == sorted(step['contract_types']) for step in steps)
    step = [row for row in steps if len(row['contract_types']) > 1][0]
    _ok(api.as_(HR_MGR).put('/requests/directories/offboarding/%s' % step['id'], {
        'title': step['title'], 'executor': step['executor'], 'department_id': step['department_id'],
        'executor_label': step.get('executor_label') or '', 'offset_days': step['offset_days'],
        'contract_types': list(reversed(step['contract_types'])), 'required': step['required'], 'is_active': True}))
    payload = db.one("SELECT payload FROM hrp_audit WHERE entity = 'offboarding_step' AND entity_id = %s "
                     "ORDER BY id DESC LIMIT 1", (step['id'],))[0]
    assert 'contract_types' not in {change['field'] for change in payload['changes']}


def test_one_employee_takes_one_place_across_requests(api, db):
    first = _approved(api, _position(api, LINEAR_POSITION))                       # 2 FTE
    second = _approved(api, _position(api, dict(LINEAR_POSITION, name='Старший менеджер')), fte_count=1)
    assert first['plan']['id'] != second['plan']['id']
    _add_user(db, 70, 'Иванова Айгерим Сериковна', department_id=OP)
    first = _ok(api.as_(HR_MGR).post('/requests/%s/internal' % first['id'], {'variant': 'internal', 'employee_id': 70}))
    assert first['status'] == 'approved'
    # Сотрудник уже занял место в другой действующей заявке — второе закрытие задвоило бы факт.
    duplicate = api.as_(HR_MGR).post('/requests/%s/internal' % second['id'], {'variant': 'internal', 'employee_id': 70})
    assert duplicate.status_code == 409 and 'employee_id' in duplicate.get_json()['fields']
    # Ошибочное закрытие отменили — сотрудник свободен для другой заявки.
    _ok(api.as_(HR_MGR).post('/requests/%s/internal/%s/cancel' % (first['id'], first['closures'][0]['id']),
                             {'reason': 'Не та заявка'}))
    second = _ok(api.as_(HR_MGR).post('/requests/%s/internal' % second['id'], {'variant': 'internal', 'employee_id': 70}))
    assert second['status'] == 'closed'


def test_bell_skips_people_who_left(api, db):
    _add_user(db, 73, 'Ушедший Сотрудник')
    with db._get_cursor() as cur:
        cur.execute("UPDATE users SET status = 'fired' WHERE id = 73")
    with db._get_cursor() as cur:
        assert api.hr._reachable(cur, [REC, 73, None]) == [REC]
        assert api.hr._reachable(cur, []) == []


def test_settings_save_keeps_a_responsible_who_left_hr(api, db):
    _ok(api.as_(HR_HEAD).put('/requests/settings', {'monitoring_hr_id': HR_MGR}))
    with db._get_cursor() as cur:
        cur.execute("UPDATE users SET department_id = %s WHERE id = %s", (OP, HR_MGR))
    settings = _ok(api.as_(HR_HEAD).get('/requests/settings'))
    assert settings['settings']['monitoring_hr_id'] == HR_MGR and settings['monitoring_hr_name'] == 'Кадровик Кадровиков'
    assert HR_MGR not in {person['id'] for person in settings['hr_people']}
    # Форма присылает прежнего ответственного вместе со сроками — сроки сохраняются (система его и так пропускает).
    assert _ok(api.as_(HR_HEAD).put('/requests/settings', {'monitoring_hr_id': HR_MGR, 'approval_days': 4}))[
        'settings']['approval_days'] == 4
    # Новый выбор — только сотрудник HR; «HRD» (пусто) — можно.
    assert api.as_(HR_HEAD).put('/requests/settings', {'monitoring_hr_id': OP_HEAD}).status_code == 400
    assert _ok(api.as_(HR_HEAD).put('/requests/settings', {'monitoring_hr_id': None}))['settings']['monitoring_hr_id'] is None


def test_open_subtasks_follow_the_new_recruiter_and_the_carry(api, db, clock):
    card = _approved(api, _position(api, LINEAR_POSITION))                         # 2 FTE, задача декабря
    plan_id = card['plan']['id']
    _ok(api.as_(HR_MGR).patch('/plans/%s' % plan_id, {'recruiter_id': REC}))
    search = _ok(api.as_(REC).post('/plans/%s/subtasks' % plan_id, {'kind': 'search'}), 201)['subtasks'][0]
    offer = _ok(api.as_(REC).post('/plans/%s/subtasks' % plan_id, {'kind': 'offer', 'assignee_id': HR_HEAD}),
                201)['subtasks'][1]
    done = _ok(api.as_(REC).post('/plans/%s/subtasks' % plan_id, {'kind': 'other', 'title': 'Созвон с отделом'}),
               201)['subtasks'][2]
    _ok(api.as_(REC).patch('/plans/%s/subtasks/%s' % (plan_id, done['id']), {'status': 'done'}))
    # Сменили рекрутера: его открытые подзадачи — новому (прежний задачу больше не откроет), чужие и выполненные — как были.
    _add_user(db, 11, 'Второй Рекрутер')
    with db._get_cursor() as cur:
        cur.execute("INSERT INTO hiring_people (user_id, kind, is_active, granted_at, updated_at) "
                    "VALUES (11, 'staff', TRUE, now(), now())")
    _ok(api.as_(HR_MGR).patch('/plans/%s' % plan_id, {'recruiter_id': 11}))
    assert dict(db.all("SELECT id, assignee_id FROM hrp_plan_subtasks")) == {
        search['id']: 11, offer['id']: HR_HEAD, done['id']: REC}
    assert api.as_(REC).get('/plans/%s/card' % plan_id).status_code == 200      # его выполненная подзадача — в задаче
    assert {row['id']: row['assignee_id'] for row in _ok(api.as_(11).get('/plans/%s/card' % plan_id))['subtasks']}[
        search['id']] == 11
    # Перенос остатка (ФТ-7): открытые подзадачи едут в задачу января, выполненная остаётся в декабре.
    clock.moment = datetime(2027, 1, 1, 0, 30)
    assert api.hr.carry_over()[0]['fte'] == 2
    january = db.one("SELECT id FROM hiring_plans WHERE month = %s", (date(2027, 1, 1),))[0]
    assert dict(db.all("SELECT id, plan_id FROM hrp_plan_subtasks")) == {
        search['id']: january, offer['id']: january, done['id']: plan_id}
    assert [row['id'] for row in _ok(api.as_(11).get('/plans/%s/card' % january))['subtasks']] == [search['id'], offer['id']]


def test_overdue_runs_recheck_each_row_under_lock(api, db, clock, monkeypatch):
    from hr_process import queries as hr_queries
    position_id = _position(api, LINEAR_POSITION)
    # Согласование: выборка нашла заявку, а шаг к замку уже свежий (утвердили, новый круг) — о нём рано.
    _ok(api.as_(HR_MGR).put('/requests/settings', {'approval_days': 2}))
    waiting = _linear_request(api, position_id)
    _ok(api.as_(OP_HEAD).post('/requests/%s/submit' % waiting['id']))              # шаг начат 03.12, 10:00
    monkeypatch.setattr(hr_queries, 'approval_overdue', lambda cursor, cutoff: [waiting['id']])
    # Подзадача: выборка нашла её, а срок к замку — сегодня (перенесли) — не просрочена.
    plan_id = _approved(api, position_id)['plan']['id']
    _ok(api.as_(HR_MGR).patch('/plans/%s' % plan_id, {'recruiter_id': REC}))
    search = _ok(api.as_(REC).post('/plans/%s/subtasks' % plan_id, {'kind': 'search', 'due_date': '2026-12-05'}),
                 201)['subtasks'][0]
    monkeypatch.setattr(hr_queries, 'subtasks_overdue', lambda cursor, today: [search['id']])
    clock.moment = datetime(2026, 12, 5, 9, 10)
    api.telegram.clear()
    assert api.hr.sla_overdue() == 0 and api.telegram == []
    assert db.one("SELECT step_notified_at FROM hrp_requests WHERE id = %s", (waiting['id'],))[0] is None
    assert db.one("SELECT overdue_notified_at FROM hrp_plan_subtasks WHERE id = %s", (search['id'],))[0] is None
    assert db.one("SELECT COUNT(*) FROM hiring_notifications "
                  "WHERE kind IN ('hrp_approval_overdue', 'hrp_subtask_overdue')")[0] == 0
