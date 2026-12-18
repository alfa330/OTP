# -*- coding: utf-8 -*-
"""«Запросы КЦ» для чата Тез на настоящем Postgres: CLIENT_CARDS_TEST_PORT — порт локального кластера.

Внешний вход партнёра (client_cards/partner.py, partner_routes.py) поверх настоящих схем раздела и
ключей партнёров: связь аккаунта Тез с учёткой кодом с почты, запрос из чата с источником «Чат Тез»,
переписка и возврат в работу от имени связанного сотрудника, события вебхуком в очереди доставки,
повторы по номерам партнёра, справочник и его версия. Telegram, хранилище и почта подставные.

Ни боевых учёток, ни импорта приложения: только 127.0.0.1, своя схема со случайным именем, в конце
она удаляется. Люди, почты и номера выдуманы.

    CLIENT_CARDS_TEST_PORT=55437 python -m pytest tests/test_cc_partner_postgres.py
"""

import base64
import contextlib
import json
import os
import re
import uuid
from datetime import datetime, timedelta

import pytest
from flask import Flask

from client_cards import access, partner as partner_module, partner_queries as pq, queries, rules, schema, transport
from client_cards import routes as card_routes
from client_cards.partner import PartnerError, PartnerRequests
from client_cards.partner_routes import build_cc_partner_blueprint
from client_cards.service import CardError, ClientCardsService
from partner_keys import keys as partner_keys_keys
from partner_keys import queries as partner_keys_queries
from partner_keys import schema as partner_keys_schema
from partner_keys import scopes as partner_scopes
from partner_keys import webhooks as partner_webhooks

PORT = os.environ.get('CLIENT_CARDS_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (CLIENT_CARDS_TEST_PORT)')

TEZ, OP, OOZ = 560, 367, 2008
HEAD, ANNA, BORIS, SALES, OUTSIDER, LEAD, EXEC = 300, 30, 31, 40, 50, 60, 61
GROUP_TP, GROUP_OP = 34, 35
CHAT_L2 = -1001
ANNA_MAIL, BORIS_MAIL = 'anna.op@example.com', 'boris.op@example.com'
SECRET = 'otpk_' + 'T' * 40

BASE_DDL = '''
    CREATE TABLE departments (id integer PRIMARY KEY, code text UNIQUE, name text NOT NULL,
                              head_user_id integer, is_active boolean DEFAULT TRUE);
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, role text NOT NULL,
                        status text DEFAULT 'working', department_id integer, telegram_id bigint,
                        sip_number text, email text, personal_email text);
    CREATE TABLE groups (id integer PRIMARY KEY, name text NOT NULL, department_id integer,
                         status text NOT NULL DEFAULT 'active');
    CREATE TABLE group_operator_memberships (id serial PRIMARY KEY, group_id integer NOT NULL,
                                             operator_id integer NOT NULL, start_date date NOT NULL,
                                             end_date date);
    CREATE TABLE it_ticket_channels (id serial PRIMARY KEY, chat_id bigint NOT NULL UNIQUE,
                                     title text, chat_type text, is_active boolean NOT NULL DEFAULT TRUE);
    INSERT INTO departments (id, code, name, head_user_id) VALUES
        (560, 'tez', 'Тез КЦ', 300), (367, 'op', 'Отдел продаж', NULL),
        (2008, 'request_processing_department', 'Отдел обработки запросов', 60);
    INSERT INTO users (id, name, role, status, department_id, email, personal_email) VALUES
        (300, 'Глава Теза', 'admin', 'working', 560, 'head@example.com', NULL),
        (30, 'Анна Оператор', 'operator', 'working', 560, ' Anna.Op@Example.com ', NULL),
        (31, 'Борис Оператор', 'operator', 'working', 560, NULL, 'boris.op@example.com'),
        (40, 'Продавец Теза', 'operator', 'working', 560, 'twin@example.com', NULL),
        (41, 'Двойник Продавца', 'operator', 'working', 560, NULL, 'twin@example.com'),
        (50, 'Чужой Оператор', 'operator', 'working', 367, 'stranger@example.com', NULL),
        (60, 'Руководитель L2', 'admin', 'working', 2008, NULL, NULL),
        (61, 'Исполнитель L2', 'operator', 'working', 2008, NULL, NULL),
        (70, 'Уволенная Оператор', 'operator', 'fired', 560, 'gone@example.com', NULL);
    INSERT INTO groups (id, name, department_id) VALUES
        (34, 'Тез КЦ - Тех поддержка', 560), (35, 'Tez КЦ - Отдел продаж', 560);
    INSERT INTO group_operator_memberships (group_id, operator_id, start_date) VALUES
        (34, 30, DATE '2026-01-01'), (34, 31, DATE '2026-01-01'), (35, 40, DATE '2026-01-01');
    INSERT INTO it_ticket_channels (chat_id, title, chat_type) VALUES (-1001, 'Тез · L2', 'supergroup');
'''


class _Db:
    def __init__(self, name):
        self.name = name

    def connect(self):
        import psycopg2
        conn = psycopg2.connect(host='127.0.0.1', port=int(PORT),
                                user=os.environ.get('CLIENT_CARDS_TEST_USER', 'postgres'),
                                dbname='postgres', connect_timeout=3)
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


@pytest.fixture()
def db():
    import psycopg2
    name = 'cc_partner_' + uuid.uuid4().hex[:12]
    admin = psycopg2.connect(host='127.0.0.1', port=int(PORT),
                             user=os.environ.get('CLIENT_CARDS_TEST_USER', 'postgres'),
                             dbname='postgres', connect_timeout=3)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute('CREATE SCHEMA ' + name)
    store = _Db(name)
    try:
        with store._get_cursor() as cursor:
            cursor.execute(BASE_DDL)
            partner_keys_schema.init_partner_keys_schema(cursor)
            schema.init_client_cards_schema(cursor)
            # Повторный разворот на развёрнутой базе ничего не ломает.
            schema.init_client_cards_schema(cursor)
        yield store
    finally:
        with admin.cursor() as cur:
            cur.execute('DROP SCHEMA %s CASCADE' % name)
        admin.close()


