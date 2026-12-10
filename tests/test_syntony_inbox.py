# -*- coding: utf-8 -*-
"""Экран «Чаты Syntony» (IC-358): правила вкладок, уведомления, гейты ручек, переписка.

Без базы и сети: SQL подменён фальшивым store, Syntony — фальшивыми file_link/конфигом.
Совпадение SQL вкладок с rules.chat_tabs на настоящем Postgres —
tests/test_syntony_inbox_postgres.py. Люди и номера выдуманы.
"""

import contextlib
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from flask import Flask

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from syntony_inbox import queries, routes, rules  # noqa: E402

UTC = timezone.utc
NOW = datetime(2026, 12, 4, 13, 0, tzinfo=UTC)          # 18:00 по Алматы


def at(minutes_ago):
    return NOW - timedelta(minutes=minutes_ago)


# ── Вкладки ─────────────────────────────────────────────────────────────────

def chat(**fields):
    base = {'status': 'active', 'assigned_kind': None, 'assigned_user_id': None, 'handoff': None,
            'last_message_at': at(5), 'last_inbound_at': at(10), 'closed_at': None}
    base.update(fields)
    return base


def test_ai_and_nobody_are_ai_tab():
    assert rules.chat_tabs(chat(assigned_kind='ai')) == {rules.TAB_AI}
    # «никто» (assignedTo null): Syntony держит такие чаты в «ИИ ведёт» — замер 04.12.
    assert rules.chat_tabs(chat()) == {rules.TAB_AI}


def test_open_handoff_waits_for_operator():
    handoff = {'requestedAt': '2026-12-04T12:50:00Z', 'resolvedAt': None}
    assert rules.chat_tabs(chat(handoff=handoff)) == {rules.TAB_WAITING}
    assert rules.chat_tabs(chat(assigned_kind='ai', handoff=handoff)) == {rules.TAB_WAITING}


def test_returned_to_ai_after_resolved_handoff():
    handoff = {'requestedAt': '2026-12-04T11:00:00Z', 'resolvedAt': '2026-12-04T11:05:00Z'}
    assert rules.chat_tabs(chat(assigned_kind='ai', handoff=handoff)) == {rules.TAB_RETURNED}
    # «Никто» после передачи — не «Вернули ИИ»: ИИ его не ведёт.
    assert rules.chat_tabs(chat(handoff=handoff)) == {rules.TAB_AI}


def test_operator_chats_split_into_mine_and_colleagues_and_waiting():
    mine = chat(assigned_kind='user', assigned_user_id='u-1', last_inbound_at=at(30))
    assert rules.chat_tabs(mine, me_ids=['u-1']) == {rules.TAB_OPERATOR, rules.TAB_MINE}
    other = chat(assigned_kind='user', assigned_user_id='u-2', last_inbound_at=at(30))
    assert rules.chat_tabs(other, me_ids=['u-1']) == {rules.TAB_OPERATOR, rules.TAB_COLLEAGUES}
    # Водитель написал последним — чат ждёт ответа сотрудника.
    waiting = chat(assigned_kind='user', assigned_user_id='u-2', last_inbound_at=at(5))
    assert rules.chat_tabs(waiting, me_ids=['u-1']) == {
        rules.TAB_OPERATOR, rules.TAB_COLLEAGUES, rules.TAB_WAITING}


def test_closed_is_only_closed():
    assert rules.chat_tabs(chat(status='closed', assigned_kind='user')) == {rules.TAB_CLOSED}
    assert rules.chat_tabs(chat(status='weird')) == set()


def test_tab_and_search_cleaning():
    assert rules.clean_tab('MINE') == 'mine'
    assert rules.clean_tab('drop table') == rules.TAB_AI
    assert rules.clean_search('  Асхат\n\t 7701 ') == 'Асхат 7701'
    assert len(rules.clean_search('x' * 500)) == rules.SEARCH_MAX_LENGTH
    assert rules.search_digits('+7 (701) 123') == '7701123'
    assert rules.search_digits('кв 12') == ''
    assert rules.like_pattern('100%_\\') == '%100\\%\\_\\\\%'


