# -*- coding: utf-8 -*-
"""«Кому звонить сейчас» (владелец, 10.12.2026) — разбивка остатка базы в сводке leads_summary, на настоящем PostgreSQL.

Владелец 10.12.2026: «Надо в отображении визуально отображать такие моменты. Исправь во всех разделах которые
занимаются обзвоном этот момент» — у файла было «осталось 372», а телефоны операторов писали, что звонить некому: весь
остаток ждал третьего звонка по интервалу повтора. Сводка (queue у отдела и у каждого файла, _QUEUE_LEADS_SQL) теперь
раскладывает всех, кто ещё в обзвоне: можно звонить, у операторов, ждут повтора (и с какого времени), перезвон назначен,
ждут проверки ЭДО, база на паузе.

Что проверяется: каждое состояние у Тез КЦ (открытый список, недозвон с расписанием, перезвон впереди и наступивший,
новый, файл на паузе, закреплённый мимо паузы, вышедший на линию — не в счёт), сумма частей = «осталось» у файла и
отдела, время «с какого момента»; не обзваниваемый месяц — разбивки нет; удалённый КЦ — ожидание по часам повтора;
«Активация» — недозвон раньше срока (не ближе 30 минут) и «ждут проверки ЭДО» у обзвона «провайдер».

Ни боевых учёток, ни импорта приложения: только 127.0.0.1, своя схема со случайным именем, в конце она удаляется.
Запуск: DIAL_LIST_TEST_PORT=<порт> python -m pytest tests/test_dial_list_queue_state_postgres.py

Люди и номера выдуманы.
"""
import contextlib
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dial_list import schema as dial_schema  # noqa: E402
from dial_list import service as dial_service  # noqa: E402
from dial_list.sign_check import SignChecker  # noqa: E402

PORT = os.environ.get('DIAL_LIST_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (DIAL_LIST_TEST_PORT)')

TEZ, RCC, ACT = 560, 1954, 2100
A, B = 530, 531

