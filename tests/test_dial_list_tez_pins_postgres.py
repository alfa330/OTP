# -*- coding: utf-8 -*-
"""Тез КЦ: водитель закреплён за тем, кто с ним поговорил (владелец, 10.12.2026), на настоящем PostgreSQL.

С 05.12.2026 водителя закрепляла сама выдача (просьба владельца: «Контакты операторов, после распределения по операторам
не должны дублироваться больше никому… (до увольнения)»), и недозвоны копились за теми, кому их выдали: 10.12 у троих
звонящих список опустел («контактов не осталось»), а остаток базы ждал четверых, одной из которых в тот день не было.
Решение владельца 10.12.2026 — «закреплять после разговора»: недозвон возвращается в общий список, его получит любой
свободный; водитель, с которым поговорили, остаётся за оператором до увольнения, как было.

Что проверяется: выдача, «Позвонить ещё раз» и «Вернуть в список» не закрепляют, недозвон — любому свободному; разговор
закрепляет — исходом АТС, поздним ответом поверх провизорного исхода, уточнённой длительностью — и тот же номер в базе
другого месяца; «сообщение сети» вместо разговора закрепление снимает, если с водителем не говорил никто; закреплённого
разговором — только своему, пока свой не уволен (БС и чужая линия не снимают); порядок пула у Тез прежний (новые
первыми); вкладки итогов — водители, с которыми оператор говорил, с тем итогом, что у водителя сейчас, и «Успешки»;
«Позвонить ещё раз» — своему с любой вкладки, кроме успешки; свой срок прежнего оператора закреплённого за другим не
возвращает; база следующего месяца наследует закрепление того же номера; удалённый КЦ не закрепляет ни выдачей, ни
разговором.

Ни боевых учёток, ни импорта приложения: только 127.0.0.1, своя схема со случайным именем, в конце она удаляется.
Binotel и TEZ APP подменены. Запуск: DIAL_LIST_TEST_PORT=<порт> python -m pytest tests/test_dial_list_tez_pins_postgres.py

Люди и номера выдуманы.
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
from dial_list.sign_check import SignChecker  # noqa: E402

PORT = os.environ.get('DIAL_LIST_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (DIAL_LIST_TEST_PORT)')

TEZ, RCC = 560, 1954
A, B, C = 530, 531, 532          # операторы Тез
RCC_OP = 520                     # оператор удалённого КЦ
GUARDED = '3.22.36'              # телефон без прямого звонка: номеров на вкладках нет
DIRECT = '3.22.46'               # телефон с прямым звонком Тез: номер на вкладках есть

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
        (531, 'Серикова Сауле', 'saule', 'operator', 'working', 560, '602'),
        (532, 'Темирова Томирис', 'tomiris', 'operator', 'working', 560, '603'),
        (520, 'Своев Сава', 'sava', 'operator', 'working', 1954, '902');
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
    def originate_internal_to_external(self, internal_number, external_number, **extra):
        return 'gc-' + uuid.uuid4().hex[:8]

    def call_details(self, general_call_ids, max_wait=None, timeout=None):
        return {}


class _TezApp:
    def fetch(self, phones, month, timeout=None):
        return {}


def _sync(fn):
    fn()


NUMBERS = {A: '601', B: '602', C: '603', RCC_OP: '902'}


class _Env:
    def __init__(self, db, svc):
        self.db, self.svc = db, svc
        self.month = dial_service.current_period()
        self.next_month = (self.month.replace(day=28) + timedelta(days=4)).replace(day=1)

    def q(self, sql, params=None):
        with self.db._get_cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall() if cur.description else None

    def one(self, sql, params=None):
        rows = self.q(sql, params)
        return rows[0] if rows else None

    def upload(self, phones, period=None, department=TEZ, file_name='tez.xlsx'):
        rows = [(i, f'Водитель {p[-4:]}', p, p, '') for i, p in enumerate(phones, start=2)]
        return self.svc.import_leads(department, 1, file_name, rows, period=period, require_iin=False)

    def legacy_row(self, phone, period):
        """Строка того же водителя в базе другого месяца — как до 12.12.2026, когда у Тез база была помесячной (загрузка
        файла такую уже не заводит: база одна). Возвращает id строки."""
        return str(self.one("INSERT INTO dial_list_leads (department_id, phone_norm, full_name, iin, period) "
                            "VALUES (%s, %s, %s, '', %s) RETURNING id",
                            (TEZ, phone, f'Водитель {phone[-4:]}', period))[0])

    def lead(self, phone, period=None):
        period = period or self.month
        return str(self.one("SELECT id FROM dial_list_leads WHERE phone_norm = %s AND period = %s",
                            (phone, period))[0])

    def phone_of(self, lead_id):
        return self.one("SELECT phone_norm FROM dial_list_leads WHERE id = %s", (lead_id,))[0]

    def issue(self, operator):
        items = self.svc.issue_next_portion(operator, phone_version=GUARDED)["portion"]["items"]
        return [self.phone_of(i["lead_id"]) for i in items if i["state"] == 'issued']

    def pinned(self, phone, period=None):
        return self.one("SELECT pinned_operator_id FROM dial_list_leads WHERE phone_norm = %s AND period = %s",
                        (phone, period or self.month))[0]

    def outcome(self, name):
        return str(self.one("SELECT id FROM dial_list_outcomes WHERE department_id = %s AND name = %s",
                            (TEZ, name))[0])

    def _open_rows(self, operator, phone=None):
        sql = ("SELECT a.id, a.lead_id FROM dial_list_assignments a JOIN dial_list_leads l ON l.id = a.lead_id "
               "WHERE a.operator_id = %s AND a.state = 'issued'")
        params = [operator]
        if phone:
            sql += " AND l.phone_norm = %s"
            params.append(phone)
        return self.q(sql, params)

    def no_answer(self, operator, ready=True):
        """Открытые строки оператора — недозвон, как после исхода Binotel; ready — повтор уже наступил."""
        with self.db._get_cursor() as cur:
            cur.execute("SELECT a.id, a.lead_id FROM dial_list_assignments a "
                        "WHERE a.operator_id = %s AND a.state = 'issued'", (operator,))
            for asg, lead in cur.fetchall():
                cur.execute("INSERT INTO dial_list_attempts (assignment_id, operator_id, state, disposition, billsec, "
                            "requested_at) VALUES (%s, %s, 'finished', 'NOANSWER', 0, "
                            "CURRENT_TIMESTAMP - INTERVAL '3 hours')", (asg, operator))
                self.svc._close_assignment(cur, str(asg), str(lead), 'no_answer', answered=False, count_attempt=True)
        if ready:
            self.q("UPDATE dial_list_leads SET next_call_at = CURRENT_TIMESTAMP - INTERVAL '1 minute', "
                   "last_attempt_at = CURRENT_TIMESTAMP - INTERVAL '3 hours' WHERE next_call_at IS NOT NULL")

    def talk(self, operator, phone, outcome, comment=''):
        """Разговор оператора с водителем по его открытой строке и итог без «перезвонить»: водитель обработан."""
        (asg, lead), = self._open_rows(operator, phone)
        with self.db._get_cursor() as cur:
            cur.execute("INSERT INTO dial_list_attempts (assignment_id, operator_id, state, disposition, billsec, "
                        "outcome_id, outcome_at, operator_comment, requested_at) VALUES (%s, %s, 'finished', 'ANSWER', "
                        "40, %s, CURRENT_TIMESTAMP, %s, CURRENT_TIMESTAMP - INTERVAL '2 hours') RETURNING id",
                        (asg, operator, self.outcome(outcome), comment))
            attempt = str(cur.fetchone()[0])
            self.svc._close_assignment(cur, str(asg), str(lead), 'answered', answered=True, count_attempt=True)
        return attempt

    def worked(self, operator, phone_version=GUARDED, q=''):
        return self.svc.operator_worked(operator, q=q, phone_version=phone_version)

    def refused(self, fn, *args, **kwargs):
        try:
            fn(*args, **kwargs)
        except dial_service.DialListError as exc:
            return str(exc), exc.status
        return None


@pytest.fixture
def env():
    schema = 't_dial_tezpin_' + uuid.uuid4().hex
    db = _Db(schema)
    admin = db.connect()
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute('CREATE SCHEMA ' + schema)
        cur.execute('SET search_path TO ' + schema)
        cur.execute(BASE_DDL)
        dial_schema.init_dial_list_schema(cur)
        cur.execute("INSERT INTO dial_list_department_settings (department_id, enabled, binotel_company) "
                    "VALUES (560, FALSE, 'remote_cc'), (1954, TRUE, 'remote_cc')")
        cur.execute("INSERT INTO dial_list_outcomes (department_id, name, position, requeue) VALUES "
                    "(1954, 'Отказ', 1, FALSE), (1954, 'Перезвонить позже', 2, TRUE)")
    tez = _TezApp()
    svc = dial_service.DialListService(db, client_factory=lambda dep: _Binotel(), sign_checker=SignChecker(db),
                                       calls_submit=_sync, trips_fetch=tez.fetch, trips_configured=lambda: False)

    def context(uid):
        uid = int(uid)
        department = RCC if uid == RCC_OP else TEZ
        return {"user_id": uid, "name": "Оператор", "department_id": department, "internal_number": NUMBERS[uid],
                "settings": svc.department_settings(department)}

    svc.operator_context = context
    svc.enroll_department(TEZ, changed_by=1, profile='tez')
    # Как на проде с 01.12.2026: итоги без «перезвонить» и без даты; порция 2, три попытки.
    svc.save_department_settings(TEZ, {"portion_size": 2, "max_attempts": 3}, changed_by=1)
    with db._get_cursor() as cur:
        cur.execute("UPDATE dial_list_outcomes SET requeue = FALSE, due_kind = '' WHERE department_id = 560")
        cur.execute("INSERT INTO dial_list_outcomes (department_id, name, position, requeue) "
                    "VALUES (560, 'Подумает', 7, FALSE)")
        cur.execute("UPDATE dial_list_department_settings SET portion_size = 3 WHERE department_id = 1954")
    try:
        yield _Env(db, svc)
    finally:
        with admin.cursor() as cur:
            cur.execute('DROP SCHEMA ' + schema + ' CASCADE')
        admin.close()


PHONES = ['77010000001', '77010000002', '77010000003', '77010000004', '77010000005', '77010000006']


def _attempt(env, operator, phone):
    """Попытка по открытой строке оператора, плечо идёт (исход от АТС ещё не пришёл) → (id попытки, id строки)."""
    (asg, _lead), = env._open_rows(operator, phone)
    attempt = env.one("INSERT INTO dial_list_attempts (assignment_id, operator_id, state, requested_at) "
                      "VALUES (%s, %s, 'leg_answered', CURRENT_TIMESTAMP - INTERVAL '5 minutes') RETURNING id",
                      (asg, operator))[0]
    return str(attempt), str(asg)


def test_issue_does_not_pin_and_a_no_answer_goes_to_anyone_free(env):
    env.upload(PHONES[:4])
    assert env.issue(A) == PHONES[:2]
    # Выдача не закрепляет (10.12.2026): закрепит только разговор.
    assert [env.pinned(p) for p in PHONES[:4]] == [None] * 4
    env.no_answer(A)
    assert [env.pinned(p) for p in PHONES[:2]] == [None, None]
    # Б — сначала новые, как всегда.
    assert env.issue(B) == PHONES[2:4]
    env.no_answer(B)
    # Новых больше нет — третьему достаются недозвоны А и Б, а не «Список пуст» (так было 10.12 у троих звонящих).
    assert env.svc.get_state(C, phone_version=GUARDED)["pool_available"] == 4
    got_c = env.issue(C)
    assert len(got_c) == 2 and set(got_c) <= set(PHONES[:4])
    assert env.svc.leads_summary(TEZ)["pool_available"] == 2
    assert [env.pinned(p) for p in PHONES[:4]] == [None] * 4


def test_new_drivers_still_come_first_and_retries_after_them(env):
    env.upload(PHONES[:2])
    assert env.issue(A) == PHONES[:2]
    env.no_answer(A)
    env.upload(PHONES[2:4], file_name='tez-2.xlsx')
    # У Тез порядок пула прежний: ни разу не звонённые — раньше повторов (у удалённого КЦ свои — первыми).
    assert env.issue(A) == PHONES[2:4]
    env.no_answer(A)
    assert env.issue(A) == PHONES[:2]


def test_a_talk_pins_the_driver_and_his_number_in_another_month(env):
    env.upload(PHONES[:2])
    env.legacy_row(PHONES[0], env.next_month)
    assert env.issue(A) == PHONES[:2]
    env.talk(A, PHONES[0], 'Отказ')
    env.no_answer(A)
    # Поговорил — водитель за А (закрепил разговор, не руководитель), и тот же номер в базе другого месяца; недозвон — общий.
    assert (env.pinned(PHONES[0]), env.pinned(PHONES[0], env.next_month), env.pinned(PHONES[1])) == (A, A, None)
    assert env.one("SELECT pinned_by FROM dial_list_leads WHERE phone_norm = %s AND period = %s",
                   (PHONES[0], env.month)) == (None,)
    assert env.issue(B) == PHONES[1:2]


def test_binotel_finals_pin_only_a_talk_and_a_network_message_unpins(env):
    env.upload(PHONES[:4])
    assert env.issue(A) == PHONES[:2]
    talk, talk_row = _attempt(env, A, PHONES[0])
    silent, _ = _attempt(env, A, PHONES[1])
    env.svc._finish_attempt(talk, 'ANSWER', 35, 4, 'webhook')
    env.svc._finish_attempt(silent, 'NOANSWER', 0, 25, 'webhook')
    assert (env.pinned(PHONES[0]), env.pinned(PHONES[1])) == (A, None)
    # Телефон: это было сообщение сети, а не разговор — дозвон снят, и закрепление тоже: с водителем не говорил никто.
    env.q("UPDATE dial_list_attempts SET auto_hangup = 'announcement' WHERE id = %s", (talk,))
    with env.db._get_cursor() as cur:
        assert env.svc._unanswer_attempt(cur, talk, talk_row) is True
    assert env.one("SELECT answered_at, pinned_operator_id FROM dial_list_leads WHERE phone_norm = %s",
                   (PHONES[0],)) == (None, None)
    # Поздний финал Binotel поверх провизорного исхода (таймаут): разговор — закрепляет.
    assert env.issue(B) == PHONES[2:4]
    late, _ = _attempt(env, B, PHONES[2])
    env.svc._finish_attempt(late, 'UNKNOWN', 0, 0, 'timeout')
    assert env.pinned(PHONES[2]) is None
    env.svc._finish_attempt(late, 'ANSWER', 40, 3, 'webhook')
    assert env.pinned(PHONES[2]) == B
    # Ответ без разговора (0 с, телефон разговора не слышал) — недозвон; уточнённая длительность — разговор, закрепляет.
    short, _ = _attempt(env, B, PHONES[3])
    env.q("UPDATE dial_list_attempts SET talk_detected = FALSE WHERE id = %s", (short,))
    env.svc._finish_attempt(short, 'ANSWER', 0, 5, 'poll')
    assert env.pinned(PHONES[3]) is None
    env.svc._finish_attempt(short, 'ANSWER', 12, 5, 'webhook')
    assert env.pinned(PHONES[3]) == B
    # С водителем уже говорили — снятый «разговор» другой попытки закрепление не снимает.
    with env.db._get_cursor() as cur:
        assert env.svc._unpin_untalked_tez(cur, env.lead(PHONES[2])) == 0
    assert env.pinned(PHONES[2]) == B
    # Две попытки одной строки: первая закрыла строку недозвоном, финал второй — разговор (строка уже закрыта).
    env.upload(PHONES[4:6], file_name='tez-2.xlsx')
    assert env.issue(C) == PHONES[4:6]
    first, _ = _attempt(env, C, PHONES[4])
    second, _ = _attempt(env, C, PHONES[4])
    env.svc._finish_attempt(first, 'NOANSWER', 0, 25, 'webhook')
    assert env.pinned(PHONES[4]) is None
    env.svc._finish_attempt(second, 'ANSWER', 20, 3, 'webhook')
    assert env.pinned(PHONES[4]) == C
    # Отбой оператора до исхода — попытка отменена; позже Binotel: водитель ответил — разговор, закрепляет.
    hung, _ = _attempt(env, C, PHONES[5])
    env.q("UPDATE dial_list_attempts SET operator_hangup_at = CURRENT_TIMESTAMP WHERE id = %s", (hung,))
    env.svc._finish_attempt(hung, 'UNKNOWN', 0, 0, 'timeout')
    assert (env.one("SELECT cancelled FROM dial_list_attempts WHERE id = %s", (hung,)), env.pinned(PHONES[5])) == (
        (True,), None)
    env.svc._finish_attempt(hung, 'ANSWER', 30, 3, 'webhook')
    assert env.pinned(PHONES[5]) == C


def test_a_cancelled_attempt_confirmed_after_its_row_was_closed_pins_too(env):
    env.upload(PHONES[:1])
    assert env.issue(A) == PHONES[:1]
    # Отбой оператора до исхода АТС — попытка отменена, строка в работе.
    hung, _ = _attempt(env, A, PHONES[0])
    env.q("UPDATE dial_list_attempts SET operator_hangup_at = CURRENT_TIMESTAMP WHERE id = %s", (hung,))
    env.svc._finish_attempt(hung, 'UNKNOWN', 0, 0, 'timeout')
    # Вторая попытка закрыла строку недозвоном.
    other, _ = _attempt(env, A, PHONES[0])
    env.svc._finish_attempt(other, 'NOANSWER', 0, 25, 'webhook')
    assert env.pinned(PHONES[0]) is None
    # Binotel: по первой водитель ответил — разговор засчитан уже закрытой строке, водитель за А.
    env.svc._finish_attempt(hung, 'ANSWER', 30, 3, 'webhook')
    assert env.one("SELECT cancelled FROM dial_list_attempts WHERE id = %s", (hung,)) == (False,)
    assert env.pinned(PHONES[0]) == A


def test_until_dismissal_bs_and_another_line_keep_the_talked_driver(env):
    env.upload(PHONES[:2])
    assert env.issue(A) == PHONES[:2]
    env.talk(A, PHONES[0], 'Подумает')
    env.talk(A, PHONES[1], 'Подумает')
    # Водители снова в обзвоне (как перезвон, срок которого наступил) — они за А.
    env.q("UPDATE dial_list_leads SET status = 'in_progress', next_call_at = NULL, "
          "last_attempt_at = CURRENT_TIMESTAMP - INTERVAL '3 hours'")
    # БС (без сохранения), больничный — не увольнение: водители ждут своего.
    env.q("UPDATE users SET status = 'bs' WHERE id = %s", (A,))
    assert env.refused(env.svc.issue_next_portion, B, phone_version=GUARDED)[1] == 404
    env.q("UPDATE users SET status = 'sick_leave' WHERE id = %s", (A,))
    assert env.refused(env.svc.issue_next_portion, B, phone_version=GUARDED)[1] == 404
    # Посадили на линию удалённого КЦ — у Тез водители всё равно за ним (у удалённого КЦ сняли бы).
    env.q("UPDATE users SET status = 'working' WHERE id = %s", (A,))
    env.q("INSERT INTO dial_list_line_members (user_id, department_id, internal_number) VALUES (%s, 1954, '981')",
          (A,))
    assert env.refused(env.svc.issue_next_portion, B, phone_version=GUARDED)[1] == 404
    journal = {i["id"]: i for i in env.svc.leads_journal(TEZ)["items"]}
    assert journal[env.lead(PHONES[0])]["pinned_operator"] == {"id": A, "name": 'Ашимова Айгерим'}
    # Уволили — водители свободны: их получит другой, а за ним закрепит только разговор.
    env.q("UPDATE dial_list_line_members SET released_at = CURRENT_TIMESTAMP")
    env.q("UPDATE users SET status = 'fired' WHERE id = %s", (A,))
    assert env.issue(B) == PHONES[:2]
    env.talk(B, PHONES[0], 'Отказ')
    env.no_answer(B)
    assert env.pinned(PHONES[0]) == B
    assert env.svc.get_state(C, phone_version=GUARDED)["pool_available"] == 1


def test_tabs_show_own_drivers_with_their_status_now_and_successes(env):
    env.upload(PHONES[:4])
    assert env.issue(A) == PHONES[:2]
    env.talk(A, PHONES[0], 'Подумает', 'перезвонить вечером')
    env.talk(A, PHONES[1], 'Отказ')
    assert env.issue(B) == PHONES[2:4]
    env.talk(B, PHONES[2], 'Согласен выйти на линию')
    env.no_answer(B, ready=False)
    # Водитель А, которого (до правки) звонил и Б: последний звонок Б — итог «Перезвонить».
    with env.db._get_cursor() as cur:
        cur.execute("INSERT INTO dial_list_portions (operator_id, department_id, size) VALUES (%s, 560, 1) "
                    "RETURNING id", (B,))
        portion = cur.fetchone()[0]
        cur.execute("INSERT INTO dial_list_assignments (portion_id, lead_id, operator_id, position, state, result, "
                    "done_at) VALUES (%s, %s, %s, 1, 'done', 'answered', CURRENT_TIMESTAMP) RETURNING id",
                    (portion, env.lead(PHONES[1]), B))
        asg = cur.fetchone()[0]
        cur.execute("INSERT INTO dial_list_attempts (assignment_id, operator_id, state, disposition, billsec, "
                    "outcome_id, outcome_at, operator_comment, requested_at) VALUES (%s, %s, 'finished', 'ANSWER', 30, "
                    "%s, CURRENT_TIMESTAMP, 'чужая заметка', CURRENT_TIMESTAMP - INTERVAL '1 hour')",
                    (asg, B, env.outcome('Перезвонить')))
    # Успешка А: вышел на линию после разговора с ним.
    env.q("UPDATE dial_list_leads SET signed_at = CURRENT_TIMESTAMP - INTERVAL '30 minutes', sign_status = 'online', "
          "success_attempt_id = (SELECT t.id FROM dial_list_attempts t JOIN dial_list_assignments a "
          "ON a.id = t.assignment_id JOIN dial_list_leads l ON l.id = a.lead_id WHERE l.phone_norm = %s LIMIT 1), "
          "success_operator_id = %s WHERE phone_norm = %s", (PHONES[0], A, PHONES[0]))

    worked = env.worked(A)
    names = [t["name"] for t in worked["tabs"]]
    # Вкладки: итоги отдела по порядку, «Успешки», «Не дозвонились».
    assert names[-2:] == ['Успешки', 'Не дозвонились']
    assert names.index('Подумает') < names.index('Успешки')
    counts = {t["name"]: t["count"] for t in worked["tabs"]}
    assert (counts["Успешки"], counts["Перезвонить"], counts["Отказ"], counts["Подумает"]) == (1, 1, 0, 0)
    by_lead = {i["lead_id"]: i for i in worked["items"]}
    success = by_lead[env.lead(PHONES[0])]
    assert (success["tab"], success["subtype_name"], success["can_call_again"], success["call_again_block"]) == (
        dial_service.WORKED_SUCCESS, 'Вышел на линию', False, 'Водитель уже вышел на линию — звонить не нужно')
    tab_key = {t["name"]: t["key"] for t in worked["tabs"]}
    assert tab_key["Успешки"] == 'success'
    assert next(t for t in worked["tabs"] if t["key"] == 'success')["color"] == dial_service.WORKED_SUCCESS_COLOR
    # Водитель А с итогом, что у него сейчас (звонил Б), — позвонить ещё раз можно.
    other = by_lead[env.lead(PHONES[1])]
    assert (other["tab"], other["can_call_again"], other["call_again_block"]) == (
        tab_key["Перезвонить"], True, '')
    assert 'phone' not in other
    # Водители Б у А не видны; у Б — тот, с кем он поговорил («Согласен»). Недозвон Б не закреплён — он в общем
    # списке, на вкладках Б его нет; водителя А, которого Б звонил, у Б тоже нет.
    assert set(by_lead) == {env.lead(PHONES[0]), env.lead(PHONES[1])}
    worked_b = env.worked(B)
    tabs_b = {t["key"]: t for t in worked_b["tabs"]}
    assert {i["lead_id"]: i["tab"] for i in worked_b["items"]} == {env.lead(PHONES[2]): tab_key["Согласен выйти на линию"]}
    assert (tabs_b['success']["count"], tabs_b['no_answer']["count"]) == (0, 0)
    # Телефон с прямым звонком: номер на строке и поиск по номеру.
    direct = env.worked(A, phone_version=DIRECT, q='0000002')
    assert [(i["lead_id"], i["phone"]) for i in direct["items"]] == [
        (env.lead(PHONES[1]), dial_service.phone_display(PHONES[1]))]


def test_call_again_from_any_tab_only_to_ones_own_driver(env):
    env.upload(PHONES[:2])
    assert env.issue(A) == PHONES[:2]
    env.talk(A, PHONES[0], 'Отказ')
    env.no_answer(A, ready=False)
    lead = env.lead(PHONES[0])
    # Звонок Б тому же водителю (было до правки): последним звонил Б.
    with env.db._get_cursor() as cur:
        cur.execute("INSERT INTO dial_list_portions (operator_id, department_id, size) VALUES (%s, 560, 1) "
                    "RETURNING id", (B,))
        portion = cur.fetchone()[0]
        cur.execute("INSERT INTO dial_list_assignments (portion_id, lead_id, operator_id, position, state, result, "
                    "done_at) VALUES (%s, %s, %s, 1, 'done', 'no_answer', CURRENT_TIMESTAMP) RETURNING id",
                    (portion, lead, B))
        cur.execute("INSERT INTO dial_list_attempts (assignment_id, operator_id, state, disposition) "
                    "VALUES (%s, %s, 'finished', 'NOANSWER')", (cur.fetchone()[0], B))
    # Б — нельзя: водитель закреплён за А (последним звонил Б, но водитель не его).
    assert env.refused(env.svc.recall_lead, B, lead, phone_version=GUARDED) == (
        dial_service.RECALL_PINNED_OTHER, 409)
    # А — можно, хотя последним звонил Б.
    res = env.svc.recall_lead(A, lead, phone_version=GUARDED)
    assert env.one("SELECT operator_id, state FROM dial_list_assignments WHERE id = %s", (res["assignment_id"],)) == (
        A, 'issued')
    # Свой недозвон (последним звонил А) — тоже можно; водителя это не закрепляет.
    env.svc.recall_lead(A, env.lead(PHONES[1]), phone_version=GUARDED)
    assert env.pinned(PHONES[1]) is None
    # Вышел на линию — ни ему, ни другим.
    env.q("UPDATE dial_list_assignments SET state = 'done', result = 'other' WHERE state = 'issued'")
    env.q("UPDATE dial_list_leads SET signed_at = CURRENT_TIMESTAMP, sign_status = 'online' WHERE id = %s", (lead,))
    assert env.refused(env.svc.recall_lead, A, lead, phone_version=GUARDED) == (
        'Водитель уже вышел на линию — звонить не нужно', 409)


def test_old_callback_of_another_operator_does_not_take_the_driver(env, monkeypatch):
    monkeypatch.setattr(dial_service, 'AUTO_RETRY_GAP_SEC', 0)
    env.upload(PHONES[:1])
    assert env.issue(A) == PHONES[:1]
    env.talk(A, PHONES[0], 'Перезвонить')
    lead = env.lead(PHONES[0])
    # Срок перезвона остался за Б (поставлен до правки), водитель закреплён за А.
    env.q("UPDATE dial_list_leads SET status = 'in_progress', owner_operator_id = %s, due_kind = 'callback', "
          "owner_call_at = CURRENT_TIMESTAMP - INTERVAL '1 minute', "
          "next_call_at = CURRENT_TIMESTAMP + INTERVAL '2 hours' WHERE id = %s", (B, lead))
    res = env.svc.auto_next(B, status='active', phone_version=GUARDED)
    assert (res["next"], res["reason"]) == (None, 'empty')
    assert env.one("SELECT COUNT(*) FROM dial_list_assignments WHERE operator_id = %s", (B,)) == (0,)
    # Срок своего оператора — как раньше: автоцикл берёт его.
    env.q("UPDATE dial_list_leads SET owner_operator_id = %s WHERE id = %s", (A, lead))
    res = env.svc.auto_next(A, status='active', phone_version=GUARDED)
    assert (res["next"]["kind"], res["next"]["lead_id"]) == ('callback', lead)


def test_next_month_file_keeps_the_talked_driver_with_his_operator_in_the_one_base(env):
    # База Тез одна (владелец, 12.12.2026): файл «следующего месяца» второй базы не заводит — те же водители в нём
    # повтор, их строки (и закрепления) остаются, новый ложится в ту же базу свободным.
    env.upload(PHONES[:4])
    assert env.issue(A) == PHONES[:2]
    env.talk(A, PHONES[0], 'Отказ')
    env.talk(A, PHONES[1], 'Отказ')
    assert env.issue(B) == PHONES[2:4]
    env.talk(B, PHONES[2], 'Отказ')
    env.no_answer(B, ready=False)
    counts = env.upload(PHONES[:5], period=env.next_month, file_name='декабрь.xlsx')
    assert (counts["rows_new"], counts["rows_duplicate"], counts["period"]) == (1, 4, env.month.isoformat())
    assert env.one("SELECT COUNT(*) FROM dial_list_leads WHERE department_id = %s AND period <> %s",
                   (TEZ, env.month)) == (0,)
    assert [env.pinned(p) for p in PHONES[:5]] == [A, A, B, None, None]
    # Строка прошлых месяцев (данные до 12.12.2026): поговорили с водителем в базе — закрепляется и там; закреплённого
    # за другим, пока тот работает, соседняя строка не перезакрепляет.
    env.upload(PHONES[5:6], file_name='ноябрь-2.xlsx')
    env.legacy_row(PHONES[5], env.next_month)
    env.legacy_row(PHONES[2], env.next_month)
    # Свободны новый из файла «декабря» и новый из второго файла — оба уходят свободному C.
    assert env.issue(C) == PHONES[4:6]
    assert (env.pinned(PHONES[5]), env.pinned(PHONES[5], env.next_month)) == (None, None)
    env.talk(C, PHONES[5], 'Отказ')
    assert (env.pinned(PHONES[5]), env.pinned(PHONES[5], env.next_month)) == (C, C)
    assert env.pinned(PHONES[2], env.next_month) is None


def test_one_driver_of_two_monthly_bases_is_one_row_by_the_latest_call(env):
    # Две строки одного водителя в базах разных месяцев остались с тех пор, как база Тез была помесячной (до 12.12.2026).
    env.upload(PHONES[:1])
    env.legacy_row(PHONES[0], env.next_month)
    assert env.issue(A) == PHONES[:1]
    env.talk(A, PHONES[0], 'Отказ')
    # База следующего месяца: тот же водитель, закреплён за тем же А, звонок свежее — «Перезвонить».
    december = env.lead(PHONES[0], env.next_month)
    assert env.pinned(PHONES[0], env.next_month) == A
    with env.db._get_cursor() as cur:
        cur.execute("INSERT INTO dial_list_portions (operator_id, department_id, size, closed_at) "
                    "VALUES (%s, 560, 1, CURRENT_TIMESTAMP) RETURNING id", (A,))
        portion = cur.fetchone()[0]
        cur.execute("INSERT INTO dial_list_assignments (portion_id, lead_id, operator_id, position, state, result, "
                    "done_at) VALUES (%s, %s, %s, 1, 'done', 'answered', CURRENT_TIMESTAMP + INTERVAL '1 minute') "
                    "RETURNING id", (portion, december, A))
        cur.execute("INSERT INTO dial_list_attempts (assignment_id, operator_id, state, disposition, billsec, outcome_id, "
                    "outcome_at) VALUES (%s, %s, 'finished', 'ANSWER', 30, %s, CURRENT_TIMESTAMP + INTERVAL '1 minute')",
                    (cur.fetchone()[0], A, env.outcome('Перезвонить')))
    worked = env.worked(A)
    assert [(i["lead_id"], i["tab"]) for i in worked["items"]] == [(december, env.outcome('Перезвонить'))]
    assert sum(t["count"] for t in worked["tabs"]) == 1


def test_manager_requeue_does_not_hand_the_driver_to_another_operator(env):
    env.upload(PHONES[:1])
    assert env.issue(A) == PHONES[:1]
    env.talk(A, PHONES[0], 'Отказ')
    lead = env.lead(PHONES[0])
    # Последняя строка — Б (было до правки): «Вернуть в список» не открывает её Б.
    with env.db._get_cursor() as cur:
        cur.execute("INSERT INTO dial_list_portions (operator_id, department_id, size, closed_at) "
                    "VALUES (%s, 560, 1, CURRENT_TIMESTAMP) RETURNING id", (B,))
        portion = cur.fetchone()[0]
        cur.execute("INSERT INTO dial_list_assignments (portion_id, lead_id, operator_id, position, state, result, "
                    "done_at, created_at) VALUES (%s, %s, %s, 1, 'done', 'answered', CURRENT_TIMESTAMP, "
                    "CURRENT_TIMESTAMP + INTERVAL '1 second')", (portion, lead, B))
    card = env.svc.requeue_lead(lead, actor_id=1)
    assert card["reopened_for_operator"] is False
    assert env.one("SELECT COUNT(*) FROM dial_list_assignments WHERE state = 'issued'") == (0,)
    assert env.refused(env.svc.issue_next_portion, B, phone_version=GUARDED)[1] == 404
    assert env.issue(A) == PHONES[:1]


def test_call_again_and_manager_requeue_do_not_pin_only_a_talk_does(env):
    env.upload(PHONES[:2])
    assert env.issue(A) == PHONES[:2]
    env.no_answer(A, ready=False)
    # «Позвонить ещё раз» своему недозвону (последним звонил А) — строка снова у А, водитель не закреплён.
    env.svc.recall_lead(A, env.lead(PHONES[0]), phone_version=GUARDED)
    assert env.pinned(PHONES[0]) is None
    # «Вернуть в список» руководителя: строка А в его последней выдаче снова открыта — закрепления тоже нет.
    card = env.svc.requeue_lead(env.lead(PHONES[1]), actor_id=1)
    assert card["reopened_for_operator"] is True
    assert env.pinned(PHONES[1]) is None
    # Поговорил — водитель за ним.
    env.talk(A, PHONES[1], 'Отказ')
    assert (env.pinned(PHONES[0]), env.pinned(PHONES[1])) == (None, A)


def test_remote_cc_is_pinned_neither_by_issue_nor_by_talk(env):
    env.upload(['77020000001', '77020000002'], department=RCC, period=env.svc.department_settings(RCC)["_period"])
    items = env.svc.issue_next_portion(RCC_OP, phone_version=GUARDED)["portion"]["items"]
    assert len(items) == 2
    (asg, lead), *_ = env._open_rows(RCC_OP)
    with env.db._get_cursor() as cur:
        cur.execute("INSERT INTO dial_list_attempts (assignment_id, operator_id, state, disposition, billsec) "
                    "VALUES (%s, %s, 'finished', 'ANSWER', 40)", (asg, RCC_OP))
        env.svc._close_assignment(cur, str(asg), str(lead), 'answered', answered=True, count_attempt=True)
    assert env.q("SELECT pinned_operator_id FROM dial_list_leads WHERE department_id = 1954") == [(None,), (None,)]