def test_window_is_a_day_back_and_today_in_almaty():
    since, day_start = rules.window_bounds(NOW)
    assert since == NOW - timedelta(hours=24)
    assert day_start.isoformat() == '2026-12-04T00:00:00+05:00'
    # 23:30 UTC — это уже завтра по Алматы.
    _since, late_day = rules.window_bounds(datetime(2026, 12, 4, 23, 30, tzinfo=UTC))
    assert late_day.isoformat() == '2026-12-05T00:00:00+05:00'


def test_labels_keep_unknown_values_readable():
    assert rules.closed_reason_label('driver_timeout') == 'водитель не ответил'
    assert rules.closed_reason_label('new_reason') == 'new_reason'
    assert rules.handoff_reason_label('complaint') == 'жалоба'
    assert rules.handoff_reason_label('needs_human_now') == 'needs human now'
    assert 'шаблон' in rules.delivery_error_text('131047', 'Re-engagement message')
    assert rules.delivery_error_text('999', 'Strange') == 'Strange (код 999)'
    assert rules.delivery_error_text(None, None) == 'Сообщение не доставлено'
    assert rules.preview_text('', 'audio') == 'Голосовое сообщение'
    assert rules.preview_text('секрет', 'text', 'contact') == 'Водитель удалил сообщение'
    assert rules.display_name(' ', '77011234567') == '77011234567'


def test_same_person_needs_two_words_of_the_syntony_name():
    assert rules.same_person('Мерей Сабитова', 'Сабитова Мерей Болатқызы')
    assert rules.same_person('Әсет Нұрланов', 'Нурланов Асет')
    assert not rules.same_person('Мерей', 'Сабитова Мерей')
    assert not rules.same_person('Мерей Ахметова', 'Сабитова Мерей')


def test_notifications_merge_newest_first_and_count_unseen():
    handoff = rules.notification_from_handoff({
        'id': 'c1', 'contact_name': 'Асхат', 'contact_phone': '77010000001', 'park_name': 'Ноль такси',
        'handoff': {'requestedAt': '2026-12-04T12:40:00Z', 'resolvedAt': None, 'reason': 'complaint',
                    'summary': 'Водитель   спрашивает про штраф'},
        'assigned_kind': None})
    error = rules.notification_from_error({
        'message_id': 'm9', 'conversation_id': 'c2', 'text': 'Добрый день', 'content_type': 'text',
        'error_code': '131047', 'error_message': 'Re-engagement message', 'at': at(5),
        'contact_name': None, 'contact_phone': '77010000002', 'park_name': 'iTaxi',
        'author_name': 'Бекова Динара', 'sender_type': 'human'})
    old = rules.notification_from_handoff({
        'id': 'c3', 'contact_name': 'Старый', 'handoff': {'requestedAt': '2026-12-02T10:00:00Z'}})
    since = NOW - timedelta(hours=24)
    items = rules.merge_notifications([handoff, old], [error], since)
    assert [item['kind'] for item in items] == ['error', 'handoff']
    assert all('at_utc' not in item for item in items)
    assert items[1]['summary'] == 'Водитель спрашивает про штраф'
    assert items[1]['reason'] == 'жалоба' and items[1]['taken'] is False
    assert items[0]['name'] == '77010000002' and items[0]['author'] == 'Бекова Динара'
    assert rules.count_after([handoff, error], None) == 2
    assert rules.count_after([handoff, error], at(10)) == 1
    assert rules.notification_from_handoff({'id': 'x', 'handoff': {'requestedAt': ''}}) is None


def test_pilot_is_owner_and_sabyr_azana_unless_environment_says_otherwise():
    assert rules.PILOT_USER_IDS == frozenset({448, 55, 37, 227, 388, 225, 159, 13, 170, 134, 184, 188})
    assert rules.enabled_for(448, {}) and rules.enabled_for('55', {})
    assert not rules.enabled_for(4, {}) and not rules.enabled_for(None, {})
    assert rules.enabled_for(4, {rules.ENV_USERS: '4, 7'}) and not rules.enabled_for(448, {rules.ENV_USERS: '4,7'})
    assert rules.enabled_for(4, {rules.ENV_USERS: 'all'})


