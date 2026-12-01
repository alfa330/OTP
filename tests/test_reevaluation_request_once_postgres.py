# -*- coding: utf-8 -*-
"""«Запрос на переоценку» и решение по нему уходят в Telegram один раз — на настоящем Postgres.

30.11.2026 руководитель получал каждый «Запрос на переоценку» дважды. Сервер проверял
«заявки ещё нет» чтением строки ДО записи: два запроса одного звонка почти разом
(окно в «Моих оценках» стояло двумя копиями, и в верхней «Отправить» не гасла на время
отправки) оба проходили проверку, оба писали и оба слали уведомления. Та же гонка у
решения: «Одобрить» приходит каждому руководителю, два нажатия разом дважды слали
«одобрен».

Гонка здесь без случайности: подменённое чтение строки ждёт, пока её прочитают ОБА
запроса, и только потом пускает их писать. Ручка — настоящая (call_evaluation.routes
через Flask test client, модуль `database` подменён: на импорте настоящий поднимает
пул), решение — настоящая функция монолита, вынутая ast'ом. SQL живой, у каждого
захода в базу своё соединение, как у пула прода; схема со случайным именем, в конце
удаляется. Люди и номера выдуманы.

    REEVALUATION_TEST_PORT=5432 python -m pytest tests/test_reevaluation_request_once_postgres.py
"""
import contextlib
import html
import inspect
import logging
import sys
import threading
import types
import uuid
from datetime import datetime
from pathlib import Path
from unittest import mock

import os
import pytest

from tests import source_cache

PORT = os.environ.get('REEVALUATION_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (REEVALUATION_TEST_PORT)')

ROOT = Path(__file__).resolve().parents[1]
CALL = 101
OPERATOR, SUPERVISOR, HEAD, ADMIN = 501, 502, 503, 504
OPERATOR_TG, SUPERVISOR_TG, HEAD_TG, ADMIN_TG = 9501, 9502, 9503, 9504
TELEGRAM = {OPERATOR: OPERATOR_TG, SUPERVISOR: SUPERVISOR_TG, HEAD: HEAD_TG, ADMIN: ADMIN_TG}

DDL = '''
    CREATE TABLE calls (
        id INTEGER PRIMARY KEY,
        operator_id INTEGER NOT NULL,
        is_draft BOOLEAN NOT NULL DEFAULT FALSE,
        score NUMERIC,
        sv_request BOOLEAN NOT NULL DEFAULT FALSE,
        sv_request_comment TEXT,
        sv_request_by INTEGER,
        sv_request_by_role VARCHAR(20),
        sv_request_at TIMESTAMP,
        sv_request_approved BOOLEAN NOT NULL DEFAULT FALSE,
        sv_request_approved_by INTEGER,
        sv_request_approved_at TIMESTAMP,
        sv_request_rejected BOOLEAN NOT NULL DEFAULT FALSE,
        sv_request_rejected_by INTEGER,
        sv_request_rejected_at TIMESTAMP,
        sv_request_reject_comment TEXT,
        sv_request_approve_comment TEXT
    );
'''


@contextlib.contextmanager
def _connection(schema):
    import psycopg2
    conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres',
                            connect_timeout=3)
    cur = conn.cursor()
    try:
        cur.execute("SET statement_timeout TO '10s'")
        cur.execute('SET search_path TO ' + schema)
        yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


@pytest.fixture
def schema():
    name = 'reevaluation_once_' + uuid.uuid4().hex[:10]
    with _connection('public') as base:
        base.execute('CREATE SCHEMA ' + name)
    try:
        with _connection(name) as cur:
            cur.execute(DDL)
            cur.execute('INSERT INTO calls (id, operator_id, score) VALUES (%s, %s, 77)', (CALL, OPERATOR))
        yield name
    finally:
        with _connection('public') as base:
            base.execute('DROP SCHEMA %s CASCADE' % name)


def _row(schema):
    with _connection(schema) as cur:
        cur.execute('''SELECT sv_request, sv_request_by, sv_request_comment, sv_request_approved,
                              sv_request_approved_by, sv_request_rejected, sv_request_rejected_by
                         FROM calls WHERE id = %s''', (CALL,))
        return cur.fetchone()


def _set(schema, sql, params=()):
    with _connection(schema) as cur:
        cur.execute(sql, params)


