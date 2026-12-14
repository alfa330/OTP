# -*- coding: utf-8 -*-
"""Заявки водителей с сайта (Тильда) → база автообзвона Тез КЦ, первыми в очереди — на настоящем PostgreSQL.

Владелец 09.12.2026: «нужно сделать так что бы лиды падали оттуда к нам а не в битрикс и сделать возможность их
обработки как базы тез кц приоритетом»; «Отдельно пока что снимать битрикс не нужно, просто делай подключение».

Что проверяется: заявка ложится в базу обзваниваемого месяца файлом «Заявки с сайта» (один на месяц, счётчики
прибавляются), повторная отправка той же заявки не задваивается, повторная заявка того же номера — та же строка;
«Ещё» даёт заявку первой, автоцикл — следующему свободному оператору сразу (строкой в его выдаче, kind 'site'), в
телефоне — подпись «Заявка с сайта …»; разговор после заявки её «остужает», новая заявка обработанного возвращает его
в список; исключённого и вышедшего на линию не трогает; строку у оператора не отнимает; закреплённого за другим отдаёт
только ему; отметки файлов «в работу» заявку не держат, а сам файл заявок не отмечается; номер не разобран —
invalid; сбой раскладки — error и добор; история журнала; база успешек (tez_leads) — настоящим методом
db/tez.add_tez_site_lead. Формы comfort-kk и comfort-ru — не в базу (владелец 10.12.2026: запросы с них — в ТП,
IC-368): skipped, водитель, файл заявок и база успешек не трогаются.

Ни боевых учёток, ни импорта приложения: только 127.0.0.1, своя схема со случайным именем, в конце она удаляется.
Binotel и TEZ APP подменены. Запуск: DIAL_LIST_TEST_PORT=<порт> python -m pytest tests/test_dial_list_site_leads_postgres.py

Номера — учебный блок 7xx555xxxx, люди выдуманы.
"""
import contextlib
import os
import sys
import uuid
from datetime import timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dial_list import schema as dial_schema  # noqa: E402
from dial_list import service as dial_service  # noqa: E402
from dial_list import site_leads as SL  # noqa: E402
from dial_list.sign_check import SignChecker  # noqa: E402

PORT = os.environ.get('DIAL_LIST_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (DIAL_LIST_TEST_PORT)')

TEZ, RCC = 560, 1954
A, B = 530, 531                  # операторы Тез
GUARDED = '3.22.36'
KEY = {'id': 7, 'name': 'Тильда', 'department_id': TEZ}
# Заявки в базу Тез КЦ — с форм всех страниц, кроме comfort-kk и comfort-ru (владелец 10.12.2026; те — в ТП, IC-368).
# По умолчанию — форма страницы «Заработок» (каз.), как в разметке 10.12.2026: имя, телефон, язык.
REFERER = 'https://tez-driver.kz/voditel-tez-taxi-zarabotok-kk'
FORM_ID = 'form1042049041'
COMFORT = {'FORM TYPE:': 'Заявка на тариф Комфорт', 'status': 'Я уже зарегистрирован в TezDriver'}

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
    INSERT INTO departments (id, name, code) VALUES (560, 'Тез КЦ', 'tez'), (1954, 'Удаленный КЦ', 'remote_cc');
    INSERT INTO sip_department_config VALUES (560, 'binotel', 'sip52.binotel.com', NULL),
                                             (1954, 'binotel', 'sip53.binotel.com', NULL);
    INSERT INTO users (id, name, login, role, status, department_id, sip_number) VALUES
        (1, 'Руководитель', 'boss', 'admin', 'working', NULL, NULL),
        (530, 'Ашимова Айгерим', 'aigerim', 'operator', 'working', 560, '601'),
        (531, 'Серикова Сауле', 'saule', 'operator', 'working', 560, '602');
