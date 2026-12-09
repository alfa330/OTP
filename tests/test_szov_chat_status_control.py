# -*- coding: utf-8 -*-
"""Табло СЗоВ «Чат»: статус чат-менеджера меняют с табло, и он уходит в Syntony (09.12.2026).

Владелец: «в разделе табло сзов - чат, сделай так чтобы можно было управлять статусами чат
менеджера, то есть нужно использовать вебхуки которые мы кидаем синтони». Отправка — та же, что у
кнопки чат-менеджера в «Чатах Syntony» (syntony_inbox/status.py, POST /v1/operator-statuses), с
пометкой, кто поменял. Что проверяется:

* наложение (syntony_chats/szov.apply_pushed): принятый Syntony статус виден на табло сразу, до
  следующего забора статусов (раз в 3 минуты), — чип, счётчики плиток, вкладки «На смене» и «Не в
  системе»; то, что снимок уже знает, наложение не трогает;
* выборка из журнала (statuses.load_pushed) и сквозной путь на настоящем Postgres:
  SYNTONY_CHATS_TEST_PORT=55433 PGPASSWORD=… python -m pytest tests/test_szov_chat_status_control.py
* ручки szov_wallboard/routes.py — исполняются из файла на заглушках: кто может, кому, что уходит
  в отправку.

Люди, id и время выдуманы.
"""

import ast
import copy
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from syntony_chats import statuses, szov  # noqa: E402
from syntony_inbox import status as shift_status  # noqa: E402
from tests import source_cache  # noqa: E402

ROUTES = ROOT / 'szov_wallboard' / 'routes.py'
UTC = timezone.utc


def _snapshot():
    """Снимок табло 20.11 15:00 Алматы со статусами Syntony: Бекова онлайн, Ахметова на перерыве,
    Жумабаева ушла в 13:00, Ким не заходила вовсе."""
    return {
        'day': '2026-11-20', 'source': 'syntony', 'statuses': True,
        'now': {
            'operators_online': 1, 'operators_busy': None, 'operators_on_training': 0,
            'operators_on_break': 1, 'operators_on_holiday': 0, 'operators_other': 0,
            'operators_offline': 2, 'open_chats': None,
            'operators': [
                {'operator_id': 2, 'name': 'Бекова Динара', 'status': 'Онлайн', 'status_key': 'online',
                 'syntony_status': 'available', 'since': '2026-11-20 14:30:00', 'seconds': 1800,
                 'open_chats': None, 'chats': 4, 'first_reply_seconds': 60.0, 'inner_reply_seconds': 90.0},
                {'operator_id': 1, 'name': 'Ахметова Айгерим', 'status': 'Перерыв', 'status_key': 'break',
                 'syntony_status': 'break', 'since': '2026-11-20 14:55:00', 'seconds': 300,
                 'open_chats': None, 'chats': 1, 'first_reply_seconds': 120.0, 'inner_reply_seconds': None},
            ],
            'offline_operators': [
                {'operator_id': 3, 'name': 'Жумабаева Сауле', 'since': '2026-11-20 13:00:00'},
                {'operator_id': 4, 'name': 'Ким Алина', 'since': ''},
            ],
        },
        'today': {'operators_day': [
            {'name': 'Жумабаева Сауле', 'chats': 3, 'first_sum': 300.0, 'first_count': 2,
             'inner_sum': 0.0, 'inner_count': 0},
        ]},
    }


def at(text):
    """Момент по стенным часам Алматы → UTC, как его хранит журнал."""
    return datetime.strptime(text, '%Y-%m-%d %H:%M:%S').replace(tzinfo=szov.LOCAL_TZ).astimezone(UTC)


NOW = at('2026-11-20 15:02:00')


def _people(snapshot):
    return [(item['name'], item['status'], item['status_key'], item['since'])
            for item in snapshot['now']['operators']]


def _counts(snapshot):
    block = snapshot['now']
    return (block['operators_online'], block['operators_on_break'], block['operators_on_holiday'],
            block['operators_on_training'], block['operators_other'], block['operators_offline'])


# ── Наложение на снимок ──────────────────────────────────────────────────────────────────

