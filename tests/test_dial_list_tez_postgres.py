# -*- coding: utf-8 -*-
"""Автообзвон Тез КЦ (15.10.2026) на настоящем PostgreSQL: перевод отдела из удалённого КЦ,
база без ИИН, проверка поездок в TEZ APP, автоцикл, итоги с датой, офферы, WhatsApp, сводки
руководителя. Binotel, TEZ APP и ChatApp — подделки без сети.

Запуск: DIAL_LIST_TEST_PORT=<порт локального PostgreSQL> pytest tests/test_dial_list_tez_postgres.py
(пользователь postgres без пароля; каждый тест — в своей схеме, схема удаляется)."""
import contextlib
import json
import os
import sys
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dial_list import schema as dial_schema  # noqa: E402
from dial_list import service as dial_service  # noqa: E402
from dial_list.sign_check import SignChecker  # noqa: E402

PORT = os.environ.get('DIAL_LIST_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (DIAL_LIST_TEST_PORT)')

TEZ, RCC = 560, 1954
OPERATOR, OTHER = 530, 531
GUARDED = '3.22.36'

BASE_DDL = '''
    CREATE TABLE departments (id integer PRIMARY KEY, name text NOT NULL, code text,
                              is_active boolean DEFAULT TRUE);
    CREATE TABLE test_phone_numbers (phone_key varchar(10) UNIQUE);
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, login text, role text,
                        status text NOT NULL DEFAULT 'working', department_id integer,
                        sip_number text, rate numeric);
    CREATE TABLE sip_department_config (department_id integer PRIMARY KEY, provider text,
                                        sip_server text, ring_timeout_rings smallint);
    INSERT INTO departments (id, name, code) VALUES (560, 'Тез КЦ', 'tez'), (1954, 'Удаленный КЦ', 'remote_cc');
    INSERT INTO sip_department_config VALUES (560, 'binotel', 'sip53.binotel.com', NULL),
                                             (1954, 'binotel', 'sip53.binotel.com', NULL);
    INSERT INTO users (id, name, login, role, status, department_id, sip_number) VALUES
        (1, 'Админ', 'admin', 'admin', 'working', NULL, NULL),
        (530, 'Ашимова Айгерим', 'aigerim', 'operator', 'working', 560, '601'),
        (531, 'Серикова Сауле', 'saule', 'operator', 'working', 560, '602');
    -- Привязка сотрудников ChatApp к нашим (db/schema.py, ведёт сбор чатов ChatApp).
    CREATE TABLE chatapp_operator_map (employee_id bigint PRIMARY KEY, employee_name text, email text,
                                       role_name text, user_id integer REFERENCES users(id) ON DELETE SET NULL,
                                       is_bot boolean NOT NULL DEFAULT FALSE, updated_by integer,
                                       updated_at timestamptz NOT NULL DEFAULT now());
'''


class _Db:
    _SIP_INACTIVE_STATUSES = ('fired', 'dismissal')

    def __init__(self, schema):
        self.schema = schema

    def connect(self):
        import psycopg2
        conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres',
                                connect_timeout=3)
        with conn.cursor() as cur:
            cur.execute('SET search_path TO ' + self.schema)
            cur.execute("SET statement_timeout TO '10s'")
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


class _Binotel:
    def __init__(self):
        self.live, self.originated, self.extras, self.refuse = {}, [], [], None

    def originate_internal_to_external(self, internal_number, external_number, **extra):
        if self.refuse is not None:
            raise self.refuse
        self.originated.append((internal_number, external_number))
        self.extras.append(dict(extra))
        return 'gc-%d-%s' % (len(self.originated), uuid.uuid4().hex[:6])

    def call_details(self, general_call_ids, max_wait=None, timeout=None):
        ids = general_call_ids if isinstance(general_call_ids, (list, tuple)) else [general_call_ids]
        return {str(g): dict(self.live[str(g)], general_call_id=str(g)) for g in ids if str(g) in self.live}


class _TezApp:
    """TEZ APP /drivers/first-orders без сети: answers — номер → {'month', 'prev', 'last_before'}; by_month — свои
    ответы на месяц запроса ('YYYY-MM' → такой же словарь), иначе answers."""

    def __init__(self):
        self.answers, self.asked, self.by_month = {}, [], {}

    def fetch(self, phones, month, timeout=None):
        self.asked.append((sorted(phones), month, timeout))
        answers = self.by_month.get(month, self.answers)
        return {p: answers[p] for p in phones if p in answers}


class _ChatApp:
    def __init__(self):
        self.sent, self.files = [], []
        # Назначения ответственного: (лицензия, чат, сотрудник, таймаут); responsible_errors — что бросить
        # на очередной вызов (по порядку; пусто — успех).
        self.responsible, self.responsible_errors = [], []
        # Имена чатов (#469, п. 7): (лицензия, чат, имя, таймаут); name_errors — что бросить на очередной вызов.
        self.names, self.name_errors = [], []
        self.templates = [{"id": "tpl-bonus", "elementName": "bonus", "data": "Здравствуйте, {{1}}! Бонус за выход",
                           "languageCode": "ru", "status": "APPROVED", "templateType": "TEXT"}]

    def active_messenger_licenses(self, only_license_ids=None):
        return [(70651, 'caWhatsApp', 'Отдел продаж', '77000000000'), (70652, 'telegram', 'Бот', None)]

    def list_templates(self, license_id, messenger_type='caWhatsApp'):
        return [dict(t) for t in self.templates]

    def send_template(self, license_id, phone, template_id, params=None, tracking=None,
                      messenger_type='caWhatsApp', file=None):
        self.sent.append((license_id, phone, template_id, list(params or [])))
        self.files.append(file)
        return 'wa-%d' % len(self.sent)

    def set_chat_responsible(self, license_id, chat_id, employee_id, messenger_type='caWhatsApp', timeout=None):
        self.responsible.append((license_id, chat_id, employee_id, timeout))
        if self.responsible_errors:
            raise self.responsible_errors.pop(0)
        return True

    def set_chat_name(self, license_id, chat_id, name, messenger_type='caWhatsApp', timeout=None):
        self.names.append((license_id, chat_id, name, timeout))
        if self.name_errors:
            raise self.name_errors.pop(0)
        return True


def _sync(fn):
    fn()


class _EmployeeRefresh:
    """wa_employee_refresh без ChatApp: on_call — привязка, которую «найдёт» освежение справочника
    ({employee_id: user_id}); calls — сколько раз его звали."""

    def __init__(self, db):
        self.db, self.on_call, self.calls = db, {}, 0

    def __call__(self):
        self.calls += 1
        with self.db._get_cursor() as cur:
            for employee_id, user_id in self.on_call.items():
                cur.execute("INSERT INTO chatapp_operator_map (employee_id, employee_name, user_id) VALUES (%s, %s, %s)",
                            (employee_id, 'Новичок', user_id))
        return len(self.on_call)


class _Env:
    def __init__(self, db, svc, binotel, tez, chatapp):
        self.db, self.svc, self.binotel, self.tez, self.chatapp = db, svc, binotel, tez, chatapp

    def q(self, sql, params=None):
        with self.db._get_cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall() if cur.description else None

    def one(self, sql, params=None):
        rows = self.q(sql, params)
        return rows[0] if rows else None

    def enroll(self, **settings):
        """Тез КЦ — как на проде 01.10.2026 (удалённый КЦ без данных) — переводит админ."""
        self.svc.enroll_department(TEZ, changed_by=1, profile='tez')
        if settings:
            self.svc.save_department_settings(TEZ, settings, changed_by=1)

    def leads(self, count, start=1):
        rows = [(i, f'Водитель{i} Имя{i}', f'8701000{i:04d}', f'7701000{i:04d}')
                for i in range(start, start + count)]
        self.svc.import_leads(TEZ, 1, 'tez.xlsx', rows, require_iin=False)
        return {r[3]: str(self.one("SELECT id FROM dial_list_leads WHERE phone_norm = %s", (r[3],))[0])
                for r in rows}

    def outcome(self, name):
        return str(self.one("SELECT id FROM dial_list_outcomes WHERE department_id = %s AND name = %s",
                            (TEZ, name))[0])

    def binotel_says(self, attempt, disposition, billsec=0, waitsec=7):
        self.binotel.live[attempt["general_call_id"]] = {"disposition": disposition, "billsec": billsec,
                                                         "waitsec": waitsec}

    def poll_now(self):
        for calls in self.svc._calls.values():
            with calls._lock:
                calls._entries.clear()
                calls._last_start = None
                calls._not_before = 0.0

    def finish(self, attempt, disposition, billsec=0, operator=OPERATOR, talk=None):
        """Плечо кончилось на телефоне, финал — от Binotel (опрос в get_state)."""
        self.svc.phone_event(operator, attempt["attempt_id"], 'ringing', phone_version=GUARDED)
        if billsec:
            self.svc.phone_event(operator, attempt["attempt_id"], 'answered', phone_version=GUARDED)
        self.svc.phone_event(operator, attempt["attempt_id"], 'ended', by_operator=False, leg_sec=billsec or 20,
                             talk_detected=talk if talk is not None else bool(billsec), phone_version=GUARDED)
        self.binotel_says(attempt, disposition, billsec)
        self.poll_now()
        return self.svc.get_state(operator, phone_version=GUARDED)

    def refused(self, fn, *args, **kwargs):
        try:
            fn(*args, **kwargs)
        except dial_service.DialListError as exc:
            return str(exc), exc.status, exc.kind
        return None


@pytest.fixture
def env():
    schema = 't_dial_tez_' + uuid.uuid4().hex
    db = _Db(schema)
    admin = db.connect()
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute('CREATE SCHEMA ' + schema)
        cur.execute('SET search_path TO ' + schema)
        cur.execute(BASE_DDL)
        dial_schema.init_dial_list_schema(cur)
        # Как на проде: Тез КЦ подключён к удалённому КЦ 01.10.2026 (компания 'remote_cc', режим
        # выключен, стандартные итоги) и не обзвонил никого; у удалённого КЦ база есть.
        cur.execute("INSERT INTO dial_list_department_settings (department_id, enabled, binotel_company) "
                    "VALUES (560, FALSE, 'remote_cc'), (1954, TRUE, 'remote_cc')")
        cur.execute("INSERT INTO dial_list_outcomes (department_id, name, position, requeue) VALUES "
                    "(560, 'Заинтересован', 1, FALSE), (560, 'Отказ', 2, FALSE), "
                    "(560, 'Перезвонить позже', 3, TRUE), (560, 'Неверный номер', 4, FALSE)")
        cur.execute("INSERT INTO dial_list_leads (department_id, phone_norm, full_name, iin) "
                    "VALUES (1954, '77019999999', 'Чужой Водитель', '')")
    binotel, tez, chatapp = _Binotel(), _TezApp(), _ChatApp()
    refresh = _EmployeeRefresh(db)
    svc = dial_service.DialListService(db, client_factory=lambda dep: binotel, sign_checker=SignChecker(db),
                                       calls_submit=_sync, trips_fetch=tez.fetch, trips_configured=lambda: True,
                                       wa_client_factory=lambda: chatapp, wa_employee_refresh=refresh,
                                       wa_spawn=_sync)
    svc.operator_context = lambda uid: {
        "user_id": int(uid), "name": {OPERATOR: 'Айгерим', OTHER: 'Сауле'}[int(uid)], "department_id": TEZ,
        "internal_number": {OPERATOR: '601', OTHER: '602'}[int(uid)],
        "settings": svc.department_settings(TEZ)}
    try:
        env = _Env(db, svc, binotel, tez, chatapp)
        env.refresh = refresh
        yield env
    finally:
        with admin.cursor() as cur:
            cur.execute('DROP SCHEMA ' + schema + ' CASCADE')
        admin.close()


@pytest.fixture
def settle_now(monkeypatch):
    monkeypatch.setattr(dial_service, 'ANSWER_SETTLE_SEC', 0.0)


def _now():
    return datetime.now(timezone.utc)


# ── подключение ──────────────────────────────────────────────────────────────

def test_enroll_turns_a_dataless_remote_cc_department_into_tez(env):
    svc = env.svc
    assert [d["department_id"] for d in svc.candidate_departments(profile='tez')] == [TEZ]
    assert {d["department_id"] for d in svc.list_departments(profile='remote_cc')} == {TEZ, RCC}
    # Удалённый КЦ свой список кандидатов не меняет: подключённых в нём нет.
    assert svc.candidate_departments() == []

    settings = svc.enroll_department(TEZ, changed_by=1, profile='tez')
    assert (settings["profile"], settings["binotel_company"], settings["auto_dial"], settings["enabled"],
            settings["retry_after_hours"], settings["retry_schedule_min"]) == ('tez', 'tez', True, False, 0,
                                                                              [60, 180, 1440])
    # Стандартные итоги, ни разу не выбранные, заменены набором Тез с датами.
    assert env.q("SELECT name, due_kind, requeue FROM dial_list_outcomes WHERE department_id = %s "
                 "ORDER BY position", (TEZ,)) == [
        ('Согласен выйти на линию', 'online', True), ('Перезвонить', 'callback', True),
        ('Отказ', '', False), ('Неверный номер', '', False), ('Уже работает', '', False)]
    assert {d["department_id"] for d in svc.list_departments(profile='remote_cc')} == {RCC}
    assert [d["department_id"] for d in svc.list_departments(profile='tez')] == [TEZ]
    assert svc.candidate_departments(profile='tez') == []
    # Повторное подключение — без изменений; отдел с базой удалённого КЦ не переводится.
    assert svc.enroll_department(TEZ, changed_by=1, profile='tez')["profile"] == 'tez'
    assert env.refused(svc.enroll_department, RCC, changed_by=1, profile='tez')[1] == 409
    assert svc.department_settings(RCC)["profile"] == 'remote_cc'


def test_profile_switch_from_a_full_settings_form_still_gets_tez_values(env):
    # Форма сайта шлёт настройки целиком — прежняя компания 'remote_cc' смену профиля не переживает.
    current = env.svc.department_settings(TEZ)
    form = {k: current[k] for k in ("enabled", "portion_size", "max_attempts", "retry_after_hours",
                                    "binotel_company", "auto_dial", "retry_schedule_min")}
    settings = env.svc.save_department_settings(TEZ, dict(form, profile='tez'), changed_by=1)
    assert (settings["binotel_company"], settings["auto_dial"], settings["retry_schedule_min"],
            settings["retry_after_hours"]) == ('tez', True, [60, 180, 1440], 0)
    # Явно другое значение в том же запросе — остаётся.
    env.svc.save_department_settings(TEZ, {"profile": "remote_cc"}, changed_by=1)
    settings = env.svc.save_department_settings(TEZ, dict(form, profile='tez', retry_schedule_min=[30]),
                                                changed_by=1)
    assert settings["retry_schedule_min"] == [30]