'''

# База успешек — те же таблицы и колонки, что делает db/schema.py (только нужное методу add_tez_site_lead).
TEZ_DDL = '''
    CREATE TABLE tez_drivers (phone_norm varchar(16) PRIMARY KEY);
    CREATE TABLE tez_lead_batches (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(), department_id integer, year integer NOT NULL,
        month integer NOT NULL, uploaded_by integer, file_name text NOT NULL DEFAULT '',
        rows_total integer NOT NULL DEFAULT 0, rows_new integer NOT NULL DEFAULT 0,
        rows_duplicate integer NOT NULL DEFAULT 0, rows_invalid integer NOT NULL DEFAULT 0,
        already_working integer NOT NULL DEFAULT 0,
        check_status varchar(20) NOT NULL DEFAULT 'pending'
            CHECK (check_status IN ('pending', 'running', 'done', 'error')),
        check_error text, created_at timestamp NOT NULL DEFAULT now(), deleted_at timestamptz);
    CREATE TABLE tez_leads (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(), year integer NOT NULL, month integer NOT NULL,
        phone_norm varchar(16) NOT NULL REFERENCES tez_drivers(phone_norm) ON DELETE CASCADE,
        full_name text NOT NULL DEFAULT '', first_batch_id uuid REFERENCES tez_lead_batches(id) ON DELETE SET NULL,
        last_batch_id uuid REFERENCES tez_lead_batches(id) ON DELETE SET NULL, upload_count integer NOT NULL DEFAULT 1,
        status varchar(20) NOT NULL DEFAULT 'new', city varchar(64) NOT NULL DEFAULT '',
        created_at timestamp NOT NULL DEFAULT now(), updated_at timestamp NOT NULL DEFAULT now(),
        UNIQUE (year, month, phone_norm));
    CREATE TABLE tez_lead_batch_rows (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        batch_id uuid NOT NULL REFERENCES tez_lead_batches(id) ON DELETE CASCADE,
        row_number integer NOT NULL DEFAULT 0, raw_full_name text NOT NULL DEFAULT '', raw_phone text NOT NULL DEFAULT '',
        phone_norm varchar(16), lead_id uuid REFERENCES tez_leads(id) ON DELETE SET NULL,
        row_status varchar(20) NOT NULL CHECK (row_status IN ('new', 'duplicate', 'invalid')),
        created_at timestamp NOT NULL DEFAULT now());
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


def _tez_db(schema):
    """База раздела + настоящий метод базы успешек (db/tez.add_tez_site_lead). Импорт — здесь, а не наверху: db/core при
    импорте ставит поясу процесса Алматы (time.tzset, которого нет на Windows), а сбору других тестов это не нужно."""
    import time
    time.tzset = getattr(time, 'tzset', lambda: None)
    from db.tez import TezMixin

    class _TezDb(_Db, TezMixin):
        TEZ_LEAD_PERIOD_LOCK_NAMESPACE = 915904140

    return _TezDb(schema)


class _Binotel:
    def originate_internal_to_external(self, internal_number, external_number, **extra):
        return 'gc-' + uuid.uuid4().hex[:8]

    def call_details(self, general_call_ids, max_wait=None, timeout=None):
        return {}


class _TezApp:
    def fetch(self, phones, month, timeout=None):
        return {}


def _sync(fn):
    fn()


NUMBERS = {A: '601', B: '602'}