BASE_DDL = '''
    CREATE TABLE departments (id integer PRIMARY KEY, name text NOT NULL, code text,
                              is_active boolean DEFAULT TRUE);
    CREATE TABLE test_phone_numbers (phone_key varchar(10) UNIQUE);
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, login text, role text,
                        status text NOT NULL DEFAULT 'working', department_id integer,
                        sip_number text, rate numeric);
    CREATE TABLE sip_department_config (department_id integer PRIMARY KEY, provider text,
                                        sip_server text, ring_timeout_rings smallint);
    CREATE TABLE chatapp_operator_map (employee_id bigint PRIMARY KEY, employee_name text, email text,
                                       role_name text, user_id integer, is_bot boolean NOT NULL DEFAULT FALSE,
                                       updated_by integer, updated_at timestamptz NOT NULL DEFAULT now());
    INSERT INTO departments (id, name, code) VALUES (560, 'Тез КЦ', 'tez'), (1954, 'Удаленный КЦ', 'remote_cc'),
                                                    (2100, 'Обзвон СЗоК', 'activation');
    INSERT INTO sip_department_config VALUES (560, 'binotel', 'sip52.binotel.com', NULL),
                                             (1954, 'binotel', 'sip53.binotel.com', NULL),
                                             (2100, 'binotel', 'sip53.binotel.com', NULL);
    INSERT INTO users (id, name, login, role, status, department_id, sip_number) VALUES
        (1, 'Руководитель', 'boss', 'admin', 'working', NULL, NULL),
        (530, 'Ашимова Айгерим', 'aigerim', 'operator', 'working', 560, '601'),
        (531, 'Серикова Сауле', 'saule', 'operator', 'working', 560, '602');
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


class _Env:
    def __init__(self, db, svc):
        self.db, self.svc = db, svc
        self.month = dial_service.current_period()
        self.next_month = (self.month.replace(day=28) + timedelta(days=4)).replace(day=1)

    def q(self, sql, params=None):
        with self.db._get_cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall() if cur.description else None

    def upload(self, phones, department=TEZ, file_name='tez.xlsx', period=None):
        rows = [(i, f'Водитель {p[-4:]}', p, p, '') for i, p in enumerate(phones, start=2)]
        counts = self.svc.import_leads(department, 1, file_name, rows, period=period, require_iin=False)
        return counts["batch_id"]

    def set(self, phone, sql, *params):
        self.q("UPDATE dial_list_leads SET " + sql + " WHERE phone_norm = %s", (*params, phone))

    def issue_to(self, operator, phone, department=TEZ):
        with self.db._get_cursor() as cur:
            cur.execute("INSERT INTO dial_list_portions (operator_id, department_id, size) VALUES (%s, %s, 1) "
                        "RETURNING id", (operator, department))
            portion = cur.fetchone()[0]
            cur.execute("INSERT INTO dial_list_assignments (portion_id, lead_id, operator_id, position) "
                        "SELECT %s, id, %s, 1 FROM dial_list_leads WHERE phone_norm = %s", (portion, operator, phone))

    def file(self, summary, batch_id):
        return next(b for b in summary["batches"] if b["id"] == str(batch_id))


@pytest.fixture
def env():
    schema = 't_dial_queue_' + uuid.uuid4().hex
    db = _Db(schema)
    admin = db.connect()
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute('CREATE SCHEMA ' + schema)
        cur.execute('SET search_path TO ' + schema)
        cur.execute(BASE_DDL)
        dial_schema.init_dial_list_schema(cur)
    svc = dial_service.DialListService(db, sign_checker=SignChecker(db), calls_submit=lambda fn: fn(),
                                       trips_configured=lambda: False)
    svc.enroll_department(TEZ, changed_by=1, profile='tez')
    try:
        yield _Env(db, svc)
    finally:
        with admin.cursor() as cur:
            cur.execute('DROP SCHEMA ' + schema + ' CASCADE')
        admin.close()


P = ['77010000101', '77010000102', '77010000103', '77010000104', '77010000105', '77010000106', '77010000107',
     '77010000108']
PARTS = ('now', 'in_lists', 'waiting', 'callbacks', 'checking', 'paused')


def _parts(queue):
    return {k: queue[k] for k in PARTS if queue[k]}


def _at(iso):
    return datetime.fromisoformat(iso).astimezone(timezone.utc)


def test_tez_every_state_and_the_parts_add_up_to_what_is_left(env):
    main = env.upload(P[:7])
    side = env.upload(P[7:8], file_name='tez-2.xlsx')
    now = datetime.now(timezone.utc)
    env.issue_to(A, P[0])                                                        # у оператора в списке
    env.set(P[1], "status = 'in_progress', attempts_total = 2, last_attempt_at = %s, next_call_at = %s",
            now - timedelta(hours=1), now + timedelta(hours=2))                   # недозвон, третий звонок впереди
    env.set(P[2], "status = 'in_progress', attempts_total = 1, answered_at = %s, owner_operator_id = %s, "
                  "due_kind = 'callback', owner_call_at = %s, next_call_at = %s",
            now - timedelta(hours=1), A, now + timedelta(hours=3), now + timedelta(hours=5))   # перезвон впереди
    env.set(P[3], "status = 'in_progress', attempts_total = 1, answered_at = %s, owner_operator_id = %s, "
                  "due_kind = 'online', owner_call_at = %s, next_call_at = %s",
            now - timedelta(hours=1), A, now - timedelta(minutes=5), now + timedelta(hours=1))  # свой срок наступил
    env.set(P[5], "signed_at = %s", now)                                         # вышел на линию — не в обзвоне
    env.set(P[6], "status = 'in_progress', attempts_total = 3, last_attempt_at = %s", now - timedelta(hours=9))
    summary = env.svc.leads_summary(TEZ)
    # P[4] и P[7] — новые: можно звонить; P[6] — попытки кончились: не в обзвоне.
    assert _parts(summary["queue"]) == {"now": 3, "in_lists": 1, "waiting": 1, "callbacks": 1}
    assert abs(_at(summary["queue"]["waiting_from"]) - (now + timedelta(hours=2))) < timedelta(seconds=2)
    assert abs(_at(summary["queue"]["callbacks_from"]) - (now + timedelta(hours=3))) < timedelta(seconds=2)
    first = env.file(summary, main)
    assert _parts(first["queue"]) == {"now": 2, "in_lists": 1, "waiting": 1, "callbacks": 1}
    assert sum(first["queue"][k] for k in PARTS) == first["progress"]["open"] == 5
    assert _parts(env.file(summary, side)["queue"]) == {"now": 1}
    # Отметили «в работу» только первый файл — новый из второго на паузе; закреплённый за оператором — мимо паузы.
    env.svc.set_batch_focus(TEZ, [str(main)], requester_id=1)
    summary = env.svc.leads_summary(TEZ)
    assert _parts(summary["queue"]) == {"now": 2, "in_lists": 1, "waiting": 1, "callbacks": 1, "paused": 1}
    assert _parts(env.file(summary, side)["queue"]) == {"paused": 1}
    env.set(P[7], "pinned_operator_id = %s", B)
    assert _parts(env.file(env.svc.leads_summary(TEZ), side)["queue"]) == {"now": 1}
    # Сумма частей отдела — все, кто ещё в обзвоне.
    summary = env.svc.leads_summary(TEZ)
    assert sum(summary["queue"][k] for k in PARTS) == 6


def test_nobody_to_call_now_when_the_rest_waits_for_the_retry(env):
    env.upload(P[:3])
    now = datetime.now(timezone.utc)
    for i, phone in enumerate(P[:3]):
        env.set(phone, "status = 'in_progress', attempts_total = 2, last_attempt_at = %s, next_call_at = %s",
                now - timedelta(hours=1), now + timedelta(minutes=30 + 10 * i))
    summary = env.svc.leads_summary(TEZ)
    assert summary["pool_available"] == 0
    assert _parts(summary["queue"]) == {"waiting": 3}
    # Первые освободятся через 30 минут — самый ранний срок из трёх.
    assert abs(_at(summary["queue"]["waiting_from"]) - (now + timedelta(minutes=30))) < timedelta(seconds=2)
    # Срок прошёл — можно звонить, и пул отдела с этим согласен.
    env.set(P[0], "next_call_at = %s", now - timedelta(minutes=1))
    summary = env.svc.leads_summary(TEZ)
    assert (_parts(summary["queue"]), summary["pool_available"]) == ({"now": 1, "waiting": 2}, 1)


def test_other_month_has_no_breakdown(env):
    # Месяц, который не обзванивается, — без разбивки: пул из него никого не выдаёт (удалённый КЦ).
    env.svc.enroll_department(RCC, changed_by=1)
    env.upload(['77020000201'], department=RCC, period=env.next_month, file_name='next.xlsx')
    summary = env.svc.leads_summary(RCC, period=env.next_month)
    assert summary["queue"] is None
    assert all(b["queue"] is None for b in summary["batches"])


def test_tez_base_has_no_other_month(env):
    # Тез КЦ (владелец, 12.12.2026): база к месяцу не привязана — файл «следующего месяца» ложится в неё же, а сводка
    # за любой месяц — сводка базы с разбивкой «кому звонить сейчас».
    env.upload(P[:1], period=env.next_month, file_name='next.xlsx')
    summary = env.svc.leads_summary(TEZ, period=env.next_month)
    assert (summary["period"], summary["is_active_period"], summary["total"]) == (
        env.svc.department_settings(TEZ)["period"], True, 1)
    assert _parts(summary["queue"]) == {"now": 1}
    assert all(b["queue"] is not None for b in summary["batches"])


def test_remote_cc_waits_by_retry_hours(env):
    env.svc.enroll_department(RCC, changed_by=1)
    env.svc.save_department_settings(RCC, {"retry_after_hours": 24}, changed_by=1)
    period = env.svc.department_settings(RCC)["_period"]
    env.upload(['77020000101', '77020000102'], department=RCC, period=period)
    last = datetime.now(timezone.utc) - timedelta(hours=2)
    env.set('77020000101', "status = 'in_progress', attempts_total = 1, last_attempt_at = %s", last)
    queue = env.svc.leads_summary(RCC)["queue"]
    assert _parts(queue) == {"now": 1, "waiting": 1}
    assert abs(_at(queue["waiting_from"]) - (last + timedelta(hours=24))) < timedelta(seconds=2)


def test_activation_early_retry_and_provider_check(env):
    env.svc.enroll_department(ACT, changed_by=1, profile='activation')
    period = env.svc.department_settings(ACT)["_period"]
    phones = ['77050000101', '77050000102', '77050000103']
    env.upload(phones, department=ACT, period=period)
    now = datetime.now(timezone.utc)
    # Недозвон 40 минут назад: срок повтора впереди, но «Активация» выдаёт такого раньше срока — можно звонить.
    env.set(phones[0], "status = 'in_progress', attempts_total = 1, last_attempt_at = %s, next_call_at = %s",
            now - timedelta(minutes=40), now + timedelta(hours=2))
    # Недозвон 10 минут назад — ждёт: раньше срока не ближе 30 минут после звонка.
    env.set(phones[1], "status = 'in_progress', attempts_total = 1, last_attempt_at = %s, next_call_at = %s",
            now - timedelta(minutes=10), now + timedelta(hours=2))
    queue = env.svc.leads_summary(ACT)["queue"]
    assert _parts(queue) == {"now": 2, "waiting": 1}
    assert abs(_at(queue["waiting_from"]) - (now + timedelta(minutes=20))) < timedelta(seconds=2)
    # Обзвон «провайдер»: без карточки Fleet водителя не выдают — «ждут проверки ЭДО».
    env.q("UPDATE dial_list_department_settings SET check_kind = 'provider' WHERE department_id = %s", (ACT,))
    queue = env.svc.leads_summary(ACT)["queue"]
    assert _parts(queue) == {"checking": 2, "waiting": 1}
    env.set(phones[2], "edm_source = 'card'")
    assert _parts(env.svc.leads_summary(ACT)["queue"]) == {"now": 1, "checking": 1, "waiting": 1}