def test_sql_knows_every_chat_tab():
    assert set(queries.TAB_SQL) == set(rules.CHAT_TABS)
    assert rules.TABS[-1] == rules.TAB_NOTIFICATIONS


def test_phone_detection():
    assert routes.from_phone({'Sec-CH-UA-Mobile': '?1'})
    assert routes.from_phone({'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)'})
    assert routes.from_phone({'User-Agent': 'Mozilla/5.0 (Linux; Android 14; SM-S918B) Mobile Safari'})
    assert not routes.from_phone({'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)'})
    assert not routes.from_phone({'User-Agent': 'Mozilla/5.0 (Linux; Android 14; SM-X710) Safari'})


# ── Ручки ───────────────────────────────────────────────────────────────────

class FakeCursor:
    pass


class FakeDb:
    @contextlib.contextmanager
    def _get_cursor(self):
        yield FakeCursor()


class FakeStore:
    def __init__(self):
        self.calls = []
        self.scopes = []
        self.conversation_row = {
            'id': 'conv-1', 'contact_name': 'Асхат', 'contact_phone': '77010000001',
            'contact_external_id': None, 'park_id': 'p1', 'park_name': 'Ноль такси',
            'channel_id': 'ch1', 'channel_type': 'whatsapp', 'channel_name': 'WhatsApp',
            'channel_phone': '77000000000', 'status': 'closed', 'assigned_kind': 'user',
            'assigned_user_id': 'u-1', 'assigned_user_name': 'Бекова Динара',
            'handoff': {'requestedAt': '2026-12-04T12:00:00Z', 'resolvedAt': '2026-12-04T12:02:00Z',
                        'reason': 'complaint', 'summary': 'Штраф'},
            'created_at': at(90), 'last_message_at': at(20), 'last_inbound_at': at(25),
            'closed_at': at(10), 'closed_reason': 'resolved', 'lead_id': None, 'message_count': 3,
        }

    def my_syntony_ids(self, cursor, user_id, name, *, since):
        self.calls.append(('me', user_id))
        return ['u-1']

    def tab_counts(self, cursor, **kwargs):
        self.calls.append(('counts', kwargs.get('park'), kwargs.get('operator')))
        self.scopes.append(('counts', kwargs.get('scope')))
        return {tab: index for index, tab in enumerate(rules.CHAT_TABS)}

    def notifications(self, cursor, *, since, park=None, scope=None):
        self.scopes.append(('notifications', scope))
        return [rules.notification_from_handoff({
            'id': 'conv-1', 'contact_name': 'Асхат',
            'handoff': {'requestedAt': '2026-12-04T12:00:00Z', 'resolvedAt': None}})]

    def list_chats(self, cursor, tab, **kwargs):
        self.calls.append(('list', tab, kwargs.get('search')))
        self.scopes.append(('list', kwargs.get('scope')))
        return [{
            'id': 'conv-2', 'contact_name': None, 'contact_phone': '77010000002',
            'contact_external_id': None, 'park_id': 'p1', 'park_name': 'iTaxi', 'channel_type': 'whatsapp',
            'channel_name': 'WA', 'status': 'active', 'assigned_kind': 'ai', 'assigned_user_id': None,
            'assigned_user_name': None, 'handoff': None, 'last_message_at': at(3),
            'last_inbound_at': at(3), 'closed_at': None, 'closed_reason': None, 'created_at': at(60),
            'last_text': 'Го', 'last_content_type': 'text', 'last_direction': 'inbound',
            'last_sender_type': 'contact', 'last_delete_scope': None, 'last_author_name': None,
            'unanswered': 2,
        }], False

    def my_status(self, cursor, me_ids):
        return {'key': 'available', 'label': 'Онлайн', 'since': '2026-12-04T09:00:00'}

    def filter_options(self, cursor, *, since, day_start, scope=None):
        self.calls.append(('filters',))
        self.scopes.append(('filters', scope))
        return {'parks': [{'id': 'p1', 'name': 'iTaxi', 'count': 1}], 'operators': []}

    def conversation(self, cursor, conversation_id):
        return dict(self.conversation_row) if conversation_id == 'conv-1' else None

    def thread_rows(self, cursor, conversation_id):
        return [
            ('m1', 'conv-1', 'inbound', 'contact', None, 'text', 'Здравствуйте', None,
             at(90), None, 'received', 'ch1', None, None),
            ('m2', 'conv-1', 'outbound', 'ai', None, 'text', 'Здравствуйте! Чем помочь?', None,
             at(89), None, 'read', 'ch1', None, None),
            ('m3', 'conv-1', 'outbound', 'human', 'Бекова Динара', 'image', 'Образец', {'mimeType': 'image/jpeg'},
             at(50), None, 'failed', 'ch1', '131047', 'Re-engagement message'),
        ], False

    def media_allowed(self, cursor, message_id, channel_ok=None):
        # m3 — вложение в чате conv-1, а он на канале ch1 (ОП).
        return message_id == 'm3' and (channel_ok is None or channel_ok('ch1'))

    def department_codes(self, cursor, user_id):
        return DEPARTMENTS.get(user_id, ())