class Clock:
    def __init__(self, start):
        self.now = start

    def __call__(self):
        return self.now

    def tick(self, **kwargs):
        self.now += timedelta(**kwargs)
        return self.now


class Outbox:
    """Подставной Telegram."""

    def __init__(self):
        self.messages, self.files = [], []
        self._next = 1000

    def send_message(self, chat_id, text, *, reply_to_message_id=None):
        self._next += 1
        self.messages.append({'chat_id': chat_id, 'text': text, 'reply_to': reply_to_message_id,
                              'message_id': self._next})
        return {'message_id': self._next}, None

    def send_file(self, chat_id, *, name, data, mime=None, kind=None, reply_to_message_id=None, caption=None):
        self._next += 1
        self.files.append({'chat_id': chat_id, 'name': name, 'size': len(data), 'message_id': self._next})
        return {'message_id': self._next}, None


class Mailer:
    """Подставная почта: запоминает письма, код достаётся из текста."""

    def __init__(self, ok=True):
        self.sent, self.ok = [], ok

    def configured(self):
        return self.ok

    def send(self, to, subject, text, html=None):
        self.sent.append({'to': to, 'subject': subject, 'text': text, 'html': html})
        return (True, None) if self.ok else (False, 'not_configured')

    def last_code(self):
        found = re.search(r'Код: (\d{3}) (\d{3})', self.sent[-1]['text'])
        return found.group(1) + found.group(2)


class Storage:
    def __init__(self):
        self.blobs = {}

    def gcs(self):
        return {'bucket_name': lambda: 'test-bucket', 'client': lambda: self}

    def bucket(self, name):
        storage = self

        class Bucket:
            def blob(self, path):
                key = (name, path)

                class Blob:
                    def upload_from_string(self, data, content_type=None):
                        storage.blobs[key] = bytes(data)

                    def exists(self):
                        return key in storage.blobs

                    def download_as_bytes(self):
                        return storage.blobs[key]

                    def delete(self):
                        storage.blobs.pop(key, None)

                    def generate_signed_url(self, **_kwargs):
                        return 'https://storage.example/%s/%s?sig=1' % key
                return Blob()
        return Bucket()


@pytest.fixture()
def world(db, monkeypatch):
    outbox, storage, mailer = Outbox(), Storage(), Mailer()
    monkeypatch.setattr(access, 'BOARD_USER_IDS', {'tez': ()})
    monkeypatch.setattr(transport, 'send_message', outbox.send_message)
    monkeypatch.setattr(transport, 'send_file', outbox.send_file)
    clock = Clock(datetime(2026, 12, 18, 10, 0, 0))
    svc = ClientCardsService(cursor_factory=db._get_cursor, gcs=storage.gcs(), now=clock, spawn=lambda work: work())
    partner = PartnerRequests(db=db, service=svc, gcs=storage.gcs(), mailer=mailer, now=clock, environ={})
    svc.set_request_change_hook(partner.emit_request)
    with db._get_cursor() as cursor:
        queries.save_settings(cursor, TEZ, {'enabled': True, 'group_ids': [GROUP_TP], 'wrapup_sec': 60},
                              by=HEAD, by_name='Глава Теза', now=clock())
        request_root = queries.create_category(cursor, TEZ, title='Запрос', parent_id=None, by=HEAD, now=clock())
        l2 = queries.create_category(cursor, TEZ, title='L2 (ООЗ)', parent_id=request_root, by=HEAD, now=clock())
        finance = queries.create_category(cursor, TEZ, title='Финансовые запросы', parent_id=l2, by=HEAD,
                                          now=clock())
        unfreeze = queries.create_category(cursor, TEZ, title='Разморозка баланса', parent_id=finance, by=HEAD,
                                           now=clock())
        other = queries.create_category(cursor, TEZ, title='Прочее', parent_id=l2, by=HEAD, now=clock())
        client_root = queries.create_category(cursor, TEZ, title='Жалоба клиента', parent_id=None, by=HEAD,
                                              now=clock(), audience=rules.KIND_CLIENT)
        destination = queries.create_destination(
            cursor, TEZ, {'title': 'L2 (ООЗ)', 'chat_id': CHAT_L2, 'chat_title': 'Тез · L2', 'accept_min': 15,
                          'resolve_min': 240, 'category_ids': [l2]}, by=HEAD, now=clock())
        type_id = queries.create_request_type(
            cursor, destination, {'title': 'Финансовые запросы', 'order_required': True,
                                  'fields': rules.normalize_type_fields([
                                      {'label': 'Сумма', 'kind': 'number', 'required': True},
                                      {'label': 'Способ', 'kind': 'choice', 'options': ['Kaspi', 'Карта']}]),
                                  'category_ids': [finance]}, by=HEAD, now=clock())
        misc_type = queries.create_request_type(cursor, destination, {'title': 'Прочие запросы', 'category_ids': [other]},
                                                by=HEAD, now=clock())
        queries.set_destination_members(cursor, destination, [(LEAD, rules.MEMBER_LEAD), (EXEC, rules.MEMBER_EXECUTOR)],
                                        by=HEAD, now=clock())
        key_id = partner_keys_queries.create_key(
            cursor, name='TEZ APP', key_hash=partner_keys_keys.digest(SECRET), key_mark=partner_keys_keys.mark(SECRET),
            scopes=[partner_scopes.CC_REQUESTS], otp_role='operator', department_id=TEZ, created_by=None)
        key = partner_keys_queries.get_key(cursor, key_id)

    class World:
        pass

    w = World()
    w.db, w.svc, w.partner, w.clock, w.outbox, w.storage, w.mailer = db, svc, partner, clock, outbox, storage, mailer
    w.key, w.key_id = key, key_id
    w.unfreeze, w.other, w.finance, w.l2, w.client_root = unfreeze, other, finance, l2, client_root
    w.root = request_root
    w.destination, w.type_id, w.misc_type = destination, type_id, misc_type
    w.ctx = lambda user_id: svc.context(user_id)
    return w