# ── база и поездки ───────────────────────────────────────────────────────────

def test_base_without_iin_and_trip_check_takes_drivers_already_online_out(env):
    env.enroll()
    rows = [(1, 'Иванов Иван', '87010000001', '77010000001'), (2, 'Петров Пётр', '87010000002', '77010000002'),
            (3, 'Без номера', 'abc', None)]
    counts = env.svc.import_leads(TEZ, 1, 'tez.xlsx', rows, require_iin=False)
    assert (counts["rows_new"], counts["rows_invalid"], counts["rows_bad_iin"]) == (2, 1, 0)
    assert env.q("SELECT iin FROM dial_list_leads WHERE department_id = %s", (TEZ,)) == [('',), ('',)]
    went = _now() - timedelta(hours=2)
    env.tez.answers['77010000001'] = {'month': went, 'prev': None, 'last_before': went - timedelta(days=60)}
    env.tez.answers['77010000002'] = {'month': None, 'prev': None, 'last_before': went - timedelta(days=3)}
    summary = env.svc.trip_checker.run(reason='тест')
    assert (summary["checked"], summary["online"], summary["errors"]) == (2, 1, 0)
    # Месяц запроса — месяц базы, и только номера отдела Тез (чужой удалённого КЦ не спрошен).
    phones, month, _timeout = env.tez.asked[0]
    assert phones == ['77010000001', '77010000002']
    assert month == dial_service.current_period().strftime('%Y-%m')
    online = env.one("SELECT signed_at IS NOT NULL, sign_status, trip_checked_at IS NOT NULL FROM dial_list_leads "
                     "WHERE phone_norm = '77010000001'")
    assert online == (True, 'online', True)
    summary = env.svc.leads_summary(TEZ)
    assert (summary["profile"], summary["total"], summary["signed"], summary["online"], summary["trip_checked"],
            summary["without_iin"]) == ('tez', 2, 1, 1, 2, 2)
    # В пачку вышедший на линию не попадает; у второго — метка «Работал …».
    state = env.svc.issue_next_portion(OPERATOR, phone_version=GUARDED)
    items = state["portion"]["items"]
    assert [i["full_name"] for i in items] == ['Петров Пётр']
    assert items[0]["driver"]["label"].startswith('Работал ')
    assert (items[0]["due_kind"], items[0]["due_label"]) == ('', '')
    assert '77010000002' not in json.dumps(state, ensure_ascii=False)


def test_base_is_one_and_trips_are_asked_for_the_current_month_whenever_the_driver_was_loaded(env):
    """Владелец 12.12.2026: «вообще нужно убрать закрепление базы за какой либо месяц». Водителя спрашиваем за текущий
    месяц, пока не выйдет на линию, сколько бы месяцев он ни был в базе; поздний заказ прошлого месяца — отдельным
    запросом, только у тех, кто был в базе в прошлом месяце и чей последний заказ — в нём."""
    from dial_list import signing
    env.enroll()
    env.leads(4)
    current = dial_service.current_period()
    previous = signing.shift_month(current, -1)
    prev_local = lambda day: datetime(previous.year, previous.month, day, 12, 0, tzinfo=signing.PERIOD_TZ)  # noqa: E731
    # База началась в прошлом месяце: трое загружены тогда, четвёртый — в этом (в ту же базу).
    env.q("UPDATE dial_list_leads SET period = %s", (previous,))
    env.q("UPDATE dial_list_leads SET created_at = %s WHERE phone_norm <> '77010000004'", (prev_local(10),))
    went = _now() - timedelta(minutes=5)
    late = prev_local(25)
    env.tez.by_month[current.strftime('%Y-%m')] = {
        '77010000001': {'month': went, 'last_before': prev_local(20)},       # вышел в этом месяце
        '77010000002': {'month': None, 'last_before': late},                 # заказ прошлого месяца пришёл поздно
        '77010000003': {'month': None, 'last_before': went - timedelta(days=60)},
        '77010000004': {'month': None, 'last_before': late}}                 # загружен в этом месяце — не ищем
    env.tez.by_month[previous.strftime('%Y-%m')] = {
        '77010000002': {'month': late, 'last_before': late - timedelta(days=40)},
        '77010000004': {'month': prev_local(3), 'last_before': None}}
    summary = env.svc.trip_checker.run(reason='тест')
    assert (summary["checked"], summary["online"], summary["errors"], summary["reopened"]) == (4, 2, 0, 0)
    assert [(phones, month) for phones, month, _t in env.tez.asked] == [
        (['77010000001', '77010000002', '77010000003', '77010000004'], current.strftime('%Y-%m')),
        (['77010000002'], previous.strftime('%Y-%m'))]
    rows = {r[0]: r[1:] for r in env.q("SELECT phone_norm, signed_at, sign_status, month_first_order_at, "
                                       "last_order_before_at FROM dial_list_leads")}
    assert rows['77010000001'][:2] == (went, 'online')
    assert rows['77010000002'] == (late, 'online', late, late - timedelta(days=40))
    assert rows['77010000003'] == (None, '', None, went - timedelta(days=60))
    assert rows['77010000004'] == (None, '', None, late)
    # Месяц базы у Тез один и формой не меняется; файл ложится в неё, какой бы месяц ни пришёл.
    settings = env.svc.save_department_settings(TEZ, {"active_period": "2099-01"}, changed_by=1)
    assert settings["_period"] == previous
    counts = env.svc.import_leads(TEZ, 1, 'ещё.xlsx', [(2, 'Водитель3', '87010000003', '77010000003'),
                                                       (3, 'Новый', '87010000009', '77010000009')],
                                  period=date(2099, 1, 1), require_iin=False)
    assert (counts["rows_new"], counts["rows_duplicate"], counts["period"]) == (1, 1, previous.isoformat())
    # Конверсия в «Моём прогрессе» — за текущий календарный месяц, а не за месяц базы.
    ctx = {"user_id": OPERATOR, "department_id": TEZ, "settings": env.svc.department_settings(TEZ)}
    assert env.svc._operator_base_counts(ctx)[0] == current
    assert env.svc.leads_summary(TEZ)["months"][0]["period"] == current.isoformat()


def test_driver_marked_online_by_an_order_before_the_month_of_upload_goes_back_to_the_pool(env):
    """След месячной базы (до 12.12.2026): файлы декабря ложились в ноябрьскую базу, о них спрашивали ноябрь, и
    ездивший в ноябре водитель выпадал из обзвона как «уже работал при загрузке». Прогон возвращает таких в обзвон и
    спрашивает текущий месяц; вышедшего по заказу месяца загрузки не трогает."""
    from dial_list import signing
    env.enroll()
    env.leads(2)
    previous = signing.shift_month(dial_service.current_period(), -1)
    old_order = datetime(previous.year, previous.month, 15, 12, 0, tzinfo=signing.PERIOD_TZ)
    env.q("UPDATE dial_list_leads SET signed_at = %s, sign_status = 'online', month_first_order_at = %s, "
          "trip_checked_at = now(), success_resolved_at = now() WHERE phone_norm = '77010000001'",
          (old_order, old_order))
    fresh = _now() - timedelta(minutes=1)
    env.q("UPDATE dial_list_leads SET signed_at = %s, sign_status = 'online', month_first_order_at = %s, "
          "trip_checked_at = now() WHERE phone_norm = '77010000002'", (fresh, fresh))
    summary = env.svc.trip_checker.run(reason='тест')
    assert (summary["reopened"], summary["checked"]) == (1, 1)
    # Второй вышел по заказу месяца загрузки — остаётся вышедшим (решение по успешке прогон принял, успешки нет).
    assert env.q("SELECT phone_norm, signed_at, sign_status, trip_checked_at IS NOT NULL, success_resolved_at IS NULL "
                 "FROM dial_list_leads WHERE department_id = %s ORDER BY phone_norm", (TEZ,)) == [
        ('77010000001', None, '', True, True), ('77010000002', fresh, 'online', True, False)]
    assert env.svc.trip_checker.run(reason='тест')["reopened"] == 0


def test_driver_card_shows_city_from_the_file_and_tez_app_account(env):
    """Владелец 06.11.2026: город из файла базы и «зарегистрирован или нет» по TEZ APP — в карточке
    водителя у оператора (строка пачки, идущий звонок) и в журнале руководителя."""
    env.enroll()
    rows = [(1, 'Иванов Иван', '87010000001', '77010000001', '', 'Алматы'),
            (2, 'Петров Пётр', '87010000002', '77010000002', '', ''),
            (3, 'Сидоров Сидр', '87010000003', '77010000003', '', ' Шымкент ')]
    env.svc.import_leads(TEZ, 1, 'tez.xlsx', rows, require_iin=False)
    ids = {p: str(env.one("SELECT id FROM dial_list_leads WHERE phone_norm = %s", (p,))[0])
           for p in ('77010000001', '77010000002', '77010000003')}
    registered = datetime(2026, 1, 31, 19, 50, tzinfo=timezone.utc)   # 01.02.2026 00:50 по Алматы
    env.tez.answers['77010000001'] = {'month': None, 'last_before': None, 'registered': registered,
                                      'account_known': True}
    env.tez.answers['77010000002'] = {'month': None, 'last_before': None, 'registered': None,
                                      'account_known': True}
    # Третьего TEZ APP не вернул — про аккаунт ничего не известно.
    env.svc.trip_checker.run(reason='тест')
    drivers = {i["lead_id"]: i["driver"]
               for i in env.svc.issue_next_portion(OPERATOR, phone_version=GUARDED)["portion"]["items"]}
    assert (drivers[ids['77010000001']]["city"], drivers[ids['77010000001']]["registered"],
            drivers[ids['77010000001']]["registration_label"]) == ('Алматы', True, 'Зарегистрирован 01.02.2026')
    assert (drivers[ids['77010000002']]["city"], drivers[ids['77010000002']]["registered"],
            drivers[ids['77010000002']]["registration_label"]) == ('', False, 'Не зарегистрирован')
    assert (drivers[ids['77010000003']]["city"], drivers[ids['77010000003']]["registered"],
            drivers[ids['77010000003']]["registration_label"]) == ('Шымкент', None, '')
    # Пропажа поля из ответа (account_known нет) прежнее не стирает; новый ответ — переписывает.
    env.q("UPDATE dial_list_leads SET trip_checked_at = NULL")
    env.tez.answers['77010000001'] = {'month': None, 'last_before': None, 'registered': None}
    env.tez.answers['77010000002'] = {'month': None, 'last_before': None, 'registered': registered,
                                      'account_known': True}
    env.svc.trip_checker.run(reason='тест')
    card = env.svc.lead_card(ids['77010000001'])
    assert (card["city"], card["trip"]["registration_label"], card["trip"]["registered_at"] is not None) == (
        'Алматы', 'Зарегистрирован 01.02.2026', True)
    card = env.svc.lead_card(ids['77010000002'])
    assert (card["city"], card["trip"]["registration_label"]) == ('', 'Зарегистрирован 01.02.2026')
    card = env.svc.lead_card(ids['77010000003'])
    assert (card["trip"]["registration_label"], card["trip"]["account_checked_at"]) == ('', None)
    # Идущий звонок несёт те же поля.
    asg = env.one("SELECT id FROM dial_list_assignments WHERE lead_id = %s", (ids['77010000001'],))[0]
    env.svc.start_call(OPERATOR, asg, operator_status='outbound')
    active = env.svc.get_state(OPERATOR, phone_version=GUARDED)["active_attempt"]
    assert (active["driver"]["city"], active["driver"]["registration_label"]) == ('Алматы', 'Зарегистрирован 01.02.2026')


class _TezAccounts:
    """accounts/lookup TEZ APP без сети: answers — номер → список аккаунтов или {'ok': False, 'error': …}."""

    def __init__(self):
        self.answers, self.asked = {}, []

    def __call__(self, phone):
        self.asked.append(phone)
        answer = self.answers.get(phone, [])
        if isinstance(answer, dict):
            return answer
        return {'ok': True, 'error': None, 'accounts': answer}


def _resolver(env):
    from dial_list import driver_accounts
    lookup = _TezAccounts()
    env.svc.account_resolver = driver_accounts.AccountResolver(env.db, lookup=lookup, configured=lambda: True,
                                                            sleep=lambda _s: None)
    return lookup


def test_tez_app_account_opens_the_driver_or_client_in_the_admin(env, monkeypatch):
    """#469, п. 4: «переход из карточки контакта в iCorePhone в соответствующий аккаунт водителя или клиента в
    админ-панели. Сейчас переход не работает» — ID в файлах базы нет, шаблона ссылки на проде нет. Теперь ID
    берётся у TEZ APP по номеру; ссылка — в строке пачки (окно итога телефона) и в идущем звонке."""
    monkeypatch.delenv('TEZ_ADMIN_URL', raising=False)
    monkeypatch.delenv(dial_service.DRIVER_URL_TEMPLATE_ENV, raising=False)
    env.enroll()
    ids = env.leads(4)
    lookup = _resolver(env)
    lookup.answers = {
        '77010000001': [{'kind': 'client', 'tez_id': 9, 'matched_by': 'phone', 'deleted_at': None},
                        {'kind': 'driver', 'tez_id': 123, 'matched_by': 'phone', 'deleted_at': None}],
        '77010000002': [{'kind': 'client', 'tez_id': 456, 'matched_by': 'phone', 'deleted_at': None}],
        '77010000003': [],
        '77010000004': {'ok': False, 'error': 'TEZ APP не отвечает', 'accounts': []},
    }
    summary = env.svc.account_resolver.run(reason='тест')
    assert (summary["checked"], summary["found"], summary["clients"], summary["missing"], summary["errors"]) == (
        3, 2, 1, 1, 1)
    # Чужой отдел (удалённый КЦ) TEZ APP не спрошен.
    assert sorted(lookup.asked) == ['77010000001', '77010000002', '77010000003', '77010000004']
    stored = dict(env.q("SELECT phone_norm, driver_id FROM dial_list_leads WHERE department_id = %s", (TEZ,)))
    assert stored == {'77010000001': '123', '77010000002': 'client:456', '77010000003': '', '77010000004': ''}
    assert env.one("SELECT tez_account_error FROM dial_list_leads WHERE phone_norm = '77010000004'")[0] == \
        'TEZ APP не отвечает'
    items = {i["lead_id"]: i for i in env.svc.issue_next_portion(OPERATOR, phone_version=GUARDED)["portion"]["items"]}
    assert items[ids['77010000001']]["driver"]["profile_url"] == 'https://tez-admin.tezapp.org/#/show-driver?detail=driver%3A123&view=overview'
    assert items[ids['77010000002']]["driver"]["profile_url"] == 'https://tez-admin.tezapp.org/#/passengers?detail=passenger%3A456&view=overview'
    assert items[ids['77010000003']]["driver"]["profile_url"] == ''
    # Идущий звонок несёт ту же ссылку (окно итога открывается во время разговора).
    asg = env.one("SELECT id FROM dial_list_assignments WHERE lead_id = %s", (ids['77010000001'],))[0]
    env.svc.start_call(OPERATOR, asg, operator_status='outbound')
    active = env.svc.get_state(OPERATOR, phone_version=GUARDED)["active_attempt"]
    assert active["driver"]["profile_url"] == 'https://tez-admin.tezapp.org/#/show-driver?detail=driver%3A123&view=overview'
    # Журнал руководителя — та же ссылка.
    journal = {r["id"]: r for r in env.svc.leads_journal(TEZ)["items"]}
    assert journal[ids['77010000002']]["profile_url"] == 'https://tez-admin.tezapp.org/#/passengers?detail=passenger%3A456&view=overview'
    assert journal[ids['77010000003']]["profile_url"] == ''