PEOPLE = {
    1: {'user_id': 1, 'name': 'Оператор Тест', 'role': 'operator', 'status': 'working', 'is_head': False,
        'granted': True, 'email': 'op@example.test', 'link_state': 'linked'},
    2: {'user_id': 2, 'name': 'Глава Тест', 'role': 'admin', 'status': 'working', 'is_head': True,
        'granted': True, 'email': '', 'link_state': ''},
    3: {'user_id': 3, 'name': 'Чужой Тест', 'role': 'operator', 'status': 'working', 'is_head': False,
        'granted': False, 'email': '', 'link_state': ''},
    4: {'user_id': 4, 'name': 'Уволен Тест', 'role': 'operator', 'status': 'fired', 'is_head': False,
        'granted': True, 'email': '', 'link_state': ''},
    5: {'user_id': 5, 'name': 'Супервайзер Тест', 'role': 'supervisor', 'status': 'working', 'is_head': False,
        'granted': True, 'email': 'sv@example.test', 'link_state': 'linked'},
    6: {'user_id': 6, 'name': 'Суперадмин Тест', 'role': 'super_admin', 'status': 'working', 'is_head': False,
        'granted': False, 'email': '', 'link_state': ''},
}
# Отделы людей (коды): 5 — СВ СЗоВ, 6 — суперадмин из отдела СЗоВ; у остальных отдел вне ОП и СЗоВ.
DEPARTMENTS = {5: ('szov',), 6: ('szov',)}
SZOV_CHANNELS = frozenset({'ch-szov-1', 'ch-szov-2'})


@pytest.fixture()
def app(monkeypatch):
    # Пилот здесь открыт всем: гейты раздела проверяются отдельно от списка пилота.
    monkeypatch.setenv(rules.ENV_USERS, 'all')
    state = {'user': 1, 'qr': True}
    store = FakeStore()
    monkeypatch.setattr(routes.access_queries, 'load_access_context',
                        lambda cursor, user_id: PEOPLE.get(user_id))

    def resolve():
        return state['user'], {}, None

    links = []

    def file_link(config, message_id):
        links.append(message_id)
        return {'url': 'https://app.syntony.kz/minio/file?sig=1'}

    bp = routes.build_syntony_inbox_blueprint(
        db=FakeDb(), require_api_key=lambda fn: fn, build_cors_preflight_response=lambda: ('', 204),
        resolve_requester=resolve, sensitive_access_granted=lambda user_id: state['qr'],
        media_secret='test-secret', store=store, now=lambda: NOW,
        load_history_config=lambda: object(), file_link=file_link, stale_minutes=lambda cursor: None,
        szov_channels=lambda: SZOV_CHANNELS, shift=FakeShift(state))
    flask_app = Flask(__name__)
    flask_app.register_blueprint(bp)
    return flask_app.test_client(), state, store, links