def _subscribe(w, events=()):
    with w.db._get_cursor() as cursor:
        partner_webhooks.upsert_subscription(cursor, w.key_id, partner_scopes.CC_REQUESTS,
                                             url='https://tez.example/hooks/icore', secret='s' * 20, events=list(events))


def _outbox_events(w):
    with w.db._get_cursor() as cursor:
        cursor.execute("SELECT event, payload FROM partner_webhook_outbox ORDER BY id")
        return [(event, payload if isinstance(payload, dict) else json.loads(payload))
                for event, payload in cursor.fetchall()]


def _link(w, external='tez-u-1', email=ANNA_MAIL, name='Анна (Тез)'):
    result = w.partner.start_link(w.key, {'external_user_id': external, 'email': email, 'name': name})
    return result, w.mailer.last_code()


def _linked(w, external='tez-u-1', email=ANNA_MAIL):
    result, code = _link(w, external, email)
    return w.partner.confirm_link(w.key, result['link']['id'], code)


def _payload(w, **extra):
    payload = {'external_id': 'chat-msg-1', 'author': {'external_user_id': 'tez-u-1'}, 'reason_id': w.unfreeze,
               'text': 'Водителю нужно разморозить баланс', 'order_number': 'A-1001',
               'fields': {'f1': '5000', 'f2': 'Kaspi'},
               'account': {'kind': 'driver', 'id': 70001, 'name': 'Сериков Ерлан', 'phone': '+7 701 555 12 34',
                           'city': 'Алматы'},
               'chat': {'id': 'chat-991', 'message_id': 'm-77', 'title': 'Чат с водителем',
                        'url': 'https://tez-admin.tezapp.org/#/chats/991'}}
    payload.update(extra)
    return payload


# ─── Связь аккаунта Тез с учёткой ────────────────────────────────────────────

def test_link_by_email_code(world):
    w = world
    result, code = _link(w)
    assert result['link']['status'] == rules.LINK_PENDING and result['delivery']['email'] is True
    assert result['delivery']['email_masked'] == 'an***@example.com'
    # До подтверждения партнёр не узнаёт, что за сотрудник за этой почтой.
    assert result['link']['operator'] is None
    mail = w.mailer.sent[-1]
    assert mail['to'] == ANNA_MAIL and 'Анна Оператор' in mail['text'] and 'tez-u-1' in mail['text']
    with w.db._get_cursor() as cursor:
        cursor.execute("SELECT code_hash FROM client_card_partner_links WHERE id = %s", (result['link']['id'],))
        stored = cursor.fetchone()[0]
    # В базе только хеш, а не сам код.
    assert code not in stored and len(stored) == 64
    link = w.partner.confirm_link(w.key, result['link']['id'], code[:3] + ' ' + code[3:])
    assert link['status'] == rules.LINK_ACTIVE and link['operator'] == {'id': ANNA, 'name': 'Анна Оператор'}
    # Повторное подтверждение того же кода — та же связь, без ошибки.
    assert w.partner.confirm_link(w.key, result['link']['id'], code)['status'] == rules.LINK_ACTIVE
    # Повторная просьба той же почтой — «уже связан», письмо второй раз не уходит.
    sent = len(w.mailer.sent)
    again = w.partner.start_link(w.key, {'external_user_id': 'tez-u-1', 'email': ANNA_MAIL})
    assert again['already_linked'] is True and len(w.mailer.sent) == sent


def test_link_email_must_belong_to_one_working_employee_of_the_department(world):
    w = world
    for email, code in (('nobody@example.com', 'CC_EMAIL_NOT_FOUND'), ('stranger@example.com', 'CC_EMAIL_NOT_FOUND'),
                        ('gone@example.com', 'CC_EMAIL_NOT_FOUND'), ('twin@example.com', 'CC_EMAIL_AMBIGUOUS'),
                        ('not-an-email', 'CC_INVALID')):
        with pytest.raises(PartnerError) as error:
            w.partner.start_link(w.key, {'external_user_id': 'x-%s' % code, 'email': email})
        assert error.value.code == code, email
    # Личная почта из карточки тоже годится.
    result, _code = _link(w, 'tez-u-2', BORIS_MAIL)
    assert result['delivery']['email'] is True


def test_wrong_code_counts_attempts_and_locks(world):
    w = world
    result, code = _link(w)
    wrong = '000000' if code != '000000' else '111111'
    for left in (4, 3, 2, 1):
        with pytest.raises(PartnerError) as error:
            w.partner.confirm_link(w.key, result['link']['id'], wrong)
        assert error.value.code == 'CC_LINK_CODE_WRONG' and error.value.extra['attempts_left'] == left
    with pytest.raises(PartnerError) as error:
        w.partner.confirm_link(w.key, result['link']['id'], wrong)
    assert error.value.code == 'CC_LINK_ATTEMPTS' and error.value.status == 410
    # Даже верный код после этого не действует.
    with pytest.raises(PartnerError) as error:
        w.partner.confirm_link(w.key, result['link']['id'], code)
    assert error.value.code == 'CC_LINK_EXPIRED'


def test_code_expires_and_new_code_replaces_old(world):
    w = world
    first, first_code = _link(w)
    second, second_code = _link(w)
    with pytest.raises(PartnerError) as error:
        w.partner.confirm_link(w.key, first['link']['id'], first_code)
    assert error.value.code == 'CC_LINK_EXPIRED'
    w.clock.tick(minutes=rules.LINK_CODE_TTL_MIN + 1)
    with pytest.raises(PartnerError) as error:
        w.partner.confirm_link(w.key, second['link']['id'], second_code)
    assert error.value.code == 'CC_LINK_EXPIRED'


