# -*- coding: utf-8 -*-
"""Статус Syntony у верификаторов ОП (владелец 10.12.2026): «верификаторам добавить кнопку статуса
синтони вебхуком как у чат менеджеров» и «обновить табло оп чат, добавить контрол смен как и у чат
менеджеров».

Что закреплено:
  * кнопка статуса «Чатов Syntony» — верификаторам (группа модели op_verificator на сегодня) без пилота
    своего экрана: ручка /api/syntony/inbox/status их пускает, остальные ручки экрана — нет, QR и
    телефон — те же замки; «Занят» у них — «Занят», а не «Закрытие чатов» чатников СЗоВ; выход из
    iCORE — «Не в сети», как у чат-менеджера с кнопкой;
  * «Табло ОП → Чат»: при статусах Syntony у человека — меню статуса (status_control), выбор —
    POST /api/op_wallboard/chat_status, уходит тем же путём (source='wallboard', actor_id — кто),
    только верификаторам состава стены и только работающим; принятое Syntony видно на стене сразу
    (verifiers.apply_pushed), пока сторож его не перечитал;
  * «верификатор» у кнопки — то же правило, что состав стены (членство с самым поздним началом).

Postgres-часть: SYNTONY_CHATS_TEST_PORT=55433 PGPASSWORD=verify python -m pytest tests/test_op_chat_status_control.py
Люди выдуманы.
"""
import contextlib
import logging
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import pytest
from flask import Flask

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from op_wallboard import chat as C, routes as op_routes  # noqa: E402
from syntony_chats import szov as S, verifiers as V  # noqa: E402
from syntony_inbox import routes as inbox_routes, rules as inbox_rules, status  # noqa: E402
from syntony_window import access as window_access  # noqa: E402
from syntony_window.client import Config  # noqa: E402
from tests import source_cache  # noqa: E402
from tests import test_op_chat_syntony as base  # noqa: E402
from test_szov_chat_syntony_postgres import PORT, db  # noqa: E402,F401

ALMATY = ZoneInfo('Asia/Almaty')
VER_A, VER_B, VER_C, OTHER = base.VER_A, base.VER_B, base.VER_C, base.OTHER
NOW_UTC = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)      # 15:00 по Алматы
NOW_LOCAL = datetime(2026, 12, 10, 15, 0)
VERIFIER_MENU = ['Активный', 'Занят', 'Перерыв', 'Тренинг', 'Тех. причина', 'Офлайн работа']
CHAT_MANAGER_MENU = ['Активный', 'Закрытие чатов', 'Перерыв', 'Тренинг', 'Тех. причина', 'Офлайн работа']


def stamp(moment):
    return moment.strftime('%Y-%m-%dT%H:%M:%S')


# ── Подписи и справочник (status.py) ─────────────────────────────────────────────────────

def test_verifier_menu_renames_only_busy_and_keeps_the_catalogue():
    assert status.VERIFIER_GROUP_MODEL == C.VERIFIER_GROUP_MODEL, 'кнопка и стена — один состав'
    assert [item['label'] for item in status.menu(status.VERIFIER_LABELS)] == VERIFIER_MENU
    assert [item['label'] for item in status.menu()] == CHAT_MANAGER_MENU
    assert [item['key'] for item in status.menu(status.VERIFIER_LABELS)] == [item['key'] for item in status.STATUSES]
    items = status.menu(status.VERIFIER_LABELS)
    items[1]['label'] = 'испорчено'
    assert status.STATUSES[1]['label'] == 'Закрытие чатов', 'меню — копии справочника'
    assert status.label_of('busy', status.VERIFIER_LABELS) == 'Занят'
    assert status.label_of('offline', status.VERIFIER_LABELS) == 'Не в сети'
    row = {'status': 'busy', 'at': NOW_UTC, 'sent_at': NOW_UTC, 'result': 'applied'}
    assert status.view(row, NOW_UTC, labels=status.VERIFIER_LABELS)['label'] == 'Занят'
    assert status.view(row, NOW_UTC)['label'] == 'Закрытие чатов'


def test_logout_needs_the_button_or_a_verifier_before_touching_the_base():
    class NoDb:
        def _get_cursor(self):
            raise AssertionError('база не нужна: кнопки нет — выход Syntony не трогает')
    assert status.on_logout(NoDb(), 7001) is None
    assert status.on_logout(NoDb(), 7001, verifier=False) is None
    assert status.on_logout(NoDb(), None, verifier=True) is None


# ── Наложение поставленного в iCORE на снимок стены (verifiers.apply_pushed) ──────────────

def _person(user_id, name, key, label, style, weight, since=None, entry=None):
    return {'id': user_id, 'user_id': user_id, 'name': name, 'status_label': label, 'status_key': style,
            'status_weight': weight, 'status_seconds': int((NOW_LOCAL - since).total_seconds()) if since else None,
            'status_at': stamp(since) if since else '', 'entry_at': stamp(entry) if entry else None,
            'syntony_status': key, 'chats': 0}