DESKTOP = {'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)'}


class FakeShift:
    """Модуль статусов без базы и без Syntony: справочник и подписи — настоящие (status.py),
    журнал — в памяти, итог Syntony задаёт тест (state['syntony'])."""

    def __init__(self, state):
        from syntony_inbox import status as real
        self.real, self.state, self.rows = real, state, {}
        self.STATUSES, self.START, self.OFFLINE, self.Outcome = real.STATUSES, real.START, real.OFFLINE, real.Outcome
        self.clean_status, self.view, self.enabled_for = real.clean_status, real.view, real.enabled_for
        self.problem = real.problem

    def current(self, cursor, user_id):
        return self.rows.get(user_id)

    def set_status(self, db, user_id, key, now=None):
        reply = self.state.get('syntony', 'applied')
        row = {'id': len(self.rows) + 1, 'user_id': user_id, 'status': key, 'at': now, 'source': 'user',
               'sent_at': now if reply in self.real.FINAL_RESULTS else None,
               'result': reply, 'attempts': 1}
        self.rows[user_id] = row
        outcome = self.real.Outcome(results=[reply]) if reply in self.real.FINAL_RESULTS else \
            self.real.Outcome(retry_after=60, code=reply)
        return row, outcome


def test_list_returns_counts_chats_me_and_filters(app):
    client, _state, store, _links = app
    response = client.get('/api/syntony/inbox?tab=ai&filters=1&seen=2026-12-04T11:00:00Z', headers=DESKTOP)
    assert response.status_code == 200
    data = response.json
    assert data['tab'] == 'ai'
    assert data['counts']['operator'] == 1 and data['counts']['notifications'] == 1
    assert data['notifications_total'] == 1
    item = data['chats'][0]
    assert item['name'] == '77010000002' and item['kind'] == 'ai' and item['unanswered'] == 2
    assert item['preview'] == 'Го' and item['preview_from'] == 'driver'
    assert item['last_at'] == '2026-12-04T17:57:00'
    assert data['me'] == {'linked': True, 'syntony_ids': ['u-1'],
                          'status': {'key': 'available', 'label': 'Онлайн', 'since': '2026-12-04T09:00:00'}}
    assert data['filters']['parks'][0]['name'] == 'iTaxi'
    # Отметка «просмотрено» позже уведомления — новых нет.
    later = client.get('/api/syntony/inbox?seen=2026-12-04T12:30:00Z', headers=DESKTOP).json
    assert later['counts']['notifications'] == 0 and 'filters' not in later


def test_notifications_tab_lists_items_without_chats(app):
    client, _state, store, _links = app
    data = client.get('/api/syntony/inbox?tab=notifications', headers=DESKTOP).json
    assert data['chats'] == [] and data['notifications'][0]['kind'] == 'handoff'
    assert not any(call[0] == 'list' for call in store.calls)


def test_gates(app):
    client, state, _store, _links = app
    state['qr'] = False
    response = client.get('/api/syntony/inbox', headers=DESKTOP)
    assert response.status_code == 403 and response.json['code'] == 'SYNTONY_INBOX_QR_REQUIRED'
    state['qr'] = True
    phone = {'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)'}
    response = client.get('/api/syntony/inbox', headers=phone)
    assert response.status_code == 403 and response.json['code'] == 'SYNTONY_INBOX_PHONE'
    # Главе QR портала не выдаётся — ни замка, ни запрета телефона.
    state['user'], state['qr'] = 2, False
    assert client.get('/api/syntony/inbox', headers=phone).status_code == 200
    for user in (3, 4):
        state['user'] = user
        response = client.get('/api/syntony/inbox', headers=DESKTOP)
        assert response.status_code == 403 and response.json['code'] == 'SYNTONY_INBOX_NO_ACCESS'
    state['user'] = 99
    assert client.get('/api/syntony/inbox', headers=DESKTOP).status_code == 404