class _Env:
    def __init__(self, db, svc, intake, mirrored):
        self.db, self.svc, self.intake, self.mirrored = db, svc, intake, mirrored
        self.month = dial_service.current_period()
        self.prev_month = (self.month - timedelta(days=1)).replace(day=1)

    def q(self, sql, params=None):
        with self.db._get_cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall() if cur.description else None

    def one(self, sql, params=None):
        rows = self.q(sql, params)
        return rows[0] if rows else None

    def receive(self, phone, tranid=None, name='Дархан', referer=REFERER, form_id=FORM_ID, **extra):
        form = {'Name': name, 'Phone': phone, 'LANG': 'KAZ', 'tranid': tranid or ('6903456:' + uuid.uuid4().hex[:10]),
                'formid': form_id, **extra}
        return self.intake.receive(SL.parse(form, referer=referer), key=KEY)

    def upload(self, phones, file_name='tez.xlsx'):
        rows = [(i, f'Водитель {p[-4:]}', p, p, '') for i, p in enumerate(phones, start=2)]
        return self.svc.import_leads(TEZ, 1, file_name, rows, require_iin=False)

    def lead(self, phone, period=None):
        return str(self.one("SELECT id FROM dial_list_leads WHERE phone_norm = %s AND period = %s",
                            (phone, period or self.month))[0])

    def phone_of(self, lead_id):
        return self.one("SELECT phone_norm FROM dial_list_leads WHERE id = %s", (lead_id,))[0]

    def issue(self, operator):
        items = self.svc.issue_next_portion(operator, phone_version=GUARDED)["portion"]["items"]
        return [self.phone_of(i["lead_id"]) for i in items if i["state"] == 'issued']

    def auto(self, operator):
        return self.svc.auto_next(operator, status='active', phone_version=GUARDED)

    def hot(self, phone):
        return self.one("SELECT " + SL.hot_sql('l') + " FROM dial_list_leads l WHERE l.phone_norm = %s "
                        "AND l.period = %s", (phone, self.month))[0]

    def outcome(self, name):
        return str(self.one("SELECT id FROM dial_list_outcomes WHERE department_id = %s AND name = %s",
                            (TEZ, name))[0])

    def talk(self, operator, phone, outcome):
        (asg, lead), = self.q("SELECT a.id, a.lead_id FROM dial_list_assignments a JOIN dial_list_leads l "
                              "ON l.id = a.lead_id WHERE a.operator_id = %s AND a.state = 'issued' "
                              "AND l.phone_norm = %s", (operator, phone))
        with self.db._get_cursor() as cur:
            cur.execute("INSERT INTO dial_list_attempts (assignment_id, operator_id, state, disposition, billsec, "
                        "outcome_id, outcome_at, requested_at) VALUES (%s, %s, 'finished', 'ANSWER', 40, %s, "
                        "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)", (asg, operator, self.outcome(outcome)))
            self.svc._close_assignment(cur, str(asg), str(lead), 'answered', answered=True, count_attempt=True)

    def refused(self, fn, *args, **kwargs):
        try:
            fn(*args, **kwargs)
        except dial_service.DialListError as exc:
            return str(exc), exc.status
        return None


@pytest.fixture
def env():
    schema = 't_dial_site_' + uuid.uuid4().hex
    db = _tez_db(schema)
    admin = db.connect()
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute('CREATE SCHEMA ' + schema)
        cur.execute('SET search_path TO ' + schema)
        cur.execute(BASE_DDL)
        cur.execute(TEZ_DDL)
        dial_schema.init_dial_list_schema(cur)
        cur.execute("INSERT INTO dial_list_department_settings (department_id, enabled, binotel_company) "
                    "VALUES (560, FALSE, 'remote_cc'), (1954, TRUE, 'remote_cc')")
    tez = _TezApp()
    svc = dial_service.DialListService(db, client_factory=lambda dep: _Binotel(), sign_checker=SignChecker(db),
                                       calls_submit=_sync, trips_fetch=tez.fetch, trips_configured=lambda: False)

    def context(uid):
        uid = int(uid)
        return {"user_id": uid, "name": "Оператор", "department_id": TEZ, "internal_number": NUMBERS[uid],
                "settings": svc.department_settings(TEZ)}

    svc.operator_context = context
    svc.enroll_department(TEZ, changed_by=1, profile='tez')
    svc.save_department_settings(TEZ, {"portion_size": 2, "max_attempts": 3}, changed_by=1)
    with db._get_cursor() as cur:
        cur.execute("UPDATE dial_list_outcomes SET requeue = FALSE, due_kind = '' WHERE department_id = 560")
    mirrored = []

    def mirror(department_id, year, month, phone, name, city):
        mirrored.append((department_id, year, month, phone, name, city))
        return db.add_tez_site_lead(department_id, year, month, phone, full_name=name, city=city)

    intake = SL.SiteLeadsIntake(svc, mirror=mirror, spawn=lambda target, name: target())
    svc.site_leads = intake
    try:
        yield _Env(db, svc, intake, mirrored)
    finally:
        with admin.cursor() as cur:
            cur.execute('DROP SCHEMA ' + schema + ' CASCADE')
        admin.close()