def _wall(rows, source='syntony', statuses_source='syntony'):
    counts = V._breakdown((row['syntony_status'], row['status_label']) for row in rows)
    return {'source': source, 'statuses_source': statuses_source, 'captured_at': stamp(NOW_LOCAL),
            'now': {'operators': rows, 'chats_in_work': 3, 'verifiers_online': counts['online'],
                    'verifiers_on_break': counts['on_break'], 'verifiers_offline': counts['offline'],
                    'verifiers_other': counts['other']}}


def _people():
    return [
        _person(VER_A, 'Әсем', 'available', 'Онлайн', 'free', 20, since=datetime(2026, 12, 10, 12, 0),
                entry=datetime(2026, 12, 10, 12, 0)),
        _person(VER_B, 'Нұрлан', 'break', 'Перерыв', 'break', 30, since=datetime(2026, 12, 10, 14, 50),
                entry=datetime(2026, 12, 10, 9, 0)),
        _person(VER_C, 'Дилбар', None, 'Не в системе', 'unknown', 90),
    ]


def _local_aware(hh, mm, ss=0, micro=0):
    return datetime(2026, 12, 10, hh, mm, ss, micro, tzinfo=ALMATY)


def test_a_newer_status_from_icore_shows_at_once_with_tiles_and_order():
    people = _people()
    people[0]['status_label'] = 'На линии'        # так Syntony подписала «available» сегодня
    wall = _wall(people)
    shown = V.apply_pushed(wall, {VER_C: ('available', _local_aware(14, 58)),
                                  VER_B: ('available', _local_aware(14, 40))}, now=NOW_LOCAL)
    rows = {row['id']: row for row in shown['now']['operators']}
    c = rows[VER_C]
    # Подпись — та, что Syntony даёт статусу сегодня у других, а не слово меню («Активный»).
    assert (c['status_label'], c['status_key'], c['status_weight'], c['syntony_status']) == ('На линии', 'free', 20, 'available')
    assert (c['status_at'], c['status_seconds']) == ('2026-12-10T14:58:00', 120)
    assert c['entry_at'] == '2026-12-10T14:58:00', 'смену начали с табло — это её вход'
    # У Б статус в снимке новее отправленного — снимок прав.
    assert rows[VER_B]['syntony_status'] == 'break' and rows[VER_B]['status_at'] == '2026-12-10T14:50:00'
    assert [row['id'] for row in shown['now']['operators']] == [VER_C, VER_A, VER_B]   # онлайн по алфавиту
    # Без подписи у других — подпись Syntony по умолчанию.
    alone = V.apply_pushed(_wall(_people()[1:]), {VER_C: ('available', _local_aware(14, 58))}, now=NOW_LOCAL)
    assert alone['now']['operators'][0]['status_label'] == 'Онлайн'
    now = shown['now']
    assert (now['verifiers_online'], now['verifiers_on_break'], now['verifiers_offline'], now['verifiers_other']) == (2, 1, 0, [])
    assert now['chats_in_work'] == 3, 'остальное в блоке «сейчас» не трогается'
    # Снимок из кэша общий — он не меняется.
    assert wall['now']['operators'][2]['syntony_status'] is None and wall['now']['verifiers_online'] == 1


def test_finish_shift_and_other_statuses_from_icore():
    shown = V.apply_pushed(_wall(_people()), {VER_A: ('offline', _local_aware(14, 59)),
                                              VER_C: ('busy', _local_aware(14, 30))}, now=NOW_LOCAL)
    rows = {row['id']: row for row in shown['now']['operators']}
    a = rows[VER_A]
    assert (a['status_label'], a['status_key'], a['syntony_status'], a['status_seconds']) == ('Не в системе', 'offline', None, 60)
    assert a['entry_at'] == '2026-12-10T12:00:00', 'вход смены остаётся'
    c = rows[VER_C]
    assert (c['status_label'], c['status_key'], c['status_weight'], c['syntony_status']) == ('Занят', 'busy', 40, 'busy')
    now = shown['now']
    assert (now['verifiers_online'], now['verifiers_on_break'], now['verifiers_offline']) == (0, 1, 1)
    assert now['verifiers_other'] == [{'key': 'busy', 'label': 'Занят', 'count': 1}]


def test_nothing_to_lay_over_returns_the_same_snapshot():
    wall = _wall(_people())
    assert V.apply_pushed(wall, {}, now=NOW_LOCAL) is wall
    assert V.apply_pushed(wall, {OTHER: ('break', _local_aware(14, 59))}, now=NOW_LOCAL) is wall
    # Тот же момент, что знает снимок (Syntony помнит его с точностью до секунды), — снимок прав.
    assert V.apply_pushed(wall, {VER_B: ('training', _local_aware(14, 50, 0, 400000))}, now=NOW_LOCAL) is wall
    assert V.apply_pushed(wall, {VER_A: ('break', _local_aware(11, 0))}, now=NOW_LOCAL) is wall
    replies = _wall(_people(), statuses_source='replies')
    assert V.apply_pushed(replies, {VER_C: ('available', _local_aware(14, 58))}, now=NOW_LOCAL) is replies
    wazzup = _wall(_people(), source='wazzup')
    assert V.apply_pushed(wazzup, {VER_C: ('available', _local_aware(14, 58))}, now=NOW_LOCAL) is wazzup


