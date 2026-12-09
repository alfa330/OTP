# -*- coding: utf-8 -*-
"""Статус чат-менеджера из iCORE в Syntony (syntony_inbox/status.py, владелец 08.12.2026).

Разбор ответов POST /v1/operator-statuses — без сети (подставной post); журнал и очередь — на
настоящем Postgres (как test_syntony_inbox_postgres.py):

    SYNTONY_CHATS_TEST_PORT=55433 PGPASSWORD=… python -m pytest tests/test_syntony_status_push.py
"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from syntony_inbox import status  # noqa: E402
from syntony_window.client import Config  # noqa: E402
from test_szov_chat_syntony_postgres import PORT, db  # noqa: E402,F401

CONFIG = Config(url='https://app.syntony.kz/v1/iframe', key='sk_live_test')
NOW = datetime(2026, 12, 8, 9, 15, tzinfo=timezone.utc)


class Reply:
    def __init__(self, status_code, payload=None, headers=None, text=None):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}
        self.content = (text or '{}').encode()

    def json(self):
        if self._payload is None:
            raise ValueError('не JSON')
        return self._payload


class Post:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, url, json=None, headers=None, timeout=None, allow_redirects=None):
        self.calls.append({'url': url, 'json': json, 'headers': headers, 'redirects': allow_redirects})
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def test_the_status_set_is_syntonys_and_the_address_is_next_to_the_window():
    assert [item['key'] for item in status.STATUSES] == [
        'available', 'busy', 'break', 'training', 'technical', 'offline_work']
    assert status.label_of('busy') == 'Закрытие чатов' and status.label_of('offline') == 'Не в сети'
    assert status.clean_status(' Break ') == 'break'
    assert status.clean_status('offline') == 'offline'
    assert status.clean_status('lunch') is None
    assert status.status_url(CONFIG) == 'https://app.syntony.kz/v1/operator-statuses'


def test_push_sends_the_window_key_and_reads_results_in_order():
    post = Post(Reply(200, {'results': [{'partnerUserId': '9', 'result': 'applied'},
                                        {'partnerUserId': '9', 'result': 'operator_not_linked'}]}))
    outcome = status.push(CONFIG, [{'partnerUserId': '9', 'status': 'busy', 'at': '2026-12-08T09:15:00Z'},
                                   {'partnerUserId': '9', 'status': 'offline', 'at': '2026-12-08T09:16:00Z'}],
                          post=post)
    assert outcome.results == ['applied', 'operator_not_linked']
    call = post.calls[0]
    assert call['url'] == 'https://app.syntony.kz/v1/operator-statuses'
    assert call['headers']['Authorization'] == 'Bearer sk_live_test'
    assert call['redirects'] is False, 'ключ не должен уйти по редиректу'
    assert call['json']['statuses'][0] == {'partnerUserId': '9', 'status': 'busy', 'at': '2026-12-08T09:15:00Z'}


@pytest.mark.parametrize('reply, retry, final', [
    (Reply(429, {'error': 'rate_limited'}, {'Retry-After': '17'}), 17, None),
    (Reply(503, {'error': 'operator_status_unavailable'}), status.RETRY_SECONDS, None),
    (Reply(403, {'error': 'insufficient_scope'}), status.SCOPE_RETRY_SECONDS, None),
    (Reply(400, {'error': 'invalid_request'}), None, 'invalid_request'),
    (Reply(502, None, text='<html>'), status.RETRY_SECONDS, None),
    (Reply(200, {'results': []}), status.RETRY_SECONDS, None),          # итогов не столько, сколько записей
    (requests.ConnectionError('нет сети'), status.RETRY_SECONDS, None),
])
def test_push_failures_say_when_to_retry_or_stop(reply, retry, final):
    outcome = status.push(CONFIG, [{'partnerUserId': '9', 'status': 'break', 'at': '2026-12-08T09:15:00Z'}],
                          post=Post(reply))
    assert outcome.results is None
    assert outcome.retry_after == retry and outcome.final == final


# ── Журнал и очередь на Postgres ────────────────────────────────────────────

pg = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (SYNTONY_CHATS_TEST_PORT)')


def _rows(db):
    with db._get_cursor() as cur:
        cur.execute('SELECT user_id, status, source, sent_at IS NOT NULL, result, attempts, next_attempt_at '
                    'FROM syntony_status_events ORDER BY id')
        return cur.fetchall()


@pg
def test_set_status_records_sends_at_once_and_shows_the_result(db):
    post = Post(Reply(200, {'results': [{'partnerUserId': '7', 'result': 'applied'}]}))
    row, outcome = status.set_status(db, 7, 'busy', config=CONFIG, now=NOW, post=post)
    assert outcome.results == ['applied']
    assert row['status'] == 'busy' and row['result'] == 'applied' and row['sent_at'] is not None
    assert post.calls[0]['json']['statuses'] == [{'partnerUserId': '7', 'status': 'busy', 'at': '2026-12-08T09:15:00Z'}]
    view = status.view(row, NOW + timedelta(minutes=12))
    assert view == {'key': 'busy', 'label': 'Закрытие чатов', 'tone': 'closing', 'since': '2026-12-08T14:15:00',
                    'elapsedSeconds': 720, 'result': 'applied', 'delivered': True}


@pg
def test_what_did_not_go_through_waits_and_the_worker_delivers_it(db):
    post = Post(Reply(503, {'error': 'operator_status_unavailable'}))
    row, outcome = status.set_status(db, 7, 'break', config=CONFIG, now=NOW, post=post)
    assert outcome.retry_after == status.RETRY_SECONDS and row['sent_at'] is None
    # До срока повтора поток её не берёт.
    assert status.deliver(db, config=CONFIG, now=NOW + timedelta(seconds=30), post=Post()) == 0
    later = Post(Reply(200, {'results': [{'partnerUserId': '7', 'result': 'applied'}]}))
    assert status.deliver(db, config=CONFIG, now=NOW + timedelta(seconds=61), post=later) == 1
    # В Syntony уходит момент смены статуса, а не момент доставки.
    assert later.calls[0]['json']['statuses'][0]['at'] == '2026-12-08T09:15:00Z'
    assert _rows(db) == [(7, 'break', 'user', True, 'applied', 2, None)]


@pg
def test_a_final_refusal_stops_and_a_day_old_status_is_given_up(db):
    status.set_status(db, 7, 'training', config=CONFIG, now=NOW, post=Post(Reply(400, {'error': 'invalid_request'})))
    status.set_status(db, 8, 'available', config=CONFIG, now=NOW,
                      post=Post(requests.Timeout('долго')))
    assert status.deliver(db, config=CONFIG, now=NOW + timedelta(hours=25), post=Post()) == 0
    rows = _rows(db)
    assert rows[0][1:5] == ('training', 'user', True, 'invalid_request')
    assert rows[1][1:5] == ('available', 'user', True, 'expired')


@pg
def test_logout_sets_offline_only_after_a_status_from_icore(db, monkeypatch):
    monkeypatch.setenv(status.ENV_USERS, '7')                       # 7 — статус ведёт iCORE
    assert status.on_logout(db, 7, now=NOW) is None                 # статусов из iCORE не было
    status.set_status(db, 7, 'available', config=CONFIG, now=NOW,
                      post=Post(Reply(200, {'results': [{'partnerUserId': '7', 'result': 'applied'}]})))
    row = status.on_logout(db, 7, now=NOW + timedelta(hours=8))
    assert row['status'] == 'offline' and row['source'] == 'logout' and row['sent_at'] is None
    assert status.on_logout(db, 7, now=NOW + timedelta(hours=9)) is None   # уже «Не в сети»
    with db._get_cursor() as cur:
        assert status.current(cur, 7)['status'] == 'offline'
    post = Post(Reply(200, {'results': [{'partnerUserId': '7', 'result': 'applied'}]}))
    assert status.deliver(db, config=CONFIG, now=NOW + timedelta(hours=8, seconds=5), post=post) == 1
    assert post.calls[0]['json']['statuses'] == [
        {'partnerUserId': '7', 'status': 'offline', 'at': '2026-12-08T17:15:00Z'}]


@pg
def test_status_set_from_the_wallboard_keeps_who_and_does_not_arm_the_logout(db, monkeypatch):
    """Табло СЗоВ «Чат» (09.12.2026): СВ ставит статус чат-менеджеру — та же отправка, кто поменял
    — в actor_id. Смену этого чат-менеджера iCORE не ведёт (нет кнопки), и его выход из iCORE
    Syntony не трогает: «Не в сети» он поставит себе в самой Syntony."""
    monkeypatch.setenv(status.ENV_USERS, '7')                       # кнопка — только у 7
    post = Post(Reply(200, {'results': [{'partnerUserId': '8', 'result': 'applied'}]}))
    row, outcome = status.set_status(db, 8, 'break', source=status.SOURCE_WALLBOARD, actor_id=55,
                                     config=CONFIG, now=NOW, post=post)
    assert outcome.results == ['applied'] and row['result'] == 'applied'
    assert post.calls[0]['json']['statuses'] == [{'partnerUserId': '8', 'status': 'break', 'at': '2026-12-08T09:15:00Z'}]
    with db._get_cursor() as cur:
        cur.execute('SELECT user_id, status, source, actor_id FROM syntony_status_events ORDER BY id')
        assert cur.fetchall() == [(8, 'break', 'wallboard', 55)]
    assert status.on_logout(db, 8, now=NOW + timedelta(hours=1)) is None
    # Свой статус человек ставит без actor_id — колонка пустая.
    status.set_status(db, 7, 'available', config=CONFIG, now=NOW,
                      post=Post(Reply(200, {'results': [{'partnerUserId': '7', 'result': 'applied'}]})))
    with db._get_cursor() as cur:
        cur.execute('SELECT actor_id FROM syntony_status_events WHERE user_id = 7')
        assert cur.fetchall() == [(None,)]
    # Чат-менеджеру с кнопкой СВ тоже может поставить статус — и его выход тогда «Не в сети».
    status.set_status(db, 7, 'training', source=status.SOURCE_WALLBOARD, actor_id=55, config=CONFIG,
                      now=NOW + timedelta(minutes=5),
                      post=Post(Reply(200, {'results': [{'partnerUserId': '7', 'result': 'applied'}]})))
    assert status.on_logout(db, 7, now=NOW + timedelta(hours=2))['status'] == 'offline'


def test_problem_says_whose_account_is_not_linked():
    linked_no = {'status': 'busy', 'sent_at': NOW, 'result': 'operator_not_linked'}
    assert status.problem(linked_no, None) == (
        'Syntony не связала вашу учётку с сотрудником Syntony — статус там не сменился')
    assert status.problem(linked_no, None, whose='учётку этого чат-менеджера') == (
        'Syntony не связала учётку этого чат-менеджера с сотрудником Syntony — статус там не сменился')
    assert status.problem({'status': 'busy', 'sent_at': NOW, 'result': 'applied'}, None) == ''
    assert status.problem({'status': 'busy', 'sent_at': NOW, 'result': 'unchanged'}, None) == ''
    waiting = {'status': 'busy', 'sent_at': None, 'result': 'network'}
    assert 'отправим' in status.problem(waiting, status.Outcome(retry_after=60))
    assert 'нет ключа' in status.problem(waiting, None)