def test_code_requests_are_limited_per_hour(world):
    w = world
    for _ in range(rules.LINK_STARTS_PER_HOUR):
        _link(w)
    with pytest.raises(PartnerError) as error:
        _link(w)
    assert error.value.code == 'CC_LINK_TOO_MANY' and error.value.status == 429
    w.clock.tick(minutes=61)
    _link(w)


def test_without_mail_the_employee_confirms_in_the_portal(world):
    w = world
    w.mailer.ok = False
    result, _code = _link(w)
    assert result['delivery'] == {'email': False, 'email_masked': 'an***@example.com',
                                  'email_error': 'not_configured', 'portal': True}
    mine = w.partner.portal_links(w.ctx(ANNA), TEZ)['mine']
    assert [(item['id'], item['status']) for item in mine] == [(result['link']['id'], rules.LINK_PENDING)]
    # Чужую просьбу подтвердить нельзя.
    with pytest.raises(CardError):
        w.partner.portal_confirm(w.ctx(BORIS), result['link']['id'])
    _subscribe(w)
    confirmed = w.partner.portal_confirm(w.ctx(ANNA), result['link']['id'])
    assert confirmed['status'] == rules.LINK_ACTIVE
    events = _outbox_events(w)
    assert [event for event, _ in events] == ['link.confirmed']
    assert events[0][1]['link']['operator'] == {'id': ANNA, 'name': 'Анна Оператор'}


def test_employee_declines_and_revokes(world):
    w = world
    result, code = _link(w)
    declined = w.partner.portal_decline(w.ctx(ANNA), result['link']['id'])
    assert declined['status'] == rules.LINK_DECLINED
    with pytest.raises(PartnerError) as error:
        w.partner.confirm_link(w.key, result['link']['id'], code)
    assert error.value.code == 'CC_LINK_DECLINED'
    link = _linked(w)
    _subscribe(w)
    # Руководитель отдела снимает связь; чужой — нет.
    with pytest.raises(CardError):
        w.partner.portal_revoke(w.ctx(BORIS), link['id'], department_ids=[])
    revoked = w.partner.portal_revoke(w.ctx(HEAD), link['id'], department_ids=[TEZ])
    assert revoked['status'] == rules.LINK_REVOKED
    assert [event for event, _ in _outbox_events(w)] == ['link.revoked']
    with pytest.raises(PartnerError) as error:
        w.partner.create_request(w.key, _payload(w))
    assert error.value.code == 'CC_AUTHOR_NOT_LINKED'


def test_relinking_replaces_the_author(world):
    w = world
    first = _linked(w, email=ANNA_MAIL)
    second = _linked(w, email=BORIS_MAIL)
    assert second['operator']['id'] == BORIS
    links = w.partner.links(w.key)['items']
    assert [(item['id'], item['status']) for item in links] == [(second['id'], rules.LINK_ACTIVE)]
    with w.db._get_cursor() as cursor:
        old = pq.get_link(cursor, first['id'])
    assert old['status'] == rules.LINK_REVOKED and old['close_reason'] == 'relinked'


# ─── Запрос из чата ──────────────────────────────────────────────────────────

def test_request_from_chat_is_authored_by_the_linked_employee(world):
    w = world
    _linked(w)
    _subscribe(w)
    document, duplicate, error = w.partner.create_request(w.key, _payload(w))
    assert duplicate is False and error is None
    assert document['source'] == rules.SOURCE_TEZ_CHAT and document['source_label'] == 'Чат Тез'
    assert document['author'] == {'operator_id': ANNA, 'name': 'Анна Оператор', 'external_user_id': 'tez-u-1'}
    # Отдел и тип подставлены по причине — как в окне запроса карточки.
    assert document['destination'] == {'id': w.destination, 'title': 'L2 (ООЗ)'}
    assert document['type'] == {'id': w.type_id, 'title': 'Финансовые запросы'}
    assert document['reason']['id'] == w.unfreeze
    assert document['reason']['title'] == 'Запрос → L2 (ООЗ) → Финансовые запросы → Разморозка баланса'
    assert [field['value'] for field in document['fields']] == ['5000', 'Kaspi']
    assert document['account']['kind'] == 'driver' and document['account']['id'] == 70001
    assert document['phone'] == '+7 701 555-12-34' and document['city'] == 'Алматы'
    assert document['chat']['id'] == 'chat-991' and document['status'] == 'new'
    assert document['due']['accept_by'] == '2026-12-18T10:15:00+05:00'
    # Отдел видит его в Telegram-группе с источником.
    text = w.outbox.messages[-1]['text']
    assert 'Источник:</b> Чат Тез · Чат с водителем' in text
    # Сотрудник видит его у себя в разделе, отдел-получатель — в очереди.
    rows, _more, _names = w.svc.list_requests(w.ctx(ANNA))
    assert [row['id'] for row in rows] == [document['id']]
    assert rows[0]['source'] == rules.SOURCE_TEZ_CHAT and rows[0]['card_id'] is None
    public = card_routes.public_request(rows[0])
    assert public['source_label'] == 'Чат Тез'
    assert public['source_chat'] == {'title': 'Чат с водителем', 'url': 'https://tez-admin.tezapp.org/#/chats/991',
                                     'author': 'Анна (Тез)'}
    # Фильтр «Источник» в списке раздела.
    rows, _more, _names = w.svc.list_requests(w.ctx(HEAD), filters={'source': rules.SOURCE_CARD})
    assert rows == []
    rows, _more, _names = w.svc.list_requests(w.ctx(HEAD), filters={'source': rules.SOURCE_TEZ_CHAT,
                                                                     'category_nodes': [w.unfreeze]})
    assert [row['id'] for row in rows] == [document['id']]
    events = _outbox_events(w)
    assert [event for event, _ in events] == ['request.created']
    assert events[0][1]['request']['id'] == document['id']