def test_rows_carry_the_open_syntony_key():
    rows = [{'id': VER_A}, {'id': VER_B}, {'id': VER_C}]
    V.mark_syntony_status(rows, {VER_A: {'open': True, 'syntony_key': 'available'},
                                 VER_B: {'open': False, 'status_key': V.OFFLINE_KEY}})
    assert [row['syntony_status'] for row in rows] == ['available', None, None]


def test_breakdown_is_the_same_by_live_statuses_and_by_rows():
    live = {VER_A: {'open': True, 'syntony_key': 'available', 'label': 'Онлайн'},
            VER_B: {'open': True, 'syntony_key': 'training', 'label': 'Тренинг'},
            VER_C: {'open': False}}
    by_live = V.status_breakdown(live, [VER_A, VER_B, VER_C])
    assert by_live == {'online': 1, 'on_break': 0, 'offline': 1,
                       'other': [{'key': 'training', 'label': 'Тренинг', 'count': 1}]}
    assert V._breakdown([('available', 'Онлайн'), ('training', 'Тренинг'), (None, 'Не в системе')]) == by_live


# ── Стена «Чат»: снимок с меню и ручка статуса ───────────────────────────────────────────

class FakePush:
    """Модуль статусов без базы и без Syntony: справочник, подписи и слова — настоящие (status.py),
    итог Syntony задаёт тест (reply)."""

    def __init__(self):
        self.OFFLINE, self.OFFLINE_LABEL = status.OFFLINE, status.OFFLINE_LABEL
        self.VERIFIER_LABELS, self.SOURCE_WALLBOARD = status.VERIFIER_LABELS, status.SOURCE_WALLBOARD
        self.menu, self.view, self.problem, self.clean_status = status.menu, status.view, status.problem, status.clean_status
        self.enabled, self.reply, self.calls = True, 'applied', []

    def is_enabled(self):
        return self.enabled

    def set_status(self, db, user_id, key, *, source, actor_id):
        self.calls.append((user_id, key, source, actor_id))
        final = self.reply in status.FINAL_RESULTS
        row = {'id': len(self.calls), 'user_id': user_id, 'status': key, 'at': NOW_UTC, 'source': source,
               'sent_at': NOW_UTC if final else None, 'result': self.reply, 'attempts': 1}
        outcome = status.Outcome(results=[self.reply]) if final else status.Outcome(retry_after=60, code=self.reply)
        return row, outcome


@pytest.fixture()
def wall(monkeypatch):
    now = datetime.now(ALMATY).replace(tzinfo=None, hour=12, minute=0, second=0, microsecond=0)
    monkeypatch.setattr(S, '_puller_on', lambda *args, **kwargs: False)
    monkeypatch.setattr(op_routes, 'datetime', base._clock_at(now))
    minutes = lambda value: now - timedelta(minutes=value)
    mark = base._aware(now - timedelta(minutes=1))
    box = {
        'now': now, 'allowed': True, 'covers': True, 'configured': True, 'pushed': {}, 'asked': [],
        'working': {VER_A: True, VER_B: True, VER_C: True},
        'status_state': {'since': (mark, mark), 'from': base._aware(now - timedelta(days=5))},
        'intervals': [
            base.interval('available', now - timedelta(hours=2), partner=[str(VER_A)], label='Онлайн'),
            base.interval('break', now - timedelta(minutes=10), author='Нұрлан Бекет', label='Перерыв'),
        ],
    }
    window = V.Window(messages=[
        base._msg('1', 'inbound', 'contact', when=minutes(10), chat='d1'),
        base._msg('2', 'outbound', 'human', 'Тлеукабыл Асем', minutes(9), chat='d1'),
    ], conversations={}, newest=minutes(9))

    def pushed(cursor, ids, since):
        box['asked'].append((set(ids), since))
        if isinstance(box['pushed'], Exception):
            raise box['pushed']
        return dict(box['pushed'])

    for name, value in (
            ('load_chat_verifiers', lambda cursor, day_from, day_to=None: dict(base.NAMES)),
            ('load_chat_verifier_days', lambda cursor, day_from, day_to=None: (dict(base.NAMES), {})),
            ('load_syntony_window', lambda cursor, since, until, channels, is_test_sql=None: window),
            ('load_syntony_replies', lambda cursor, since, until: [('Тлеукабыл Асем', minutes(9))]),
            ('load_syntony_state', lambda cursor: {'marks': {}, 'earliest': datetime(2026, 11, 17, tzinfo=ALMATY)}),
            ('load_syntony_status_state', lambda cursor: dict(box['status_state'])),
            ('load_syntony_statuses', lambda cursor, since, until: list(box['intervals'])),
            ('load_pushed_statuses', pushed),
            ('load_user_working', lambda cursor, user_id: box['working'].get(user_id, True))):
        monkeypatch.setattr(op_routes, name, value)
    fake_db = base._FakeDb()
    push = FakePush()
    box['push'] = push

    def guard():
        return 10, (None if box['allowed'] else ('{"error": "forbidden"}', 403))

    app = Flask(__name__)
    app.register_blueprint(op_routes.build_op_wallboard_blueprint(
        db=fake_db, require_api_key=lambda fn: fn, build_cors_preflight_response=lambda: ('', 204),
        guard=guard, department_id=op_routes.make_department_resolver(fake_db),
        snapshot_with_cache=base._passthrough_cache,
        restore_cache=lambda *a, **k: None, persist_cache=lambda *a, **k: None,
        status_entry=lambda key: ('Нет событий', 'unknown', 90),
        load_people=lambda dept, day: [], live_statuses=lambda ids: {},
        chat_syntony={'matcher': lambda names: base._resolve, 'covers': lambda day: box['covers'],
                      'channels': lambda: frozenset({'ch'})},
        status_push=push, status_push_configured=lambda: box['configured']))
    return app.test_client(), box