SITE = ['77775550101', '77015550202', '77075550303']
BASE = ['77475550401', '77475550402', '77475550403', '77475550404']


def test_application_lands_as_the_site_file_of_the_month(env):
    result = env.receive(SITE[0], tranid='6903456:1')
    assert result['status'] == SL.LOADED
    lead = env.one("SELECT period, status, full_name, site_info, site_lead_at IS NOT NULL, first_batch_id, "
                   "last_batch_id FROM dial_list_leads WHERE phone_norm = %s", (SITE[0],))
    assert lead[:5] == (env.month, 'new', 'Дархан', 'каз.', True)
    batch = env.one("SELECT id, file_name, source, rows_total, rows_new, rows_duplicate, focused FROM "
                    "dial_list_lead_batches WHERE department_id = 560")
    assert batch[1:] == ('Заявки с сайта', 'site', 1, 1, 0, False)
    assert lead[5] == batch[0] and lead[6] == batch[0]
    assert env.one("SELECT COUNT(*) FROM dial_list_batch_leads WHERE batch_id = %s", (batch[0],))[0] == 1
    raw = env.one("SELECT status, department_id, period, lead_id::text, mirrored_at IS NOT NULL, key_id, "
                  "page_url, fields ? 'tranid' FROM dial_list_site_leads")
    assert raw == (SL.LOADED, TEZ, env.month, env.lead(SITE[0]), True, 7, REFERER, False)
    assert env.mirrored == [(TEZ, env.month.year, env.month.month, SITE[0], 'Дархан', '')]
    # Повторная отправка той же заявки (Тильда не дождалась ответа) — не задваивается нигде.
    assert env.receive(SITE[0], tranid='6903456:1') == {'id': None, 'status': 'duplicate'}
    assert env.one("SELECT COUNT(*) FROM dial_list_site_leads")[0] == 1
    # Вторая заявка того же человека — та же строка базы, счётчики файла прибавились.
    assert env.receive(SITE[0], tranid='6903456:2', name='Другое имя')['status'] == SL.REPEAT
    assert env.one("SELECT COUNT(*), MAX(full_name), MAX(upload_count) FROM dial_list_leads")[:3] == (1, 'Дархан', 2)
    assert env.one("SELECT rows_total, rows_new, rows_duplicate FROM dial_list_lead_batches") == (2, 1, 1)
    # Один файл на месяц: заявки другого номера — туда же.
    assert env.receive(SITE[1])['status'] == SL.LOADED
    assert env.one("SELECT COUNT(*), MAX(rows_total) FROM dial_list_lead_batches") == (1, 3)


def test_successes_base_gets_the_same_number_and_month(env):
    env.receive(SITE[0], tranid='t1', city='Туркестан')
    env.receive(SITE[0], tranid='t2')
    env.receive(SITE[1], tranid='t3')
    lead = env.one("SELECT year, month, full_name, upload_count, city FROM tez_leads WHERE phone_norm = %s",
                   (SITE[0],))
    assert lead == (env.month.year, env.month.month, 'Дархан', 2, 'Туркестан')
    batch = env.one("SELECT file_name, uploaded_by, rows_total, rows_new, rows_duplicate, check_status, department_id "
                    "FROM tez_lead_batches")
    assert batch == ('Заявки с сайта', None, 3, 2, 1, 'done', TEZ)
    assert [r[0] for r in env.q("SELECT row_status FROM tez_lead_batch_rows ORDER BY row_number")] == [
        'new', 'duplicate', 'new']
    assert env.one("SELECT COUNT(*) FROM dial_list_site_leads WHERE mirrored_at IS NULL")[0] == 0


def test_more_comes_with_the_application_first(env):
    env.upload(BASE[:4])
    env.receive(SITE[0])
    # Порция 2: заявка с сайта первой, хотя файл загружен раньше.
    assert env.issue(A) == [SITE[0], BASE[0]]