def test_same_external_id_returns_the_same_request(world):
    w = world
    _linked(w)
    first, _dup, _err = w.partner.create_request(w.key, _payload(w))
    sent = len(w.outbox.messages)
    second, duplicate, _err = w.partner.create_request(w.key, _payload(w, text='Другой текст'))
    assert duplicate is True and second['id'] == first['id'] and second['text'] == first['text']
    assert len(w.outbox.messages) == sent
    assert w.partner.get_by_external(w.key, 'chat-msg-1')['id'] == first['id']


def test_form_rules_are_the_card_rules(world):
    w = world
    _linked(w)
    with pytest.raises(PartnerError) as error:
        w.partner.create_request(w.key, _payload(w, fields={'f2': 'Наличные'}, order_number=''))
    assert error.value.code == 'CC_INVALID'
    assert set(error.value.fields) == {'fields.f1', 'fields.f2', 'order_number'}
    with pytest.raises(PartnerError) as error:
        w.partner.create_request(w.key, _payload(w, reason_id=w.finance))
    assert error.value.fields == {'reason_id': 'Выберите подтему'}
    # Причина клиента к водителю не подходит.
    with pytest.raises(PartnerError) as error:
        w.partner.create_request(w.key, _payload(w, reason_id=w.client_root))
    assert error.value.fields == {'reason_id': 'Причина из другой ветки'}
    with pytest.raises(PartnerError) as error:
        w.partner.create_request(w.key, _payload(w, reason_id=None))
    assert error.value.fields == {'reason_id': 'Обязательно'}
    with pytest.raises(PartnerError) as error:
        w.partner.create_request(w.key, _payload(w, chat={'url': 'https://evil.example/x'}))
    assert 'chat' in error.value.fields
    with pytest.raises(PartnerError) as error:
        w.partner.create_request(w.key, _payload(w, author={'external_user_id': 'tez-unknown'}))
    assert error.value.code == 'CC_AUTHOR_NOT_LINKED' and error.value.status == 403


def test_fired_employee_link_stops_working(world):
    w = world
    _linked(w)
    with w.db._get_cursor() as cursor:
        cursor.execute("UPDATE users SET status = 'fired' WHERE id = %s", (ANNA,))
    with pytest.raises(PartnerError) as error:
        w.partner.create_request(w.key, _payload(w))
    assert error.value.code == 'CC_AUTHOR_INACTIVE'


def test_files_go_with_the_request(world):
    w = world
    _linked(w)
    content = base64.b64encode(b'\x89PNG fake screenshot').decode('ascii')
    document, _dup, _err = w.partner.create_request(
        w.key, _payload(w, files=[{'name': 'screen.png', 'mime': 'image/png',
                                   'content_base64': 'data:image/png;base64,' + content}]))
    files = [item for item in document['messages'] if item.get('file')]
    assert len(files) == 1 and files[0]['file']['name'] == 'screen.png' and files[0]['via_api'] is True
    assert w.outbox.files and w.outbox.files[-1]['name'] == 'screen.png'
    found = w.partner.request_file(w.key, document['id'], files[0]['file']['message_id'])
    assert found['url'].startswith('https://storage.example/')
    with pytest.raises(PartnerError) as error:
        w.partner.create_request(w.key, _payload(w, external_id='chat-msg-2',
                                                 files=[{'name': 'x.png', 'content_base64': '%%%'}]))
    assert error.value.code == 'CC_INVALID'


# ─── Жизнь запроса и события ─────────────────────────────────────────────────

def test_lifecycle_events_reach_the_partner_once(world):
    w = world
    _linked(w)
    _subscribe(w)
    document, _dup, _err = w.partner.create_request(w.key, _payload(w))
    request_id = document['id']
    lead, executor = w.ctx(LEAD), w.ctx(EXEC)
    w.clock.tick(minutes=5)
    w.svc.take_request(executor, request_id)
    w.svc.set_request_stage(executor, request_id, rules.STAGE_NEEDS_INFO)
    w.svc.reply(executor, request_id, body='Пришлите скрин баланса')
    # Сотрудник отвечает из чата Тез — партнёру это событием не возвращается.
    reply, duplicate, _err = w.partner.post_message(w.key, request_id, {
        'author': {'external_user_id': 'tez-u-1'}, 'external_id': 'chat-msg-5', 'text': 'Скрин в приложении'})
    assert duplicate is False and reply['messages'][-1]['via_api'] is True
    again, duplicate, _err = w.partner.post_message(w.key, request_id, {
        'author': {'external_user_id': 'tez-u-1'}, 'external_id': 'chat-msg-5', 'text': 'Скрин в приложении'})
    assert duplicate is True and len(again['messages']) == len(reply['messages'])
    w.svc.correct_topic(lead, request_id, category_id=w.root, subcategory_id=w.other)
    w.svc.set_request_stage(executor, request_id, rules.STAGE_RESOLVED, resolution='Баланс разморожен')
    reopened = w.partner.reopen(w.key, request_id, {'author': {'external_user_id': 'tez-u-1'},
                                                     'reason': 'Снова заморожен'})
    assert reopened['status'] == rules.STAGE_IN_WORK and reopened['reopen_count'] == 1
    events = _outbox_events(w)
    names = [event for event, _ in events]
    assert names == ['request.created', 'request.assigned', 'request.status_changed', 'request.message',
                     'request.reason_changed', 'request.status_changed']
    by_name = {}
    for event, payload in events:
        by_name.setdefault(event, []).append(payload)
    assert by_name['request.assigned'][0]['change']['kind'] == 'taken'
    assert by_name['request.assigned'][0]['change']['assignee'] == {'name': 'Исполнитель L2'}
    assert by_name['request.status_changed'][0]['change']['status'] == 'needs_info'
    message = by_name['request.message'][0]['message']
    assert message['side'] == 'department' and message['text'] == 'Пришлите скрин баланса'
    closed = by_name['request.status_changed'][1]['change']
    assert closed == {'status': 'resolved', 'status_label': 'Решён', 'closed': True,
                      'resolution': 'Баланс разморожен', 'by': {'name': 'Исполнитель L2'},
                      'at': '2026-12-18T10:05:00+05:00'}
    # Версия растёт: у каждого следующего события снимок не старее прошлого.
    versions = [payload['request']['version'] for _event, payload in events]
    assert versions == sorted(versions)
    # Сторож ничего не дублирует.
    w.clock.tick(minutes=1)
    assert w.partner.sweep()['events'] == 0
    assert len(_outbox_events(w)) == len(events)