def _snapshot(client):
    body = client.get('/api/op_wallboard/chat_snapshot').get_json()
    return body, {row['user_id']: row for row in body['now']['operators']}


def test_wall_sends_the_menu_with_verifier_words_and_open_keys(wall):
    client, _box = wall
    body, people = _snapshot(client)
    assert body['statuses_source'] == 'syntony'
    assert body['status_control'] == {'statuses': status.menu(status.VERIFIER_LABELS), 'offline': 'offline',
                                      'offline_label': 'Не в сети'}
    assert [item['label'] for item in body['status_control']['statuses']] == VERIFIER_MENU
    assert [people[uid]['syntony_status'] for uid in (VER_A, VER_B, VER_C)] == ['available', 'break', None]


def test_no_menu_without_the_key_with_push_off_or_while_statuses_are_frozen(wall):
    client, box = wall
    box['configured'] = False
    assert 'status_control' not in _snapshot(client)[0]
    box['configured'], box['push'].enabled = True, False
    assert 'status_control' not in _snapshot(client)[0]
    box['push'].enabled, box['asked'] = True, []
    # Статусы замерли больше 10 минут — стена считает по ответам, менять нечего.
    mark = base._aware(box['now'] - timedelta(minutes=20))
    box['status_state'] = {'since': (mark, mark), 'from': base._aware(box['now'] - timedelta(days=5))}
    body, people = _snapshot(client)
    assert body['statuses_source'] == 'replies' and 'status_control' not in body
    assert all('syntony_status' not in row for row in people.values())
    assert box['asked'] == [], 'по ответам журнал отправленного не читается'


def test_post_sends_the_status_to_syntony_with_who_changed_it(wall):
    client, box = wall
    reply = client.post('/api/op_wallboard/chat_status', json={'operator_id': VER_C, 'status': 'available'})
    assert reply.status_code == 200
    assert reply.get_json()['current']['label'] == 'Активный' and reply.get_json()['problem'] == ''
    reply = client.post('/api/op_wallboard/chat_status', json={'operator_id': str(VER_A), 'status': 'busy'})
    assert reply.get_json()['current']['label'] == 'Занят'
    reply = client.post('/api/op_wallboard/chat_status', json={'operator_id': VER_A, 'status': 'offline'})
    assert reply.get_json()['current']['label'] == 'Не в сети'
    assert box['push'].calls == [(VER_C, 'available', 'wallboard', 10), (VER_A, 'busy', 'wallboard', 10),
                                 (VER_A, 'offline', 'wallboard', 10)]
    box['push'].reply = 'operator_not_linked'
    problem = client.post('/api/op_wallboard/chat_status', json={'operator_id': VER_B, 'status': 'break'}).get_json()['problem']
    assert problem == 'Syntony не связала учётку этого верификатора с сотрудником Syntony — статус там не сменился'
    box['push'].reply = 'network'
    assert 'отправим' in client.post('/api/op_wallboard/chat_status',
                                     json={'operator_id': VER_B, 'status': 'break'}).get_json()['problem']


def test_post_refuses_wrong_people_and_statuses(wall):
    client, box = wall
    post = lambda body: client.post('/api/op_wallboard/chat_status', json=body)
    assert post({'operator_id': VER_A, 'status': 'lunch'}).status_code == 400
    assert post({'operator_id': VER_A}).status_code == 400
    assert post({'operator_id': 'кто-то', 'status': 'break'}).status_code == 400
    assert post({'operator_id': OTHER, 'status': 'break'}).status_code == 404       # не верификатор
    box['working'][VER_B] = False
    assert post({'operator_id': VER_B, 'status': 'break'}).status_code == 404       # уволен
    assert client.post('/api/op_wallboard/chat_status', data='не json').status_code == 400
    assert box['push'].calls == []