def test_autocycle_gives_the_application_to_the_next_free_operator(env):
    env.upload(BASE[:4])
    assert env.issue(A) == BASE[:2]            # у А открытая пачка с двумя ещё не звонёнными
    env.receive(SITE[0])
    nxt = env.auto(A)["next"]
    assert nxt["kind"] == 'site' and env.phone_of(nxt["lead_id"]) == SITE[0]
    # Строкой в выдаче А; за ним водителя закрепит только разговор (у Тез с 10.12.2026 выдача не закрепляет).
    assert env.one("SELECT pinned_operator_id FROM dial_list_leads WHERE phone_norm = %s", (SITE[0],))[0] is None
    items = {i["lead_id"]: i for i in env.svc.get_state(A, phone_version=GUARDED)["portion"]["items"]}
    label = items[nxt["lead_id"]]["due_label"]
    assert label.startswith('Заявка с сайта сегодня, ') and label.endswith(' · каз.')
    # У строк из файла подписи нет.
    assert not items[env.lead(BASE[0])]["due_label"]
    # Второй оператор эту заявку уже не получит: она у А.
    env.receive(SITE[1])
    nxt_b = env.auto(B)["next"]
    assert nxt_b["kind"] == 'site' and env.phone_of(nxt_b["lead_id"]) == SITE[1]


def test_own_due_callback_still_comes_before_the_application(env):
    env.upload(BASE[:1])
    assert env.issue(A) == BASE[:1]
    lead = env.lead(BASE[0])
    env.q("UPDATE dial_list_assignments SET state = 'done', result = 'no_answer', done_at = CURRENT_TIMESTAMP")
    env.q("UPDATE dial_list_leads SET owner_operator_id = %s, owner_call_at = CURRENT_TIMESTAMP - INTERVAL '1 minute', "
          "due_kind = 'callback', status = 'in_progress' WHERE id = %s", (A, lead))
    env.receive(SITE[0])
    nxt = env.auto(A)["next"]
    assert (nxt["kind"], nxt["lead_id"]) == ('callback', lead)


def test_talk_cools_it_and_a_new_application_reopens_the_driver(env):
    env.receive(SITE[0], tranid='t1')
    assert env.hot(SITE[0]) is True
    assert env.issue(A) == [SITE[0]]
    env.talk(A, SITE[0], 'Отказ')
    assert env.hot(SITE[0]) is False
    assert env.one("SELECT status FROM dial_list_leads")[0] == 'done'
    # Водитель передумал и снова оставил заявку — снова в списке, с нуля попыток, и снова первым.
    assert env.receive(SITE[0], tranid='t2')['status'] == SL.REOPENED
    assert env.one("SELECT status, attempts_total, next_call_at FROM dial_list_leads") == ('new', 0, None)
    assert env.hot(SITE[0]) is True
    # Закреплён за А: Б его не получит, А — получит.
    assert env.refused(env.svc.issue_next_portion, B, phone_version=GUARDED)[1] == 404
    assert env.issue(A) == [SITE[0]]


def test_excluded_and_online_drivers_are_left_alone(env):
    env.upload(BASE[:2])
    env.q("UPDATE dial_list_leads SET status = 'excluded' WHERE phone_norm = %s", (BASE[0],))
    env.q("UPDATE dial_list_leads SET signed_at = CURRENT_TIMESTAMP, sign_status = 'online' WHERE phone_norm = %s",
          (BASE[1],))
    assert env.receive(BASE[0])['status'] == SL.KEPT
    assert env.receive(BASE[1])['status'] == SL.KEPT
    assert [r[0] for r in env.q("SELECT status FROM dial_list_leads ORDER BY phone_norm")] == ['excluded', 'new']
    assert env.refused(env.svc.issue_next_portion, A, phone_version=GUARDED)[1] == 404