def test_tez_app_account_is_asked_again_only_when_due(env):
    """Найденный ID не переспрашивается; «аккаунта нет» — через неделю; сбой — через час. Срочный поиск
    перед выдачей спрашивает только своих и не обходит базу."""
    from dial_list import driver_accounts
    env.enroll()
    ids = env.leads(3)
    lookup = _resolver(env)
    lookup.answers = {'77010000001': [{'kind': 'driver', 'tez_id': 5, 'matched_by': 'phone', 'deleted_at': None}],
                      '77010000003': {'ok': False, 'error': 'TEZ APP не отвечает'}}
    env.svc.account_resolver.run(reason='тест')
    assert len(lookup.asked) == 3
    env.svc.account_resolver.run(reason='тест')
    assert len(lookup.asked) == 3
    # Сбой старше часа и «нет аккаунта» старше недели — снова к TEZ APP; найденный — нет.
    env.q("UPDATE dial_list_leads SET tez_account_checked_at = tez_account_checked_at - interval '61 minutes'")
    env.svc.account_resolver.run(reason='тест')
    assert lookup.asked[3:] == ['77010000003']
    env.q("UPDATE dial_list_leads SET tez_account_checked_at = tez_account_checked_at - interval '7 days'")
    env.svc.account_resolver.run(reason='тест')
    assert sorted(lookup.asked[4:]) == ['77010000002', '77010000003']
    # Срочный поиск: только названные, без обхода базы.
    env.q("UPDATE dial_list_leads SET tez_account_checked_at = NULL WHERE driver_id = ''")
    asked = len(lookup.asked)
    env.svc.account_resolver._priority = [ids['77010000002']]
    summary = env.svc.account_resolver.run(reason='выдача пачки', full=False)
    assert (summary["checked"], lookup.asked[asked:]) == (1, ['77010000002'])
    # Пять сбоев подряд — TEZ APP лежит, прогон останавливается.
    env.leads(6, start=10)
    lookup.answers = {f'7701000{i:04d}': {'ok': False, 'error': 'нет связи'} for i in range(1, 20)}
    env.q("UPDATE dial_list_leads SET tez_account_checked_at = NULL WHERE driver_id = ''")
    summary = env.svc.account_resolver.run(reason='тест')
    assert (summary["errors"], summary["stopped"]) == (driver_accounts.MAX_ERRORS_IN_ROW, 'tez_app_unavailable')


# ── автоцикл ─────────────────────────────────────────────────────────────────

def test_auto_loop_calls_in_order_waits_for_retries_and_reports_empty(env, settle_now, monkeypatch):
    env.enroll(portion_size=2)
    leads = env.leads(3)
    res = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)
    first = res["next"]
    assert (first["kind"], first["full_name"], res["reason"]) == ('queue', 'Водитель1 Имя1', '')
    assert [i["full_name"] for i in res["portion"]["items"]] == ['Водитель1 Имя1', 'Водитель2 Имя2']
    assert (res["profile"], res["auto"]["enabled"]) == ('tez', True)
    # Не «Активный» — автоцикл не выдаёт.
    assert env.refused(env.svc.auto_next, OPERATOR, status='outbound')[1:] == (409, 'status')

    attempt = env.svc.start_call(OPERATOR, first["assignment_id"], auto=True, operator_status='active')
    assert env.one("SELECT auto, operator_status FROM dial_list_attempts WHERE id = %s",
                   (attempt["attempt_id"],)) == (True, 'active')
    # Пока плечо идёт — следующего нет.
    assert env.refused(env.svc.auto_next, OPERATOR, status='active')[1] == 409
    state = env.finish(attempt, 'NOANSWER')
    assert state["pending_outcome"] is None
    # Недозвон: повтор — по расписанию отдела (60 минут после первой попытки).
    wait = env.one("SELECT EXTRACT(EPOCH FROM next_call_at - CURRENT_TIMESTAMP) / 60, owner_operator_id "
                   "FROM dial_list_leads WHERE id = %s", (leads['77010000001'],))
    assert 58 <= float(wait[0]) <= 61 and wait[1] is None

    second = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)["next"]
    assert second["full_name"] == 'Водитель2 Имя2'
    # Оператор сбросил до ответа: строка в работе, но снова — не раньше чем через AUTO_RETRY_GAP_SEC.
    call = env.svc.start_call(OPERATOR, second["assignment_id"], auto=True, operator_status='active')
    for event in ('ringing', 'operator_hangup'):
        env.svc.phone_event(OPERATOR, call["attempt_id"], event, phone_version=GUARDED)
    env.svc.phone_event(OPERATOR, call["attempt_id"], 'ended', by_operator=True, leg_sec=5, phone_version=GUARDED)
    env.binotel_says(call, 'CANCEL')
    env.poll_now()
    env.svc.get_state(OPERATOR, phone_version=GUARDED)
    res = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)
    assert (res["next"], res["reason"]) == (None, 'wait')
    assert 100 <= res["retry_after_sec"] <= dial_service.AUTO_RETRY_GAP_SEC + 1
    monkeypatch.setattr(dial_service, 'AUTO_RETRY_GAP_SEC', 0)
    again = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)["next"]
    assert again["assignment_id"] == second["assignment_id"]
    call = env.svc.start_call(OPERATOR, again["assignment_id"], auto=True, operator_status='active')
    env.finish(call, 'BUSY')

    # Выдача обработана — новая пачка сама: третий водитель.
    third = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)["next"]
    assert third["full_name"] == 'Водитель3 Имя3'
    call = env.svc.start_call(OPERATOR, third["assignment_id"], auto=True, operator_status='active')
    state = env.finish(call, 'ANSWER', 45)
    assert state["pending_outcome"]["attempt_id"] == call["attempt_id"]
    # Без итога дальше нельзя.
    assert env.refused(env.svc.auto_next, OPERATOR, status='active')[1] == 409
    env.svc.set_attempt_outcome(OPERATOR, call["attempt_id"], env.outcome('Отказ'), '')
    # Остальные ждут повтора по расписанию — пул пуст.
    res = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)
    assert (res["next"], res["reason"], res["retry_after_sec"]) == (None, 'empty', dial_service.AUTO_EMPTY_RETRY_SEC)


def test_call_is_refused_outside_active_or_outbound_and_for_a_driver_already_online(env):
    env.enroll()
    env.leads(2)
    items = env.svc.issue_next_portion(OPERATOR, phone_version=GUARDED)["portion"]["items"]
    first, second = items[0]["assignment_id"], items[1]["assignment_id"]
    message, status, kind = env.refused(env.svc.start_call, OPERATOR, first, operator_status='break')
    assert (status, kind) == (409, 'status')
    # Водитель вышел на линию после выдачи: проверка перед звонком (данные старше 15 минут) снимает
    # строку, звонка нет.
    env.q("UPDATE dial_list_leads SET trip_checked_at = CURRENT_TIMESTAMP - INTERVAL '1 hour'")
    env.tez.answers['77010000001'] = {'month': _now() - timedelta(minutes=30), 'prev': None, 'last_before': None}
    assert env.refused(env.svc.start_call, OPERATOR, first, auto=True, operator_status='active') == (
        dial_service.GOAL_ROW_CLOSED_TEZ, 409, 'goal')
    assert env.one("SELECT state FROM dial_list_assignments WHERE id = %s", (first,)) == ('done',)
    assert env.binotel.originated == []
    # Сам, в «Исходе» — звонит; попытка помечена ручной.
    attempt = env.svc.start_call(OPERATOR, second, operator_status='outbound')
    assert env.one("SELECT auto, operator_status FROM dial_list_attempts WHERE id = %s",
                   (attempt["attempt_id"],)) == (False, 'outbound')
    assert env.binotel.originated == [('601', '77010000002')]


# ── итоги с датой и офферы ───────────────────────────────────────────────────

def test_callback_waits_for_its_operator_then_goes_to_the_pool(env, settle_now):
    env.enroll()
    leads = env.leads(1)
    lead = leads['77010000001']
    offers = env.svc.save_offers(TEZ, [{"title": "Бонус 5000 за 10 поездок"}, {"title": "Комиссия 0% неделю"}])
    bonus = offers["items"][0]["id"]
    nxt = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)["next"]
    attempt = env.svc.start_call(OPERATOR, nxt["assignment_id"], auto=True, operator_status='active')
    env.finish(attempt, 'ANSWER', 60)
    callback = env.outcome('Перезвонить')
    # Новый телефон шлёт due_at всегда; пустой срок — 400 словами итога.
    assert env.refused(env.svc.set_attempt_outcome, OPERATOR, attempt["attempt_id"], callback,
                       due_at=None)[:2] == ('Укажите дату и время перезвона', 400)
    past = (_now() - timedelta(hours=1)).isoformat()
    assert env.refused(env.svc.set_attempt_outcome, OPERATOR, attempt["attempt_id"], callback,
                       due_at=past)[1] == 400
    assert env.refused(env.svc.set_attempt_outcome, OPERATOR, attempt["attempt_id"], callback,
                       due_at=(_now() + timedelta(hours=2)).isoformat(), offer_ids=[str(uuid.uuid4())])[1] == 400
    due = (_now() + timedelta(hours=2)).replace(microsecond=0)
    result = env.svc.set_attempt_outcome(OPERATOR, attempt["attempt_id"], callback, 'просил вечером',
                                         due_at=due.isoformat().replace('+00:00', 'Z'), offer_ids=[bonus])
    assert (result["outcome"]["due_kind"], result["offer_ids"]) == ('callback', [bonus])
    row = env.one("SELECT owner_operator_id, due_kind, owner_call_at, next_call_at, status FROM dial_list_leads "
                  "WHERE id = %s", (lead,))
    assert (row[0], row[1], row[2], row[4]) == (OPERATOR, 'callback', due, 'in_progress')
    assert row[3] == due + timedelta(minutes=120)
    assert env.q("SELECT offer_id::text FROM dial_list_attempt_offers WHERE attempt_id = %s",
                 (attempt["attempt_id"],)) == [(bonus,)]
    # До срока — ни своему автоциклу, ни чужому пулу.
    assert env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)["reason"] == 'empty'
    assert env.svc.auto_next(OTHER, status='active', phone_version=GUARDED)["reason"] == 'empty'
    # Срок наступил — автоцикл берёт его первым, строкой в своей выдаче; чужому он не виден. Время
    # «прошло» и для звонка: сразу после разговора цикл ждёт паузу повтора (AUTO_RETRY_GAP_SEC).
    env.q("UPDATE dial_list_leads SET owner_call_at = CURRENT_TIMESTAMP - INTERVAL '1 minute' WHERE id = %s",
          (lead,))
    assert env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)["reason"] == 'wait'
    env.q("UPDATE dial_list_attempts SET requested_at = requested_at - INTERVAL '3 hours'")
    assert env.svc.auto_next(OTHER, status='active', phone_version=GUARDED)["reason"] == 'empty'
    res = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)
    assert (res["next"]["kind"], res["next"]["lead_id"]) == ('callback', lead)
    item, = [i for i in res["portion"]["items"] if i["assignment_id"] == res["next"]["assignment_id"]]
    assert item["due_kind"] == 'callback' and item["due_label"].startswith('Перезвон ')
    # Согласие выйти на линию: дожим — через followup_after_min после обещанного выхода.
    attempt = env.svc.start_call(OPERATOR, res["next"]["assignment_id"], auto=True, operator_status='active')
    env.finish(attempt, 'ANSWER', 30)
    promised = (_now() + timedelta(hours=1)).replace(microsecond=0)
    env.svc.set_attempt_outcome(OPERATOR, attempt["attempt_id"], env.outcome('Согласен выйти на линию'), '',
                                due_at=promised.isoformat())
    row = env.one("SELECT due_kind, owner_call_at, promised_online_at, next_call_at FROM dial_list_leads "
                  "WHERE id = %s", (lead,))
    assert row == ('online', promised + timedelta(minutes=60), promised, promised + timedelta(minutes=180))
    # Вышел на линию — снят со всех списков, успешка — тому, кто дожал (разговор ≥ порога). Прогон
    # переспрашивает не чаще RECHECK_MINUTES: перед звонками водителя только что проверяли.
    env.tez.answers['77010000001'] = {'month': _now(), 'prev': None, 'last_before': None}
    assert env.svc.trip_checker.run(reason='тест')["checked"] == 0
    env.q("UPDATE dial_list_leads SET trip_checked_at = CURRENT_TIMESTAMP - INTERVAL '2 hours'")
    assert env.svc.trip_checker.run(reason='тест')["online"] == 1
    assert env.one("SELECT sign_status, success_operator_id FROM dial_list_leads WHERE id = %s",
                   (lead,)) == ('online', OPERATOR)
    analytics = env.svc.analytics(TEZ)
    assert analytics["profile"] == 'tez'
    assert {k: analytics["totals"][k] for k in ("leads", "called", "talked", "agreements", "callbacks",
                                                "went_online", "successes", "auto_attempts")} == {
        "leads": 1, "called": 1, "talked": 1, "agreements": 1, "callbacks": 1, "went_online": 1, "successes": 1,
        "auto_attempts": 2}
    assert [(o["title"], o["offered"]) for o in analytics["offers"]] == [
        ('Бонус 5000 за 10 поездок', 1), ('Комиссия 0% неделю', 0)]
    journal = env.svc.leads_journal(TEZ)
    assert [(i["stage"], i["stage_label"]) for i in journal["items"]] == [('signed', 'Вышел на линию')]
    card = env.svc.lead_card(lead)
    assert [a["due_at"] is not None for a in card["attempts"]] == [True, True]
    assert sorted(len(a["offers"]) for a in card["attempts"]) == [0, 1]