def test_outside_the_pilot_the_screen_is_closed(app, monkeypatch):
    client, state, _store, _links = app
    monkeypatch.setenv(rules.ENV_USERS, '2')
    response = client.get('/api/syntony/inbox', headers=DESKTOP)
    assert response.status_code == 403 and response.json['code'] == 'SYNTONY_INBOX_NOT_ENABLED'
    state['user'] = 2
    assert client.get('/api/syntony/inbox', headers=DESKTOP).status_code == 200


def test_thread_adds_handoff_failure_and_close_marks(app):
    client, _state, _store, _links = app
    data = client.get('/api/syntony/inbox/conv-1', headers=DESKTOP).json
    card = data['conversation']
    assert card['operator'] == 'Бекова Динара' and card['closed_reason'] == 'вопрос решён'
    assert card['handoff']['state'] == 'resolved' and card['handoff']['reason'] == 'жалоба'
    kinds = [(item['type'], item['text'][:20]) for item in data['messages']]
    assert kinds == [(kind, text[:20]) for kind, text in [
        ('from_client', 'Здравствуйте'),
        ('autoreply', 'Здравствуйте! Чем помочь?'),
        ('system', 'ИИ передал чат оператору — жалоба'),     # 17:00
        ('system', 'Сотрудник взял чат'),                      # 17:02
        ('to_client', 'Образец'),                              # 17:10
        ('system', 'Не доставлено: Прошло больше'),            # сразу за своим сообщением
        ('system', 'Чат завершён — вопрос решён'),             # 17:50
    ]]
    photo = data['messages'][4]['photo']
    assert photo.startswith('/api/syntony/inbox/media/m3?')
    assert client.get('/api/syntony/inbox/nope', headers=DESKTOP).status_code == 404
    assert client.get('/api/syntony/inbox/bad%20id', headers=DESKTOP).status_code == 404


def test_media_needs_a_valid_signature_and_access(app):
    client, state, _store, links = app
    photo = client.get('/api/syntony/inbox/conv-1', headers=DESKTOP).json['messages'][4]['photo']
    response = client.get(photo)
    assert response.status_code == 302 and response.headers['Location'].startswith('https://app.syntony.kz/')
    assert response.headers['Cache-Control'] == 'no-store' and links == ['m3']
    assert client.get(photo.replace('&s=', '&s=0')).status_code == 403
    # Ссылка ручки «Чатов водителей» здесь не действует: своя соль подписи.
    from driver_chats import syntony as driver
    foreign_key = driver.media_key('test-secret')
    foreign = driver.media_url_builder(foreign_key, 1, now_ts=NOW.timestamp(), path=routes.MEDIA_PATH)('m3')
    assert client.get(foreign).status_code == 403
    # Человек потерял доступ — подписанная ссылка больше не открывает файл.
    PEOPLE[1]['granted'] = False
    try:
        assert client.get(photo).status_code == 403
    finally:
        PEOPLE[1]['granted'] = True


def test_assist_shares_the_chat_ai_rules_and_gates(app, monkeypatch):
    client, state, _store, _links = app
    from wazzup import assist
    assist._requests.clear()
    monkeypatch.setattr(assist, 'transform', lambda action, text: 'Құжаттарды жіберуіңізді сұраймыз')
    body = {'account': 'op', 'action': 'kk', 'text': 'Пришлите документы'}
    response = client.post('/api/syntony/inbox/assist', json=body, headers=DESKTOP)
    assert response.status_code == 200 and response.json['text'] == 'Құжаттарды жіберуіңізді сұраймыз'
    state['qr'] = False
    response = client.post('/api/syntony/inbox/assist', json=body, headers=DESKTOP)
    assert response.status_code == 403


# ── ОП и чат-менеджеры СЗоВ (владелец 07.12.2026) ─────────────────────────────