def test_status_set_after_the_snapshot_shows_at_once_and_moves_the_counters():
    snapshot = _snapshot()
    original = copy.deepcopy(snapshot)
    shown = szov.apply_pushed(snapshot, {
        2: ('break', at('2026-11-20 15:01:00')),          # Бекову отправили на перерыв
        3: ('available', at('2026-11-20 15:01:30')),      # Жумабаевой начали смену
        1: ('offline', at('2026-11-20 15:00:10')),        # Ахметовой закончили смену
    }, now=NOW)
    # Сверху онлайн, ниже перерыв; подпись — та, что Syntony даёт статусу сегодня у других.
    assert _people(shown) == [
        ('Жумабаева Сауле', 'Онлайн', 'online', '2026-11-20 15:01:30'),
        ('Бекова Динара', 'Перерыв', 'break', '2026-11-20 15:01:00'),
    ]
    assert [item['seconds'] for item in shown['now']['operators']] == [30, 60]
    # Вернувшаяся — со своими чатами за сутки и временем ответа.
    back = shown['now']['operators'][0]
    assert (back['chats'], back['first_reply_seconds'], back['inner_reply_seconds']) == (3, 150.0, None)
    assert back['syntony_status'] == 'available' and back['open_chats'] is None
    # «Не в системе»: свежие выходы сверху, без момента — в конце.
    assert shown['now']['offline_operators'] == [
        {'operator_id': 1, 'name': 'Ахметова Айгерим', 'since': '2026-11-20 15:00:10'},
        {'operator_id': 4, 'name': 'Ким Алина', 'since': ''},
    ]
    assert _counts(shown) == (1, 1, 0, 0, 0, 2)
    # Снимок из кэша общий для всех зрителей — его не трогаем.
    assert snapshot == original


def test_what_the_snapshot_already_knows_is_left_alone():
    snapshot = _snapshot()
    # Перерыв Ахметовой Syntony уже отдала (с 14:55), онлайн Бековой — тоже (с 14:30, раньше
    # поставленного в iCORE в 14:00): снимок прав, и он возвращается как есть.
    pushed = {1: ('break', at('2026-11-20 14:55:00')), 2: ('break', at('2026-11-20 14:00:00')),
              3: ('available', at('2026-11-20 12:00:00')), 99: ('available', at('2026-11-20 15:01:00'))}
    assert szov.apply_pushed(snapshot, pushed, now=NOW) is snapshot
    assert szov.apply_pushed(snapshot, {}, now=NOW) is snapshot


def test_syntony_since_is_to_the_second_so_microseconds_do_not_win():
    snapshot = _snapshot()
    moment = at('2026-11-20 14:55:00') + timedelta(microseconds=400000)
    assert szov.apply_pushed(snapshot, {1: ('break', moment)}, now=NOW) is snapshot


def test_offline_person_set_offline_again_only_moves_the_moment():
    shown = szov.apply_pushed(_snapshot(), {4: ('offline', at('2026-11-20 15:01:00'))}, now=NOW)
    assert shown['now']['offline_operators'] == [
        {'operator_id': 4, 'name': 'Ким Алина', 'since': '2026-11-20 15:01:00'},
        {'operator_id': 3, 'name': 'Жумабаева Сауле', 'since': '2026-11-20 13:00:00'},
    ]
    assert _counts(shown) == (1, 1, 0, 0, 0, 2)


def test_closing_chats_and_other_statuses_get_their_own_words_and_buckets():
    shown = szov.apply_pushed(_snapshot(), {
        2: ('busy', at('2026-11-20 15:01:00')),
        3: ('technical', at('2026-11-20 15:01:00')),
        4: ('training', at('2026-11-20 15:01:00')),
    }, now=NOW)
    assert _people(shown) == [
        ('Ахметова Айгерим', 'Перерыв', 'break', '2026-11-20 14:55:00'),
        ('Бекова Динара', 'Закрытие чатов', 'holiday', '2026-11-20 15:01:00'),
        ('Ким Алина', 'Тренинг', 'training', '2026-11-20 15:01:00'),
        ('Жумабаева Сауле', 'Техническая причина', 'tech', '2026-11-20 15:01:00'),
    ]
    assert _counts(shown) == (0, 1, 1, 1, 1, 0)