def test_wrapup_expired_is_recorded_and_counted(env, settle_now):
    env.enroll()
    env.leads(1)
    nxt = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)["next"]
    attempt = env.svc.start_call(OPERATOR, nxt["assignment_id"], auto=True, operator_status='active')
    env.finish(attempt, 'ANSWER', 25)
    assert env.svc.phone_event(OPERATOR, attempt["attempt_id"], 'wrapup_expired', phone_version=GUARDED) == {
        "ok": True}
    assert env.one("SELECT wrapup_expired_at IS NOT NULL FROM dial_list_attempts WHERE id = %s",
                   (attempt["attempt_id"],)) == (True,)
    # Отметка не снимает долг по итогу.
    assert env.svc.get_state(OPERATOR, phone_version=GUARDED)["pending_outcome"]["attempt_id"] == \
        attempt["attempt_id"]
    # Включённый лично, но ещё не звонивший — тоже в сводке, нулями.
    env.svc.save_user_setting(OTHER, True, changed_by=1)
    rows = env.svc.overview([TEZ], datetime.now(dial_service.PERIOD_TZ).date(), tez=True)
    assert [(r["operator_id"], r["attempts"], r["auto_attempts"], r["wrapup_expired"], r["live_status"])
            for r in rows] == [(OPERATOR, 1, 1, 1, 'off'), (OTHER, 0, 0, 0, 'off')]
    # Удалённому КЦ сводка — прежними ключами.
    plain = env.svc.overview([TEZ], datetime.now(dial_service.PERIOD_TZ).date())
    assert 'wrapup_expired' not in plain[0] and 'live_status' not in plain[0]


def test_tez_still_counts_any_talk_as_a_dial(env, settle_now):
    """Порог 10 с у дозвона (владелец, 29.10.2026: «с засчитанного кол-во дозвонов убрать звонки меньше
    10 секунд») — только у удалённого КЦ: у автообзвона Тез «Дозвонились» — любой разговор, как было."""
    env.enroll()
    env.leads(1)
    nxt = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)["next"]
    attempt = env.svc.start_call(OPERATOR, nxt["assignment_id"], auto=True, operator_status='active')
    env.finish(attempt, 'ANSWER', 5)
    rows = env.svc.overview([TEZ], datetime.now(dial_service.PERIOD_TZ).date(), tez=True)
    assert [(r["attempts"], r["answered"], r["talk_sec"]) for r in rows if r["operator_id"] == OPERATOR] == [(1, 1, 5)]
    progress = env.svc.operator_progress(OPERATOR)
    assert (progress["month"]["answered"], progress["today_stats"]["answered"]) == (1, 1)


# ── WhatsApp ─────────────────────────────────────────────────────────────────

def test_whatsapp_template_goes_to_own_driver_once_a_day(env):
    env.enroll()
    leads = env.leads(1)
    lead = leads['77010000001']
    settings = env.svc.whatsapp_settings(TEZ)
    assert [l["id"] for l in settings["licenses"]] == [70651]
    saved = env.svc.save_whatsapp(TEZ, {"license_id": 70651, "allowed": [
        {"id": "tpl-bonus", "title": "Бонус", "text": "Здравствуйте, {{1}}! Бонус за выход",
         "params": ["{first_name}"]}]}, changed_by=1)
    assert [t["id"] for t in saved["templates"]] == ['tpl-bonus']
    state = env.svc.issue_next_portion(OPERATOR, phone_version=GUARDED)
    assert state["whatsapp"]["enabled"] is True
    assert [t["id"] for t in state["whatsapp"]["templates"]] == ['tpl-bonus']
    # Чужой водитель — нельзя.
    assert env.refused(env.svc.send_whatsapp, OTHER, lead, 'tpl-bonus')[1] == 403
    assert env.refused(env.svc.send_whatsapp, OPERATOR, lead, 'нет-такого')[1] == 400
    sent = env.svc.send_whatsapp(OPERATOR, lead, 'tpl-bonus')
    assert (sent["sent"], sent["template_title"]) == (True, 'Бонус')
    assert env.chatapp.sent == [(70651, '77010000001', 'tpl-bonus', ['Имя1'])]
    assert env.one("SELECT status, provider_message_id, operator_id FROM dial_list_wa_messages") == (
        'sent', 'wa-1', OPERATOR)
    # Второй раз за сутки — нет, и ChatApp не спрошен.
    assert env.refused(env.svc.send_whatsapp, OPERATOR, lead, 'tpl-bonus')[1] == 409
    assert len(env.chatapp.sent) == 1
    assert env.svc.analytics(TEZ)["whatsapp"] == {"sent": 1, "failed": 0}


def test_outcomes_save_from_a_stale_editor_is_refused_and_loses_nothing(env):
    """20.11.2026: «причины в разделе Воронка Тез иногда сбрасываются сами по себе». Редактор итогов теперь
    сохраняет сам по каждой правке и шлёт версию справочника, с которой начинал. Справочник уже другой
    (в другой вкладке добавили причину) — 409 stale и ничего не меняется: причина другой вкладки не
    выключается. Тот же список ещё раз — та же версия, не конфликт. Без версии (старая сборка сайта) —
    как раньше, без проверки."""
    env.enroll()
    rows, v1 = env.svc.outcomes(TEZ, with_version=True)
    assert rows == env.svc.outcomes(TEZ) and len(v1) == 16
    refusal = next(o for o in rows if o["name"] == 'Отказ')
    # Вкладка A добавляет «Отказу» причину «Дорого».
    tab_a = [dict(o, subtypes=[{"name": 'Дорого'}]) if o["id"] == refusal["id"] else dict(o) for o in rows]
    saved_a, v2 = env.svc.save_outcomes(TEZ, tab_a, changed_by=1, version=v1, with_version=True)
    assert v2 != v1
    assert [s["name"] for o in saved_a if o["id"] == refusal["id"] for s in o["subtypes"]] == ['Дорого']
    # Вкладка B открыта раньше (версия v1) и меняет цвет «Отказа» — отказ, ничего не тронуто.
    tab_b = [dict(o, color='#000000') if o["id"] == refusal["id"] else dict(o) for o in rows]
    message, status, kind = env.refused(env.svc.save_outcomes, TEZ, tab_b, changed_by=1, version=v1,
                                        with_version=True)
    assert (message, status, kind) == (dial_service.OUTCOMES_STALE, 409, 'stale')
    assert env.q("SELECT name, is_active FROM dial_list_outcome_subtypes WHERE department_id = %s", (TEZ,)) == [
        ('Дорого', True)]
    assert env.one("SELECT color FROM dial_list_outcomes WHERE id = %s", (refusal["id"],))[0] == refusal["color"]
    # Тот же список ещё раз (повтор автосохранения) — версия не меняется.
    again, v3 = env.svc.save_outcomes(TEZ, [dict(o) for o in saved_a], changed_by=1, version=v2, with_version=True)
    assert v3 == v2 and again == saved_a
    # Число использований версию не меняет: его двигают телефоны, а не руководитель.
    lead = env.leads(1)['77010000001']
    assignment = env.svc.issue_next_portion(OPERATOR, phone_version=GUARDED)["portion"]["items"][0]["assignment_id"]
    env.q("INSERT INTO dial_list_attempts (assignment_id, operator_id, outcome_id) VALUES (%s, %s, %s)",
          (assignment, OPERATOR, refusal["id"]))
    used_rows, v4 = env.svc.outcomes(TEZ, with_version=True)
    assert v4 == v2 and next(o for o in used_rows if o["id"] == refusal["id"])["used"] == 1
    assert lead
    # Старая сборка сайта (без версии) — без проверки, список целиком, как раньше.
    env.svc.save_outcomes(TEZ, tab_b, changed_by=1)
    assert env.one("SELECT color FROM dial_list_outcomes WHERE id = %s", (refusal["id"],))[0] == '#000000'


def _route_operators(env, monkeypatch):
    """Карточки SIP глазами раздела: OPERATOR — Тез КЦ на Binotel с линией 601, OTHER — удалённый КЦ."""
    cards = {OPERATOR: {"id": OPERATOR, "name": 'Айгерим', "department_id": TEZ, "department_provider": 'binotel',
                        "sip_number": '601'},
             OTHER: {"id": OTHER, "name": 'Сауле', "department_id": RCC, "department_provider": 'binotel',
                     "sip_number": '602'}}
    monkeypatch.setattr(env.svc, 'dial_operator', lambda uid, *a, **k: cards.get(int(uid)))


def test_route_call_dials_from_the_number_of_the_prefix_only_for_tez(env, monkeypatch):
    """#451 (владелец 20.11.2026: «давай просто свою маршрутизацию делаем только у тез»): оператор Тез набрал
    префикс и номер — Binotel звонит на его линию, потом клиенту с номера Тез этого префикса (pbxNumber), без
    «ожидайте соединения» (playbackWaiting FALSE). Префикс клиенту не уходит. Каждый запрос — строкой журнала
    с временем ответа Binotel. Чужой отдел, чужой префикс и не номер — отказ без запроса к Binotel."""
    env.enroll()
    _route_operators(env, monkeypatch)
    assert env.svc.outgoing_routes_for(OPERATOR) == [
        {"prefix": '1111', "title": '8 700 300 07 70'}, {"prefix": '2222', "title": '8 707 080 00 80 (пассажиры)'}]
    assert env.svc.outgoing_routes_for(OTHER) is None
    assert env.svc.outgoing_routes_for(999) is None

    res = env.svc.route_call(OPERATOR, '2222', '8 747 352 42 48')
    assert env.binotel.originated == [('601', '77473524248')]
    # callerIdForEmployee — номер клиента на плече: по нему телефон узнаёт своё плечо (не звонок очереди).
    assert env.binotel.extras == [{"pbxNumber": '77070800080', "playbackWaiting": 'FALSE',
                                   "callerIdForEmployee": '77473524248'}]
    assert (res["prefix"], res["from_title"], res["number"]) == ('2222', '8 707 080 00 80 (пассажиры)',
                                                                 dial_service.phone_display('77473524248'))
    assert res["general_call_id"].startswith('gc-1-') and res["api_ms"] >= 0
    env.svc.route_call(OPERATOR, ' 1111 ', '+7 747 352 42 48')
    assert env.binotel.extras[-1]["pbxNumber"] == '77003000770'
    rows = env.q("SELECT prefix, pbx_number, phone_norm, internal_number, status, general_call_id IS NOT NULL, "
                 "operator_id, department_id FROM dial_list_routed_calls ORDER BY id")
    assert rows == [('2222', '77070800080', '77473524248', '601', 'started', True, OPERATOR, TEZ),
                    ('1111', '77003000770', '77473524248', '601', 'started', True, OPERATOR, TEZ)]

    for args, status in (((OTHER, '2222', '87473524248'), 403), ((OPERATOR, '3333', '87473524248'), 400),
                         ((OPERATOR, '22', '87473524248'), 400), ((OPERATOR, '2222', '12345'), 400),
                         ((OPERATOR, '2222', ''), 400)):
        assert env.refused(env.svc.route_call, *args)[1] == status, args
    assert len(env.binotel.originated) == 2

    # Binotel отказал — 502 с видом ошибки, строка журнала «failed» без длинных чисел.
    env.binotel.refuse = RuntimeError('Binotel: code 150 Can\'t call to the ext 601 (77473524248)')
    message, status, kind = env.refused(env.svc.route_call, OPERATOR, '2222', '87473524248')
    assert (status, kind) == (502, dial_service.CALL_ERROR_LINE)
    assert message.startswith('Звонок с номера 8 707 080 00 80 (пассажиры) не начался:')
    failed = env.one("SELECT status, general_call_id, error FROM dial_list_routed_calls ORDER BY id DESC LIMIT 1")
    assert failed[0] == 'failed' and failed[1] is None and '77473524248' not in failed[2] and '150' in failed[2]


def _allow_bonus(env):
    env.svc.save_whatsapp(TEZ, {"license_id": 70651, "allowed": [
        {"id": "tpl-bonus", "title": "Бонус", "text": "Здравствуйте, {{1}}! Бонус за выход",
         "params": ["{first_name}"]}]}, changed_by=1)


def _responsible_rows(env):
    return env.q("SELECT responsible_status, responsible_employee_id, responsible_error, responsible_at IS NOT NULL "
                 "FROM dial_list_wa_messages ORDER BY created_at")


def test_whatsapp_sender_becomes_the_responsible_in_chatapp(env):
    """20.11.2026: «когда сообщение отправляется через айкор фон в чатап, то не видно ответственного». После
    отправки ответственный в чате водителя — сотрудник ChatApp этого оператора: новейшая привязка (человека
    пересоздавали в ChatApp), не бот и не чужая. Итог — в строке отправки."""
    env.enroll()
    lead = env.leads(1)['77010000001']
    _allow_bonus(env)
    env.q("INSERT INTO chatapp_operator_map (employee_id, employee_name, user_id, is_bot) VALUES "
          "(103000, 'Айгерим (старая)', 530, FALSE), (103888, 'Айгерим', 530, FALSE), "
          "(199999, 'Интеграция', 530, TRUE), (104000, 'Сауле', 531, FALSE)")
    env.svc.issue_next_portion(OPERATOR, phone_version=GUARDED)
    assert env.svc.send_whatsapp(OPERATOR, lead, 'tpl-bonus')["sent"] is True
    assert env.chatapp.responsible == [(70651, '77010000001', 103888, dial_service.WA_RESPONSIBLE_TIMEOUT_SEC)]
    assert _responsible_rows(env) == [('set', 103888, '', True)]
    assert env.refresh.calls == 0


def _name_rows(env):
    return env.q("SELECT name_status, name_error, name_at IS NOT NULL FROM dial_list_wa_messages ORDER BY created_at")


def test_whatsapp_chat_is_named_with_the_driver_full_name(env):
    """#469, п. 7: «при отправке маркетинговых шаблонов через ChatApp не у всех контактов отображается ФИО». ChatApp
    сам называет чат номером или именем из профиля WhatsApp; после отправки сервер задаёт имя чата — ФИО водителя из
    базы — и только потом ответственного. Итог — в строке отправки."""
    env.enroll()
    lead = env.leads(1)['77010000001']
    env.q("UPDATE dial_list_leads SET full_name = '  Иванов   Иван Иванович ' WHERE id = %s", (lead,))
    _allow_bonus(env)
    env.q("INSERT INTO chatapp_operator_map (employee_id, employee_name, user_id) VALUES (103888, 'Айгерим', 530)")
    env.svc.issue_next_portion(OPERATOR, phone_version=GUARDED)
    assert env.svc.send_whatsapp(OPERATOR, lead, 'tpl-bonus')["sent"] is True
    assert env.chatapp.names == [(70651, '77010000001', 'Иванов Иван Иванович', dial_service.WA_RESPONSIBLE_TIMEOUT_SEC)]
    assert _name_rows(env) == [('set', '', True)]
    # Ответственный — как и раньше.
    assert env.chatapp.responsible == [(70651, '77010000001', 103888, dial_service.WA_RESPONSIBLE_TIMEOUT_SEC)]