class LiveDb:
    """Только то, что трогают ручка и решение: курсор — своё соединение на каждый
    заход, получатели «Запроса на переоценку» — глава отдела и админ."""

    def __init__(self, schema):
        self.schema = schema

    @contextlib.contextmanager
    def _get_cursor(self):
        with _connection(self.schema) as cur:
            yield cur

    def get_call_evaluation_notify_recipients(self, operator_id):
        return [{'id': HEAD, 'telegram_id': HEAD_TG}, {'id': ADMIN, 'telegram_id': ADMIN_TG}]

    def get_user(self, id=None, telegram_id=None):
        names = {HEAD: 'Глава отдела', ADMIN: 'Админ'}
        return (id, TELEGRAM.get(id), names.get(id, 'Сотрудник'), 'admin')


class ContextReader:
    """Чтение строки звонка вместо _get_call_reevaluation_context монолита.

    С `together=2` первые два чтения ждут друг друга: оба запроса видят строку
    такой, какой она была до записи, — ровно то окно, в котором случались дубли."""

    def __init__(self, schema, together=0):
        self.schema = schema
        self.barrier = threading.Barrier(together) if together else None
        self.waiting = together
        self.lock = threading.Lock()

    def __call__(self, call_id):
        with _connection(self.schema) as cur:
            cur.execute('''SELECT c.operator_id, c.is_draft, c.score, c.sv_request, c.sv_request_comment,
                                  c.sv_request_by, c.sv_request_by_role, c.sv_request_approved,
                                  c.sv_request_rejected
                             FROM calls c WHERE c.id = %s''', (call_id,))
            row = cur.fetchone()
        with self.lock:
            wait = self.waiting > 0
            self.waiting -= 1
        if wait:
            self.barrier.wait(timeout=10)
        if not row:
            return None
        return {
            'call_id': int(call_id), 'operator_id': row[0], 'operator_name': 'Оператор Тестовый',
            'operator_tg_id': OPERATOR_TG, 'supervisor_id': SUPERVISOR, 'supervisor_name': 'СВ Тестовый',
            'supervisor_tg_id': SUPERVISOR_TG, 'evaluator_id': None, 'evaluator_name': 'ИИ',
            'evaluator_tg_id': None, 'is_ai': True, 'month': '2026-11', 'phone_number': '77000000000',
            'appeal_date_text': '2026-11-29 13:33', 'score': float(row[2]) if row[2] is not None else None,
            'is_draft': bool(row[1]), 'sv_request': bool(row[3]), 'sv_request_comment': row[4],
            'sv_request_by': row[5], 'requester_name': 'Оператор Тестовый',
            'requester_tg_id': TELEGRAM.get(row[5]), 'sv_request_by_role': row[6],
            'sv_request_at_text': '2026-11-30 21:43', 'sv_request_approved': bool(row[7]),
            'sv_request_approved_by': None, 'sv_request_rejected': bool(row[8]),
            'sv_request_rejected_by': None, 'sv_request_reject_comment': None,
        }


class Telegram:
    def __init__(self):
        self.sent = []
        self.lock = threading.Lock()

    def __call__(self, chat_id, text, parse_mode='HTML', reply_markup=None):
        with self.lock:
            self.sent.append((int(chat_id), text))
        return types.SimpleNamespace(status_code=200)

    def to(self, chat_id, marker):
        return [text for chat, text in self.sent if chat == chat_id and marker in text]


def _escape(value, limit=None):
    return html.escape(str(value if value is not None else ''))[: limit or None]


def _load_routes():
    fake_database = types.ModuleType('database')
    fake_database.db = mock.MagicMock()
    with mock.patch.dict(sys.modules, {'database': fake_database}):
        sys.modules.pop('call_evaluation.routes', None)
        import call_evaluation.routes as routes
    sys.modules.pop('call_evaluation.routes', None)
    return routes


class SyncNotify:
    """Вместо фонового пула (call_evaluation/notify.py) — отправка сразу: тестам гонки важно,
    сколько сообщений ушло, а не в каком потоке."""

    @staticmethod
    def submit(fn, *args, **kwargs):
        fn(*args, **kwargs)