def test_post_needs_the_wall_syntony_and_the_key(wall):
    client, box = wall
    post = lambda: client.post('/api/op_wallboard/chat_status', json={'operator_id': VER_A, 'status': 'break'})
    box['allowed'] = False
    assert post().status_code == 403
    box['allowed'], box['covers'] = True, False
    assert post().status_code == 409            # сутки по Wazzup — статусов Syntony нет
    box['covers'], box['configured'] = True, False
    assert post().status_code == 503
    box['configured'], box['push'].enabled = True, False
    assert post().status_code == 503
    assert box['push'].calls == []
    assert client.open('/api/op_wallboard/chat_status', method='OPTIONS').status_code == 204


def test_post_failure_is_said_in_words(wall):
    client, box = wall

    def broken(*args, **kwargs):
        raise RuntimeError('база недоступна')
    box['push'].set_status = broken
    with mock.patch.object(op_routes.log, 'exception') as logged:
        reply = client.post('/api/op_wallboard/chat_status', json={'operator_id': VER_A, 'status': 'break'})
    assert reply.status_code == 500 and 'Не удалось' in reply.get_json()['error']
    assert logged.called


def test_status_accepted_by_syntony_is_on_the_wall_at_once(wall):
    client, box = wall
    now = box['now']
    box['pushed'] = {VER_C: ('available', base._aware(now - timedelta(minutes=1)))}
    body, people = _snapshot(client)
    c = people[VER_C]
    assert (c['status_label'], c['status_key'], c['syntony_status'], c['status_seconds']) == ('Онлайн', 'free', 'available', 60)
    assert c['entry_at'] == stamp(now - timedelta(minutes=1))
    assert (body['now']['verifiers_online'], body['now']['verifiers_on_break'], body['now']['verifiers_offline']) == (2, 1, 0)
    ids, since = box['asked'][-1]
    assert ids == {VER_A, VER_B, VER_C}
    assert since == base._aware(now) - timedelta(minutes=15)


def test_wall_survives_a_failed_overlay(wall):
    client, box = wall
    box['pushed'] = RuntimeError('база недоступна')
    with mock.patch.object(op_routes.log, 'exception') as logged:
        body, people = _snapshot(client)
    assert logged.called
    assert people[VER_C]['syntony_status'] is None and body['status_control']['offline'] == 'offline'


# ── «Чаты Syntony»: кнопка статуса верификатора ─────────────────────────────────────────

VERIFIER, OPERATOR, CHAT_MANAGER, SZOV_OPERATOR = 7001, 7002, 37, 7003
INBOX_PEOPLE = {
    VERIFIER: {'user_id': VERIFIER, 'name': 'Верификатор Тест', 'role': 'operator', 'status': 'working',
               'is_head': False, 'granted': True, 'email': 'v@example.test', 'link_state': 'linked',
               'department_code': 'op', 'direction_model': ''},
    OPERATOR: {'user_id': OPERATOR, 'name': 'Оператор Тест', 'role': 'operator', 'status': 'working',
               'is_head': False, 'granted': True, 'email': 'o@example.test', 'link_state': 'linked',
               'department_code': 'op', 'direction_model': ''},
    CHAT_MANAGER: {'user_id': CHAT_MANAGER, 'name': 'Чат-менеджер Тест', 'role': 'operator', 'status': 'working',
                   'is_head': False, 'granted': True, 'email': 'c@example.test', 'link_state': 'linked',
                   'department_code': 'szov', 'direction_model': 'chat_manager'},
    SZOV_OPERATOR: {'user_id': SZOV_OPERATOR, 'name': 'Оператор СЗоВ Тест', 'role': 'operator', 'status': 'working',
                    'is_head': False, 'granted': True, 'email': 's@example.test', 'link_state': 'linked',
                    'department_code': 'szov', 'direction_model': 'operator'},
}
DESKTOP = {'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)'}
PHONE = {'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Mobile/15E148'}


class InboxStore:
    def my_syntony_ids(self, cursor, user_id, name, *, since):
        return ['u-1']

    def department_codes(self, cursor, user_id):
        return ('szov',) if user_id in (CHAT_MANAGER, SZOV_OPERATOR) else ('op',)

    def my_status(self, cursor, me_ids):
        return {'key': 'available', 'label': 'Онлайн', 'since': '2026-12-10T09:00:00'}


class InboxShift:
    """Модуль статусов без базы и без Syntony: справочник и подписи — настоящие, журнал — в памяти."""

    def __init__(self):
        self.STATUSES, self.START, self.OFFLINE, self.Outcome = status.STATUSES, status.START, status.OFFLINE, status.Outcome
        self.clean_status, self.view, self.enabled_for, self.problem = status.clean_status, status.view, status.enabled_for, status.problem
        self.rows = {}

    def current(self, cursor, user_id):
        return self.rows.get(user_id)

    def set_status(self, db, user_id, key, now=None):
        row = {'id': len(self.rows) + 1, 'user_id': user_id, 'status': key, 'at': now, 'source': 'user',
               'sent_at': now, 'result': 'applied', 'attempts': 1}
        self.rows[user_id] = row
        return row, status.Outcome(results=['applied'])


class _InboxDb:
    @contextlib.contextmanager
    def _get_cursor(self):
        yield object()