def test_whatsapp_chat_name_failure_does_not_stop_the_responsible_and_is_retried_by_the_sweep(env, monkeypatch):
    """Не поставили имя — повтор через 5 с; не поставили вовсе — 'failed' (без номера в тексте), ответственный всё равно
    назначается. Доводка повторяет неудачные не раньше чем через WA_NAME_RETRY_HOURS и проставляет имя чатам
    отправок до правки (name_status ''): по одному запросу на чат, итог — во всех строках этого чата."""
    monkeypatch.setattr(dial_service, 'WA_RESPONSIBLE_AT_SEC', (0, 0))
    monkeypatch.setattr(dial_service, 'WA_NAME_SWEEP_PAUSE_SEC', 0)
    env.enroll()
    leads = env.leads(3)
    _allow_bonus(env)
    env.q("INSERT INTO chatapp_operator_map (employee_id, employee_name, user_id) VALUES (103888, 'Айгерим', 530)")
    env.svc.issue_next_portion(OPERATOR, phone_version=GUARDED)
    env.chatapp.name_errors = [RuntimeError('чат 77010000001 не найден')] * 2
    env.svc.send_whatsapp(OPERATOR, leads['77010000001'], 'tpl-bonus')
    assert len(env.chatapp.names) == 2 and len(env.chatapp.responsible) == 1
    status, error, at = _name_rows(env)[0]
    assert (status, at) == ('failed', True) and '77010000001' not in error and 'не найден' in error
    # Отправки до правки: имени не ставили (как у строк, созданных до появления колонки).
    env.svc.send_whatsapp(OPERATOR, leads['77010000002'], 'tpl-bonus')
    env.q("UPDATE dial_list_wa_messages SET name_status = '', name_at = NULL "
          "WHERE lead_id = %s", (leads['77010000002'],))
    env.q("INSERT INTO dial_list_wa_messages (department_id, lead_id, operator_id, license_id, template_id, status, "
          "created_at) VALUES (%s, %s, %s, 70651, 'tpl-bonus', 'sent', now() - interval '3 days')",
          (TEZ, leads['77010000002'], OPERATOR))
    # Третий водитель без ФИО — имя чата не трогаем.
    env.svc.send_whatsapp(OPERATOR, leads['77010000003'], 'tpl-bonus')
    env.q("UPDATE dial_list_leads SET full_name = ' ' WHERE id = %s", (leads['77010000003'],))
    env.q("UPDATE dial_list_wa_messages SET name_status = '' WHERE lead_id = %s", (leads['77010000003'],))
    env.chatapp.names.clear()
    summary = env.svc.sweep_wa_chat_names(sleep=lambda _s: None)
    # Неудачный — ещё рано (6 ч не прошло); чат второго — один запрос на две строки; третий — без ФИО.
    assert (summary["due"], summary["set"], summary["no_name"], summary["failed"]) == (2, 1, 1, 0)
    assert env.chatapp.names == [(70651, '77010000002', 'Водитель2 Имя2', dial_service.WA_RESPONSIBLE_TIMEOUT_SEC)]
    by_lead = dict(env.q("SELECT lead_id::text, array_agg(name_status ORDER BY created_at) FROM dial_list_wa_messages "
                         "GROUP BY 1"))
    assert by_lead[leads['77010000002']] == ['set', 'set']
    assert by_lead[leads['77010000003']] == ['no_name']
    # Повторная доводка ничего не спрашивает; неудачный — после WA_NAME_RETRY_HOURS.
    assert env.svc.sweep_wa_chat_names(sleep=lambda _s: None)["due"] == 0
    env.q("UPDATE dial_list_wa_messages SET name_at = name_at - interval '7 hours' WHERE name_status = 'failed'")
    summary = env.svc.sweep_wa_chat_names(sleep=lambda _s: None)
    assert (summary["due"], summary["set"]) == (1, 1)
    assert env.chatapp.names[-1][1:3] == ('77010000001', 'Водитель1 Имя1')
    # Отправки старше WA_NAME_SWEEP_DAYS доводка не трогает.
    env.q("UPDATE dial_list_wa_messages SET name_status = '', created_at = now() - interval '61 days'")
    assert env.svc.sweep_wa_chat_names(sleep=lambda _s: None)["due"] == 0


def test_whatsapp_name_sweep_runs_in_its_own_thread_once_at_a_time(env):
    """Планировщик ставит доводку своим потоком; пока идёт прошлая — вторая не запускается; без ChatApp — no-op."""
    spawned = []
    env.svc._wa_spawn = spawned.append
    assert env.svc.request_wa_name_sweep('планировщик') is True
    assert env.svc.request_wa_name_sweep('планировщик') is False
    spawned[0]()
    assert env.svc.request_wa_name_sweep('планировщик') is True
    off = dial_service.DialListService(env.db)
    assert off.request_wa_name_sweep('планировщик') is False
    assert off.sweep_wa_chat_names()["stopped"] == 'not_configured'


def test_whatsapp_responsible_for_an_unmapped_operator_refreshes_employees_at_most_every_10_minutes(env):
    """Оператор не привязан к сотруднику ChatApp (новичок до ночного сбора чатов) — справочник сотрудников
    освежается, привязка ищется снова. Не нашлось — 'no_employee' и ChatApp не спрошен; следующие 10 минут
    справочник не дёргаем, потом — снова, и найденного назначаем."""
    env.enroll()
    leads = env.leads(3)
    _allow_bonus(env)
    env.svc.issue_next_portion(OPERATOR, phone_version=GUARDED)
    env.svc.send_whatsapp(OPERATOR, leads['77010000001'], 'tpl-bonus')
    assert (env.refresh.calls, env.chatapp.responsible) == (1, [])
    env.refresh.on_call = {105000: OPERATOR}
    env.svc.send_whatsapp(OPERATOR, leads['77010000002'], 'tpl-bonus')
    assert (env.refresh.calls, env.chatapp.responsible) == (1, [])
    env.svc._wa_employees_refreshed_at -= dial_service.WA_EMPLOYEES_REFRESH_SEC + 1
    env.svc.send_whatsapp(OPERATOR, leads['77010000003'], 'tpl-bonus')
    assert env.refresh.calls == 2
    assert env.chatapp.responsible == [(70651, '77010000003', 105000, dial_service.WA_RESPONSIBLE_TIMEOUT_SEC)]
    assert [r[:2] for r in _responsible_rows(env)] == [('no_employee', None), ('no_employee', None), ('set', 105000)]
    # Сбой освежения — тоже 'no_employee', отправка удалась.
    env.svc._wa_employees_refreshed_at = None
    env.q("DELETE FROM chatapp_operator_map")

    def broken_refresh():
        raise RuntimeError('ChatApp не ответил')

    env.svc._wa_employee_refresh = broken_refresh
    assert env.svc._assign_wa_responsible(str(uuid.uuid4()), 70651, '77010000009', OPERATOR) == 'no_employee'
    assert len(env.chatapp.responsible) == 1


def test_whatsapp_responsible_is_retried_and_a_failure_is_recorded(env, monkeypatch):
    """ChatApp не назначил с первого раза — повтор; не назначил вовсе — 'failed' с причиной без длинных чисел
    (номер водителя руководителю не виден), а отправка шаблона всё равно удалась."""
    monkeypatch.setattr(dial_service, 'WA_RESPONSIBLE_AT_SEC', (0, 0))
    env.enroll()
    leads = env.leads(2)
    _allow_bonus(env)
    env.q("INSERT INTO chatapp_operator_map (employee_id, employee_name, user_id) VALUES (103888, 'Айгерим', 530)")
    env.svc.issue_next_portion(OPERATOR, phone_version=GUARDED)
    env.chatapp.responsible_errors = [RuntimeError('ChatApp HTTP 404')]
    env.svc.send_whatsapp(OPERATOR, leads['77010000001'], 'tpl-bonus')
    assert len(env.chatapp.responsible) == 2
    env.chatapp.responsible_errors = [RuntimeError('чат 77010000002 не найден')] * 2
    assert env.svc.send_whatsapp(OPERATOR, leads['77010000002'], 'tpl-bonus')["sent"] is True
    assert len(env.chatapp.responsible) == 4
    rows = _responsible_rows(env)
    assert rows[0] == ('set', 103888, '', True)
    assert rows[1][:2] == ('failed', 103888) and rows[1][3] is True
    assert '77010000002' not in rows[1][2] and 'не найден' in rows[1][2]
    assert env.one("SELECT COUNT(*) FROM dial_list_wa_messages WHERE status = 'sent'")[0] == 2


PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 64
JPEG = b'\xff\xd8\xff\xe0' + b'\x00' * 64


def test_whatsapp_template_with_a_picture_needs_a_file_and_sends_it(env):
    """Владелец 06.11.2026: к шаблону с картинкой (видео, PDF) руководитель загружает файл, оператор
    отправляет шаблон вместе с ним. Без файла шаблон не разрешается и не уходит; файл проверяется
    по байтам, а не по имени; у каждой лицензии — свои файлы."""
    env.enroll()
    lead = env.leads(1)['77010000001']
    env.chatapp.templates += [
        {"id": "tpl-promo", "elementName": "promo", "data": "Акция недели", "languageCode": "ru",
         "status": "APPROVED", "templateType": "IMAGE"},
        {"id": "tpl-where", "elementName": "where", "data": "Мы здесь", "languageCode": "ru",
         "status": "APPROVED", "templateType": "LOCATION"},
        {"id": "tpl-wait", "elementName": "wait", "data": "Ещё на проверке", "languageCode": "ru",
         "status": "PENDING", "templateType": "IMAGE"}]
    promo = {"id": "tpl-promo", "title": "promo", "text": "Акция недели", "params": [], "type": "IMAGE"}
    env.svc.save_whatsapp(TEZ, {"license_id": 70651, "allowed": []}, changed_by=1)
    rows = {t["id"]: t for t in env.svc.whatsapp_settings(TEZ)["templates"]}
    assert {k: (t["supported"], t["media"]) for k, t in rows.items()} == {
        'tpl-bonus': (True, None), 'tpl-promo': (True, None), 'tpl-where': (False, None), 'tpl-wait': (False, None)}
    # Без файла — не разрешается.
    message, status, _kind = env.refused(env.svc.save_whatsapp, TEZ, {"license_id": 70651, "allowed": [promo]},
                                         changed_by=1)
    assert (message, status) == ('Шаблон «promo»: сначала загрузите картинку', 400)
    # Файл: тип — по байтам и по типу шаблона, размер — предел картинки, текстовому файл не нужен.
    assert env.refused(env.svc.save_wa_media, TEZ, 'tpl-promo', b'GIF89a' + b'\x00' * 20, 'promo.png')[0] == \
        'Нужен файл JPEG или PNG'
    assert env.refused(env.svc.save_wa_media, TEZ, 'tpl-promo', b'', 'promo.png')[0] == 'Файл пустой'
    assert env.refused(env.svc.save_wa_media, TEZ, 'tpl-promo', PNG + b'\x00' * (5 * 1024 * 1024), 'big.png')[0] == \
        'Файл больше 5 МБ'
    assert env.refused(env.svc.save_wa_media, TEZ, 'tpl-bonus', PNG, 'a.png')[:2] == ('Этому шаблону файл не нужен', 409)
    assert env.refused(env.svc.save_wa_media, TEZ, 'нет-такого', PNG, 'a.png')[1] == 404
    saved = env.svc.save_wa_media(TEZ, 'tpl-promo', JPEG, r'C:\Users\Анель\Desktop\акция.jpeg', uploaded_by=1)
    assert (saved["media"]["file_name"], saved["media"]["content_type"], saved["media"]["size"]) == (
        'акция.jpg', 'image/jpeg', len(JPEG))
    # Замена — тем же ключом.
    saved = env.svc.save_wa_media(TEZ, 'tpl-promo', PNG, 'promo.png', uploaded_by=1)
    assert saved["media"]["content_type"] == 'image/png'
    assert env.one("SELECT COUNT(*) FROM dial_list_wa_media")[0] == 1
    assert env.svc.wa_media(TEZ, 'tpl-promo') == (PNG, 'image/png', 'promo.png')
    # Теперь разрешается; тип — из ответа ChatApp, даже если сайт его не прислал.
    settings = env.svc.save_whatsapp(TEZ, {"license_id": 70651, "allowed": [dict(promo, type='')]}, changed_by=1)
    assert [(t["id"], t["type"]) for t in settings["allowed"]] == [('tpl-promo', 'IMAGE')]
    assert {t["id"]: t["media"] and t["media"]["file_name"] for t in settings["templates"]}['tpl-promo'] == 'promo.png'
    # Оператору — текст с пометкой о картинке; ChatApp — шаблон вместе с файлом.
    state = env.svc.issue_next_portion(OPERATOR, phone_version=GUARDED)
    assert state["whatsapp"]["templates"] == [{"id": "tpl-promo", "title": "promo",
                                               "text": "Акция недели\n\n(с картинкой)"}]
    env.svc.send_whatsapp(OPERATOR, lead, 'tpl-promo')
    assert env.chatapp.sent == [(70651, '77010000001', 'tpl-promo', [])]
    assert env.chatapp.files == [('promo.png', PNG, 'image/png')]
    # Файл исчез (другая лицензия у отдела теперь) — отказ до попытки отправки.
    env.q("DELETE FROM dial_list_wa_media")
    env.q("DELETE FROM dial_list_wa_messages")
    message, status, _kind = env.refused(env.svc.send_whatsapp, OPERATOR, lead, 'tpl-promo')
    assert status == 409 and message.startswith('У шаблона «promo» нет файла')
    assert env.one("SELECT COUNT(*) FROM dial_list_wa_messages")[0] == 0
    assert len(env.chatapp.sent) == 1