def test_sweeper_picks_up_what_the_hook_missed(world):
    w = world
    _linked(w)
    _subscribe(w)
    document, _dup, _err = w.partner.create_request(w.key, _payload(w))
    w.svc.set_request_change_hook(None)
    w.svc.take_request(w.ctx(EXEC), document['id'])
    assert [event for event, _ in _outbox_events(w)] == ['request.created']
    w.clock.tick(seconds=30)
    assert w.partner.sweep() == {'requests': 1, 'events': 1}
    assert [event for event, _ in _outbox_events(w)] == ['request.created', 'request.assigned']


def test_event_filter_and_ping(world):
    w = world
    _linked(w)
    _subscribe(w, events=['request.status_changed'])
    document, _dup, _err = w.partner.create_request(w.key, _payload(w))
    w.svc.take_request(w.ctx(EXEC), document['id'])
    w.svc.set_request_stage(w.ctx(EXEC), document['id'], rules.STAGE_FAILED, resolution='Дубль')
    events = _outbox_events(w)
    assert [event for event, _ in events] == ['request.status_changed']
    assert events[0][1]['change']['status'] == 'cancelled' and events[0][1]['request']['status'] == 'cancelled'
    assert w.partner.ping(w.key_id) == 1


def test_list_and_account_requests(world):
    w = world
    _linked(w)
    _linked(w, 'tez-u-2', BORIS_MAIL)
    first, _d, _e = w.partner.create_request(w.key, _payload(w))
    w.clock.tick(minutes=1)
    second, _d, _e = w.partner.create_request(w.key, _payload(
        w, external_id='chat-msg-2', author={'external_user_id': 'tez-u-2'}, chat={'id': 'chat-992'},
        reason_id=w.other, fields={}, order_number=''))
    w.clock.tick(minutes=1)
    w.svc.set_request_stage(w.ctx(LEAD), second['id'], rules.STAGE_RESOLVED, resolution='Готово')
    page = w.partner.list_requests(w.key, limit=1)
    assert [item['id'] for item in page['items']] == [second['id']] and page['next_cursor']
    page = w.partner.list_requests(w.key, limit=1, cursor_token=page['next_cursor'])
    assert [item['id'] for item in page['items']] == [first['id']] and page['next_cursor'] is None
    assert [item['id'] for item in w.partner.list_requests(w.key, status='open')['items']] == [first['id']]
    assert [item['id'] for item in w.partner.list_requests(w.key, status='resolved')['items']] == [second['id']]
    assert [item['id'] for item in w.partner.list_requests(w.key, author='tez-u-2')['items']] == [second['id']]
    assert [item['id'] for item in w.partner.list_requests(w.key, chat_id='chat-991')['items']] == [first['id']]
    open_rows = w.partner.account_requests(w.key, 'driver', 70001)['items']
    assert [item['id'] for item in open_rows] == [first['id']]
    assert w.partner.account_requests(w.key, 'passenger', 70001)['items'] == []


def test_reopen_only_by_the_author_and_only_closed(world):
    w = world
    _linked(w)
    _linked(w, 'tez-u-2', BORIS_MAIL)
    document, _d, _e = w.partner.create_request(w.key, _payload(w))
    with pytest.raises(PartnerError) as error:
        w.partner.reopen(w.key, document['id'], {'author': {'external_user_id': 'tez-u-1'}})
    assert error.value.code == 'CC_REOPEN_FORBIDDEN'
    w.svc.set_request_stage(w.ctx(LEAD), document['id'], rules.STAGE_RESOLVED, resolution='Готово')
    with pytest.raises(PartnerError) as error:
        w.partner.reopen(w.key, document['id'], {'author': {'external_user_id': 'tez-u-2'}})
    assert error.value.code == 'CC_REOPEN_FORBIDDEN'
    with pytest.raises(PartnerError) as error:
        w.partner.post_message(w.key, document['id'], {'author': {'external_user_id': 'tez-u-1'}, 'text': 'Ещё'})
    assert error.value.code == 'CC_REQUEST_CLOSED'


def test_foreign_requests_are_invisible_to_the_key(world):
    w = world
    _linked(w)
    with w.db._get_cursor() as cursor:
        other_key = partner_keys_queries.create_key(
            cursor, name='Другой', key_hash=partner_keys_keys.digest('otpk_' + 'O' * 40),
            key_mark='oooooooo', scopes=[partner_scopes.CC_REQUESTS], otp_role='operator', department_id=TEZ,
            created_by=None)
        other = partner_keys_queries.get_key(cursor, other_key)
    document, _d, _e = w.partner.create_request(w.key, _payload(w))
    with pytest.raises(PartnerError) as error:
        w.partner.get_request(other, document['id'])
    assert error.value.code == 'CC_NOT_FOUND'
    assert w.partner.list_requests(other)['items'] == []
    # Чужая связь чужому ключу не служит.
    with pytest.raises(PartnerError) as error:
        w.partner.create_request(other, _payload(w))
    assert error.value.code == 'CC_AUTHOR_NOT_LINKED'


# ─── Обращения из чата без запроса (v1.1) ────────────────────────────────────

def _contact(w, **extra):
    body = {'author': {'external_user_id': 'tez-u-1'}, 'reasons': [w.unfreeze, w.other],
            'account': {'kind': 'driver', 'id': 70001, 'name': 'Сериков Ерлан', 'phone': '+7 701 555 12 34',
                        'city': 'Алматы'},
            'comment': 'Спросил про баланс', 'chat': {'id': '991', 'title': 'Чат с водителем'},
            'started_at': '2026-12-18T09:50:00+05:00', 'closed_at': '2026-12-18T09:58:00+05:00'}
    body.update(extra)
    return body