def test_row_with_an_operator_stays_with_him(env):
    env.upload(BASE[:2])
    assert env.issue(A) == BASE[:2]
    assert env.receive(BASE[1])['status'] == SL.REPEAT
    assert env.one("SELECT COUNT(*) FROM dial_list_assignments WHERE state = 'issued' AND operator_id = %s", (A,))[0] == 2
    # В его пачке строка с горячей заявкой — первой из ещё не звонённых.
    nxt = env.auto(A)["next"]
    assert (nxt["kind"], env.phone_of(nxt["lead_id"])) == ('queue', BASE[1])
    # Обработанный, но оператор сам вернул его себе («Позвонить ещё раз»): строка у него — заявка не переписывает
    # водителю ни статус, ни попытки (иначе вернула бы его в общий список мимо оператора).
    env.talk(A, BASE[0], 'Отказ')
    env.svc.recall_lead(A, env.lead(BASE[0]), phone_version=GUARDED)
    before = env.one("SELECT status, attempts_total FROM dial_list_leads WHERE phone_norm = %s", (BASE[0],))
    assert before[0] == 'done'
    assert env.receive(BASE[0])['status'] == SL.REPEAT
    assert env.one("SELECT status, attempts_total FROM dial_list_leads WHERE phone_norm = %s", (BASE[0],)) == before
    assert env.one("SELECT COUNT(*) FROM dial_list_assignments a JOIN dial_list_leads l ON l.id = a.lead_id "
                   "WHERE l.phone_norm = %s AND a.state = 'issued' AND a.operator_id = %s", (BASE[0], A))[0] == 1


def test_driver_pinned_in_another_month_waits_for_his_operator(env):
    # База Тез одна (владелец, 12.12.2026): водитель, закреплённый за оператором, уже в ней (строка прошлого месяца —
    # месяца, где база началась) — заявка с сайта ложится в его же строку и возвращает её в обзвон, а ждёт он своего
    # оператора. Второй строки того же водителя в другом месяце больше не бывает.
    with env.db._get_cursor() as cur:
        cur.execute("INSERT INTO dial_list_leads (department_id, phone_norm, period, status, pinned_operator_id) "
                    "VALUES (560, %s, %s, 'done', %s)", (SITE[0], env.prev_month, B))
    assert env.receive(SITE[0])['status'] == SL.REOPENED
    assert env.q("SELECT period, status, pinned_operator_id FROM dial_list_leads WHERE phone_norm = %s",
                 (SITE[0],)) == [(env.prev_month, 'new', B)]
    assert env.auto(A)["next"] is None
    nxt = env.auto(B)["next"]
    assert nxt["kind"] == 'site' and env.phone_of(nxt["lead_id"]) == SITE[0]


def test_file_marks_do_not_hold_applications_and_the_site_file_is_never_marked(env):
    env.upload(BASE[:2], file_name='a.xlsx')
    env.upload(BASE[2:4], file_name='b.xlsx')
    env.receive(SITE[0])
    batches = {b["file_name"]: b for b in env.svc.leads_summary(TEZ)["batches"]}
    assert (batches['Заявки с сайта']["source"], batches['a.xlsx']["source"]) == ('site', '')
    env.svc.set_batch_focus(TEZ, [batches['b.xlsx']["id"], batches['Заявки с сайта']["id"]], requester_id=1)
    focused = {r[0]: r[1] for r in env.q("SELECT file_name, focused FROM dial_list_lead_batches")}
    assert focused == {'a.xlsx': False, 'b.xlsx': True, 'Заявки с сайта': False}
    # Отмечен только b.xlsx — а заявка с сайта всё равно идёт первой.
    assert env.issue(A) == [SITE[0], BASE[2]]


def test_bad_number_and_failed_sorting_with_the_sweep(env):
    assert env.receive('+998 50 555 56 46')['status'] == SL.INVALID
    assert env.one("SELECT COUNT(*) FROM dial_list_leads")[0] == 0
    # Отдела с автообзвоном Тез нет — заявка записана, но не легла: error, добор потом раскладывает.
    env.q("UPDATE dial_list_department_settings SET profile = 'remote_cc' WHERE department_id = 560")
    result = env.receive(SITE[0])
    assert result['status'] == SL.ERROR
    assert env.one("SELECT status, tries, error <> '' FROM dial_list_site_leads WHERE id = %s",
                   (result['id'],)) == (SL.ERROR, 1, True)
    env.q("UPDATE dial_list_department_settings SET profile = 'tez' WHERE department_id = 560")
    summary = env.intake.sweep()
    assert (summary['due'], summary['placed'], summary['errors']) == (1, 1, 0)
    assert env.one("SELECT status FROM dial_list_site_leads WHERE id = %s", (result['id'],))[0] == SL.LOADED
    assert env.intake.sweep()['due'] == 0