def _client_factory(schema, reader, telegram, notify=None):
    """Flask-приложение с настоящим Blueprint раздела; запрос подаёт оператор звонка."""
    from flask import Flask
    routes = _load_routes()
    routes.db = LiveDb(schema)
    routes.call_eval_notify = notify or SyncNotify()
    params = inspect.signature(routes.build_call_evaluation_blueprint).parameters
    deps = {name: mock.MagicMock(name=name) for name in params}
    deps.update(
        API_TOKEN='test-token',
        require_api_key=lambda fn: fn,
        _get_authenticated_requester=lambda: (OPERATOR, (OPERATOR, OPERATOR_TG, 'Оператор Тестовый', 'operator'), None),
        _get_call_reevaluation_context=reader,
        _normalize_reevaluation_request_role=lambda role: 'operator' if role == 'operator' else str(role or ''),
        _normalize_user_role=lambda role: str(role or '').lower(),
        _headed_department_id=lambda _user_id: None,
        _is_super_admin_role=lambda _role: False,
        _ensure_call_access_for_requester=lambda *_args: True,
        _escape_telegram_html=_escape,
        _get_telegram_error_text=lambda response: 'error',
        _send_telegram_text_message=telegram,
    )
    app = Flask(__name__)
    app.register_blueprint(routes.build_call_evaluation_blueprint(**deps))
    return app.test_client


def _dispute(client_factory, text='Не согласен с замечаниями'):
    response = client_factory().post('/api/call_evaluation/dispute',
                                     json={'id': CALL, 'dispute_text': text})
    return response.status_code


def _both(fn, *args):
    """Два одинаковых вызова в двух потоках разом; результаты — в порядке завершения."""
    results, errors = [], []

    def run():
        try:
            results.append(fn(*args))
        except Exception as error:  # noqa: BLE001 — решение отдаёт RuntimeError проигравшему
            errors.append(error)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    return results, errors


# ── Запрос на переоценку ──────────────────────────────────────────────────────

def test_two_requests_at_once_notify_heads_once(schema):
    telegram = Telegram()
    client_factory = _client_factory(schema, ContextReader(schema, together=2), telegram)

    statuses, errors = _both(_dispute, client_factory)

    assert not errors
    assert sorted(statuses) == [200, 409]
    assert len(telegram.to(HEAD_TG, 'Запрос на переоценку')) == 1
    assert len(telegram.to(ADMIN_TG, 'Запрос на переоценку')) == 1
    assert len(telegram.to(SUPERVISOR_TG, 'Новая заявка оператора на переоценку')) == 1
    assert _row(schema)[:3] == (True, OPERATOR, 'Не согласен с замечаниями')


def test_request_after_pending_or_approved_is_refused_silently(schema):
    telegram = Telegram()
    client_factory = _client_factory(schema, ContextReader(schema), telegram)

    assert _dispute(client_factory) == 200
    assert _dispute(client_factory, 'ещё раз') == 409
    _set(schema, 'UPDATE calls SET sv_request_approved = TRUE WHERE id = %s', (CALL,))
    assert _dispute(client_factory, 'и ещё') == 409

    assert len(telegram.to(HEAD_TG, 'Запрос на переоценку')) == 1
    assert _row(schema)[2] == 'Не согласен с замечаниями'


def test_rejected_request_can_be_filed_again_once(schema):
    """Отклонённую заявку оператор вправе подать снова — и снова один раз."""
    _set(schema, '''UPDATE calls SET sv_request = TRUE, sv_request_by = %s, sv_request_by_role = 'operator',
                                      sv_request_rejected = TRUE, sv_request_rejected_by = %s
                     WHERE id = %s''', (OPERATOR, HEAD, CALL))
    telegram = Telegram()
    client_factory = _client_factory(schema, ContextReader(schema, together=2), telegram)

    statuses, errors = _both(_dispute, client_factory)

    assert not errors
    assert sorted(statuses) == [200, 409]
    assert len(telegram.to(HEAD_TG, 'Запрос на переоценку')) == 1
    row = _row(schema)
    assert row[0] is True and row[5] is False and row[6] is None


# ── Решение по заявке («Одобрить» / «Отклонить») ─────────────────────────────

def _resolve_function(schema, reader, telegram, notify=None):
    """Настоящий _resolve_reevaluation_request из bot_schedule2.py со своими зависимостями."""
    path = ROOT / 'bot_schedule2.py'
    node = source_cache.function_node(path, '_resolve_reevaluation_request')
    import ast
    source = ast.get_source_segment(source_cache.read(path), node)
    namespace = {
        'db': LiveDb(schema),
        'datetime': datetime,
        'logging': logging,
        'API_TOKEN': 'test-token',
        '_get_call_reevaluation_context': reader,
        '_normalize_user_role': lambda role: str(role or '').lower(),
        '_headed_department_id': lambda _user_id: None,
        '_is_admin_role': lambda role: role == 'admin',
        '_ensure_call_access_for_requester': lambda *_args: True,
        '_normalize_reevaluation_request_role': lambda role: str(role or ''),
        '_send_telegram_text_message': telegram,
        '_escape_telegram_html': _escape,
        '_get_telegram_error_text': lambda response: 'error',
        '_call_eval_notify': notify or SyncNotify(),
    }
    exec(compile(source, str(path), 'exec'), namespace)
    return namespace['_resolve_reevaluation_request']