def test_without_live_statuses_nothing_is_laid_over():
    pushed = {2: ('break', at('2026-11-20 15:01:00'))}
    by_replies = dict(_snapshot(), statuses=False)
    assert szov.apply_pushed(by_replies, pushed, now=NOW) is by_replies
    chat2desk = dict(_snapshot(), source='chat2desk')
    assert szov.apply_pushed(chat2desk, pushed, now=NOW) is chat2desk


def test_label_for_a_key_without_an_interval_at_hand():
    assert statuses.label_for('busy') == 'Закрытие чатов'
    assert statuses.label_for('break') == 'Перерыв'
    assert statuses.label_for('новый') == 'новый'


# ── Журнал и сквозной путь на Postgres ───────────────────────────────────────────────────

PORT = os.environ.get('SYNTONY_CHATS_TEST_PORT')
pg = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (SYNTONY_CHATS_TEST_PORT)')
if PORT:
    from test_szov_chat_syntony_postgres import db  # noqa: E402,F401


def _event(db, user_id, key, moment, result, *, sent=True):
    with db._get_cursor() as cur:
        cur.execute('INSERT INTO syntony_status_events (user_id, status, at, source, sent_at, result) '
                    "VALUES (%s, %s, %s, 'wallboard', %s, %s)",
                    (user_id, key, moment, moment if sent else None, result))


@pg
def test_journal_gives_the_last_status_syntony_applied(db):
    base = at('2026-11-20 15:00:00')
    _event(db, 1, 'break', base, 'applied')
    _event(db, 1, 'available', base + timedelta(minutes=1), 'applied')      # новее — он
    _event(db, 2, 'busy', base, 'applied')
    _event(db, 2, 'break', base + timedelta(minutes=1), 'network', sent=False)  # ещё не дошёл
    _event(db, 2, 'busy', base + timedelta(minutes=2), 'unchanged')          # у Syntony уже был
    _event(db, 3, 'available', base, 'operator_not_linked')                  # не применён
    _event(db, 4, 'available', base - timedelta(hours=1), 'applied')         # старше окна
    with db._get_cursor() as cur:
        pushed = statuses.load_pushed(cur, [1, 2, 3, 4, 5], base - timedelta(minutes=15))
        assert statuses.load_pushed(cur, [], base) == {}
    assert pushed == {1: ('available', base + timedelta(minutes=1)), 2: ('busy', base)}


@pg
def test_status_set_on_the_wallboard_is_on_it_before_the_next_pull(db):
    """Сквозной путь: снимок из базы со статусами Syntony → СВ ставит Бековой перерыв, Syntony
    применила → табло показывает перерыв; сторож перечитал интервал — снимок прав сам."""
    from test_syntony_chat_billing import KEY_ENV, _ctx, _interval, _seed, _seed_statuses
    from test_syntony_chat_billing import NOW as DAY_NOW
    from test_syntony_status_push import CONFIG, Post, Reply

    _seed(db)
    _seed_statuses(db)
    with mock.patch.dict(os.environ, KEY_ENV):
        snapshot = szov.wallboard_snapshot(db, _ctx(), now=DAY_NOW)
    assert [(item['operator_id'], item['status']) for item in snapshot['now']['operators']] == [
        (2, 'Онлайн'), (1, 'Перерыв')]
    moment = DAY_NOW + timedelta(seconds=30)
    post = Post(Reply(200, {'results': [{'partnerUserId': '2', 'result': 'applied'}]}))
    row, _outcome = shift_status.set_status(db, 2, 'break', source=shift_status.SOURCE_WALLBOARD,
                                            actor_id=55, config=CONFIG, now=moment, post=post)
    assert row['result'] == 'applied'
    later = DAY_NOW + timedelta(minutes=1)
    with db._get_cursor() as cur:
        pushed = statuses.load_pushed(cur, [1, 2, 3], later - statuses.PUSHED_FRESH)
    shown = szov.apply_pushed(snapshot, pushed, now=later)
    assert [(item['operator_id'], item['status'], item['since']) for item in shown['now']['operators']] == [
        (1, 'Перерыв', '2026-11-20 14:55:00'), (2, 'Перерыв', '2026-11-20 15:00:30')]
    assert (shown['now']['operators_online'], shown['now']['operators_on_break']) == (0, 2)
    # Сторож перечитал: у Syntony перерыв Бековой с того же момента — снимок уже прав.
    with db._get_cursor() as cur:
        cur.execute("UPDATE syntony_operator_statuses SET ended_at = %s WHERE id = 'st-1'", (moment,))
        statuses.upsert(cur, statuses.interval_row(
            _interval(9, 2, 'break', '2026-11-20T10:00:30Z'), later))
    with mock.patch.dict(os.environ, KEY_ENV):
        fresh = szov.wallboard_snapshot(db, _ctx(), now=later)
    assert szov.apply_pushed(fresh, pushed, now=later) is fresh