@pytest.fixture()
def inbox(monkeypatch):
    # Пилоты — как на проде (списки в коде): верификатора в них нет.
    monkeypatch.delenv(inbox_rules.ENV_USERS, raising=False)
    monkeypatch.delenv(status.ENV_USERS, raising=False)
    monkeypatch.setattr(inbox_routes.access_queries, 'load_access_context',
                        lambda cursor, user_id: INBOX_PEOPLE.get(user_id))
    box = {'user': VERIFIER, 'qr': True, 'asked': []}

    def is_verifier(cursor, user_id):
        box['asked'].append(user_id)
        return user_id == VERIFIER

    def build(**extra):
        bp = inbox_routes.build_syntony_inbox_blueprint(
            db=_InboxDb(), require_api_key=lambda fn: fn, build_cors_preflight_response=lambda: ('', 204),
            resolve_requester=lambda: (box['user'], {}, None),
            sensitive_access_granted=lambda user_id: box['qr'], media_secret='test-secret',
            store=InboxStore(), now=lambda: NOW_UTC, load_history_config=lambda: object(),
            file_link=lambda config, message_id: {'url': 'https://app.syntony.kz/minio/file?sig=1'},
            stale_minutes=lambda cursor: None, szov_channels=lambda: frozenset({'ch-szov'}),
            shift=InboxShift(), **extra)
        app = Flask(__name__)
        app.register_blueprint(bp)
        return app.test_client()

    box['build'] = build
    return build(is_verifier=is_verifier), box


def test_a_verifier_gets_the_status_button_without_the_screen_pilot(inbox):
    client, box = inbox
    assert not inbox_rules.enabled_for(VERIFIER) and not status.enabled_for(VERIFIER)
    data = client.get('/api/syntony/inbox/status', headers=DESKTOP).get_json()
    assert data['enabled'] is True and data['current'] is None and data['linked'] is True
    assert [item['label'] for item in data['statuses']] == VERIFIER_MENU
    assert data['syntony'] == {'key': 'available', 'label': 'Онлайн', 'since': '2026-12-10T09:00:00'}
    data = client.post('/api/syntony/inbox/status', json={'status': 'busy'}, headers=DESKTOP).get_json()
    assert data['current']['key'] == 'busy' and data['current']['label'] == 'Занят'
    data = client.post('/api/syntony/inbox/status', json={'status': 'offline'}, headers=DESKTOP).get_json()
    assert data['current']['label'] == 'Не в сети'
    # Свой экран чатов — по-прежнему пилот: список верификатору закрыт.
    reply = client.get('/api/syntony/inbox?tab=ai', headers=DESKTOP)
    assert reply.status_code == 403 and reply.get_json()['code'] == 'SYNTONY_INBOX_NOT_ENABLED'
    # Группа меняется редко — её помнят: три запроса к ручке статуса — один запрос группы.
    assert box['asked'] == [VERIFIER]


def test_a_button_by_the_list_does_not_open_the_screen(inbox, monkeypatch):
    client, box = inbox
    monkeypatch.setenv(status.ENV_USERS, str(OPERATOR))       # кнопка — по списку, экрана — нет
    box['user'] = OPERATOR
    assert client.get('/api/syntony/inbox/status', headers=DESKTOP).get_json()['enabled'] is True
    reply = client.get('/api/syntony/inbox?tab=ai', headers=DESKTOP)
    assert reply.status_code == 403 and reply.get_json()['code'] == 'SYNTONY_INBOX_NOT_ENABLED'


def test_others_outside_the_pilot_get_neither_button_nor_screen(inbox):
    client, box = inbox
    box['user'] = OPERATOR
    reply = client.get('/api/syntony/inbox/status', headers=DESKTOP)
    assert reply.status_code == 403 and reply.get_json()['code'] == 'SYNTONY_INBOX_NOT_ENABLED'
    reply = client.post('/api/syntony/inbox/status', json={'status': 'available'}, headers=DESKTOP)
    assert reply.status_code == 403


def test_a_szov_operator_opens_chats_without_the_status_button(inbox):
    """Владелец 11.12.2026: «Чаты Syntony» операторам СЗоВ открыть снова, «но им статусы давать не нужно как
    у чатников» — раздел открыт, «Заявки» нет, кнопки статуса нет ни в ручке, ни во флаге профиля."""
    client, box = inbox
    person = INBOX_PEOPLE[SZOV_OPERATOR]
    assert window_access.can_open_chats(person) and not window_access.can_open_leads(person)
    assert not inbox_rules.enabled_for(SZOV_OPERATOR) and not status.enabled_for(SZOV_OPERATOR)
    box['user'] = SZOV_OPERATOR
    reply = client.get('/api/syntony/inbox/status', headers=DESKTOP)
    assert reply.status_code == 403 and reply.get_json()['code'] == 'SYNTONY_INBOX_NOT_ENABLED'
    reply = client.post('/api/syntony/inbox/status', json={'status': 'available'}, headers=DESKTOP)
    assert reply.status_code == 403
    namespace = {'logging': logging, 'db': _MonolithDb('operator')}
    assert _monolith_function('_syntony_status_enabled_for', namespace)(SZOV_OPERATOR) is False