def _pending(schema):
    _set(schema, '''UPDATE calls SET sv_request = TRUE, sv_request_by = %s, sv_request_by_role = 'operator',
                                      sv_request_comment = 'Не согласен'
                     WHERE id = %s''', (OPERATOR, CALL))


@pytest.mark.parametrize('decision, marker', [('approved', 'одобрен'), ('rejected', 'отклонён')])
def test_two_decisions_at_once_notify_once(schema, decision, marker):
    _pending(schema)
    telegram = Telegram()
    resolve = _resolve_function(schema, ContextReader(schema, together=2), telegram)

    results, errors = _both(lambda approver: resolve(CALL, approver, decision), HEAD)

    assert len(results) == 1 and results[0]['decision'] == decision
    assert len(errors) == 1 and isinstance(errors[0], RuntimeError)
    assert len(telegram.to(OPERATOR_TG, marker)) == 1
    supervisor_marker = 'Одобрен запрос на переоценку' if decision == 'approved' else 'отклонён'
    assert len(telegram.to(SUPERVISOR_TG, supervisor_marker)) == 1


def test_decision_on_resolved_request_changes_nothing(schema):
    _pending(schema)
    telegram = Telegram()
    resolve = _resolve_function(schema, ContextReader(schema), telegram)

    assert resolve(CALL, HEAD, 'approved')['decision'] == 'approved'
    with pytest.raises(RuntimeError):
        resolve(CALL, ADMIN, 'rejected')

    row = _row(schema)
    assert row[3] is True and row[4] == HEAD and row[5] is False
    assert len(telegram.to(OPERATOR_TG, 'одобрен')) == 1
    assert telegram.to(OPERATOR_TG, 'отклонён') == []


# ── Медленный Telegram не держит запрос ──────────────────────────────────────

class SlowTelegram(Telegram):
    """Как 30.11.2026: Telegram с прода отвечал по 20 с на сообщение (таймаут чтения)."""

    def __init__(self, delay):
        super().__init__()
        self.delay = delay

    def __call__(self, chat_id, text, parse_mode='HTML', reply_markup=None):
        import time
        time.sleep(self.delay)
        return super().__call__(chat_id, text, parse_mode=parse_mode, reply_markup=reply_markup)


def test_request_answers_before_slow_telegram_finishes(schema):
    """«Оспорить» висело до 2 минут и обрывалось 503: сообщения слались в самом запросе.
    Теперь заявка записана и ответ ушёл сразу, сообщения — фоновым пулом, по одному разу."""
    import time
    from call_evaluation import notify
    telegram = SlowTelegram(delay=0.7)
    client_factory = _client_factory(schema, ContextReader(schema), telegram, notify=notify)

    started = time.perf_counter()
    status = _dispute(client_factory)
    elapsed = time.perf_counter() - started

    assert status == 200
    assert elapsed < 0.6, elapsed            # три сообщения подряд — это 2,1 с
    assert _row(schema)[:2] == (True, OPERATOR)
    notify.drain(timeout=10)
    assert len(telegram.to(HEAD_TG, 'Запрос на переоценку')) == 1
    assert len(telegram.to(ADMIN_TG, 'Запрос на переоценку')) == 1
    assert len(telegram.to(SUPERVISOR_TG, 'Новая заявка оператора на переоценку')) == 1


def test_decision_returns_before_slow_telegram_finishes(schema):
    """Решение («Одобрить» в журнале и кнопкой в Telegram — общий пул бота) не ждёт отправку."""
    import time
    from call_evaluation import notify
    _pending(schema)
    telegram = SlowTelegram(delay=0.7)
    resolve = _resolve_function(schema, ContextReader(schema), telegram, notify=notify)

    started = time.perf_counter()
    result = resolve(CALL, HEAD, 'approved')
    elapsed = time.perf_counter() - started

    assert result['decision'] == 'approved'
    assert elapsed < 0.6, elapsed
    notify.drain(timeout=10)
    assert len(telegram.to(OPERATOR_TG, 'одобрен')) == 1
    assert len(telegram.to(SUPERVISOR_TG, 'Одобрен запрос на переоценку')) == 1