# ── Ручки табло на заглушках ─────────────────────────────────────────────────────────────

ROSTER = [{'id': 2, 'name': 'Бекова Динара', 'status': 'working'},
          {'id': 3, 'name': 'Жумабаева Сауле', 'status': 'working'},
          {'id': 7, 'name': 'Уволенная', 'status': 'fired'}]


def _nested(names, namespace):
    """Функции строителя szov_wallboard/routes.py — без декораторов, в своём пространстве имён."""
    body = []
    for name in names:
        node = source_cache.function_copy(ROUTES, name)
        node.decorator_list = []
        body.append(node)
    module = ast.Module(body=body, type_ignores=[])
    ast.fix_missing_locations(module)
    exec(compile(module, str(ROUTES), 'exec'), namespace)
    return namespace


class _Shift:
    """Модуль статусов без базы и без Syntony: справочник, подписи и тексты — настоящие."""

    def __init__(self, result='applied', enabled=True):
        self.calls, self.result, self.enabled = [], result, enabled
        for name in ('STATUSES', 'OFFLINE', 'OFFLINE_LABEL', 'SOURCE_WALLBOARD', 'Outcome',
                     'clean_status', 'view', 'problem'):
            setattr(self, name, getattr(shift_status, name))

    def is_enabled(self):
        return self.enabled

    def set_status(self, db, user_id, key, *, source, actor_id):
        self.calls.append((user_id, key, source, actor_id))
        final = self.result in shift_status.FINAL_RESULTS
        row = {'id': 1, 'user_id': user_id, 'status': key, 'at': NOW, 'source': source,
               'sent_at': NOW if final else None, 'result': self.result, 'attempts': 1}
        outcome = (shift_status.Outcome(results=[self.result]) if final
                   else shift_status.Outcome(retry_after=60, code=self.result))
        return row, outcome


def _routes(*, body=None, refusal=None, syntony=True, shift=None, configured=True, snapshot=None,
            pushed=None):
    shift = shift or _Shift()
    request = SimpleNamespace(method='POST', get_json=lambda silent=True: body)
    ns = {
        'request': request, 'jsonify': lambda payload: payload, 'logging': logging, 'db': object(),
        'datetime': datetime, 'timezone': timezone,
        '_build_cors_preflight_response': lambda: ('preflight', 200),
        '_szov_wallboard_guard': lambda: (55, refusal),
        '_szov_chat_syntony_source': lambda: syntony,
        '_chat2desk_authorization_header': lambda: None,
        '_szov_chat_wallboard_snapshot': lambda: snapshot,
        'monolith_namespace': {'_szov_syntony_context': lambda: SimpleNamespace(roster=ROSTER)},
        'shift_status': shift,
        'syntony_window_client': SimpleNamespace(is_configured=lambda: configured),
        'syntony_szov': szov,
        'syntony_statuses': SimpleNamespace(
            PUSHED_FRESH=statuses.PUSHED_FRESH,
            load_pushed=lambda cursor, ids, since: dict(pushed or {})),
    }
    _nested(['_szov_chat_status_control', '_szov_chat_status_roster_ids', '_szov_chat_with_pushed_statuses',
             'api_szov_wallboard_chat_status', 'api_szov_wallboard_chat_snapshot'], ns)
    return ns, shift


class _Cursor:
    def __enter__(self):
        return object()

    def __exit__(self, *exc):
        return False