def test_worked_tabs_show_the_driver_number_to_a_direct_dial_phone(env, settle_now):
    """20.11.2026: «надо добавить номера водителей в категориях, куда распределяются водители, для Тез КЦ».
    На вкладке итога у строки — номер водителя, как в строке пачки: телефону с прямым звонком (3.22.46+); старому
    телефону — нет (у него номер в звонок не ходит вовсе). На «Не дозвонились» — тоже: свой водитель (с ним говорили),
    последний звонок которому — недозвон. Водитель, до которого не дозвонились ни разу, на вкладках не стоит: с
    10.12.2026 недозвон за оператором не закрепляет — водитель в общем списке, его получит любой свободный."""
    env.enroll()
    leads = env.leads(3)
    nxt = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)["next"]
    call = env.svc.start_call(OPERATOR, nxt["assignment_id"], auto=True, operator_status='active')
    env.finish(call, 'ANSWER', 30)
    env.svc.set_attempt_outcome(OPERATOR, call["attempt_id"], env.outcome('Отказ'), '')
    nxt2 = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)["next"]
    call2 = env.svc.start_call(OPERATOR, nxt2["assignment_id"], auto=True, operator_status='active')
    env.finish(call2, 'ANSWER', 30)
    env.svc.set_attempt_outcome(OPERATOR, call2["attempt_id"], env.outcome('Отказ'), '')
    # Своему водителю — ещё раз, и не дозвонились.
    again = env.svc.recall_lead(OPERATOR, nxt2["lead_id"], phone_version=GUARDED)
    call3 = env.svc.start_call(OPERATOR, again["assignment_id"], operator_status='active')
    env.finish(call3, 'NOANSWER')
    # Третьему не дозвонились ни разу.
    nxt3 = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)["next"]
    call4 = env.svc.start_call(OPERATOR, nxt3["assignment_id"], auto=True, operator_status='active')
    env.finish(call4, 'NOANSWER')

    def by_lead(worked):
        return {i["lead_id"]: i for i in worked["items"]}

    direct = by_lead(env.svc.operator_worked(OPERATOR, phone_version='3.22.60'))
    phones = {lead_id: phone for phone, lead_id in leads.items()}
    assert {lead_id: (i["tab"], i.get("phone")) for lead_id, i in direct.items()} == {
        nxt["lead_id"]: (env.outcome('Отказ'), dial_service.phone_display(phones[nxt["lead_id"]])),
        nxt2["lead_id"]: (dial_service.WORKED_NO_ANSWER, dial_service.phone_display(phones[nxt2["lead_id"]]))}
    assert env.one("SELECT pinned_operator_id FROM dial_list_leads WHERE id = %s", (nxt3["lead_id"],)) == (None,)
    old = by_lead(env.svc.operator_worked(OPERATOR, phone_version=GUARDED))
    assert all('phone' not in i for i in old.values()) and len(old) == 2
    assert all('phone' not in i for i in env.svc.operator_worked(OPERATOR)["items"])


def test_worked_search_finds_the_driver_by_number_too(env, settle_now):
    """#469, п. 3: «поиск водителей в базе не только по ФИО, но и по номеру телефона». Поиск вкладок итогов (q) у
    телефона с прямым звонком находит водителя и по номеру — любым куском, с 8 или 7, с пробелами и скобками;
    по ФИО — как раньше. Старому телефону (номер в строки не ходит) поиск по номеру не отвечает."""
    env.enroll()
    env.leads(2)
    for _ in range(2):
        nxt = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)["next"]
        call = env.svc.start_call(OPERATOR, nxt["assignment_id"], auto=True, operator_status='active')
        env.finish(call, 'ANSWER', 30)
        env.svc.set_attempt_outcome(OPERATOR, call["attempt_id"], env.outcome('Отказ'), '')
    direct = '3.22.68'

    def found(q, version=direct):
        worked = env.svc.operator_worked(OPERATOR, q=q, phone_version=version)
        return sorted(i["full_name"] for i in worked["items"]), sum(t["count"] for t in worked["tabs"])

    assert found('') == (['Водитель1 Имя1', 'Водитель2 Имя2'], 2)
    assert found('87010000002') == (['Водитель2 Имя2'], 1)
    assert found('+7 (701) 000-00-01') == (['Водитель1 Имя1'], 1)
    assert found('000 00') == (['Водитель1 Имя1', 'Водитель2 Имя2'], 2)
    assert found('0002') == (['Водитель2 Имя2'], 1)
    assert found('99') == ([], 0)          # меньше трёх цифр — не номер, и в ФИО его нет
    assert found('имя2') == (['Водитель2 Имя2'], 1)
    assert found('Водитель 0002') == ([], 0)  # смесь букв и цифр — поиск по ФИО
    # Телефон без номера в строках — по номеру не ищем.
    assert found('87010000002', version=GUARDED) == ([], 0)


def test_comment_without_a_call_reaches_the_rows_and_the_history(env, settle_now):
    """#469, п. 6: «добавить возможность оставлять комментарии в карточке контакта без обязательного совершения
    звонка… сохранять дату, время и автора». Свой водитель (был в списке оператора) — комментарий сохраняется и
    становится «прошлым комментарием» в строках телефона с пометкой «без звонка»; чужой — 403; пустой — 400. Свежее
    из двух лент побеждает: комментарий к итогу позже — он, комментарий без звонка позже — он. В журнале на сайте —
    строка истории с автором и временем."""
    env.enroll()
    leads = env.leads(2)
    nxt = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)["next"]
    call = env.svc.start_call(OPERATOR, nxt["assignment_id"], auto=True, operator_status='active')
    env.finish(call, 'ANSWER', 30)
    env.svc.set_attempt_outcome(OPERATOR, call["attempt_id"], env.outcome('Перезвонить'), 'перезвонить вечером',
                                due_at=(_now() + timedelta(hours=3)).isoformat())
    mine = nxt["lead_id"]

    res = env.svc.add_lead_comment(OPERATOR, mine, '  Договорились в WhatsApp: выйдет завтра  ')
    assert (res["lead_id"], res["last_comment"], res["last_comment_outcome"]) == (
        mine, 'Договорились в WhatsApp: выйдет завтра', 'без звонка')
    assert res["last_comment_label"].startswith('сегодня, ')
    stored = env.one("SELECT author_id, body, department_id FROM dial_list_lead_comments")
    assert stored == (OPERATOR, 'Договорились в WhatsApp: выйдет завтра', TEZ)
    # Строки телефона: вкладка итога и поиск видят новый комментарий.
    worked = {i["lead_id"]: i for i in env.svc.operator_worked(OPERATOR, phone_version=GUARDED)["items"]}
    assert (worked[mine]["last_comment"], worked[mine]["last_comment_outcome"]) == (
        'Договорились в WhatsApp: выйдет завтра', 'без звонка')
    # Комментарий к итогу позже — снова он «последний».
    env.q("UPDATE dial_list_lead_comments SET created_at = created_at - interval '1 hour'")
    worked = {i["lead_id"]: i for i in env.svc.operator_worked(OPERATOR, phone_version=GUARDED)["items"]}
    assert (worked[mine]["last_comment"], worked[mine]["last_comment_outcome"]) == ('перезвонить вечером', 'Перезвонить')
    # Чужой водитель (ни разу не был в списке) — нельзя; пустой текст и мусорный id — понятные ответы.
    assert env.refused(env.svc.add_lead_comment, OTHER, mine, 'текст')[1] == 403
    assert env.refused(env.svc.add_lead_comment, OPERATOR, mine, '   ')[1] == 400
    assert env.refused(env.svc.add_lead_comment, OPERATOR, 'abc', 'текст')[1] == 404
    assert env.refused(env.svc.add_lead_comment, OPERATOR, str(uuid.uuid4()), 'текст')[1] == 404
    long_text = 'я' * 900
    assert len(env.svc.add_lead_comment(OPERATOR, mine, long_text)["last_comment"]) == dial_service.COMMENT_MAX
    # Другой оператор своего комментария не видит в «прошлом» — у него свой.
    assert env.svc._last_comment(_Cur(env), OTHER, mine)["last_comment"] == ''
    # История на сайте: две строки «comment» с автором, свежие сверху, вместе с остальными событиями.
    card = env.svc.lead_card(mine)
    comments = [e for e in card["events"] if e["kind"] == 'comment']
    assert [c["note"][:10] for c in comments] == ['я' * 10, 'Договорили']
    assert all(c["actor"] == {"id": OPERATOR, "name": 'Ашимова Айгерим'} and c["at"] for c in comments)
    assert all(str(c["id"]).startswith('c-') for c in comments)


def test_extra_driver_numbers_count_orders_and_keep_one_driver(env, settle_now, monkeypatch):
    """#469, п. 5: «несколько контактных номеров в одну карточку водителя… система должна учитывать каждый из указанных
    номеров при сверке с админ-панелью; если водитель выполняет заказы с любого из привязанных номеров — в успешные
    сделки… исключить дублирование». Номер добавляет оператор своему водителю (телефон) или руководитель (журнал);
    номер другого водителя базы, чужой доп. номер, основной, шестой — нельзя. Заказ с доп. номера выводит водителя на
    линию — строкой основного номера, одной; строки телефона с номером несут доп. номера."""
    env.enroll()
    leads = env.leads(3)
    mine, second = leads['77010000001'], leads['77010000002']
    rechecks = []
    monkeypatch.setattr(env.svc.trip_checker, 'request', lambda reason='': rechecks.append(reason) or True)
    env.svc.issue_next_portion(OPERATOR, phone_version=DIRECT)

    # Оператор — своему водителю: номер любым видом, ответ — номера целиком, «mine» — добавил сам.
    res = env.svc.add_driver_phone(OPERATOR, mine, '8 (705) 000-00-02', operator=True)
    assert [(p["phone"], p["mine"]) for p in res["phones"]] == [('+7 705 000 00 02', True)]
    assert env.one("SELECT department_id, phone_norm, extra_phone, added_by FROM dial_list_driver_phones") == (
        TEZ, '77010000001', '77050000002', OPERATOR)
    assert rechecks == ['новый номер водителя']
    assert env.one("SELECT trip_checked_at FROM dial_list_leads WHERE id = %s", (mine,))[0] is None
    # Повтор — без изменений и без новой сверки.
    assert len(env.svc.add_driver_phone(OPERATOR, mine, '+77050000002', operator=True)["phones"]) == 1
    assert len(rechecks) == 1
    # Отказы: основной, не номер, номер другого водителя базы, чужой водитель, чужой доп. номер.
    assert env.refused(env.svc.add_driver_phone, OPERATOR, mine, '87010000001', operator=True)[1] == 400
    assert env.refused(env.svc.add_driver_phone, OPERATOR, mine, '12345', operator=True)[1] == 400
    refusal = env.refused(env.svc.add_driver_phone, OPERATOR, mine, '87010000002', operator=True)
    assert refusal[1] == 409 and 'отдельный водитель' in refusal[0]
    assert env.refused(env.svc.add_driver_phone, OTHER, mine, '87050000003', operator=True)[1] == 403
    refusal = env.refused(env.svc.add_driver_phone, 1, second, '87050000002')
    assert refusal[1] == 409 and 'другому водителю' in refusal[0]
    assert env.refused(env.svc.add_driver_phone, OPERATOR, 'abc', '87050000003', operator=True)[1] == 404
    # Руководитель добавляет ещё до пяти; шестой — нельзя.
    for n in range(3, 7):
        env.svc.add_driver_phone(1, mine, f'8705000000{n}')
    refusal = env.refused(env.svc.add_driver_phone, 1, mine, '87050000009')
    assert refusal[1] == 409 and str(dial_service.EXTRA_PHONES_MAX) in refusal[0]
    # Руководителю — хвостом номера; оператору — целиком, mine только у своего.
    assert [p["phone"] for p in env.svc.driver_phones(mine)["phones"]][:2] == ['+7 ••• ••• 00 02', '+7 ••• ••• 00 03']
    own = env.svc.driver_phones(mine, operator_id=OPERATOR)["phones"]
    assert [(p["phone"], p["mine"]) for p in own][:2] == [('+7 705 000 00 02', True), ('+7 705 000 00 03', False)]
    assert env.refused(env.svc.driver_phones, mine, operator_id=OTHER)[1] == 403

    # Убрать: оператор — только свой номер своего водителя; руководитель — любой.
    ids = {p["phone"]: p["id"] for p in own}
    assert env.refused(env.svc.remove_driver_phone, OPERATOR, mine, ids['+7 705 000 00 03'], operator=True)[1] == 403
    assert env.refused(env.svc.remove_driver_phone, OTHER, mine, ids['+7 705 000 00 02'], operator=True)[1] == 403
    assert env.refused(env.svc.remove_driver_phone, 1, second, ids['+7 705 000 00 02'])[1] == 404
    for n in range(4, 7):
        env.svc.remove_driver_phone(1, mine, ids[f'+7 705 000 00 0{n}'])
    left = env.svc.remove_driver_phone(OPERATOR, mine, ids['+7 705 000 00 02'], operator=True)["phones"]
    assert [p["phone"] for p in left] == ['+7 705 000 00 03']
    env.svc.add_driver_phone(OPERATOR, mine, '87050000002', operator=True)

    # Строки телефона с номером (прямой звонок) — с доп. номерами; старому телефону номеров нет вовсе.
    items = {i["lead_id"]: i for i in env.svc.get_state(OPERATOR, phone_version=DIRECT)["portion"]["items"]}
    assert items[mine]["extra_phones"] == ['+7 705 000 00 03', '+7 705 000 00 02']
    assert 'extra_phones' not in items[second]
    old = env.svc.get_state(OPERATOR, phone_version=GUARDED)
    assert all('extra_phones' not in i for i in old["portion"]["items"])
    assert '7050000000' not in json.dumps(old, ensure_ascii=False)

    # Сверка с TEZ APP: заказ с доп. номера — водитель на линии (строка основного), заказ второго номера — только его.
    env.q("UPDATE dial_list_leads SET trip_checked_at = NULL")
    env.tez.asked = []
    went = _now() - timedelta(hours=2)
    env.tez.answers = {'77010000001': {'month': None, 'last_before': None},
                       '77050000002': {'month': went, 'last_before': went - timedelta(days=60)},
                       '77010000002': {'month': None, 'last_before': None}}
    summary = env.svc.trip_checker.run(reason='тест')
    assert (summary["checked"], summary["online"]) == (3, 1)
    asked = sorted(p for phones, _month, _t in env.tez.asked for p in phones)
    assert asked == ['77010000001', '77010000002', '77010000003', '77050000002', '77050000003']
    online = env.q("SELECT id FROM dial_list_leads WHERE sign_status = 'online'")
    assert [str(r[0]) for r in online] == [mine]
    # Карточка журнала — доп. номера хвостом; у водителя без них — пустой список.
    assert [p["phone"] for p in env.svc.lead_card(mine)["extra_phones"]] == ['+7 ••• ••• 00 03', '+7 ••• ••• 00 02']
    assert env.svc.lead_card(second)["extra_phones"] == []
    # Не Тез КЦ («Активация водителей»: поездки — из CRM) — номера не добавляются ни оператором, ни руководителем.
    env.q("UPDATE dial_list_department_settings SET profile = 'activation' WHERE department_id = %s", (TEZ,))
    assert env.refused(env.svc.add_driver_phone, OPERATOR, second, '87050000008', operator=True)[:2] == (
        dial_service.EXTRA_PHONES_TEZ_ONLY, 403)
    assert env.refused(env.svc.add_driver_phone, 1, second, '87050000008')[:2] == (dial_service.EXTRA_PHONES_TEZ_ONLY, 409)
    assert 'extra_phones' not in env.svc.lead_card(mine)