def test_directions_follow_the_department_and_super_admin_sees_both():
    assert rules.directions_for('super_admin', ()) == ('op', 'szov')
    assert rules.directions_for('super_admin', ('szov',)) == ('op', 'szov')
    assert rules.directions_for('supervisor', ('szov',)) == ('szov',)
    assert rules.directions_for('operator', ('OP',)) == ('op',)
    assert rules.directions_for('admin', ('szov', 'op')) == ('op', 'szov')
    # Отдел вне ОП и СЗоВ (их добавил в список сам супер-админ) — как до разделения, оба.
    assert rules.directions_for('admin', ('hr',)) == ('op', 'szov')
    assert rules.directions_for(None, None) == ('op', 'szov')
    assert rules.clean_direction('szov', ('op', 'szov')) == 'szov'
    assert rules.clean_direction('op', ('szov',)) == 'szov'
    assert rules.clean_direction(None, ('op', 'szov')) == 'op'
    assert rules.direction_of('ch-szov-1', SZOV_CHANNELS) == 'szov'
    assert rules.direction_of('ch1', SZOV_CHANNELS) == 'op'
    assert rules.direction_of(None, SZOV_CHANNELS) == 'op'
    assert rules.channel_scope('szov', SZOV_CHANNELS) == ('only', ['ch-szov-1', 'ch-szov-2'])
    assert rules.channel_scope('op', SZOV_CHANNELS) == ('except', ['ch-szov-1', 'ch-szov-2'])


def test_szov_supervisor_gets_only_szov_chats_whatever_the_address_asks(app):
    client, state, store, _links = app
    state['user'] = 5
    only = ('only', ['ch-szov-1', 'ch-szov-2'])
    data = client.get('/api/syntony/inbox?tab=ai&filters=1', headers=DESKTOP).json
    assert data['direction'] == 'szov' and data['directions'] == ['szov']
    assert dict(store.scopes) == {'counts': only, 'notifications': only, 'list': only, 'filters': only}
    # Просит ОП — получает всё равно СЗоВ; подписи фильтров — из кэша того же направления.
    store.scopes.clear()
    data = client.get('/api/syntony/inbox?direction=op&filters=1', headers=DESKTOP).json
    assert data['direction'] == 'szov' and data['filters']['parks']
    assert dict(store.scopes) == {'counts': only, 'notifications': only, 'list': only}


def test_szov_supervisor_cannot_open_an_op_chat_or_its_file(app):
    client, state, store, links = app
    state['user'] = 5
    response = client.get('/api/syntony/inbox/conv-1', headers=DESKTOP)
    assert response.status_code == 404 and response.json['code'] == 'SYNTONY_INBOX_NOT_FOUND'
    # Подписанная ссылка на вложение того же чата (её выдала бы переписка ОП) — тоже нет.
    signed = routes.media.media_url_builder(routes.media.media_key('test-secret', salt=routes.MEDIA_SALT), 5,
                                            path=routes.MEDIA_PATH)('m3')
    response = client.get(signed)
    assert response.status_code == 404 and response.json['code'] == 'MEDIA_NOT_FOUND'
    assert links == []
    # Чат на номере СЗоВ — открывается.
    store.conversation_row['channel_id'] = 'ch-szov-2'
    assert client.get('/api/syntony/inbox/conv-1', headers=DESKTOP).status_code == 200


def test_super_admin_chooses_the_direction(app):
    client, state, store, _links = app
    state['user'] = 6
    data = client.get('/api/syntony/inbox', headers=DESKTOP).json
    assert data['direction'] == 'op' and data['directions'] == ['op', 'szov']
    assert dict(store.scopes)['list'] == ('except', ['ch-szov-1', 'ch-szov-2'])
    store.scopes.clear()
    data = client.get('/api/syntony/inbox?direction=szov', headers=DESKTOP).json
    assert data['direction'] == 'szov'
    assert dict(store.scopes)['list'] == ('only', ['ch-szov-1', 'ch-szov-2'])
    # Чаты обоих направлений ему открыты.
    assert client.get('/api/syntony/inbox/conv-1', headers=DESKTOP).status_code == 200



# ── Статус чат-менеджера из iCORE (владелец 08.12.2026) ──────────────────────