def test_supervisor_sets_a_status_and_it_goes_to_syntony_with_who_did_it():
    ns, shift = _routes(body={'operator_id': '2', 'status': 'Break'})
    reply = ns['api_szov_wallboard_chat_status']()
    assert shift.calls == [(2, 'break', 'wallboard', 55)]
    assert reply['status'] == 'success' and reply['problem'] == ''
    assert reply['current']['key'] == 'break' and reply['current']['label'] == 'Перерыв'


def test_end_of_shift_is_offline_and_not_linked_is_said_in_words():
    ns, shift = _routes(body={'operator_id': 3, 'status': 'offline'}, shift=_Shift('operator_not_linked'))
    reply = ns['api_szov_wallboard_chat_status']()
    assert shift.calls == [(3, 'offline', 'wallboard', 55)]
    assert reply['problem'] == ('Syntony не связала учётку этого чат-менеджера с сотрудником Syntony '
                                '— статус там не сменился')


@pytest.mark.parametrize('body, code', [
    ({'operator_id': 2, 'status': 'lunch'}, 400),        # такого статуса нет
    ({'operator_id': 'x', 'status': 'break'}, 400),      # не id
    ({'status': 'break'}, 400),
    ({'operator_id': 99, 'status': 'break'}, 404),       # не чатник СЗоВ на табло
    ({'operator_id': 7, 'status': 'break'}, 404),        # уволенная
    (['не', 'словарь'], 400),
])
def test_only_known_statuses_and_only_szov_chat_managers(body, code):
    ns, shift = _routes(body=body)
    reply = ns['api_szov_wallboard_chat_status']()
    assert reply[1] == code and shift.calls == []


def test_who_cannot_see_the_wallboard_cannot_set_statuses():
    ns, shift = _routes(body={'operator_id': 2, 'status': 'break'}, refusal=({'error': 'forbidden'}, 403))
    assert ns['api_szov_wallboard_chat_status']() == ({'error': 'forbidden'}, 403)
    assert shift.calls == []


@pytest.mark.parametrize('kwargs, code', [
    ({'syntony': False}, 409),                     # табло откатили на Chat2Desk
    ({'shift': _Shift(enabled=False)}, 503),       # отправка статусов выключена
    ({'configured': False}, 503),                  # нет ключа окна Syntony
])
def test_nothing_is_sent_when_syntony_cannot_take_it(kwargs, code):
    ns, shift = _routes(body={'operator_id': 2, 'status': 'break'}, **kwargs)
    reply = ns['api_szov_wallboard_chat_status']()
    assert reply[1] == code and shift.calls == []


def test_snapshot_carries_the_menu_and_the_fresh_status():
    db = SimpleNamespace(_get_cursor=_Cursor)
    ns, _shift = _routes(snapshot=_snapshot(), pushed={2: ('break', at('2026-11-20 15:01:00'))})
    ns['db'] = db
    ns['request'] = SimpleNamespace(method='GET')
    reply = ns['api_szov_wallboard_chat_snapshot']()
    assert [item['key'] for item in reply['status_control']['statuses']] == [
        'available', 'busy', 'break', 'training', 'technical', 'offline_work']
    assert (reply['status_control']['offline'], reply['status_control']['offline_label']) == ('offline', 'Не в сети')
    assert _counts(reply)[:2] == (0, 2)


def test_without_live_statuses_or_without_the_key_there_is_no_menu():
    db = SimpleNamespace(_get_cursor=_Cursor)
    for snapshot, configured in ((dict(_snapshot(), statuses=False), True), (_snapshot(), False)):
        ns, _shift = _routes(snapshot=snapshot, configured=configured)
        ns['db'], ns['request'] = db, SimpleNamespace(method='GET')
        assert 'status_control' not in ns['api_szov_wallboard_chat_snapshot']()


def test_a_broken_journal_does_not_take_the_wallboard_down():
    def broken():
        raise RuntimeError('нет базы')

    ns, _shift = _routes(snapshot=_snapshot())
    ns['db'], ns['request'] = SimpleNamespace(_get_cursor=broken), SimpleNamespace(method='GET')
    reply = ns['api_szov_wallboard_chat_snapshot']()
    assert _counts(reply) == _counts(_snapshot()) and 'status_control' in reply