def test_chat_managers_keep_their_words(inbox):
    client, box = inbox
    box['user'] = CHAT_MANAGER
    data = client.get('/api/syntony/inbox/status', headers=DESKTOP).get_json()
    assert data['enabled'] is True and [item['label'] for item in data['statuses']] == CHAT_MANAGER_MENU
    data = client.post('/api/syntony/inbox/status', json={'status': 'busy'}, headers=DESKTOP).get_json()
    assert data['current']['label'] == 'Закрытие чатов'


def test_the_verifier_button_keeps_qr_and_phone_locks(inbox):
    client, box = inbox
    box['qr'] = False
    reply = client.get('/api/syntony/inbox/status', headers=DESKTOP)
    assert reply.status_code == 403 and reply.get_json()['code'] == 'SYNTONY_INBOX_QR_REQUIRED'
    box['qr'] = True
    reply = client.get('/api/syntony/inbox/status', headers=PHONE)
    assert reply.status_code == 403 and reply.get_json()['code'] == 'SYNTONY_INBOX_PHONE'


def test_without_the_group_check_there_are_no_verifiers(inbox):
    _client, box = inbox
    client = box['build']()
    reply = client.get('/api/syntony/inbox/status', headers=DESKTOP)
    assert reply.status_code == 403 and reply.get_json()['code'] == 'SYNTONY_INBOX_NOT_ENABLED'


# ── Монолит: проводка, флаг профиля, выход ─────────────────────────────────────────────

MONOLITH = source_cache.monolith_flat_path().read_text(encoding='utf-8-sig')


def _monolith_function(name, namespace):
    start = MONOLITH.index('def %s(' % name)
    source = MONOLITH[start:MONOLITH.index('\n\n\n', start)]
    exec(source, namespace)
    return namespace[name]


class _Cursor:
    def __init__(self, model):
        self.model, self.sql = model, []

    def execute(self, sql, params=None):
        self.sql.append((sql, params))

    def fetchone(self):
        return None if self.model is None else (self.model,)


class _MonolithDb:
    def __init__(self, model=None, broken=False):
        self.cursor, self.broken, self.opened = _Cursor(model), broken, 0

    @contextlib.contextmanager
    def _get_cursor(self):
        self.opened += 1
        if self.broken:
            raise RuntimeError('база недоступна')
        yield self.cursor


def test_monolith_wires_the_group_check_flag_and_logout():
    assert 'is_verifier=syntony_inbox_status.is_verifier,' in MONOLITH
    assert 'syntony_status = bool(syntony_chats_access) and _syntony_status_enabled_for(user_id)' in MONOLITH
    assert '"syntony_status": syntony_status,' in MONOLITH


def test_profile_flag_is_the_pilot_or_a_verifier(monkeypatch):
    monkeypatch.delenv(status.ENV_USERS, raising=False)
    namespace = {'logging': logging}
    flag = _monolith_function('_syntony_status_enabled_for', namespace)
    namespace['db'] = _MonolithDb('op_verificator')
    assert flag(CHAT_MANAGER) is True and namespace['db'].opened == 0, 'чат-менеджеру пилота база не нужна'
    assert flag(VERIFIER) is True
    sql, params = namespace['db'].cursor.sql[-1]
    assert 'group_operator_memberships' in sql and params[0] == VERIFIER
    namespace['db'] = _MonolithDb('operator')
    assert flag(OPERATOR) is False
    namespace['db'] = _MonolithDb(None)
    assert flag(OPERATOR) is False and flag(None) is False
    namespace['db'] = _MonolithDb(broken=True)
    with mock.patch.object(logging, 'exception') as logged:
        assert flag(VERIFIER) is False
    assert logged.called


def test_logout_tells_whether_the_account_is_a_verifier(monkeypatch):
    monkeypatch.delenv(status.ENV_USERS, raising=False)
    calls = []
    monkeypatch.setattr(status, 'on_logout', lambda db, user_id, verifier=False: calls.append((user_id, verifier)))
    namespace = {'logging': logging}
    logout = _monolith_function('_syntony_status_on_logout', namespace)
    namespace['db'] = _MonolithDb('op_verificator')
    logout(VERIFIER)
    logout(CHAT_MANAGER)
    namespace['db'] = _MonolithDb('operator')
    logout(OPERATOR)
    assert calls == [(VERIFIER, True), (CHAT_MANAGER, False), (OPERATOR, False)]
    namespace['db'] = _MonolithDb(broken=True)
    with mock.patch.object(logging, 'exception') as logged:
        logout(VERIFIER)                                # сбой базы выход не роняет
    assert logged.called


# ── Настоящий Postgres: кто верификатор, выход, наложение ──────────────────────────────────

pg = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (SYNTONY_CHATS_TEST_PORT)')
CONFIG = Config(url='https://app.syntony.kz/v1/iframe', key='sk_live_test')