def test_status_is_only_for_the_marked_chat_managers(app, monkeypatch):
    """Владелец 08.12.2026: статусы пока не нужны ему и СВ — только отмеченным чат-менеджерам."""
    from syntony_inbox import status as real
    assert real.STATUS_USER_IDS == frozenset({37, 227, 388, 225, 159, 13, 170, 134, 184, 188})
    assert real.STATUS_USER_IDS <= rules.PILOT_USER_IDS, 'кнопка статуса — только у тех, кому открыт экран'
    assert real.enabled_for(37) and real.enabled_for(227) and real.enabled_for(388)
    assert not real.enabled_for(448) and not real.enabled_for(55)
    assert real.enabled_for(448, {real.ENV_USERS: 'all'}) and real.enabled_for(5, {real.ENV_USERS: '5, 6'})
    client, state, store, _links = app
    monkeypatch.delenv(real.ENV_USERS, raising=False)
    state['user'] = 5
    assert client.get('/api/syntony/inbox/status', headers=DESKTOP).json == {'status': 'success', 'enabled': False}
    response = client.post('/api/syntony/inbox/status', json={'status': 'available'}, headers=DESKTOP)
    assert response.status_code == 403 and response.json['code'] == 'SYNTONY_STATUS_NOT_ENABLED'


def test_status_starts_empty_and_is_set_here(app, monkeypatch):
    client, state, _store, _links = app
    monkeypatch.setenv('SYNTONY_STATUS_USERS', '5,6,1')
    state['user'] = 5
    data = client.get('/api/syntony/inbox/status', headers=DESKTOP).json
    assert data['enabled'] is True
    assert data['current'] is None and data['linked'] is True and data['problem'] == ''
    # Статус из самой Syntony и момент ответа — кнопка над её окном сверяет с ним свой (10.12.2026).
    assert data['syntony'] == {'key': 'available', 'label': 'Онлайн', 'since': '2026-12-04T09:00:00'}
    assert data['generated_at'] == rules.local_iso(NOW)
    assert [item['label'] for item in data['statuses']] == [
        'Активный', 'Закрытие чатов', 'Перерыв', 'Тренинг', 'Тех. причина', 'Офлайн работа']
    assert data['start'] == 'available' and data['offline'] == 'offline'
    data = client.post('/api/syntony/inbox/status', json={'status': 'available'}, headers=DESKTOP).json
    assert data['current']['key'] == 'available' and data['current']['label'] == 'Активный'
    assert data['current']['delivered'] is True and data['problem'] == ''
    # «Завершить смену» — тот же вызов с offline.
    data = client.post('/api/syntony/inbox/status', json={'status': 'offline'}, headers=DESKTOP).json
    assert data['current']['label'] == 'Не в сети'
    response = client.post('/api/syntony/inbox/status', json={'status': 'lunch'}, headers=DESKTOP)
    assert response.status_code == 400 and response.json['code'] == 'SYNTONY_STATUS_UNKNOWN'


def test_status_problems_are_said_in_words(app, monkeypatch):
    client, state, _store, _links = app
    monkeypatch.setenv('SYNTONY_STATUS_USERS', '5,6,1')
    state['user'] = 6
    state['syntony'] = 'operator_not_linked'
    data = client.post('/api/syntony/inbox/status', json={'status': 'break'}, headers=DESKTOP).json
    assert data['linked'] is False and 'не связала' in data['problem']
    state['syntony'] = 'operator_status_unavailable'
    data = client.post('/api/syntony/inbox/status', json={'status': 'busy'}, headers=DESKTOP).json
    assert data['current']['delivered'] is False and 'отправим' in data['problem']
    assert 'отправим' in client.get('/api/syntony/inbox/status', headers=DESKTOP).json['problem']


def test_status_is_behind_the_same_gates(app, monkeypatch):
    client, state, _store, _links = app
    monkeypatch.setenv('SYNTONY_STATUS_USERS', '5,6,1')
    state['user'], state['qr'] = 1, False
    response = client.post('/api/syntony/inbox/status', json={'status': 'available'}, headers=DESKTOP)
    assert response.status_code == 403 and response.json['code'] == 'SYNTONY_INBOX_QR_REQUIRED'