class _Cur:
    """Курсор одного запроса для _last_comment в тесте."""

    def __init__(self, env):
        self.env, self.rows = env, []

    def execute(self, sql, params=None):
        self.rows = self.env.q(sql, params) or []

    def fetchone(self):
        return self.rows[0] if self.rows else None


def test_requeue_takes_off_the_own_deadline(env, settle_now):
    env.enroll()
    lead = env.leads(1)['77010000001']
    nxt = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)["next"]
    attempt = env.svc.start_call(OPERATOR, nxt["assignment_id"], auto=True, operator_status='active')
    env.finish(attempt, 'ANSWER', 30)
    env.svc.set_attempt_outcome(OPERATOR, attempt["attempt_id"], env.outcome('Перезвонить'), '',
                                due_at=(_now() + timedelta(hours=3)).isoformat())
    assert env.svc.leads_journal(TEZ)["items"][0]["stage"] == 'callback'
    card = env.svc.requeue_lead(lead, 1, note='сам позвоню')
    assert card["stage"] in ('queue', 'issued')
    assert env.one("SELECT owner_operator_id, owner_call_at, due_kind, next_call_at FROM dial_list_leads "
                   "WHERE id = %s", (lead,)) == (None, None, '', None)
    # Вышедшего на линию вернуть нельзя — и слова у Тез свои.
    env.q("UPDATE dial_list_leads SET signed_at = CURRENT_TIMESTAMP, sign_status = 'online' WHERE id = %s", (lead,))
    assert env.refused(env.svc.requeue_lead, lead, 1)[:2] == ('Водитель уже вышел на линию — звонить ему незачем', 409)


def test_phone_without_dates_saves_a_dated_outcome_without_a_date(env, settle_now):
    # Телефон до 3.22.37 ключа due_at не знает: итог «Перезвонить» принимается без срока — водитель
    # вернётся по расписанию повторов (первый интервал — 60 мин), оператор не застревает с долгом.
    env.enroll()
    lead = env.leads(1)['77010000001']
    items = env.svc.issue_next_portion(OPERATOR, phone_version=GUARDED)["portion"]["items"]
    attempt = env.svc.start_call(OPERATOR, items[0]["assignment_id"])
    env.finish(attempt, 'ANSWER', 40)
    result = env.svc.set_attempt_outcome(OPERATOR, attempt["attempt_id"], env.outcome('Перезвонить'), '')
    assert (result["outcome"]["due_kind"], result["due_at"]) == ('', None)
    row = env.one("SELECT owner_operator_id, due_kind, EXTRACT(EPOCH FROM next_call_at - CURRENT_TIMESTAMP) / 60, "
                  "status FROM dial_list_leads WHERE id = %s", (lead,))
    assert (row[0], row[1], row[3]) == (None, '', 'in_progress')
    assert 58 <= float(row[2]) <= 61
    assert env.svc.get_state(OPERATOR, phone_version=GUARDED)["pending_outcome"] is None


def test_card_attempt_says_what_the_date_means(env, settle_now):
    env.enroll()
    lead = env.leads(1)['77010000001']
    nxt = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)["next"]
    attempt = env.svc.start_call(OPERATOR, nxt["assignment_id"], auto=True, operator_status='active')
    env.finish(attempt, 'ANSWER', 30)
    env.svc.set_attempt_outcome(OPERATOR, attempt["attempt_id"], env.outcome('Согласен выйти на линию'), '',
                                due_at=(_now() + timedelta(hours=5)).isoformat())
    card = env.svc.lead_card(lead)
    assert [(a["due_kind"], a["auto"], a["operator_status"]) for a in card["attempts"]] == [('online', True, 'active')]


def test_own_callback_is_not_redialled_in_a_loop_after_a_cancel(env, settle_now, monkeypatch):
    # Ревью 15.10.2026: свой срок наступил, оператор сбросил звонок до ответа — срок остаётся, и без
    # общей паузы повтора автоцикл звонил бы этому водителю снова и снова, не давая звонить другим.
    env.enroll(portion_size=1)
    leads = env.leads(2)
    first, second = leads['77010000001'], leads['77010000002']
    nxt = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)["next"]
    assert nxt["lead_id"] == first
    attempt = env.svc.start_call(OPERATOR, nxt["assignment_id"], auto=True, operator_status='active')
    env.finish(attempt, 'ANSWER', 30)
    env.svc.set_attempt_outcome(OPERATOR, attempt["attempt_id"], env.outcome('Перезвонить'), '',
                                due_at=(_now() + timedelta(minutes=1)).isoformat())
    env.q("UPDATE dial_list_leads SET owner_call_at = CURRENT_TIMESTAMP - INTERVAL '1 minute' WHERE id = %s",
          (first,))
    env.q("UPDATE dial_list_attempts SET requested_at = requested_at - INTERVAL '10 minutes'")
    res = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)
    assert (res["next"]["lead_id"], res["next"]["kind"]) == (first, 'callback')
    call = env.svc.start_call(OPERATOR, res["next"]["assignment_id"], auto=True, operator_status='active')
    for event in ('ringing', 'operator_hangup'):
        env.svc.phone_event(OPERATOR, call["attempt_id"], event, phone_version=GUARDED)
    env.svc.phone_event(OPERATOR, call["attempt_id"], 'ended', by_operator=True, leg_sec=4, phone_version=GUARDED)
    # Исход ещё едет от АТС — этому водителю нельзя; следующий — другой водитель (новая пачка).
    res = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)
    assert res["next"]["lead_id"] == second
    env.binotel_says(call, 'CANCEL')
    env.poll_now()
    env.svc.get_state(OPERATOR, phone_version=GUARDED)
    assert env.one("SELECT owner_operator_id, due_kind FROM dial_list_leads WHERE id = %s", (first,)) == (
        OPERATOR, 'callback')
    other = env.svc.start_call(OPERATOR, res["next"]["assignment_id"], auto=True, operator_status='active')
    env.finish(other, 'NOANSWER')
    # Отмена была только что — свой срок ждёт паузу повтора, цикл не звонит ему сразу.
    res = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)
    assert res["next"] is None and res["reason"] == 'wait'
    assert 100 <= res["retry_after_sec"] <= dial_service.AUTO_RETRY_GAP_SEC + 1
    monkeypatch.setattr(dial_service, 'AUTO_RETRY_GAP_SEC', 0)
    res = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)
    assert (res["next"]["lead_id"], res["next"]["kind"]) == (first, 'callback')


def test_refusal_after_an_unanswered_final_keeps_the_retry_pause(env, settle_now):
    # Ревью 15.10.2026: телефон услышал разговор, Binotel — недозвон; финал поставил паузу повтора,
    # итог «Отказ» её не снимает (у Тез retry_after_hours = 0 — водитель сразу вернулся бы в пул).
    env.enroll()
    lead = env.leads(1)['77010000001']
    nxt = env.svc.auto_next(OPERATOR, status='active', phone_version=GUARDED)["next"]
    attempt = env.svc.start_call(OPERATOR, nxt["assignment_id"], auto=True, operator_status='active')
    env.finish(attempt, 'NOANSWER', talk=True)
    env.svc.set_attempt_outcome(OPERATOR, attempt["attempt_id"], env.outcome('Отказ'), '')
    wait = env.one("SELECT EXTRACT(EPOCH FROM next_call_at - CURRENT_TIMESTAMP) / 60 FROM dial_list_leads "
                   "WHERE id = %s", (lead,))
    assert 58 <= float(wait[0]) <= 61
    assert env.svc.auto_next(OTHER, status='active', phone_version=GUARDED)["reason"] == 'empty'


DIRECT = '3.22.46'


def test_direct_call_tez_phone_dials_itself_and_closes_by_what_it_saw(env, settle_now):
    """Владелец 06.11.2026: у автообзвона Тез «просто звонок, а не безномерная связь как у удалённого КЦ» и
    номер в автообзвоне. Телефон 3.22.46+ получает номер и набирает сам; исход — по тому, что он видел
    (ответ водителя, код SIP). Старый телефон звонит через АТС, как раньше, и номера не видит."""
    env.enroll()
    leads = env.leads(6)
    # Старый телефон: ни номера, ни прямого звонка.
    old = env.svc.issue_next_portion(OPERATOR, phone_version=GUARDED)
    assert old["direct_dial"] is False and '77010000001' not in json.dumps(old, ensure_ascii=False)
    rows = {i["lead_id"]: i for i in old["portion"]["items"]}
    asg = {p: rows[lid]["assignment_id"] for p, lid in leads.items()}
    legacy = env.svc.start_call(OPERATOR, asg['77010000001'], operator_status='outbound', phone_version=GUARDED)
    assert legacy["general_call_id"] and "dial" not in legacy and env.binotel.originated == [('601', '77010000001')]
    env.finish(legacy, 'NOANSWER')
    # Новый телефон: номер в списке, «Позвонить» — без АТС, номер для набора в ответе.
    state = env.svc.get_state(OPERATOR, phone_version=DIRECT)
    assert state["direct_dial"] is True
    phones = {i["lead_id"]: i["phone"] for i in state["portion"]["items"]}
    assert phones[leads['77010000002']] == '+7 701 000 00 02'
    assert state["ring_timeout_sec"] == 5 * dial_service.RING_SECONDS_PER_RING   # от гудков, без поправки АТС

    def call(phone):
        a = env.svc.start_call(OPERATOR, asg[phone], operator_status='outbound', phone_version=DIRECT)
        assert (a["direct"], a["dial"], a["general_call_id"]) == (True, {"number": phone}, None)
        return a["attempt_id"]

    def ended(attempt, **keys):
        return env.svc.phone_event(OPERATOR, attempt, 'ended', phone_version=DIRECT, **keys)

    def row(attempt):
        return env.one("SELECT state, disposition, billsec, cancelled, direct, sip_code, talk_detected "
                       "FROM dial_list_attempts WHERE id = %s", (attempt,))

    # Разговор: ответ водителя — от телефона, итог нужен сразу, длительность — его.
    talk = call('77010000002')
    assert env.binotel.originated == [('601', '77010000001')]
    active = env.svc.get_state(OPERATOR, phone_version=DIRECT)["active_attempt"]
    assert (active["attempt_id"], active["phone"]) == (talk, '+7 701 000 00 02')
    env.svc.phone_event(OPERATOR, talk, 'ringing', phone_version=DIRECT)
    env.svc.phone_event(OPERATOR, talk, 'answered', phone_version=DIRECT)
    # «answered» прямого звонка — ответ самого водителя: разговор отмечен сразу (телефон может и не
    # дожить до «ended» — попытку тогда закроет reconcile, но разговор в ней уже есть).
    assert row(talk)[0] == 'leg_answered' and row(talk)[6] is True
    res = ended(talk, by_operator=True, leg_sec=42, talk_detected=True, sip_code=200)
    assert (res["final"], res["cancelled"], res["outcome_required"]) == (True, False, True)
    assert row(talk) == ('finished', 'ANSWER', 42, False, True, 200, True)
    env.svc.set_attempt_outcome(OPERATOR, talk, env.outcome('Отказ'))
    # Занято (486) — недозвон, итог не нужен.
    busy = call('77010000003')
    res = ended(busy, by_operator=False, leg_sec=0, talk_detected=False, sip_code=486)
    assert (res["outcome_required"], row(busy)[:4]) == (False, ('finished', 'BUSY', 0, False))
    # Оператор положил трубку до ответа — отмена, попытка не в счёт.
    cancelled = call('77010000004')
    env.svc.phone_event(OPERATOR, cancelled, 'operator_hangup', phone_version=DIRECT)
    res = ended(cancelled, by_operator=True, leg_sec=0, talk_detected=False, sip_code=487)
    assert (res["cancelled"], row(cancelled)[3]) == (True, True)
    # Гудки кончились — трубку положил телефон: «не поднял трубку», не отмена.
    rung = env.svc.start_call(OPERATOR, asg['77010000004'], operator_status='outbound', phone_version=DIRECT)
    res = ended(rung["attempt_id"], by_operator=False, leg_sec=0, talk_detected=False, sip_code=487,
                ring_timeout=True, auto_hangup='ring_timeout')
    assert (res["cancelled"], row(rung["attempt_id"])[:4]) == (False, ('finished', 'NOANSWER', 0, False))
    # Звонок не начался (статус, звук) — попытка failed и не в счёт строке.
    attempts_before = env.one("SELECT attempts FROM dial_list_assignments WHERE id = %s", (asg['77010000005'],))[0]
    failed = call('77010000005')
    res = ended(failed, by_operator=False, leg_sec=0, talk_detected=False, sip_code=0)
    assert (res["state"], res["outcome_required"]) == ('failed', False)
    assert env.one("SELECT attempts, state FROM dial_list_assignments WHERE id = %s",
                   (asg['77010000005'],)) == (attempts_before, 'issued')
    # Вебхук Binotel о прямом звонке: попытку находит по линии, номеру и времени, дописывает
    # generalCallID (запись разговора) и уточняет длительность разговора.
    from werkzeug.datastructures import ImmutableMultiDict
    start = int(env.one("SELECT extract(epoch FROM requested_at) FROM dial_list_attempts WHERE id = %s", (talk,))[0])
    form = ImmutableMultiDict({
        'requestType': 'apiCallCompleted', 'callDetails[generalCallID]': '777000555',
        'callDetails[internalNumber]': '601', 'callDetails[externalNumber]': '77010000002',
        'callDetails[startTime]': str(start + 2), 'callDetails[disposition]': 'ANSWER',
        'callDetails[billsec]': '44', 'callDetails[waitsec]': '6'})
    assert env.svc.handle_webhook(form, '194.88.218.116')["matched"] is True
    assert env.one("SELECT general_call_id, disposition, billsec FROM dial_list_attempts WHERE id = %s",
                   (talk,)) == ('777000555', 'ANSWER', 44)
    card = env.svc.lead_card(leads['77010000002'])
    assert [a["recording_available"] for a in card["attempts"] if a["id"] == talk] == [True]
    # Чужой звонок той же линии на другой номер — не попытка.
    other = ImmutableMultiDict(dict(form, **{'callDetails[generalCallID]': '777000556',
                                            'callDetails[externalNumber]': '77070000000'}))
    assert env.svc.handle_webhook(other, '194.88.218.116')["matched"] is False