class _Reply:
    status_code = 200
    headers = {}

    def __init__(self, user_id, result='applied'):
        self._payload = {'results': [{'partnerUserId': str(user_id), 'result': result}]}
        self.content = b'{}'

    def json(self):
        return self._payload


def _post(user_id, result='applied'):
    return lambda url, json=None, headers=None, timeout=None, allow_redirects=None: _Reply(user_id, result)


GROUPS_DDL = '''
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, status text DEFAULT 'working');
    CREATE TABLE groups (id integer PRIMARY KEY, name text NOT NULL, calculation_model_code text);
    CREATE TABLE group_operator_memberships (id serial PRIMARY KEY, operator_id integer NOT NULL,
                                             group_id integer NOT NULL, start_date date NOT NULL, end_date date);
    INSERT INTO groups (id, name, calculation_model_code) VALUES
        (1, 'Верификаторы', 'op_verificator'), (2, 'Линия', 'operator'), (3, 'Без модели', NULL);
    INSERT INTO users (id, name) VALUES (701, 'Один'), (702, 'Два'), (703, 'Три'), (704, 'Четыре'),
        (705, 'Пять'), (706, 'Шесть'), (707, 'Семь');
    INSERT INTO group_operator_memberships (operator_id, group_id, start_date, end_date) VALUES
        (701, 1, '2026-11-01', NULL),                                 -- верификатор
        (702, 1, '2026-11-01', '2026-12-05'),                         -- был до 05.12
        (703, 1, '2026-11-01', NULL), (703, 2, '2026-12-08', NULL),   -- с 08.12 главная — «Линия»
        (704, 2, '2026-11-01', NULL), (704, 1, '2026-12-09', NULL),   -- с 09.12 главная — верификаторы
        (706, 3, '2026-11-01', NULL),                                 -- группа без модели
        (707, 1, '2026-12-20', NULL);                                 -- ещё не начал
'''


@pg
def test_verifier_rule_is_the_wall_roster_rule(db):
    with db._get_cursor() as cur:
        cur.execute(GROUPS_DDL)
    people = (701, 702, 703, 704, 705, 706, 707)
    expected = {
        date(2026, 12, 10): {701, 704},
        date(2026, 12, 7): {701, 703},
        date(2026, 12, 5): {701, 702, 703},          # последний день членства 702 — ещё верификатор
        date(2026, 12, 1): {701, 702, 703},
    }
    with db._get_cursor() as cur:
        for day, ids in expected.items():
            assert {uid for uid in people if status.is_verifier(cur, uid, day)} == ids, day
            assert set(op_routes.load_chat_verifiers(cur, day)) == ids, day
        assert status.is_verifier(cur, 'не id') is False and status.is_verifier(cur, None) is False


@pg
def test_logout_puts_a_verifier_offline_after_a_status_from_icore(db, monkeypatch):
    monkeypatch.delenv(status.ENV_USERS, raising=False)
    status.set_status(db, 701, 'available', config=CONFIG, now=NOW_UTC, post=_post(701))
    assert status.on_logout(db, 701, now=NOW_UTC + timedelta(hours=1)) is None, 'не верификатор и не в списке'
    row = status.on_logout(db, 701, now=NOW_UTC + timedelta(hours=2), verifier=True)
    assert row['status'] == 'offline' and row['source'] == 'logout' and row['sent_at'] is None
    assert status.on_logout(db, 701, now=NOW_UTC + timedelta(hours=3), verifier=True) is None   # уже «Не в сети»


@pg
def test_status_from_the_wall_is_laid_over_through_the_real_journal(db):
    row, _outcome = status.set_status(db, 701, 'break', source=status.SOURCE_WALLBOARD, actor_id=55,
                                      config=CONFIG, now=NOW_UTC, post=_post(701))
    assert row['result'] == 'applied'
    status.set_status(db, 702, 'training', config=CONFIG, now=NOW_UTC, post=_post(702, 'operator_not_linked'))
    with db._get_cursor() as cur:
        pushed = op_routes.load_pushed_statuses(cur, [701, 702], NOW_UTC - timedelta(minutes=15))
        cur.execute('SELECT actor_id, source FROM syntony_status_events WHERE user_id = 701')
        assert cur.fetchall() == [(55, 'wallboard')]
    assert list(pushed) == [701], 'не применённое Syntony на стену не идёт'
    rows = [_person(701, 'Один', 'available', 'Онлайн', 'free', 20, since=datetime(2026, 12, 10, 12, 0),
                    entry=datetime(2026, 12, 10, 12, 0)),
            _person(702, 'Два', None, 'Не в системе', 'unknown', 90)]
    shown = V.apply_pushed(_wall(rows), pushed, now=NOW_LOCAL + timedelta(minutes=2))
    one = shown['now']['operators'][0] if shown['now']['operators'][0]['id'] == 701 else shown['now']['operators'][1]
    assert (one['syntony_status'], one['status_label'], one['status_at'], one['status_seconds']) == (
        'break', 'Перерыв', '2026-12-10T15:00:00', 120)