def test_chat_contact_goes_to_the_journal_and_the_report(world):
    w = world
    _linked(w)
    contact, created = w.partner.put_contact(w.key, 'contact-991', _contact(w))
    assert created is True and contact['status'] == 'saved'
    assert [item['id'] for item in contact['reasons']] == [w.unfreeze, w.other]
    assert contact['reasons'][0]['title'] == 'Запрос → L2 (ООЗ) → Финансовые запросы → Разморозка баланса'
    assert contact['author'] == {'operator_id': ANNA, 'name': 'Анна Оператор', 'external_user_id': 'tez-u-1'}
    assert contact['phone'] == '+7 701 555-12-34' and contact['city'] == 'Алматы'
    assert (contact['started_at'], contact['closed_at']) == ('2026-12-18T09:50:00+05:00', '2026-12-18T09:58:00+05:00')
    with w.db._get_cursor() as cursor:
        rows, _more = queries.journal(cursor, TEZ, now=w.clock())
        report = queries.report(cursor, TEZ, date_from=datetime(2026, 12, 18), date_to=datetime(2026, 12, 19))
    assert [row['id'] for row in rows] == [contact['id']]
    card = card_routes.public_card(rows[0], w.clock())
    # В журнале и окне обращения — «Чат Тез», не звонок и не WhatsApp «Чатов Тез».
    assert card['direction'] == rules.DIRECTION_CHAT and card['direction_label'] == 'Чат Тез'
    assert card['source'] == rules.SOURCE_TEZ_CHAT and card['comment'] == 'Спросил про баланс'
    assert report['totals']['chats'] == 1 and report['totals']['done'] == 1 and report['totals']['drivers'] == 1
    counted = {item['id']: item for item in _flat(report['categories'])}
    assert counted[w.unfreeze]['count'] == 1 and counted[w.other]['count'] == 1


def _flat(nodes):
    for node in nodes or ():
        yield node
        yield from _flat(node.get('children'))


def test_contact_put_again_updates_and_delete_hides_it(world):
    w = world
    _linked(w)
    _linked(w, 'tez-u-2', BORIS_MAIL)
    first, _created = w.partner.put_contact(w.key, 'contact-991', _contact(w, reasons=[w.unfreeze]))
    w.clock.tick(minutes=3)
    # Чат продолжился, его взял другой оператор — то же обращение, причины и автор новые.
    again, created = w.partner.put_contact(w.key, 'contact-991', _contact(
        w, author={'external_user_id': 'tez-u-2'}, reasons=[w.other], comment='Перевёл в L2'))
    assert created is False and again['id'] == first['id']
    assert [item['id'] for item in again['reasons']] == [w.other]
    assert again['author']['operator_id'] == BORIS and again['comment'] == 'Перевёл в L2'
    # Запрос по этому обращению — под ним, как запрос карточки звонка.
    request, _dup, _err = w.partner.create_request(w.key, _payload(w, contact_external_id='contact-991'))
    assert request['contact_external_id'] == 'contact-991'
    assert w.partner.get_contact(w.key, 'contact-991')['requests'] == [{'id': request['id'], 'status': 'new'}]
    with w.db._get_cursor() as cursor:
        assert queries.get_request(cursor, request['id'])['card_id'] == first['id']
    deleted = w.partner.delete_contact(w.key, 'contact-991')
    assert deleted['status'] == 'deleted'
    with w.db._get_cursor() as cursor:
        rows, _more = queries.journal(cursor, TEZ, now=w.clock())
    assert rows == []
    # Запрос по удалённому обращению не заводится; сам прежний запрос живёт.
    with pytest.raises(PartnerError) as error:
        w.partner.create_request(w.key, _payload(w, external_id='chat-msg-9', contact_external_id='contact-991'))
    assert error.value.fields == {'contact_external_id': 'Нет такого обращения'}
    # Повторный PUT возвращает обращение в отчёты.
    revived, created = w.partner.put_contact(w.key, 'contact-991', _contact(w))
    assert created is False and revived['status'] == 'saved'


def test_contact_rules(world):
    w = world
    _linked(w)
    with w.db._get_cursor() as cursor:
        outgoing = queries.create_category(cursor, TEZ, title='Обзвон', parent_id=None, by=HEAD, now=w.clock(),
                                           direction=rules.DIRECTION_OUT)
    for body, field in ((_contact(w, reasons=[]), 'reasons'), (_contact(w, reasons=[w.finance]), 'reasons'),
                        (_contact(w, reasons=[outgoing]), 'reasons'), (_contact(w, reasons=[w.client_root]), 'reasons'),
                        (_contact(w, account={'kind': 'none'}, phone=None), 'phone'),
                        (_contact(w, started_at='2099-01-01T00:00:00+05:00'), 'started_at'),
                        (_contact(w, reasons=[w.unfreeze] * 6), 'reasons')):
        with pytest.raises(PartnerError) as error:
            w.partner.put_contact(w.key, 'contact-x', body)
        assert error.value.code == 'CC_INVALID' and field in (error.value.fields or {}), (field, error.value.fields)
    # Причины исходящих звонков в справочник чата не входят.
    catalog = w.partner.catalog()
    assert outgoing not in {node['id'] for node in _flat(catalog['reasons'])}
    # Без аккаунта — любая ветка причин, номер обязателен.
    contact, _created = w.partner.put_contact(w.key, 'contact-y', _contact(
        w, account={'kind': 'none'}, phone='+7 702 555 00 11', reasons=[w.client_root]))
    assert contact['account'] is None and contact['phone'] == '+7 702 555-00-11'
    with pytest.raises(PartnerError) as error:
        w.partner.get_contact(w.key, 'contact-missing')
    assert error.value.code == 'CC_NOT_FOUND'


# ─── Справочник ──────────────────────────────────────────────────────────────