def test_journal_history_shows_the_applications(env):
    env.receive(SITE[0], tranid='t1')
    # Форма «Пригласите друзей»: телефон — номер друга (наш водитель), REF_* — пригласивший.
    env.receive(SITE[0], tranid='t2', name='', referer='https://tez-driver.kz/registraciya-voditeley-tez-taxi#form',
                form_id='form878941312', LANG='RUS', REF_Name='Асхат', REF_Phone='+7 (701) 555-09-09')
    card = env.svc.lead_card(env.lead(SITE[0]))
    site = [e for e in card["events"] if e["kind"] == 'site']
    assert [e["note"] for e in site] == [
        'приглашение друга, рус. · tez-driver.kz/registraciya-voditeley-tez-taxi',
        'каз. · tez-driver.kz/voditel-tez-taxi-zarabotok-kk']
    assert site[0]["actor"]["name"] == 'Сайт'


def test_comfort_forms_are_for_tp_and_stay_out_of_the_base(env):
    # Владелец 10.12.2026: в базу Тез КЦ — все формы, кроме comfort-kk и comfort-ru (запросы с них — в ТП, IC-368).
    env.upload(BASE[:1])
    # Новый номер — водителя не заводим.
    assert env.receive(SITE[0], tranid='c1', referer='https://tez-driver.kz/comfort-kk#form',
                       form_id='form799817288', **COMFORT)['status'] == SL.SKIPPED
    # Водитель уже в базе (из файла) — не трогаем: ни пометки, ни счётчика загрузок.
    assert env.receive(BASE[0], tranid='c2', referer='https://tez-driver.kz/comfort-ru', form_id='form793934103',
                       **COMFORT)['status'] == SL.SKIPPED
    # Адреса нет (Referer не пришёл) — решает номер формы; номер не разобран — всё равно «для ТП», не «invalid».
    assert env.receive(SITE[1], tranid='c3', referer='', form_id='form793934201', **COMFORT)['status'] == SL.SKIPPED
    assert env.receive('+998 50 555 56 46', tranid='c4', referer='https://tez-driver.kz/comfort-ru',
                       form_id='form793934103', **COMFORT)['status'] == SL.SKIPPED
    assert env.q("SELECT phone_norm, status, upload_count, site_lead_at FROM dial_list_leads") == [
        (BASE[0], 'new', 1, None)]
    assert env.one("SELECT COUNT(*) FROM dial_list_lead_batches WHERE source = 'site'")[0] == 0
    assert env.mirrored == []
    assert env.one("SELECT COUNT(*) FROM tez_lead_batches WHERE file_name = 'Заявки с сайта'")[0] == 0
    # Заявка остаётся в журнале: разобрана, без водителя и месяца.
    assert env.q("SELECT status, lead_id, department_id, period, processed_at IS NOT NULL FROM dial_list_site_leads "
                 "ORDER BY id") == [(SL.SKIPPED, None, None, None, True)] * 4
    # Добор её не повторяет; не разложенная до выкладки правила (pending, error) — разбирается так же, без водителя.
    assert env.intake.sweep()['due'] == 0
    env.q("UPDATE dial_list_site_leads SET status = 'error', tries = 1 WHERE id = (SELECT MIN(id) FROM dial_list_site_leads)")
    summary = env.intake.sweep()
    assert (summary['due'], summary['placed'], summary['errors']) == (1, 1, 0)
    assert env.one("SELECT COUNT(*) FROM dial_list_site_leads WHERE status = %s", (SL.SKIPPED,))[0] == 4
    assert env.one("SELECT COUNT(*) FROM dial_list_leads")[0] == 1
    # Заявка того же человека с другой страницы — в базу, как обычно.
    assert env.receive(SITE[0], tranid='c5')['status'] == SL.LOADED
    assert env.one("SELECT rows_total FROM dial_list_lead_batches WHERE source = 'site'")[0] == 1