def test_network_refusal_of_a_direct_call_is_not_counted_and_is_redialled_later(env, settle_now, monkeypatch):
    """23.11.2026: у двух операторов автообзвона Тез телефон писал «Линии оператора связи перегружены» —
    Binotel отбивал прямой звонок 503 (у себя — CONGESTION) без единого гудка: водителю звонок не ушёл, а
    попытка сгорала, водитель уходил на час и дальше, третья такая — в «Не дозвонились». Теперь не в счёт
    ни строке, ни водителю: автообзвон наберёт его снова — после свежих строк пачки и паузы повтора.
    Вебхук Binotel с тем же финалом, обогнавший событие телефона, — то же."""
    from werkzeug.datastructures import ImmutableMultiDict
    env.enroll(portion_size=3)
    env.leads(3)

    def dial(assignment_id=None):
        if assignment_id is None:
            assignment_id = env.svc.auto_next(OPERATOR, status='active', phone_version=DIRECT)["next"]["assignment_id"]
        a = env.svc.start_call(OPERATOR, assignment_id, auto=True, operator_status='active', phone_version=DIRECT)
        assert a["direct"] is True
        return a

    def ended(attempt, sip_code):
        return env.svc.phone_event(OPERATOR, attempt["attempt_id"], 'ended', phone_version=DIRECT, by_operator=False,
                                   leg_sec=0, talk_detected=False, sip_code=sip_code)

    def lead_of(attempt):
        return str(attempt["lead_id"])

    def lead_row(lead):
        return env.one("SELECT status, attempts_total, last_attempt_at, next_call_at, owner_operator_id "
                       "FROM dial_list_leads WHERE id = %s", (lead,))

    def row(attempt):
        return env.one("SELECT state, result, attempts FROM dial_list_assignments WHERE id = %s",
                       (attempt["assignment_id"],))

    first = dial()
    before = lead_row(lead_of(first))
    res = ended(first, 503)
    assert (res["state"], res["final"], res["disposition"], res["cancelled"], res["outcome_required"]) == (
        'finished', True, 'CONGESTION', False, False)
    assert env.one("SELECT disposition, sip_code FROM dial_list_attempts WHERE id = %s",
                   (first["attempt_id"],)) == ('CONGESTION', 503)
    assert row(first) == ('issued', '', 0)
    assert lead_row(lead_of(first)) == before
    # Следующий — свежая строка пачки, а не тот же водитель.
    second = dial()
    assert lead_of(second) != lead_of(first)
    # Вебхук Binotel с финалом обогнал событие телефона — тоже не в счёт; ended потом ничего не меняет.
    before2 = lead_row(lead_of(second))
    phone = env.one("SELECT phone_norm FROM dial_list_leads WHERE id = %s", (lead_of(second),))[0]
    start = int(env.one("SELECT extract(epoch FROM requested_at) FROM dial_list_attempts WHERE id = %s",
                        (second["attempt_id"],))[0])
    form = ImmutableMultiDict({
        'requestType': 'apiCallCompleted', 'callDetails[generalCallID]': '777000901',
        'callDetails[internalNumber]': '601', 'callDetails[externalNumber]': phone,
        'callDetails[startTime]': str(start + 1), 'callDetails[disposition]': 'CONGESTION',
        'callDetails[billsec]': '0', 'callDetails[waitsec]': '7'})
    assert env.svc.handle_webhook(form, '194.88.218.116')["matched"] is True
    res = ended(second, 503)
    assert (res["final"], res["cancelled"], res["outcome_required"]) == (True, False, False)
    assert row(second) == ('issued', '', 0)
    assert lead_row(lead_of(second)) == before2
    # Прочий отказ — как был: занято в счёте.
    third = dial()
    assert lead_of(third) not in (lead_of(first), lead_of(second))
    ended(third, 486)
    assert row(third) == ('done', 'busy', 1)
    # Свежих строк нет: отбитые ждут паузы повтора, потом цикл набирает их снова — первую раньше.
    res = env.svc.auto_next(OPERATOR, status='active', phone_version=DIRECT)
    assert (res["next"], res["reason"]) == (None, 'wait')
    monkeypatch.setattr(dial_service, 'AUTO_RETRY_GAP_SEC', 0)
    again = env.svc.auto_next(OPERATOR, status='active', phone_version=DIRECT)["next"]
    assert again["assignment_id"] == first["assignment_id"]
    # Отказ сети подряд у той же строки бесплатен NETWORK_REFUSALS_FREE_PER_ROW раз, следующий — в счёте.
    for n in range(dial_service.NETWORK_REFUSALS_FREE_PER_ROW - 1):
        ended(dial(first["assignment_id"]), 503)
        assert row(first) == ('issued', '', 0), n
    assert lead_row(lead_of(first)) == before
    ended(dial(first["assignment_id"]), 503)
    assert row(first) == ('done', 'other', 1)
    status, attempts_total, _last, next_call_at, _owner = lead_row(lead_of(first))
    assert (status, attempts_total) == ('in_progress', 1)
    wait = (next_call_at - _now()).total_seconds() / 60
    assert 58 <= wait <= 61                        # повтор — по расписанию отдела, как прочий недозвон


def test_direct_call_is_only_for_tez(env):
    """Удалённый КЦ и с новым телефоном звонит через АТС: номер его операторам не уходит."""
    svc = env.svc
    # Блок dial_list для телефона: номера прячет только удалённый КЦ, у Тез они видны.
    env.enroll()
    operator = {"department_id": TEZ, "department_provider": "binotel"}
    assert svc.phone_settings(OPERATOR, operator=dict(operator), member=None)["hide_numbers"] is False
    assert svc.phone_settings(OPERATOR, operator=dict(operator, department_id=RCC),
                              member=None)["hide_numbers"] is True
    svc.operator_context = lambda uid: {
        "user_id": int(uid), "name": 'Айгерим', "department_id": RCC, "internal_number": '601',
        "settings": svc.department_settings(RCC)}
    env.q("INSERT INTO dial_list_leads (department_id, phone_norm, full_name, iin, period) "
          "VALUES (%s, '77019999998', 'Водитель РКЦ', '900101300001', %s)",
          (RCC, svc.department_settings(RCC)["_period"]))
    state = svc.issue_next_portion(OPERATOR, phone_version=DIRECT)
    assert "direct_dial" not in state and '7701999999' not in json.dumps(state, ensure_ascii=False)
    item = state["portion"]["items"][0]
    attempt = svc.start_call(OPERATOR, item["assignment_id"], phone_version=DIRECT)
    assert "dial" not in attempt and attempt["general_call_id"]


REMOTE_DIRECT = '3.22.66'


def test_remote_cc_dials_directly_only_when_qr_confirmed_and_never_shows_the_number(env, monkeypatch):
    """Владелец 24.11.2026: «если оператору отсканируют QR, его звонки переводятся на прямые звонки именно в
    удалённом КЦ, а если не отсканировали — как обычно». Сессия телефона подтверждена QR и телефон 3.22.66+ —
    «Позвонить» отдаёт номер только для набора: ни в строках пачки, ни у идущего звонка, ни для показа его нет.
    Исход — по тому, что видел телефон; вебхук кабинета удалённого КЦ дописывает generalCallID — по нему
    запись разговора (ИИ-оценка удалённого КЦ берёт её отсюда). Без QR, на старом телефоне и с выключенным
    рубильником — через АТС, как всегда."""
    from werkzeug.datastructures import ImmutableMultiDict
    svc = env.svc
    env.enroll()
    svc.operator_context = lambda uid: {
        "user_id": int(uid), "name": 'Айгерим', "department_id": RCC, "internal_number": '601',
        "settings": svc.department_settings(RCC)}
    period = svc.department_settings(RCC)["_period"]
    for i in range(1, 5):
        env.q("INSERT INTO dial_list_leads (department_id, phone_norm, full_name, iin, period) "
              "VALUES (%s, %s, %s, %s, %s)", (RCC, f'7702000000{i}', f'Водитель РКЦ {i}', f'90010130000{i}', period))

    def phone_of(item):
        return env.one("SELECT phone_norm FROM dial_list_leads WHERE id = %s", (item["lead_id"],))[0]

    def no_numbers(payload):
        text = json.dumps(payload, ensure_ascii=False, default=str)
        return '7702000000' not in text and '7701999999' not in text

    # Роль без QR (СВ, админ — qr_granted None): ни кнопки, ни прямого звонка.
    assert not {"qr_direct", "direct_dial"} & set(svc.get_state(OPERATOR, phone_version=REMOTE_DIRECT))
    # Телефон 3.22.66 без QR: кнопка QR (qr_direct.granted false), звонок через АТС, номеров нет.
    state = svc.issue_next_portion(OPERATOR, phone_version=REMOTE_DIRECT, qr_granted=False)
    assert state["qr_direct"] == {"granted": False} and state["direct_dial"] is False
    assert "line_guard" in state and no_numbers(state)
    # В пачке и водитель удалённого КЦ из окружения (77019999999) — звоним своим четырём.
    items = [i for i in state["portion"]["items"] if phone_of(i).startswith('7702')]
    assert len(items) == 4
    first = svc.start_call(OPERATOR, items[0]["assignment_id"], phone_version=REMOTE_DIRECT, qr_granted=False)
    assert first["general_call_id"] and "dial" not in first and no_numbers(first)
    assert env.binotel.originated[-1] == ('601', phone_of(items[0]))
    env.finish(first, 'NOANSWER')
    originated = len(env.binotel.originated)

    # QR подтверждён: прямой звонок, номер — только для набора; защиты линии нет (плеча от АТС не будет).
    state = svc.get_state(OPERATOR, phone_version=REMOTE_DIRECT, qr_granted=True)
    assert state["qr_direct"] == {"granted": True} and state["direct_dial"] is True
    assert "line_guard" not in state and no_numbers(state)
    assert state["ring_timeout_sec"] == svc._ring_timeout_sec(RCC, lead_in=dial_service.DIRECT_RING_LEAD_IN_SEC)
    direct = svc.start_call(OPERATOR, items[1]["assignment_id"], phone_version=REMOTE_DIRECT, qr_granted=True)
    assert (direct["direct"], direct["dial"], direct["general_call_id"]) == (True, {"number": phone_of(items[1])}, None)
    assert "phone" not in direct and len(env.binotel.originated) == originated
    attempt = direct["attempt_id"]
    active = svc.get_state(OPERATOR, phone_version=REMOTE_DIRECT, qr_granted=True)["active_attempt"]
    assert active["attempt_id"] == attempt and "phone" not in active and no_numbers(active)
    # Исход — по событиям телефона: ответ водителя и разговор 30 с.
    svc.phone_event(OPERATOR, attempt, 'answered', phone_version=REMOTE_DIRECT)
    res = svc.phone_event(OPERATOR, attempt, 'ended', phone_version=REMOTE_DIRECT, by_operator=True, leg_sec=30,
                          talk_detected=True, sip_code=200)
    assert res["final"] is True and res["cancelled"] is False
    assert env.one("SELECT state, disposition, billsec, direct, sip_code FROM dial_list_attempts WHERE id = %s",
                   (attempt,)) == ('finished', 'ANSWER', 30, True, 200)
    # Вебхук кабинета удалённого КЦ о прямом звонке: попытку находит по линии, номеру и времени.
    start = int(env.one("SELECT extract(epoch FROM requested_at) FROM dial_list_attempts WHERE id = %s", (attempt,))[0])
    form = ImmutableMultiDict({
        'requestType': 'apiCallCompleted', 'callDetails[generalCallID]': '701522094',
        'callDetails[internalNumber]': '601', 'callDetails[externalNumber]': phone_of(items[1]),
        'callDetails[startTime]': str(start + 3), 'callDetails[disposition]': 'ANSWER',
        'callDetails[billsec]': '31', 'callDetails[waitsec]': '7'})
    assert svc.handle_webhook(form, '194.88.218.116')["matched"] is True
    assert env.one("SELECT general_call_id, billsec FROM dial_list_attempts WHERE id = %s",
                   (attempt,)) == ('701522094', 31)
    # Был разговор — итог нужен, как при звонке через АТС: без него следующего звонка нет.
    assert res["outcome_required"] is True
    outcome = str(env.one("SELECT id FROM dial_list_outcomes WHERE department_id = %s ORDER BY position LIMIT 1",
                          (RCC,))[0])
    svc.set_attempt_outcome(OPERATOR, attempt, outcome)

    # Старый телефон и с QR — через АТС: ни блока QR, ни прямого звонка.
    old = svc.get_state(OPERATOR, phone_version='3.22.65', qr_granted=True)
    assert "qr_direct" not in old and "direct_dial" not in old
    legacy = svc.start_call(OPERATOR, items[2]["assignment_id"], phone_version='3.22.65', qr_granted=True)
    assert legacy["general_call_id"] and "dial" not in legacy
    env.finish(legacy, 'NOANSWER')
    # Рубильник выключен — все звонки удалённого КЦ через АТС, кнопки QR нет.
    monkeypatch.setenv(dial_service.REMOTE_DIRECT_QR_ENV, '0')
    off = svc.get_state(OPERATOR, phone_version=REMOTE_DIRECT, qr_granted=True)
    assert "qr_direct" not in off and "direct_dial" not in off and "line_guard" in off
    switched = svc.start_call(OPERATOR, items[3]["assignment_id"], phone_version=REMOTE_DIRECT, qr_granted=True)
    assert switched["general_call_id"] and "dial" not in switched
    assert env.binotel.originated[-1] == ('601', phone_of(items[3]))


def test_webhook_of_a_non_dial_call_keeps_no_number(env):
    # У компании Тез вебхук «API Call Completed» приходит по всем звонкам линии: чужой звонок
    # обзвон не трогает, а в журнал вебхука его номер не попадает.
    from werkzeug.datastructures import ImmutableMultiDict
    form = ImmutableMultiDict({
        'requestType': 'apiCallCompleted', 'callDetails[generalCallID]': '999000111',
        'callDetails[externalNumber]': '77071234567', 'callDetails[disposition]': 'ANSWER',
        'callDetails[billsec]': '120', 'callDetails[waitsec]': '4'})
    res = env.svc.handle_webhook(form, '194.88.218.116')
    assert res == {"matched": False, "general_call_id": '999000111', "disposition": 'ANSWER'}
    logged = env.one("SELECT matched, payload FROM dial_list_webhook_log WHERE general_call_id = '999000111'")
    assert logged[0] is False
    assert logged[1] == {"_not_dial": True, "generalCallID": '999000111', "disposition": 'ANSWER'}
    assert '77071234567' not in json.dumps(logged[1])