def test_catalog_describes_the_form_and_changes_version(world):
    w = world
    catalog = w.partner.catalog()
    assert catalog['department'] == {'id': TEZ, 'title': 'Тез КЦ'}
    destination = catalog['destinations'][0]
    assert destination['title'] == 'L2 (ООЗ)' and destination['telegram_group'] is True
    request_type = destination['types'][0]
    assert request_type['order_number_required'] is True
    assert [field['key'] for field in request_type['fields']] == ['f1', 'f2']
    leaf = catalog['reasons'][0]['children'][0]['children'][0]['children'][0]
    assert leaf['id'] == w.unfreeze and leaf['selectable'] is True
    assert leaf['route'] == {'destination_id': w.destination, 'type_id': w.type_id, 'by': 'reason'}
    assert [item['code'] for item in catalog['statuses']] == list(partner_module.PARTNER_STATUSES)
    assert w.partner.catalog()['version'] == catalog['version']
    _subscribe(w)
    assert w.partner.watch_catalog() == 1
    assert w.partner.watch_catalog() == 0
    with w.db._get_cursor() as cursor:
        queries.update_request_type(cursor, w.type_id, {'title': 'Финансы'}, now=w.clock())
    assert w.partner.catalog()['version'] != catalog['version']
    assert w.partner.watch_catalog() == 1
    events = [event for event, _ in _outbox_events(w)]
    assert events == ['catalog.changed', 'catalog.changed']


# ─── Ручки по ключу ──────────────────────────────────────────────────────────

def _client(w):
    app = Flask(__name__)
    app.register_blueprint(build_cc_partner_blueprint(db=w.db, partner=w.partner, environ={}))
    return app.test_client()


@pytest.fixture()
def keys_in_test_schema(monkeypatch):
    """Проверка схемы ключей ищет таблицы в public, а тест живёт в своей схеме."""
    monkeypatch.setattr(partner_keys_schema, 'schema_is_ready', lambda cursor: True)


def test_http_contract(world, keys_in_test_schema):
    w = world
    client = _client(w)
    headers = {'X-Api-Key': SECRET}
    assert client.get('/api/cc-requests/ping').status_code == 401
    ping = client.get('/api/cc-requests/ping', headers=headers)
    assert ping.status_code == 200 and ping.get_json()['events'][0] == 'request.created'
    catalog = client.get('/api/cc-requests/catalog', headers=headers)
    etag = catalog.headers['ETag']
    assert catalog.status_code == 200
    assert client.get('/api/cc-requests/catalog', headers=dict(headers, **{'If-None-Match': etag})).status_code == 304
    started = client.post('/api/cc-requests/links', headers=headers,
                          json={'external_user_id': 'tez-u-1', 'email': ANNA_MAIL})
    assert started.status_code == 201
    link_id = started.get_json()['link']['id']
    wrong = client.post('/api/cc-requests/links/%d/confirm' % link_id, headers=headers, json={'code': '12'})
    assert wrong.status_code == 400 and wrong.get_json()['code'] == 'CC_INVALID'
    confirmed = client.post('/api/cc-requests/links/%d/confirm' % link_id, headers=headers,
                            json={'code': w.mailer.last_code()})
    assert confirmed.status_code == 200 and confirmed.get_json()['link']['status'] == 'active'
    assert client.get('/api/cc-requests/links/tez-u-1', headers=headers).get_json()['link']['status'] == 'active'
    created = client.post('/api/cc-requests/requests', headers=headers, json=_payload(w))
    assert created.status_code == 201, created.get_json()
    request_id = created.get_json()['request']['id']
    duplicate = client.post('/api/cc-requests/requests', headers=headers, json=_payload(w))
    assert duplicate.status_code == 200 and duplicate.get_json()['duplicate'] is True
    invalid = client.post('/api/cc-requests/requests', headers=headers, json=_payload(w, external_id='x2', fields={}))
    assert invalid.status_code == 400 and invalid.get_json()['fields']['fields.f1']
    multipart = client.post('/api/cc-requests/requests/%d/messages' % request_id, headers=headers, data={
        'payload': json.dumps({'author': {'external_user_id': 'tez-u-1'}, 'text': 'Файл ниже'}),
        'files': (__import__('io').BytesIO(b'pdf-bytes'), 'act.pdf')}, content_type='multipart/form-data')
    assert multipart.status_code == 201, multipart.get_json()
    one = client.get('/api/cc-requests/requests/%d' % request_id, headers=headers).get_json()['request']
    assert [item['file']['name'] for item in one['messages'] if item.get('file')] == ['act.pdf']
    assert client.get('/api/cc-requests/requests/999999', headers=headers).status_code == 404
    listed = client.get('/api/cc-requests/requests?status=open', headers=headers).get_json()
    assert [item['id'] for item in listed['items']] == [request_id]
    put = client.put('/api/cc-requests/webhook', headers=headers, json={'url': 'https://tez.example/hook'})
    assert put.status_code == 200 and put.get_json()['secret']
    assert client.post('/api/cc-requests/webhook/test', headers=headers).get_json()['status'] == 'queued'
    assert client.delete('/api/cc-requests/links/tez-u-1', headers=headers).get_json()['link']['status'] == 'revoked'
    # Журнал ключа пишется на каждый вызов.
    with w.db._get_cursor() as cursor:
        cursor.execute("SELECT COUNT(*) FROM partner_key_calls WHERE key_id = %s AND scope = %s",
                       (w.key_id, partner_scopes.CC_REQUESTS))
        assert cursor.fetchone()[0] >= 12


def test_key_without_the_scope_is_forbidden(world, keys_in_test_schema):
    w = world
    with w.db._get_cursor() as cursor:
        partner_keys_queries.set_scopes(cursor, w.key_id, [partner_scopes.KNOWLEDGE])
    response = _client(w).get('/api/cc-requests/ping', headers={'X-Api-Key': SECRET})
    assert response.status_code == 403 and response.get_json()['code'] == 'CC_FORBIDDEN'
