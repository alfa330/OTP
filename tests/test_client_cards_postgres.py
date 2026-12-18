# -*- coding: utf-8 -*-
"""«Карточка клиента» на настоящем Postgres: CLIENT_CARDS_TEST_PORT — порт локального кластера.

Правила и права без базы проверяет tests/test_client_cards.py. Здесь — настоящие схема и
запросы и сценарии сервиса поверх них: карточка звонка, привязка аккаунта к номеру, причины,
запросы в группу с ответами, алерты, отчёт. TEZ APP и Telegram подставные.

Ни боевых учёток, ни импорта приложения: только 127.0.0.1, своя схема со случайным именем,
в конце она удаляется. Люди и номера выдуманы.

    CLIENT_CARDS_TEST_PORT=55481 python -m pytest tests/test_client_cards_postgres.py
"""

import contextlib
import os
import uuid
from datetime import datetime, timedelta
from io import BytesIO
from urllib.parse import quote, unquote

import pytest
from openpyxl import load_workbook

from client_cards import (
    access, exports, queries, records, report, routes, rules, schema, service as service_module, transport,
)
from client_cards.service import CardError, ClientCardsService
from client_cards.tez import SOURCE_ACCOUNTS, SOURCE_FIRST_ORDERS

PORT = os.environ.get('CLIENT_CARDS_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (CLIENT_CARDS_TEST_PORT)')

TEZ, OP, OOZ = 560, 367, 2008
XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
SUPER, HEAD, SV, ANNA, BORIS, SALES, OUTSIDER = 1, 300, 3, 30, 31, 40, 50
# Глава отдела обработки запросов: ведёт доску «Запросы» Тез КЦ поимённо (access.BOARD_USER_IDS
# в тестах подменён на эту выдуманную учётку).
BOARDER = 60
GROUP_TP, GROUP_OP = 34, 35
CHAT_FINANCE, CHAT_ALERTS = -1001, -1002
PHONE = '77012345678'
OTHER_PHONE = '77075550011'

BASE_DDL = '''
    CREATE TABLE departments (id integer PRIMARY KEY, code text UNIQUE, name text NOT NULL,
                              head_user_id integer, is_active boolean DEFAULT TRUE);
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, role text NOT NULL,
                        status text DEFAULT 'working', department_id integer, telegram_id bigint,
                        sip_number text);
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
    INSERT INTO users (id, name, role, status, department_id, telegram_id) VALUES
        (1, 'Супер Админов', 'super_admin', 'working', NULL, NULL),
        (300, 'Глава Теза', 'admin', 'working', 560, 700300),
        (3, 'Старший Смены', 'sv', 'working', 560, NULL),
        (30, 'Анна Оператор', 'operator', 'working', 560, NULL),
        (31, 'Борис Оператор', 'operator', 'working', 560, NULL),
        (40, 'Продавец Теза', 'operator', 'working', 560, NULL),
        (50, 'Чужой Оператор', 'operator', 'working', 367, NULL),
        (60, 'Ведущий Доски', 'admin', 'working', 2008, NULL);
    UPDATE users SET sip_number = ' 930 ' WHERE id = 30;
    UPDATE users SET sip_number = '931' WHERE id = 31;
    INSERT INTO groups (id, name, department_id) VALUES
        (34, 'Тез КЦ - Тех поддержка', 560), (35, 'Tez КЦ - Отдел продаж', 560);
    INSERT INTO group_operator_memberships (group_id, operator_id, start_date) VALUES
        (34, 30, DATE '2026-01-01'), (34, 31, DATE '2026-01-01'), (35, 40, DATE '2026-01-01');
    INSERT INTO it_ticket_channels (chat_id, title, chat_type) VALUES
        (-1001, 'Тез · Финансы', 'supergroup'), (-1002, 'Тез · Руководители', 'supergroup');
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
    name = 'client_cards_' + uuid.uuid4().hex[:12]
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
            schema.init_client_cards_schema(cursor)
            # Повторный разворот ничего не ломает и не плодит строк.
            schema.init_client_cards_schema(cursor)
        yield store
    finally:
        with admin.cursor() as cur:
            cur.execute('DROP SCHEMA %s CASCADE' % name)
        admin.close()


class FakeTez:
    """Подставной TEZ APP: что отдать по номеру и по ID — задаёт тест."""

    def __init__(self, source=SOURCE_FIRST_ORDERS):
        self._source = source
        self.by_phone_reply = {}
        self.by_id_reply = {}
        self.calls = []
        self.forgotten = []

    def source(self):
        return self._source

    def admin_url(self):
        return rules.DEFAULT_ADMIN_URL

    def forget(self, phone=None):
        self.forgotten.append(phone)

    def by_phone(self, phone):
        self.calls.append(('phone', phone))
        reply = self.by_phone_reply.get(phone)
        if reply is not None:
            return reply
        return {'source': self._source, 'ok': True, 'error': None, 'accounts': [], 'driver_hint': None}

    def by_id(self, kind, tez_id):
        self.calls.append(('id', kind, tez_id))
        if self._source != SOURCE_ACCOUNTS:
            return {'source': self._source, 'ok': False, 'error': None, 'account': None}
        return {'source': self._source, 'ok': True, 'error': None,
                'account': self.by_id_reply.get((kind, tez_id))}


class Clock:
    def __init__(self, start):
        self.now = start

    def __call__(self):
        return self.now

    def tick(self, **kwargs):
        self.now += timedelta(**kwargs)
        return self.now


class Outbox:
    """Подставной Telegram: запоминает отправленное и раздаёт номера сообщений."""

    def __init__(self):
        self.messages = []
        self.files = []
        self.fail_chats = set()
        self.migrate = {}
        self._next = 1000

    def _id(self):
        self._next += 1
        return self._next

    def send_message(self, chat_id, text, *, reply_to_message_id=None):
        if chat_id in self.migrate:
            return None, transport.TelegramError('group chat was upgraded', self.migrate[chat_id])
        if chat_id in self.fail_chats:
            return None, transport.TelegramError('bot was kicked')
        message_id = self._id()
        self.messages.append({'chat_id': chat_id, 'text': text, 'reply_to': reply_to_message_id,
                              'message_id': message_id})
        return {'message_id': message_id}, None

    def send_file(self, chat_id, *, name, data, mime=None, kind=None, reply_to_message_id=None, caption=None):
        if chat_id in self.fail_chats:
            return None, transport.TelegramError('bot was kicked')
        message_id = self._id()
        self.files.append({'chat_id': chat_id, 'name': name, 'size': len(data), 'kind': kind,
                           'reply_to': reply_to_message_id, 'message_id': message_id})
        return {'message_id': message_id, 'document': {'file_id': 'tg-file-%d' % message_id}}, None


class FakeRecords:
    """Подставная АТС с записями разговоров: помнит, о чём её спросили, отдаёт, что велено."""

    def __init__(self):
        self.asked = []
        self.call_id = 'bn-1001'
        self.link = 'https://records.example/bn-1001.mp3'
        self.error = None

    def find(self, **kwargs):
        self.asked.append(('find', kwargs))
        if self.error:
            raise self.error
        return self.call_id

    def url(self, call_id):
        self.asked.append(('url', call_id))
        if self.error:
            raise self.error
        return self.link


class FakeStorage:
    """Подставное хранилище файлов: gs://-ссылки на байты в памяти."""

    def __init__(self):
        self.blobs = {}

    def gcs(self):
        return {'bucket_name': lambda: 'test-bucket', 'client': lambda: self}

    def bucket(self, name):
        return _Bucket(self, name)


class _Bucket:
    def __init__(self, storage, name):
        self.storage, self.name = storage, name

    def blob(self, path):
        return _Blob(self.storage, self.name, path)


class _Blob:
    def __init__(self, storage, bucket, path):
        self.storage, self.key = storage, (bucket, path)

    def upload_from_string(self, data, content_type=None):
        self.storage.blobs[self.key] = bytes(data)

    def exists(self):
        return self.key in self.storage.blobs

    def download_as_bytes(self):
        return self.storage.blobs[self.key]

    def delete(self):
        self.storage.blobs.pop(self.key, None)

    def generate_signed_url(self, **_kwargs):
        return 'https://storage.example/%s/%s?sig=1' % self.key


@pytest.fixture()
def world(db, monkeypatch):
    """Сервис с подставными TEZ APP, Telegram и хранилищем; раздел у Тез КЦ включён группе ТП."""
    outbox, storage = Outbox(), FakeStorage()
    monkeypatch.setattr(access, 'BOARD_USER_IDS', {'tez': (BOARDER,)})
    monkeypatch.setattr(transport, 'send_message', outbox.send_message)
    monkeypatch.setattr(transport, 'send_file', outbox.send_file)
    clock = Clock(datetime(2026, 11, 12, 10, 0, 0))
    tez = FakeTez()
    migrated = []
    call_records = FakeRecords()
    svc = ClientCardsService(cursor_factory=db._get_cursor, tez=tez, gcs=storage.gcs(), now=clock,
                             spawn=lambda work: work(),
                             migrate_chat=lambda old, new: migrated.append((old, new)),
                             record_sources={'tez': call_records})
    with db._get_cursor() as cursor:
        queries.save_settings(cursor, TEZ, {'enabled': True, 'group_ids': [GROUP_TP], 'wrapup_sec': 60},
                              by=HEAD, by_name='Глава Теза', now=clock())
        orders = queries.create_category(cursor, TEZ, title='Заказы', parent_id=None, by=HEAD, now=clock())
        no_orders = queries.create_category(cursor, TEZ, title='Не приходят заказы', parent_id=orders,
                                            by=HEAD, now=clock())
        cancel = queries.create_category(cursor, TEZ, title='Отмена заказа', parent_id=orders, by=HEAD,
                                         now=clock())
        money = queries.create_category(cursor, TEZ, title='Выплаты', parent_id=None, by=HEAD, now=clock())
        finance = queries.create_destination(
            cursor, TEZ, {'title': 'Финансы', 'chat_id': CHAT_FINANCE, 'chat_title': 'Тез · Финансы',
                          'mention_usernames': '@fin_lead'}, by=HEAD, now=clock())
        no_chat = queries.create_destination(cursor, TEZ, {'title': 'Модерация'}, by=HEAD, now=clock())

    class World:
        pass

    w = World()
    w.db, w.svc, w.tez, w.clock, w.outbox, w.storage, w.migrated = db, svc, tez, clock, outbox, storage, migrated
    w.records = call_records
    w.orders, w.no_orders, w.cancel, w.money = orders, no_orders, cancel, money
    w.finance, w.no_chat = finance, no_chat
    w.ctx = lambda user_id: svc.context(user_id)
    return w


def _driver(tez_id=12345, **extra):
    account = {'kind': rules.KIND_DRIVER, 'tez_id': tez_id, 'full_name': 'Иванов Иван', 'phone': PHONE,
               'city': 'Алматы', 'status': 'active', 'registered_at': datetime(2026, 11, 5, 14, 3),
               'last_order_at': datetime(2026, 11, 10, 18, 41), 'details': {}}
    account.update(extra)
    return account


def _fill(w, ctx, card_id, *, link='https://tez-admin.tezapp.org/#/show-driver?detail=driver%3A12345&view=overview', topic=None, comment=None):
    """Заполнить карточку до «можно сохранять»: ссылка на аккаунт и причина."""
    w.svc.attach_link(ctx, card_id, link)
    data = {'topics': [{'category_id': w.orders, 'subcategory_id': topic or w.no_orders}]}
    if comment is not None:
        data['comment'] = comment
    return w.svc.save_card(ctx, card_id, data)


# ─── Схема и права ───────────────────────────────────────────────────────────

def test_schema_seeds_tez_disabled(db):
    with db._get_cursor() as cursor:
        assert schema.schema_is_ready(cursor)
        settings = queries.get_settings(cursor, TEZ)
        assert settings['enabled'] is False and settings['wrapup_sec'] == rules.WRAPUP_DEFAULT_SEC
        assert settings['alerts'] == rules.normalize_alerts(None)
        assert queries.get_settings(cursor, OP) is None


def test_context_and_access_circle(world):
    w = world
    anna, sales, head, sv, sup, outsider = (w.ctx(x) for x in (ANNA, SALES, HEAD, SV, SUPER, OUTSIDER))
    # Карточка — операторам группы техподдержки; продавцу того же отдела телефон её не открывает.
    assert access.phone_card_enabled(anna) and not access.phone_card_enabled(sales)
    assert access.can_open_section(anna) and not access.can_open_section(sales)
    assert not access.can_open_section(outsider)
    # Глава отдела руководит разделом и карточку проверяет на себе, не числясь в группе.
    assert access.managed_department_ids(head) == [TEZ] and access.phone_card_enabled(head)
    assert access.managed_department_ids(sv) == [TEZ]
    # Админ, возглавляющий отдел, — руководитель отдела, а не администратор компании.
    assert not access.is_global_admin(head) and access.is_global_admin(sup)
    assert access.managed_department_ids(sup) == [TEZ] and not access.phone_card_enabled(sup)
    assert w.svc.phone_settings(ANNA) == {'enabled': True, 'wrapup_sec': 60}
    assert w.svc.phone_settings(SALES) == {'enabled': False}
    assert w.svc.phone_settings(OUTSIDER) == {'enabled': False}


def test_disabled_department_keeps_section_for_head_only(world):
    w = world
    with w.db._get_cursor() as cursor:
        queries.save_settings(cursor, TEZ, {'enabled': False}, by=HEAD, by_name='Глава', now=w.clock())
    assert not access.can_open_section(w.ctx(ANNA))
    assert access.can_open_section(w.ctx(HEAD)) and not access.phone_card_enabled(w.ctx(HEAD))
    with pytest.raises(CardError) as error:
        w.svc.open_call(w.ctx(ANNA), phone=PHONE, direction='in', call_key='c1')
    assert error.value.code == 'CARD_DISABLED' and error.value.status == 403


# ─── Карточка звонка ─────────────────────────────────────────────────────────

def test_call_opens_one_card_per_call(world):
    w = world
    ctx = w.ctx(ANNA)
    first = w.svc.open_call(ctx, phone='8 701 234-56-78', direction='in', call_key='call-1')
    again = w.svc.open_call(ctx, phone='+77012345678', direction='in', call_key='call-1')
    assert first['card']['id'] == again['card']['id']
    assert first['card']['phone'] == PHONE and first['card']['wrapup_sec'] == 60
    assert first['accounts'] == [] and first['account'] is None
    other = w.svc.open_call(ctx, phone=PHONE, direction='out', call_key='call-2')
    assert other['card']['id'] != first['card']['id'] and other['card']['direction'] == 'out'
    # Тот же идентификатор звонка у другого оператора — это другой звонок.
    boris = w.svc.open_call(w.ctx(BORIS), phone=PHONE, direction='in', call_key='call-1')
    assert boris['card']['id'] not in (first['card']['id'], other['card']['id'])
    with pytest.raises(CardError) as error:
        w.svc.open_call(ctx, phone='105', direction='in', call_key='call-3')
    assert error.value.code == 'CARD_BAD_PHONE'


def test_unanswered_call_voids_empty_card_but_keeps_a_noted_one(world):
    w = world
    ctx = w.ctx(ANNA)
    missed = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='m1')['card']['id']
    w.svc.attach_link(ctx, missed, 'admin.tezapp.org/admin/drivers/12345')
    bundle = w.svc.call_event(ctx, missed, 'ended')
    # Аккаунт выбрали ещё на гудках — записью оператора это не считается.
    assert bundle['card']['status'] == rules.STATUS_VOID
    with pytest.raises(CardError) as error:
        w.svc.save_card(ctx, missed, {'comment': 'поздно'})
    assert error.value.code == 'CARD_VOID'

    noted = w.svc.open_call(ctx, phone=PHONE, direction='out', call_key='m2')['card']['id']
    w.svc.save_card(ctx, noted, {'comment': 'не дозвонился, перезвонить после 18:00'})
    bundle = w.svc.call_event(ctx, noted, 'ended')
    assert bundle['card']['status'] == rules.STATUS_OPEN

    talked = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='m3')['card']['id']
    w.svc.call_event(ctx, talked, 'answered')
    bundle = w.svc.call_event(ctx, talked, 'ended')
    assert bundle['card']['status'] == rules.STATUS_OPEN and bundle['card']['ended_at'] == w.clock()
    # Чужой телефон события звонка не шлёт.
    with pytest.raises(CardError):
        w.svc.call_event(w.ctx(BORIS), talked, 'ended')


def test_link_binds_account_to_phone_and_next_call_finds_it(world):
    w = world
    ctx = w.ctx(ANNA)
    card_id = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='l1')['card']['id']
    with pytest.raises(CardError) as error:
        w.svc.attach_link(ctx, card_id, 'https://example.com/admin/drivers/1')
    assert error.value.code == 'CARD_BAD_LINK'
    bundle = w.svc.attach_link(ctx, card_id, 'https://admin.tezapp.org/admin/clients/67890?tab=orders')
    account = bundle['account']
    assert (account['kind'], account['tez_id']) == (rules.KIND_CLIENT, 67890)
    assert account['fetched_at'] is None and account['link']['origin'] == 'manual'
    assert bundle['card']['account_kind'] == rules.KIND_CLIENT
    assert w.tez.forgotten == [PHONE]

    # Тот же человек звонит снова с того же номера — и с другого, который привязывает другой оператор.
    again = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='l2')
    assert [(a['kind'], a['tez_id']) for a in again['accounts']] == [(rules.KIND_CLIENT, 67890)]
    assert again['card']['account_id'] is None
    other = w.svc.open_call(w.ctx(BORIS), phone=OTHER_PHONE, direction='in', call_key='l3')
    assert other['accounts'] == []
    linked = w.svc.attach_link(w.ctx(BORIS), other['card']['id'], 'admin.tezapp.org/admin/clients/67890')
    assert linked['account']['id'] == account['id']
    with w.db._get_cursor() as cursor:
        assert queries.account_phones(cursor, account['id']) == [PHONE, OTHER_PHONE]

    # Выбор из привязанных; аккаунт чужого номера выбрать нельзя — только ссылкой.
    chosen = w.svc.choose_account(ctx, again['card']['id'], account['id'])
    assert chosen['card']['account_id'] == account['id']
    stranger = w.svc.open_call(ctx, phone='77770000000', direction='in', call_key='l4')
    with pytest.raises(CardError) as error:
        w.svc.choose_account(ctx, stranger['card']['id'], account['id'])
    assert error.value.code == 'CARD_ACCOUNT_NOT_LINKED'
    cleared = w.svc.choose_account(ctx, again['card']['id'], None)
    assert cleared['card']['account_id'] is None


def test_unlink_is_for_author_and_manager(world):
    w = world
    anna, boris, head = w.ctx(ANNA), w.ctx(BORIS), w.ctx(HEAD)
    card_id = w.svc.open_call(anna, phone=PHONE, direction='in', call_key='u1')['card']['id']
    bundle = w.svc.attach_link(anna, card_id, 'admin.tezapp.org/admin/drivers/5')
    link_id = bundle['account']['link']['id']
    boris_card = w.svc.open_call(boris, phone=PHONE, direction='in', call_key='u2')['card']['id']
    with pytest.raises(CardError) as error:
        w.svc.unlink(boris, boris_card, link_id)
    assert error.value.status == 403
    after = w.svc.unlink(head, card_id, link_id)
    assert after['accounts'] == [] and after['card']['account_id'] is None


def test_tez_lookup_links_found_accounts_and_fills_city(world):
    w = world
    w.tez._source = SOURCE_ACCOUNTS
    ctx = w.ctx(ANNA)
    card_id = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='t1')['card']['id']
    w.tez.by_phone_reply[PHONE] = {
        'source': SOURCE_ACCOUNTS, 'ok': True, 'error': None, 'driver_hint': None,
        'accounts': [_driver(), {'kind': rules.KIND_CLIENT, 'tez_id': 67890, 'full_name': 'Иван',
                                 'phone': PHONE, 'city': 'Алматы', 'status': 'active',
                                 'registered_at': None, 'last_order_at': None, 'details': {}}]}
    bundle = w.svc.lookup(ctx, card_id)
    assert bundle['tez'] == {'source': SOURCE_ACCOUNTS, 'ok': True, 'error': None, 'driver_hint': None}
    assert [(a['kind'], a['tez_id'], a['link']['origin']) for a in bundle['accounts']] == [
        (rules.KIND_DRIVER, 12345, 'tez'), (rules.KIND_CLIENT, 67890, 'tez')]
    driver = next(a for a in bundle['accounts'] if a['kind'] == rules.KIND_DRIVER)
    assert driver['full_name'] == 'Иванов Иван' and driver['fetched_at'] == w.clock()
    chosen = w.svc.choose_account(ctx, card_id, driver['id'])
    assert chosen['card']['city'] == 'Алматы'
    # Найденную Тезом привязку руками не снимают — она вернётся со следующим звонком.
    with pytest.raises(CardError):
        w.svc.unlink(w.ctx(HEAD), card_id, driver['link']['id'])

    # Ссылка на аккаунт, которого в Тез нет, не закрепляется.
    with pytest.raises(CardError) as error:
        w.svc.attach_link(ctx, card_id, 'admin.tezapp.org/admin/drivers/999')
    assert error.value.code == 'CARD_ACCOUNT_NOT_FOUND'
    # А существующий приходит сразу с профилем.
    w.tez.by_id_reply[(rules.KIND_DRIVER, 80000)] = _driver(80000, full_name='Петров Пётр', city='Астана',
                                                             phone=OTHER_PHONE)
    linked = w.svc.attach_link(ctx, card_id, 'admin.tezapp.org/admin/drivers/80000')
    assert linked['account']['full_name'] == 'Петров Пётр' and linked['card']['city'] == 'Астана'


def _found(*accounts):
    return {'source': SOURCE_ACCOUNTS, 'ok': True, 'error': None, 'driver_hint': None, 'accounts': list(accounts)}


def test_accounts_of_a_number_follow_tez(world):
    """Статус, дата удаления и порядок — как отдаёт TEZ APP: действующие, удалённые, сменившие номер.
    Что TEZ APP перестал находить по номеру, с номера уходит — если по нему не обращались."""
    w = world
    w.tez._source = SOURCE_ACCOUNTS
    ctx = w.ctx(ANNA)
    driver = _driver(status='verified', status_text='Проверен')
    client = {'kind': rules.KIND_CLIENT, 'tez_id': 67890, 'full_name': 'Иван', 'phone': PHONE, 'city': 'Алматы',
              'status': 'active', 'status_text': 'Активен', 'registered_at': None, 'last_order_at': None,
              'details': {}}
    deleted = _driver(11111, status='deleted', status_text='Удалён', deleted_at=datetime(2026, 10, 1, 12, 0))
    moved = _driver(22222, full_name='Петров Пётр', phone=OTHER_PHONE, status='blocked',
                    status_text='Заблокирован')
    second_driver = _driver(33333, full_name='Сидоров Сидор', status='new', status_text='Новый')
    # Порядок держит и наш запрос, а не только очерёдность ответа: подаём вперемешку.
    w.tez.by_phone_reply[PHONE] = _found(moved, deleted, driver, client, second_driver)
    first = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='f1')['card']['id']
    bundle = w.svc.lookup(ctx, first)
    assert [(a['tez_id'], a['status'], a['status_text']) for a in bundle['accounts']] == [
        (12345, 'verified', 'Проверен'), (67890, 'active', 'Активен'), (33333, 'new', 'Новый'),
        (11111, 'deleted', 'Удалён'), (22222, 'blocked', 'Заблокирован')]
    ids = {a['tez_id']: a for a in bundle['accounts']}
    assert ids[11111]['deleted_at'] == datetime(2026, 10, 1, 12, 0) and ids[12345]['deleted_at'] is None
    # У сменившего номер в профиле — нынешний номер, а привязан он к тому, с которого звонят.
    assert ids[22222]['phone'] == OTHER_PHONE and ids[22222]['link']['origin'] == 'tez'

    # По второму водителю с этого номера обратились — карточка заполнена.
    w.svc.choose_account(ctx, first, ids[33333]['id'])
    w.svc.save_card(ctx, first, {'topics': [{'category_id': w.money}]})
    w.svc.call_event(ctx, first, 'answered')
    w.svc.call_event(ctx, first, 'ended')
    assert w.svc.complete_card(ctx, first)['card']['status'] == rules.STATUS_DONE

    # TEZ APP молчит — привязки не трогаем: «не знаем» не значит «аккаунтов нет».
    w.clock.tick(minutes=5)
    second = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='f2')['card']['id']
    w.tez.by_phone_reply[PHONE] = {'source': SOURCE_ACCOUNTS, 'ok': False, 'error': 'TEZ APP не отвечает',
                                   'accounts': [], 'driver_hint': None}
    assert len(w.svc.lookup(ctx, second)['accounts']) == 5

    # Оператор выбрал в идущей карточке сменившего номер, а другой оператор в своей — удалённого.
    # TEZ APP перестал находить по номеру их обоих, второго водителя и клиента. Второй водитель
    # остаётся — по нему отсюда обращались (и он первый); выбранные в идущих карточках остаются;
    # клиент, которого держало только слово TEZ APP, уходит.
    w.svc.choose_account(ctx, second, ids[22222]['id'])
    boris = w.ctx(BORIS)
    other = w.svc.open_call(boris, phone=PHONE, direction='in', call_key='f2-boris')['card']['id']
    w.svc.choose_account(boris, other, ids[11111]['id'])
    w.tez.by_phone_reply[PHONE] = _found(driver)
    bundle = w.svc.lookup(ctx, second)
    assert [a['tez_id'] for a in bundle['accounts']] == [33333, 12345, 11111, 22222]
    assert bundle['account']['tez_id'] == 22222
    # Следующий звонок: оператор выбрал другой аккаунт, чужая карточка не состоялась —
    # держать сменившего номер и удалённого больше нечем, уходят и они.
    w.svc.choose_account(ctx, second, ids[12345]['id'])
    assert w.svc.call_event(boris, other, 'ended')['card']['status'] == rules.STATUS_VOID
    third = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='f3')['card']['id']
    assert [a['tez_id'] for a in w.svc.lookup(ctx, third)['accounts']] == [33333, 12345]
    # Привязку ссылкой поиск не трогает, что бы он ни отвечал.
    w.tez.by_id_reply[(rules.KIND_DRIVER, 999)] = _driver(999, phone=OTHER_PHONE)
    linked = w.svc.attach_link(ctx, third, 'admin.tezapp.org/admin/drivers/999')
    assert linked['account']['link']['origin'] == 'manual'
    # У привязанного ссылкой в профиле другой номер — вниз его это не опускает: свежая привязка
    # выше давней найденной (выше всех — тот, по которому отсюда обращались).
    assert [a['tez_id'] for a in w.svc.lookup(ctx, third)['accounts']] == [33333, 999, 12345]

    # Аккаунт восстановили: статус и дата удаления — по свежему ответу, а не по первому.
    w.tez.by_phone_reply[PHONE] = _found(driver, dict(deleted, status='verified', status_text='Проверен',
                                                      deleted_at=None))
    restored = next(a for a in w.svc.lookup(ctx, third)['accounts'] if a['tez_id'] == 11111)
    assert (restored['status'], restored['status_text'], restored['deleted_at']) == ('verified', 'Проверен', None)


def _done(w, ctx, card_id, account_id):
    """Довести карточку до «заполнена»: аккаунт, причина, разговор, сохранение."""
    w.svc.choose_account(ctx, card_id, account_id)
    w.svc.save_card(ctx, card_id, {'topics': [{'category_id': w.orders, 'subcategory_id': w.no_orders}]})
    w.svc.call_event(ctx, card_id, 'answered')
    w.svc.call_event(ctx, card_id, 'ended')
    return w.svc.complete_card(ctx, card_id)


def _ids(bundle):
    return [account['tez_id'] for account in bundle['accounts']]


def test_switched_off_lookup_does_not_unlink(world):
    """Поиск выключили (TEZ_ACCOUNTS_API_ENABLED=0) — пустой ответ запасного пути ничего не
    значит: найденные раньше привязки остаются."""
    w = world
    w.tez._source = SOURCE_ACCOUNTS
    ctx = w.ctx(ANNA)
    w.tez.by_phone_reply[PHONE] = _found(_driver(67000))
    first = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='off-1')['card']['id']
    assert _ids(w.svc.lookup(ctx, first)) == [67000]
    w.tez._source = SOURCE_FIRST_ORDERS
    w.tez.by_phone_reply[PHONE] = {'source': SOURCE_FIRST_ORDERS, 'ok': True, 'error': None, 'accounts': [],
                                   'driver_hint': None}
    second = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='off-2')['card']['id']
    assert _ids(w.svc.lookup(ctx, second)) == [67000]


def test_held_link_is_refreshed_and_an_old_draft_stops_holding_it(world):
    """Тез перестал находить аккаунт по номеру, а его держит незаполненная карточка: привязка
    остаётся, но профиль освежается по ID — видно, что в профиле уже другой номер. Брошенный
    черновик старше срока черновиков привязку больше не держит."""
    w = world
    w.tez._source = SOURCE_ACCOUNTS
    ctx = w.ctx(ANNA)
    w.tez.by_phone_reply[PHONE] = _found(_driver(55555))
    draft = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='held-1')['card']['id']
    account_id = w.svc.lookup(ctx, draft)['accounts'][0]['id']
    w.svc.choose_account(ctx, draft, account_id)
    w.svc.call_event(ctx, draft, 'answered')
    w.svc.call_event(ctx, draft, 'ended')

    w.clock.tick(days=3)
    w.tez.by_phone_reply[PHONE] = _found()
    w.tez.by_id_reply[(rules.KIND_DRIVER, 55555)] = _driver(55555, phone=OTHER_PHONE)
    second = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='held-2')['card']['id']
    bundle = w.svc.lookup(ctx, second)
    assert ('id', rules.KIND_DRIVER, 55555) in w.tez.calls
    assert [(a['tez_id'], a['phone']) for a in bundle['accounts']] == [(55555, OTHER_PHONE)]

    w.clock.tick(days=service_module.PENDING_DAYS + 1)
    third = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='held-3')['card']['id']
    assert w.svc.lookup(ctx, third)['accounts'] == []


def test_operator_city_stays_editable_until_tez_gives_one(world):
    """Тез ответил без города — город указывает оператор и может его исправить. Город, который
    отдал сам Тез, руками не меняется."""
    w = world
    w.tez._source = SOURCE_ACCOUNTS
    ctx = w.ctx(ANNA)
    w.tez.by_phone_reply[PHONE] = _found(_driver(61000, city=None))
    card_id = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='city-1')['card']['id']
    account_id = w.svc.lookup(ctx, card_id)['accounts'][0]['id']
    w.svc.choose_account(ctx, card_id, account_id)
    w.svc.save_card(ctx, card_id, {'city': 'Алматы'})
    fixed = w.svc.save_card(ctx, card_id, {'city': 'Астана'})
    assert fixed['card']['city'] == 'Астана'
    assert (fixed['account']['city'], fixed['account']['city_from_tez']) == ('Астана', False)
    # Тез снова без города — город оператора остаётся.
    again = w.svc.lookup(ctx, card_id)
    assert (again['account']['city'], again['account']['city_from_tez']) == ('Астана', False)
    # Тез отдал город — он и верный, правка оператора его не меняет.
    w.tez.by_phone_reply[PHONE] = _found(_driver(61000, city='Шымкент'))
    assert w.svc.lookup(ctx, card_id)['account']['city_from_tez'] is True
    locked = w.svc.save_card(ctx, card_id, {'city': 'Астана'})
    assert (locked['card']['city'], locked['account']['city']) == ('Шымкент', 'Шымкент')


def test_card_keeps_the_account_status_it_was_saved_with(world):
    """Окно обращения показывает статус аккаунта на момент сохранения карточки, а не нынешний."""
    w = world
    w.tez._source = SOURCE_ACCOUNTS
    ctx = w.ctx(ANNA)
    w.tez.by_phone_reply[PHONE] = _found(_driver(62000, status='blocked', status_text='Заблокирован'))
    card_id = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='snap-1')['card']['id']
    account_id = w.svc.lookup(ctx, card_id)['accounts'][0]['id']
    saved = _done(w, ctx, card_id, account_id)['card']
    assert (saved['account_status'], saved['account_status_text'], saved['account_deleted_at']) == (
        'blocked', 'Заблокирован', None)
    # Водителя разблокировали — следующий звонок освежил профиль; прошлое обращение помнит своё.
    w.clock.tick(days=2)
    w.tez.by_phone_reply[PHONE] = _found(_driver(62000, status='verified', status_text='Проверен'))
    later = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='snap-2')['card']['id']
    w.svc.lookup(ctx, later)
    detail = w.svc.card_detail(ctx, card_id)
    assert (detail['card']['account_status'], detail['account']['status']) == ('blocked', 'verified')
    # Карточка без аккаунта — без статуса.
    none = w.svc.open_call(ctx, phone=OTHER_PHONE, direction='in', call_key='snap-3')['card']['id']
    w.svc.mark_no_account(ctx, none)
    w.svc.save_card(ctx, none, {'topics': [{'category_id': w.money}]})
    assert w.svc.complete_card(ctx, none)['card']['account_status'] is None


def test_page_pick_does_not_override_the_operator(world):
    """Единственный аккаунт страница подставляет сама (auto) — только в пустую открытую карточку:
    оператор мог успеть отметить «Аккаунта нет» или выбрать аккаунт, пока шёл ответ Тез."""
    w = world
    w.tez._source = SOURCE_ACCOUNTS
    ctx = w.ctx(ANNA)
    w.tez.by_phone_reply[PHONE] = _found(_driver(63000))
    marked = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='auto-1')['card']['id']
    only = w.svc.lookup(ctx, marked)['accounts'][0]['id']
    w.svc.mark_no_account(ctx, marked)
    kept = w.svc.choose_account(ctx, marked, only, auto=True)['card']
    assert (kept['account_id'], kept['account_kind']) == (None, rules.KIND_NONE)
    # Оператор успел привязать другой аккаунт ссылкой — подстановка его не перебивает.
    chosen = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='auto-2')['card']['id']
    w.svc.lookup(ctx, chosen)
    w.tez.by_id_reply[(rules.KIND_DRIVER, 64000)] = _driver(64000, phone=OTHER_PHONE)
    other = w.svc.attach_link(ctx, chosen, 'admin.tezapp.org/admin/drivers/64000')['account']['id']
    assert w.svc.choose_account(ctx, chosen, only, auto=True)['card']['account_id'] == other
    # Пустая открытая карточка — подставляется.
    empty = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='auto-3')['card']['id']
    assert w.svc.choose_account(ctx, empty, only, auto=True)['card']['account_id'] == only
    # Снять выбор подстановкой нельзя: auto без аккаунта ничего не делает.
    assert w.svc.choose_account(ctx, empty, None, auto=True)['card']['account_id'] == only


def test_account_of_the_previous_owner_of_the_number_goes_last(world):
    """Водитель обращался с этого номера, потом сменил номер, а номер достался другому. Тез
    находит прежнего владельца по прежнему номеру — он в конце списка, хотя по нему отсюда
    обращались: обращения до смены номера про нового владельца ничего не говорят."""
    w = world
    w.tez._source = SOURCE_ACCOUNTS
    ctx = w.ctx(ANNA)
    w.tez.by_phone_reply[PHONE] = _found(_driver(65000))
    first = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='prev-1')['card']['id']
    _done(w, ctx, first, w.svc.lookup(ctx, first)['accounts'][0]['id'])
    w.clock.tick(days=30)
    w.tez.by_phone_reply[PHONE] = _found(_driver(66000, full_name='Новый Владелец'),
                                         _driver(65000, phone=OTHER_PHONE))
    second = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='prev-2')['card']['id']
    bundle = w.svc.lookup(ctx, second)
    assert _ids(bundle) == [66000, 65000]
    assert bundle['accounts'][1]['last_used_at'] is not None


def test_tez_silence_keeps_card_working(world):
    w = world
    ctx = w.ctx(ANNA)
    card_id = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='s1')['card']['id']
    w.svc.attach_link(ctx, card_id, 'admin.tezapp.org/admin/drivers/12345')
    w.tez.by_phone_reply[PHONE] = {'source': SOURCE_FIRST_ORDERS, 'ok': False, 'error': 'TEZ APP не отвечает',
                                   'accounts': [], 'driver_hint': None}
    bundle = w.svc.lookup(ctx, card_id)
    assert bundle['tez']['ok'] is False and len(bundle['accounts']) == 1
    w.tez.by_phone_reply[PHONE] = {
        'source': SOURCE_FIRST_ORDERS, 'ok': True, 'error': None, 'accounts': [],
        'driver_hint': {'exists': True, 'registered_at': datetime(2026, 11, 5), 'last_order_at': None}}
    assert w.svc.lookup(ctx, card_id)['tez']['driver_hint']['exists'] is True


def test_topics_comment_and_completion(world):
    w = world
    ctx = w.ctx(ANNA)
    card_id = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='k1')['card']['id']
    w.svc.call_event(ctx, card_id, 'answered')
    with pytest.raises(CardError) as error:
        w.svc.complete_card(ctx, card_id)
    assert 'аккаунт' in error.value.message
    w.svc.attach_link(ctx, card_id, 'admin.tezapp.org/admin/drivers/12345')
    with pytest.raises(CardError) as error:
        w.svc.complete_card(ctx, card_id)
    assert 'причину' in error.value.message
    # Категорию с подтемами саму выбрать нельзя; чужую подтему — тоже.
    for bad in ([{'category_id': w.orders}], [{'category_id': w.money, 'subcategory_id': w.no_orders}],
                [{'category_id': 999999}]):
        with pytest.raises(CardError) as error:
            w.svc.save_card(ctx, card_id, {'topics': bad})
        assert error.value.code == 'CARD_BAD_TOPICS'
    bundle = w.svc.save_card(ctx, card_id, {
        'topics': [{'category_id': w.orders, 'subcategory_id': w.no_orders}, {'category_id': w.money},
                   {'category_id': w.money}],
        'comment': '  второй день тишина  ', 'city': 'Шымкент'})
    assert [(t['title'], t['sub_title']) for t in bundle['card']['topics']] == [
        ('Заказы', 'Не приходят заказы'), ('Выплаты', None)]
    assert bundle['card']['comment'] == 'второй день тишина' and bundle['card']['city'] == 'Шымкент'
    # Город со слов оператора запомнен на аккаунте: в следующий раз подставится сам.
    assert bundle['account']['city'] == 'Шымкент'

    w.svc.call_event(ctx, card_id, 'ended')
    w.clock.tick(seconds=40)
    done = w.svc.complete_card(ctx, card_id)
    assert done['card']['status'] == rules.STATUS_DONE and done['card']['completed_at'] == w.clock()
    public = routes.public_card(done['card'], w.clock())
    assert public['state'] == rules.STATE_DONE and public['late'] is False
    # Заполненную карточку правят, но без причины она остаться не может.
    with pytest.raises(CardError):
        w.svc.save_card(ctx, card_id, {'topics': []})
    # Чужую карточку оператор видит (история водителя), но не правит; руководитель — правит.
    assert w.svc.bundle(w.ctx(BORIS), card_id)['card']['id'] == card_id
    with pytest.raises(CardError):
        w.svc.save_card(w.ctx(BORIS), card_id, {'comment': 'чужое'})
    assert w.svc.save_card(w.ctx(HEAD), card_id, {'comment': 'проверено'})['card']['comment'] == 'проверено'
    with pytest.raises(CardError):
        w.svc.bundle(w.ctx(OUTSIDER), card_id)


def test_wrapup_state_and_pending_list(world):
    w = world
    ctx = w.ctx(ANNA)
    card_id = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='w1')['card']['id']
    card = w.svc.bundle(ctx, card_id)['card']
    assert rules.card_state(card, w.clock()) == rules.STATE_RINGING
    w.svc.call_event(ctx, card_id, 'answered')
    w.clock.tick(minutes=3)
    card = w.svc.call_event(ctx, card_id, 'ended')['card']
    public = routes.public_card(card, w.clock())
    assert public['state'] == rules.STATE_WRAPUP and public['wrapup_left_sec'] == 60
    w.clock.tick(seconds=61)
    assert routes.public_card(card, w.clock())['state'] == rules.STATE_OVERDUE
    cards, _names = w.svc.pending(ctx)
    assert [item['id'] for item in cards] == [card_id]
    _fill(w, ctx, card_id)
    done = w.svc.complete_card(ctx, card_id)
    assert routes.public_card(done['card'], w.clock())['late'] is True
    assert w.svc.pending(ctx)[0] == []


def test_unfilled_card_stays_in_drafts_with_the_call_record(world):
    """Владелец, 13.11.2026: оператор не успел заполнить причину даже за постобработку, ему
    поступил следующий звонок — карточка остаётся в черновиках «для последующего
    заполнения вместе с аудио»."""
    w = world
    anna = w.ctx(ANNA)
    card_id = w.svc.open_call(anna, phone=PHONE, direction='in', call_key='d1')['card']['id']
    with w.db._get_cursor() as cursor:
        # Внутренний номер оператора запомнен на момент звонка: потом его отдадут другому.
        assert queries.get_card(cursor, card_id)['operator_sip'] == '930'

    def refused(ctx=anna, target=None):
        with pytest.raises(CardError) as error:
            w.svc.card_record(ctx, target or card_id)
        return error.value

    # Пока звонит и пока идёт разговор — записи ещё нет, АТС не беспокоим.
    assert (refused().code, str(refused())) == ('RECORD_NONE', 'Разговора не было — записи нет')
    w.svc.call_event(anna, card_id, 'answered')
    answered_at = w.clock()
    assert str(refused()) == 'Запись появится, когда звонок закончится'
    w.clock.tick(minutes=4)
    w.svc.call_event(anna, card_id, 'ended')
    ended_at = w.clock()
    assert w.records.asked == []

    # Постобработка вышла, поступил следующий звонок — первая карточка осталась в черновиках.
    w.clock.tick(seconds=90)
    second = w.svc.open_call(anna, phone=OTHER_PHONE, direction='in', call_key='d2')['card']['id']
    w.svc.call_event(anna, second, 'answered')
    w.clock.tick(minutes=2)
    w.svc.call_event(anna, second, 'ended')
    _fill(w, anna, second)
    w.svc.complete_card(anna, second)
    assert [card['id'] for card in w.svc.pending(anna)[0]] == [card_id]

    # Оператор открыл черновик и слушает разговор: звонок у АТС ищется по его внутреннему
    # номеру, номеру собеседника и времени — и запоминается в карточке.
    assert w.svc.card_record(anna, card_id) == {'card_id': card_id, 'url': w.records.link}
    kind, asked = w.records.asked[0]
    assert kind == 'find' and asked == {'sip': '930', 'phone': PHONE, 'started_at': asked['started_at'],
                                        'answered_at': answered_at, 'ended_at': ended_at}
    assert asked['started_at'] <= answered_at and w.records.asked[1] == ('url', 'bn-1001')
    with w.db._get_cursor() as cursor:
        assert queries.get_card(cursor, card_id)['record_call_id'] == 'bn-1001'
    # Второе прослушивание: звонок уже известен, спрашиваем только свежую ссылку.
    w.records.asked.clear()
    w.records.link = 'https://records.example/bn-1001-again.mp3'
    assert w.svc.card_record(anna, card_id)['url'].endswith('again.mp3')
    assert w.records.asked == [('url', 'bn-1001')]

    # Слушают оператор звонка и руководитель; коллега по линии обращение видит, запись — нет.
    assert w.svc.card_record(w.ctx(HEAD), card_id)['url']
    assert refused(w.ctx(BORIS)).code == 'CARD_FORBIDDEN'
    assert w.svc.card_detail(anna, card_id)['can_listen'] is True
    assert w.svc.card_detail(w.ctx(BORIS), card_id)['can_listen'] is False
    # Публичный вид карточки внутренний номер и номер звонка АТС наружу не отдаёт.
    assert not {'operator_sip', 'record_call_id'} & set(routes.public_card(w.svc.bundle(anna, card_id)['card'], w.clock()))

    # АТС ещё не выложила запись; АТС занята — оператору понятный текст, карточка цела.
    w.records.link = None
    assert (refused().code, refused().status) == ('RECORD_NOT_READY', 404)
    w.records.error = records.RecordError('АТС сейчас занята. Попробуйте через минуту', 'RECORD_BUSY', 503)
    assert (refused().code, refused().status, str(refused())) == (
        'RECORD_BUSY', 503, 'АТС сейчас занята. Попробуйте через минуту')
    w.records.error, w.records.link = None, 'https://records.example/x.mp3'

    # Черновик дозаполняют позже — и после выходных: он в списке неделю.
    w.clock.tick(days=6)
    assert [card['id'] for card in w.svc.pending(anna)[0]] == [card_id]
    _fill(w, anna, card_id)
    assert w.svc.complete_card(anna, card_id)['card']['status'] == rules.STATUS_DONE
    assert w.svc.pending(anna)[0] == []
    # Заполненную карточку тоже можно переслушать.
    assert w.svc.card_record(anna, card_id)['url']


def test_record_needs_a_call_the_pbx_knows(world):
    w = world
    boris = w.ctx(BORIS)

    def ended_card(ctx, key, phone=PHONE):
        card_id = w.svc.open_call(ctx, phone=phone, direction='out', call_key=key)['card']['id']
        w.svc.call_event(ctx, card_id, 'answered')
        w.clock.tick(minutes=1)
        w.svc.call_event(ctx, card_id, 'ended')
        return card_id

    # АТС такого звонка (пока) не знает — запоминать нечего, в следующий раз ищем снова.
    card_id = ended_card(boris, 'r1')
    w.records.call_id = None
    with pytest.raises(CardError) as error:
        w.svc.card_record(boris, card_id)
    assert error.value.code == 'RECORD_NOT_READY' and 'пока не показывает этот звонок' in str(error.value)
    w.records.call_id = 'bn-2002'
    assert w.svc.card_record(boris, card_id)['url']
    assert [kind for kind, _ in w.records.asked] == ['find', 'find', 'url']

    # Номер оператора на момент звонка не был указан — берётся нынешний; нет и его — так и сказано.
    with w.db._get_cursor() as cursor:
        cursor.execute("UPDATE users SET sip_number = NULL WHERE id = %s", (BORIS,))
    other = ended_card(boris, 'r2', phone=OTHER_PHONE)
    with pytest.raises(CardError) as error:
        w.svc.card_record(boris, other)
    assert error.value.code == 'RECORD_NO_SIP'
    with w.db._get_cursor() as cursor:
        cursor.execute("UPDATE users SET sip_number = '955' WHERE id = %s", (BORIS,))
    w.records.asked.clear()
    assert w.svc.card_record(boris, other)['url'] and w.records.asked[0][1]['sip'] == '955'

    # Отделу записи не подключены — проигрывателя нет вовсе.
    assert w.svc.has_records('tez') and w.svc.has_records('TEZ') and not w.svc.has_records('op')
    plain = ClientCardsService(cursor_factory=w.db._get_cursor, tez=w.tez, now=w.clock, record_sources={})
    with pytest.raises(CardError) as error:
        plain.card_record(boris, other)
    assert error.value.code == 'RECORD_UNSUPPORTED'
    assert plain.card_detail(boris, other)['can_listen'] is False
    # Несостоявшийся звонок: записи нет и быть не может.
    missed = w.svc.open_call(boris, phone='77019990003', direction='in', call_key='r3')['card']['id']
    w.svc.call_event(boris, missed, 'ended')
    with pytest.raises(CardError) as error:
        w.svc.card_record(boris, missed)
    assert error.value.code == 'RECORD_NONE'

    # Телефон не донёс конец звонка (упал): пока разговор мог идти — записи нет; дольше
    # предела он идти не может — запись ищется, концом считается предел длины звонка.
    lost = w.svc.open_call(boris, phone='77019990004', direction='in', call_key='r4')['card']['id']
    started = w.clock()
    w.svc.call_event(boris, lost, 'answered')
    w.clock.tick(hours=1)
    with pytest.raises(CardError) as error:
        w.svc.card_record(boris, lost)
    assert str(error.value) == 'Запись появится, когда звонок закончится'
    assert w.svc.card_detail(boris, lost)['can_listen'] is False
    w.clock.tick(hours=rules.CALL_MAX_HOURS)
    w.records.asked.clear()
    assert w.svc.card_record(boris, lost)['url'] and w.svc.card_detail(boris, lost)['can_listen'] is True
    assert w.records.asked[0][1]['ended_at'] == started + timedelta(hours=rules.CALL_MAX_HOURS)


def test_history_follows_account_across_phones(world):
    w = world
    anna, boris = w.ctx(ANNA), w.ctx(BORIS)
    first = w.svc.open_call(anna, phone=PHONE, direction='in', call_key='h1')['card']['id']
    w.svc.call_event(anna, first, 'answered')
    _fill(w, anna, first, comment='не приходят заказы в аэропорту')
    w.svc.complete_card(anna, first)
    w.clock.tick(hours=2)
    second = w.svc.open_call(boris, phone=OTHER_PHONE, direction='in', call_key='h2')['card']['id']
    w.svc.call_event(boris, second, 'answered')
    # До выбора аккаунта у нового номера истории нет.
    cards, _more, _names, _requests = w.svc.history(boris, card_id=second)
    assert cards == []
    w.svc.attach_link(boris, second, 'admin.tezapp.org/admin/drivers/12345')
    cards, has_more, names, _requests = w.svc.history(boris, card_id=second)
    assert [card['id'] for card in cards] == [first] and has_more is False
    assert names[cards[0]['account_id']]['tez_id'] == 12345
    # Поиск: по слову комментария, по причине, по ID аккаунта; мимо — пусто.
    assert [c['id'] for c in w.svc.history(boris, card_id=second, search='аэропорт')[0]] == [first]
    assert [c['id'] for c in w.svc.history(boris, card_id=second, search='не приходят')[0]] == [first]
    assert w.svc.history(boris, card_id=second, search='выплаты')[0] == []
    assert [c['id'] for c in w.svc.history(boris, scope='all', search='12345')[0]] == [second, first]
    # «Продолжение обращения»: прошлое обращение того же отдела, не само себя.
    assert w.svc.save_card(boris, second, {'parent_id': first})['card']['parent_id'] == first
    with pytest.raises(CardError):
        w.svc.save_card(boris, second, {'parent_id': second})
    detail = w.svc.card_detail(boris, second)
    assert detail['parent']['id'] == first and detail['can_edit'] is True
    assert w.svc.card_detail(anna, second)['can_edit'] is False


# ─── Запросы в другие отделы ─────────────────────────────────────────────────

def _request(w, ctx, card_id, **kwargs):
    kwargs.setdefault('destination_id', w.finance)
    kwargs.setdefault('body', 'Водителю не пришла выплата за 10.11, проверьте, пожалуйста')
    return w.svc.create_request(ctx, card_id=card_id, **kwargs)


def _ready_card(w, ctx, key='r1'):
    card_id = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key=key)['card']['id']
    w.svc.call_event(ctx, card_id, 'answered')
    _fill(w, ctx, card_id)
    return card_id


def test_request_goes_to_group_with_files_and_answers_come_back(world):
    w = world
    anna = w.ctx(ANNA)
    card_id = _ready_card(w, anna)
    detail, error = _request(w, anna, card_id, uploads=[
        {'name': 'Скрин.png', 'data': b'png-bytes', 'mime': 'image/png'},
        {'name': 'экран.mp4', 'data': b'video-bytes' * 10, 'mime': 'video/mp4'}])
    assert error is None
    request = detail['request']
    assert request['delivery_status'] == 'sent' and request['status'] == rules.REQUEST_OPEN
    # Запрос и в группе, и на доске — в первой колонке.
    assert request['stage'] == rules.STAGE_NEW and detail['can_move'] is False
    assert request['topic_title'] == 'Заказы → Не приходят заказы'
    root = w.outbox.messages[0]
    assert root['chat_id'] == CHAT_FINANCE and request['tg_message_id'] == root['message_id']
    for part in ('Заказы → Не приходят заказы', 'Запрос №%d' % request['id'], 'Финансы', 'ID 12345',
                 'detail=driver%3A12345', '+7 701 234-56-78', 'не пришла выплата', 'Анна Оператор', '@fin_lead'):
        assert part in root['text'], part
    assert [(f['name'], f['kind'], f['reply_to']) for f in w.outbox.files] == [
        ('Скрин.png', 'photo', root['message_id']), ('экран.mp4', 'video', root['message_id'])]
    assert len(w.storage.blobs) == 2
    assert [m['direction'] for m in detail['messages']] == ['out', 'out', 'out']
    assert detail['messages'][0]['body'].startswith('Водителю не пришла') and all(
        m['tg_message_id'] for m in detail['messages'])

    # Ответ сотрудника финансов реплаем на файл — тоже в эту переписку; повтор апдейта не двоит.
    reply = {'message_id': 5001, 'text': 'Выплата ушла 11.11, проверьте карту',
             'from': {'id': 77, 'first_name': 'Айгуль', 'username': 'aigul_fin'}}
    assert w.svc.ingest_group_reply(chat_id=CHAT_FINANCE, reply_to_message_id=w.outbox.files[0]['message_id'],
                                    message=reply) == {'request_id': request['id']}
    w.svc.ingest_group_reply(chat_id=CHAT_FINANCE, reply_to_message_id=root['message_id'], message=reply)
    assert w.svc.ingest_group_reply(chat_id=CHAT_FINANCE, reply_to_message_id=424242, message=reply) is None
    assert w.svc.ingest_group_reply(chat_id=CHAT_ALERTS, reply_to_message_id=root['message_id'],
                                    message=reply) is None
    with w.db._get_cursor() as cursor:
        assert queries.unread_total(cursor, ANNA) == 1
        total, rows = queries.unread_for_bell(cursor, ANNA, 5)
        assert total == 1 and rows[0][0] == request['id']
    # Руководитель открыл запрос — «непрочитано» автора не гаснет; автор открыл — гаснет.
    seen_by_head = w.svc.request_detail(w.ctx(HEAD), request['id'])
    assert seen_by_head['request']['author_unread_count'] == 1
    mine = w.svc.request_detail(anna, request['id'])
    assert mine['request']['status'] == rules.REQUEST_ANSWERED and mine['request']['author_unread_count'] == 0
    assert [m['direction'] for m in mine['messages']] == ['out', 'out', 'out', 'in']
    assert mine['messages'][-1]['author_name'] == 'Айгуль'

    # Оператор уточняет реплаем на ответ отдела. Закрывает запрос тот, кто ведёт доску, — не
    # автор; группе уходит отбивка словами доски.
    answer_row = mine['messages'][-1]
    detail, error = w.svc.reply(anna, request['id'], body='Спасибо, передам водителю', reply_to=answer_row['id'])
    assert error is None and w.outbox.messages[-1]['reply_to'] == 5001
    with pytest.raises(CardError) as error:
        w.svc.set_request_stage(anna, request['id'], rules.STAGE_RESOLVED)
    assert (error.value.code, error.value.status) == ('REQUEST_MOVE_FORBIDDEN', 403)
    # IC-370, п. 5: закрыть без результата нельзя — его увидит автор.
    with pytest.raises(CardError) as error:
        w.svc.set_request_stage(w.ctx(HEAD), request['id'], rules.STAGE_RESOLVED)
    assert error.value.code == 'REQUEST_RESOLUTION_REQUIRED' and 'resolution' in error.value.fields
    closed = w.svc.set_request_stage(w.ctx(HEAD), request['id'], rules.STAGE_RESOLVED,
                                     resolution='Выплату провели повторно')
    assert closed['request']['status'] == rules.REQUEST_RESOLVED and closed['request']['stage'] == rules.STAGE_RESOLVED
    assert closed['request']['resolved_by_name'] == 'Глава Теза'
    # Группе — отбивка словами доски и итог (IC-370, п. 5).
    assert w.outbox.messages[-1]['text'] == ('✅ Запрос №%d — Решён (Глава Теза)\nИтог: Выплату провели повторно'
                                             % request['id'])
    assert w.outbox.messages[-1]['reply_to'] == root['message_id']
    with pytest.raises(CardError) as error:
        w.svc.reply(anna, request['id'], body='ещё вопрос')
    assert error.value.code == 'REQUEST_CLOSED'
    # Вернуть в работу — тоже переносом; группе о возврате не пишем, «есть ответ» помнится.
    sent = len(w.outbox.messages)
    reopened = w.svc.set_request_stage(w.ctx(HEAD), request['id'], rules.STAGE_IN_WORK)
    assert reopened['request']['status'] == rules.REQUEST_ANSWERED and reopened['request']['resolved_at'] is None
    assert len(w.outbox.messages) == sent

    # Вложение: наш файл — ссылкой на хранилище.
    file_row = next(m for m in mine['messages'] if m['file_name'] == 'экран.mp4')
    assert w.svc.request_file(anna, request['id'], file_row['id'])['url'].startswith('https://storage.example/')


def test_request_visibility_and_validation(world):
    w = world
    anna, boris, head = w.ctx(ANNA), w.ctx(BORIS), w.ctx(HEAD)
    card_id = _ready_card(w, anna)
    for kwargs, code in (({'body': ' '}, 'REQUEST_EMPTY'), ({'destination_id': 999999}, 'REQUEST_BAD_DESTINATION'),
                         ({'uploads': [{'name': 'f%d.png' % i, 'data': b'x', 'mime': 'image/png'}
                                       for i in range(rules.REQUEST_FILES_LIMIT + 1)]}, 'REQUEST_TOO_MANY_FILES')):
        with pytest.raises(CardError) as error:
            _request(w, anna, card_id, **kwargs)
        assert error.value.code == code
    assert w.outbox.messages == [] and w.storage.blobs == {}
    with pytest.raises(CardError):
        _request(w, boris, card_id)  # чужая карточка
    detail, _error = _request(w, anna, card_id)
    request_id = detail['request']['id']
    # IC-370: отдел без Telegram-группы — обычный получатель, запрос просто остаётся в портале.
    portal_only, error = _request(w, anna, card_id, destination_id=w.no_chat, body='В отдел без группы')
    assert error is None and portal_only['request']['delivery_status'] == rules.DELIVERY_NONE
    # Коллега по линии видит открытый запрос по тому же клиенту и может его дополнить (п. 10),
    # но статус не меняет; чужой отдел запрос не видит.
    seen = w.svc.request_detail(boris, request_id)
    assert seen['can_act'] is True and seen['can_move'] is False
    with pytest.raises(CardError) as error:
        w.svc.request_detail(w.ctx(OUTSIDER), request_id)
    assert error.value.status == 403
    assert w.svc.request_detail(head, request_id)['can_act'] is True

    boris_card = _ready_card(w, boris, key='r2')
    _request(w, boris, boris_card, body='Второй запрос от Бориса')
    # Операторы линии видят все запросы отдела, не только свои (владелец, 17.12.2026: «чтобы
    # оператор не видел только свои, а все заявки»); «только мои» — по-прежнему фильтром.
    rows, _more, _names = w.svc.list_requests(anna)
    assert len(rows) == 3 and {row['id'] for row in rows} >= {portal_only['request']['id'], request_id}
    assert request_id in [row['id'] for row in w.svc.list_requests(boris)[0]]
    assert [row['id'] for row in w.svc.list_requests(anna, mine=True)[0]] == [portal_only['request']['id'], request_id]
    # Продажник Тез КЦ без карточки в телефоне раздела не видит вовсе.
    assert w.svc.list_requests(w.ctx(SALES))[0] == []
    rows, _more, _names = w.svc.list_requests(head)
    assert len(rows) == 3
    assert [row['id'] for row in w.svc.list_requests(head, search='Борис')[0]] == [rows[0]['id']]
    assert [row['id'] for row in w.svc.list_requests(head, search=str(request_id))[0]] == [request_id]
    assert w.svc.list_requests(head, status='resolved')[0] == []
    assert w.svc.list_requests(w.ctx(OUTSIDER))[0] == []


def test_failed_delivery_is_kept_and_resent(world):
    w = world
    anna = w.ctx(ANNA)
    card_id = _ready_card(w, anna)
    w.outbox.fail_chats.add(CHAT_FINANCE)
    detail, error = _request(w, anna, card_id, uploads=[{'name': 'a.pdf', 'data': b'pdf', 'mime': 'application/pdf'}])
    assert 'kicked' in error and detail['request']['delivery_status'] == 'failed'
    with pytest.raises(CardError) as failure:
        w.svc.reply(anna, detail['request']['id'], body='уточнение')
    assert failure.value.code == 'REQUEST_NOT_DELIVERED'
    w.outbox.fail_chats.clear()
    detail, error = w.svc.retry_delivery(anna, detail['request']['id'])
    assert error is None and detail['request']['delivery_status'] == 'sent'
    assert len(w.outbox.messages) == 1 and len(w.outbox.files) == 1
    # Повтор уже доставленного ничего не шлёт второй раз.
    w.svc.retry_delivery(anna, detail['request']['id'])
    assert len(w.outbox.messages) == 1 and len(w.outbox.files) == 1


def test_group_migration_moves_destination(world):
    w = world
    anna = w.ctx(ANNA)
    card_id = _ready_card(w, anna)
    new_chat = -100777
    w.outbox.migrate[CHAT_FINANCE] = new_chat
    detail, error = _request(w, anna, card_id)
    assert error is None and w.outbox.messages[0]['chat_id'] == new_chat
    assert w.migrated == [(CHAT_FINANCE, new_chat)]
    with w.db._get_cursor() as cursor:
        assert queries.get_destination(cursor, w.finance)['chat_id'] == new_chat
        assert queries.get_request(cursor, detail['request']['id'])['tg_chat_id'] == new_chat


# ─── Доска «Запросы» ─────────────────────────────────────────────────────────

def test_request_without_group_lives_on_the_board(world):
    """Владелец, 19.11.2026: запросы ведут по доске. Telegram-группа необязательна: без неё запрос
    только на доске, а переписка оператора с ведущими доску остаётся в портале."""
    w = world
    anna, boarder = w.ctx(ANNA), w.ctx(BOARDER)
    card_id = _ready_card(w, anna)
    detail, error = _request(w, anna, card_id, destination_id=None, uploads=[
        {'name': 'Скрин.png', 'data': b'png-bytes', 'mime': 'image/png'}])
    request = detail['request']
    assert error is None and w.outbox.messages == [] and w.outbox.files == []
    assert (request['delivery_status'], request['stage'], request['destination_id']) == ('none', 'new', None)
    assert len(w.storage.blobs) == 1
    # «Отправить ещё раз» доставлять нечего — и это не сбой.
    assert w.svc.retry_delivery(anna, request['id'])[1] is None and w.outbox.messages == []

    # Ведущий доску спрашивает у оператора недостающее — у автора «непрочитано».
    seen = w.svc.request_detail(boarder, request['id'])
    assert seen['can_act'] and seen['can_move']
    asked, error = w.svc.reply(boarder, request['id'], body='Пришлите скрин ошибки целиком')
    assert error is None and w.outbox.messages == []
    assert [(m['direction'], m['author_name']) for m in asked['messages'][-1:]] == [('in', 'Ведущий Доски')]
    assert asked['request']['author_unread_count'] == 1 and asked['request']['status'] == rules.REQUEST_ANSWERED
    # Автор открыл — «непрочитано» погасло; отвечает файлом — строка out, в Telegram ничего.
    mine = w.svc.request_detail(anna, request['id'])
    assert mine['request']['author_unread_count'] == 0 and mine['can_move'] is False
    replied, error = w.svc.reply(anna, request['id'], body='', uploads=[
        {'name': 'весь экран.png', 'data': b'png2', 'mime': 'image/png'}])
    assert error is None and replied['messages'][-1]['direction'] == 'out'
    assert replied['messages'][-1]['file_name'] == 'весь экран.png' and w.outbox.files == []
    assert replied['request']['author_unread_count'] == 0
    # «Реплаем» в переписке без группы отвечать не на что.
    with pytest.raises(CardError) as failure:
        w.svc.reply(anna, request['id'], body='ещё', reply_to=asked['messages'][-1]['id'])
    assert failure.value.code == 'REQUEST_BAD_REPLY'
    # Вложение — нашей ссылкой, открывается и ведущему доску.
    file_row = replied['messages'][-1]
    assert w.svc.request_file(boarder, request['id'], file_row['id'])['url'].startswith('https://storage.example/')
    # Группа, которой нет у отдела, — отказ, а не запрос «куда-то».
    with pytest.raises(CardError) as failure:
        _request(w, anna, card_id, destination_id=999999)
    assert failure.value.code == 'REQUEST_BAD_DESTINATION'


def test_board_moves_and_who_hears_about_them(world):
    w = world
    anna, boris, head, boarder = w.ctx(ANNA), w.ctx(BORIS), w.ctx(HEAD), w.ctx(BOARDER)
    first = _request(w, anna, _ready_card(w, anna, key='b1'), destination_id=None)[0]['request']['id']
    w.clock.tick(minutes=1)
    second = _request(w, boris, _ready_card(w, boris, key='b2'), destination_id=None,
                      body='Не списались бонусы за поездку')[0]['request']['id']

    # Автор и коллега по линии (видит запрос по п. 10 IC-370) по доске не двигают, чужой отдел
    # запрос даже не видит.
    for ctx, code in ((anna, 'REQUEST_MOVE_FORBIDDEN'), (boris, 'REQUEST_MOVE_FORBIDDEN'),
                      (w.ctx(OUTSIDER), 'REQUEST_FORBIDDEN')):
        with pytest.raises(CardError) as failure:
            w.svc.set_request_stage(ctx, first, rules.STAGE_IN_WORK)
        assert (failure.value.code, failure.value.status) == (code, 403)

    w.clock.tick(minutes=1)
    moved = w.svc.set_request_stage(boarder, first, rules.STAGE_IN_WORK)
    assert moved['request']['stage'] == rules.STAGE_IN_WORK
    assert moved['request']['stage_changed_by_name'] == 'Ведущий Доски'
    assert moved['request']['last_message_at'] == w.clock()
    stages = [(m['body'], m['author_name']) for m in moved['messages'] if m['direction'] == rules.MESSAGE_STAGE]
    assert stages == [(rules.STAGE_IN_WORK, 'Ведущий Доски')]
    # «В работу» автора не дёргает; перенос в ту же стадию ничего не меняет и строк не плодит.
    again = w.svc.set_request_stage(boarder, first, rules.STAGE_IN_WORK)
    assert len([m for m in again['messages'] if m['direction'] == rules.MESSAGE_STAGE]) == 1
    with w.db._get_cursor() as cursor:
        assert queries.unread_total(cursor, ANNA) == 0
    # «Требует информацию» — от автора что-то ждут: у него «непрочитано» и строка в колоколе.
    w.svc.set_request_stage(boarder, first, rules.STAGE_NEEDS_INFO)
    with w.db._get_cursor() as cursor:
        assert queries.unread_total(cursor, ANNA) == 1
        total, rows = queries.unread_for_bell(cursor, ANNA, 5)
        assert total == 1 and (rows[0][0], rows[0][4]) == (first, rules.STAGE_NEEDS_INFO)
    with pytest.raises(CardError) as failure:
        w.svc.set_request_stage(boarder, first, 'bogus')
    assert failure.value.code == 'REQUEST_BAD_STAGE'

    # Список: ведущему и главе — все запросы отдела, над списком — счётчики стадий (раньше —
    # счётчики колонок доски) и операторы для фильтра.
    page = w.svc.requests_page(boarder, summary=True)
    assert [row['id'] for row in page['rows']] == [first, second]
    assert {stage: n for stage, n in page['counts'].items() if n} == {rules.STAGE_NEW: 1, rules.STAGE_NEEDS_INFO: 1}
    assert page['authors'] == [{'id': ANNA, 'name': 'Анна Оператор'}, {'id': BORIS, 'name': 'Борис Оператор'}]
    assert w.svc.requests_page(head, summary=True)['counts'][rules.STAGE_NEW] == 1
    # Оператору линии — все запросы отдела (владелец, 17.12.2026: «чтобы оператор не видел только
    # свои, а все заявки») и выбор автора; «только мои» — фильтром.
    own = w.svc.requests_page(anna, summary=True)
    assert [row['id'] for row in own['rows']] == [first, second] and len(own['authors']) == 2
    mine = w.svc.requests_page(anna, mine=True, summary=True)
    assert [row['id'] for row in mine['rows']] == [first] and mine['authors'] == []
    assert mine['counts'][rules.STAGE_NEEDS_INFO] == 1 and mine['counts'][rules.STAGE_NEW] == 0
    # Без сводки её и нет: список оператора в телефоне её не просит.
    assert 'counts' not in w.svc.requests_page(anna)
    # Поиск — и в строках, и в счётчиках.
    found = w.svc.requests_page(boarder, search='бонусы', summary=True)
    assert [row['id'] for row in found['rows']] == [second]
    assert found['counts'][rules.STAGE_NEW] == 1 and found['counts'][rules.STAGE_NEEDS_INFO] == 0
    # Счётчики не зависят от выбранной стадии: строка статусов показывает все сразу.
    staged = w.svc.requests_page(boarder, stage=rules.STAGE_NEW, summary=True)
    assert [row['id'] for row in staged['rows']] == [second] and staged['counts'] == page['counts']
    # «Открытые» — все незакрытые стадии.
    assert [row['id'] for row in w.svc.list_requests(boarder, stage=rules.STAGE_NEW)[0]] == [second]
    w.svc.set_request_stage(boarder, second, rules.STAGE_FAILED, resolution='Водитель отказался')
    assert [row['id'] for row in w.svc.list_requests(boarder, status='active')[0]] == [first]
    assert w.svc.list_requests(boarder, status='resolved')[0] == []
    failed = w.svc.request_detail(boarder, second)['request']
    assert (failed['status'], failed['resolved_by_name']) == (rules.REQUEST_CANCELLED, 'Ведущий Доски')
    with w.db._get_cursor() as cursor:
        assert queries.unread_total(cursor, BORIS) == 1

    # Ведущий доску — не руководитель Тез КЦ, но запрос из этой карточки разбирает он: карточку
    # клиента ему открыть можно (IC-370, п. 3), править — нет. Чужой отдел — по-прежнему нет.
    card_id = w.svc.request_detail(boarder, first)['request']['card_id']
    opened = w.svc.card_detail(boarder, card_id)
    assert opened['card']['id'] == card_id and opened['can_edit'] is False
    with pytest.raises(CardError) as failure:
        w.svc.card_detail(w.ctx(OUTSIDER), card_id)
    assert failure.value.status == 403


def test_requests_list_orders_and_pages(world, monkeypatch):
    """Порядок строк списка и порции «Показать ещё» при каждом порядке: сначала новые, сначала
    старые, недавние изменения. Счётчики стадий — по всем строкам, а не по порции."""
    w = world
    anna, boarder = w.ctx(ANNA), w.ctx(BOARDER)
    card_id = _ready_card(w, anna)
    ids = []
    for index in range(5):
        w.clock.tick(minutes=1)
        ids.append(_request(w, anna, card_id, destination_id=None, body='Запрос %d' % index)[0]['request']['id'])
    monkeypatch.setattr(service_module, 'REQUESTS_PAGE', 2)
    # Перенос делает самый старый запрос самым свежим по переписке, но по номеру он на месте.
    w.clock.tick(minutes=1)
    w.svc.set_request_stage(boarder, ids[0], rules.STAGE_IN_WORK)

    def walk(sort, **kwargs):
        seen, before = [], None
        while True:
            rows, more, _names = w.svc.list_requests(boarder, sort=sort, before=before, **kwargs)
            assert len(rows) <= 2
            seen += [row['id'] for row in rows]
            if not more:
                return seen
            before = (rows[-1]['last_message_at'], rows[-1]['id'])

    assert walk(rules.REQUEST_SORT_CREATED) == ids[::-1]
    assert walk(rules.REQUEST_SORT_OLDEST) == ids
    assert walk(rules.REQUEST_SORT_UPDATED) == [ids[0]] + ids[:0:-1]
    # Без порядка — по свежести переписки, как раньше: так листает список оператор в телефоне.
    assert walk(None) == walk(rules.REQUEST_SORT_UPDATED)
    # Порции и со стадией: «Новый» — четыре, перенесённого там нет.
    assert walk(rules.REQUEST_SORT_CREATED, stage=rules.STAGE_NEW) == ids[:0:-1]
    assert walk(rules.REQUEST_SORT_OLDEST, status='active') == ids
    with w.db._get_cursor() as cursor:
        rows, _more = queries.list_requests(cursor, [TEZ], sort='bogus', limit=10)
    assert [row['id'] for row in rows] == [ids[0]] + ids[:0:-1]
    counts = w.svc.requests_page(boarder, sort=rules.REQUEST_SORT_CREATED, summary=True)['counts']
    assert (counts[rules.STAGE_NEW], counts[rules.STAGE_IN_WORK], sum(counts.values())) == (4, 1, 5)


def test_requests_list_filters(world):
    """Фильтры списка «Запросы» (владелец, 07.12.2026: «…с фильтрацией всей нужной»): период,
    оператор, водитель или клиент, группа, причина любого уровня — и в строках, и в счётчиках
    стадий над списком; фильтры складываются."""
    w = world
    anna, boris, boarder = w.ctx(ANNA), w.ctx(BORIS), w.ctx(BOARDER)
    with w.db._get_cursor() as cursor:
        charges = queries.create_category(cursor, TEZ, title='Списания', parent_id=None, by=HEAD, now=w.clock(),
                                          audience=rules.KIND_CLIENT)
    # 12.11 Анна: водитель, «Заказы → Не приходят заказы», в группу «Финансы».
    driver_request = _request(w, anna, _ready_card(w, anna, key='f1'))[0]['request']['id']
    # 13.11 ровно в полночь Борис: клиент, «Списания», только в портале — граница периода.
    w.clock.tick(hours=14)
    card_id = w.svc.open_call(boris, phone=OTHER_PHONE, direction='in', call_key='f2')['card']['id']
    w.svc.call_event(boris, card_id, 'answered')
    w.svc.attach_link(boris, card_id, 'https://tez-admin.tezapp.org/#/passengers?detail=passenger%3A4321&view=overview')
    w.svc.save_card(boris, card_id, {'topics': [{'category_id': charges, 'subcategory_id': None}]})
    client_request = _request(w, boris, card_id, destination_id=None,
                              body='Двойное списание за поездку')[0]['request']['id']
    # 14.11 Анна: «Аккаунта нет», «Заказы → Отмена заказа», только в портале; ведущий взял в работу.
    w.clock.tick(days=1, hours=10)
    card_id = w.svc.open_call(anna, phone='77019990011', direction='in', call_key='f3')['card']['id']
    w.svc.call_event(anna, card_id, 'answered')
    w.svc.mark_no_account(anna, card_id)
    w.svc.save_card(anna, card_id, {'topics': [{'category_id': w.orders, 'subcategory_id': w.cancel}]})
    lost_request = _request(w, anna, card_id, destination_id=None, body='Заказ отменился сам')[0]['request']['id']
    w.svc.set_request_stage(boarder, lost_request, rules.STAGE_IN_WORK)

    def listed(ctx=boarder, **filters):
        page = w.svc.requests_page(ctx, filters=filters, sort=rules.REQUEST_SORT_OLDEST, summary=True)
        return [row['id'] for row in page['rows']], {stage: n for stage, n in page['counts'].items() if n}

    assert listed() == ([driver_request, client_request, lost_request], {rules.STAGE_NEW: 2, rules.STAGE_IN_WORK: 1})
    # Период — по времени создания: [начало, конец); одна граница — период открыт с другой стороны.
    day = lambda number: datetime(2026, 11, number)  # noqa: E731
    assert listed(date_from=day(13), date_to=day(14)) == ([client_request], {rules.STAGE_NEW: 1})
    assert listed(date_from=day(13))[0] == [client_request, lost_request]
    assert listed(date_to=day(13))[0] == [driver_request]
    # Оператор.
    assert listed(created_by=ANNA) == ([driver_request, lost_request], {rules.STAGE_NEW: 1, rules.STAGE_IN_WORK: 1})
    assert listed(created_by=BORIS)[0] == [client_request]
    # Водитель, клиент, без аккаунта.
    assert listed(kind=rules.KIND_DRIVER)[0] == [driver_request]
    assert listed(kind=rules.KIND_CLIENT)[0] == [client_request]
    assert listed(kind=rules.KIND_NONE) == ([lost_request], {rules.STAGE_IN_WORK: 1})
    # Группа: «Финансы» и «только в портале».
    assert listed(destination=w.finance)[0] == [driver_request]
    assert listed(destination=rules.DESTINATION_NONE)[0] == [client_request, lost_request]
    assert listed(destination=w.no_chat) == ([], {})
    # Причина любого уровня: «Заказы» — вместе с подтемами, подтема — только она.
    assert listed(category_id=w.orders)[0] == [driver_request, lost_request]
    assert listed(category_id=w.cancel) == ([lost_request], {rules.STAGE_IN_WORK: 1})
    assert listed(category_id=charges)[0] == [client_request]
    assert listed(category_id=999999) == ([], {})
    # Фильтры складываются, поиск — поверх них.
    assert listed(created_by=ANNA, category_id=w.orders, date_from=day(13))[0] == [lost_request]
    assert w.svc.requests_page(boarder, filters={'kind': rules.KIND_DRIVER}, search='списание')['rows'] == []
    # Оператору линии видны все запросы отдела, и фильтр по автору работает и у него.
    assert listed(anna, created_by=BORIS)[0] == [client_request]
    assert listed(boris) == ([driver_request, client_request, lost_request], {rules.STAGE_NEW: 2, rules.STAGE_IN_WORK: 1})
    # Кто создавал запросы — варианты фильтра «Оператор», по имени; фильтры на них не влияют.
    assert w.svc.requests_page(boarder, filters={'created_by': BORIS}, summary=True)['authors'] == [
        {'id': ANNA, 'name': 'Анна Оператор'}, {'id': BORIS, 'name': 'Борис Оператор'}]
    # Запрос другого отдела — ни в операторах, ни в строках, ни в счётчиках Тез КЦ.
    with w.db._get_cursor() as cursor:
        queries.create_request(cursor, department_id=OP, card_id=None, destination=None, body='Чужой отдел',
                               account_id=None, phone=None, topic_title=None, by=OUTSIDER,
                               by_name='Чужой Оператор', now=w.clock())
        assert [item['id'] for item in queries.request_authors(cursor, [TEZ])] == [ANNA, BORIS]
    assert listed() == ([driver_request, client_request, lost_request], {rules.STAGE_NEW: 2, rules.STAGE_IN_WORK: 1})


# ─── Алерты ──────────────────────────────────────────────────────────────────

def _calls(w, operator_id, count, *, topic, start_key, city='Алматы', same_person=False):
    """count заполненных карточек по причине; люди разные, если не сказано иное."""
    ctx = w.ctx(operator_id)
    for index in range(count):
        number = PHONE if same_person else '7701%07d' % (start_key + index)
        tez_id = 12345 if same_person else 100000 + start_key + index
        card_id = w.svc.open_call(ctx, phone=number, direction='in',
                                  call_key='a-%d-%d' % (start_key, index))['card']['id']
        w.svc.call_event(ctx, card_id, 'answered')
        w.svc.attach_link(ctx, card_id, 'admin.tezapp.org/admin/drivers/%d' % tez_id)
        w.svc.save_card(ctx, card_id, {'topics': [{'category_id': w.orders, 'subcategory_id': topic}],
                                       'city': city})
        w.svc.call_event(ctx, card_id, 'ended')
        w.svc.complete_card(ctx, card_id)
        w.clock.tick(minutes=2)


def _alerts(w):
    with w.db._get_cursor() as cursor:
        return queries.alerts_log(cursor, TEZ)


def test_alert_fires_once_and_respects_cooldown(world):
    w = world
    with w.db._get_cursor() as cursor:
        queries.save_settings(cursor, TEZ, {'alert_chat_id': CHAT_ALERTS, 'alert_chat_title': 'Руководители'},
                              by=HEAD, by_name='Глава', now=w.clock())
    _calls(w, ANNA, 4, topic=w.no_orders, start_key=0)
    assert _alerts(w) == [] and w.outbox.messages == []
    # Пятый разный человек за час — порог: одно сообщение главе лично и в группу.
    _calls(w, BORIS, 1, topic=w.no_orders, start_key=10, city='Астана')
    log = _alerts(w)
    assert [(a['title'], a['parent_title'], a['kind'], a['count'], a['delivered']) for a in log] == [
        ('Не приходят заказы', 'Заказы', rules.ALERT_NEW, 5, True)]
    assert sorted(m['chat_id'] for m in w.outbox.messages) == [CHAT_ALERTS, 700300]
    text = w.outbox.messages[0]['text']
    for part in ('Рост обращений', 'Тез КЦ', 'Заказы → Не приходят заказы', '5 человек', 'за последний час',
                 'Алматы — 4', 'Астана — 1'):
        assert part in text, part
    # Шестой и седьмой звонок — та же волна: тишина. Категорию «Заказы» отдельно тоже не шлём.
    _calls(w, ANNA, 2, topic=w.no_orders, start_key=20)
    assert len(_alerts(w)) == 1 and len(w.outbox.messages) == 2
    # Стало в полтора раза больше и прошло полчаса — «становится больше», одним сообщением;
    # девятый человек через две минуты — снова тишина.
    w.clock.tick(minutes=25)
    _calls(w, ANNA, 2, topic=w.no_orders, start_key=30)
    log = _alerts(w)
    assert [(a['kind'], a['count']) for a in log] == [(rules.ALERT_GROWING, 8), (rules.ALERT_NEW, 5)]
    assert len(w.outbox.messages) == 4
    assert 'становится больше' in w.outbox.messages[-1]['text']


def test_one_person_calling_many_times_is_not_a_wave(world):
    w = world
    _calls(w, ANNA, 7, topic=w.no_orders, start_key=0, same_person=True)
    assert _alerts(w) == [] and w.outbox.messages == []


def test_usual_volume_is_not_an_alert(world):
    w = world
    # Две недели подряд в этот же час по причине обращается по шесть человек — это норма.
    start = w.clock()
    for day in range(1, 15):
        w.clock.now = start - timedelta(days=day, minutes=40)
        with w.db._get_cursor() as cursor:
            queries.save_settings(cursor, TEZ, {'alerts': dict(rules.ALERT_DEFAULTS, enabled=False)},
                                  by=HEAD, by_name='Глава', now=w.clock())
        _calls(w, ANNA, 6, topic=w.cancel, start_key=day * 100)
    w.clock.now = start
    with w.db._get_cursor() as cursor:
        queries.save_settings(cursor, TEZ, {'alerts': rules.normalize_alerts(None)}, by=HEAD, by_name='Глава',
                              now=w.clock())
        usual = queries.alert_baseline(cursor, TEZ, queries.category_index(cursor, TEZ),
                                       until=start + timedelta(minutes=20), window_min=60,
                                       days=rules.ALERT_BASELINE_DAYS)
    assert usual[w.cancel] == pytest.approx(6.0) and usual[w.orders] == pytest.approx(6.0)
    # Сегодня — восемь: больше пяти, но не вдвое больше обычного.
    _calls(w, ANNA, 8, topic=w.cancel, start_key=5000)
    assert _alerts(w) == []
    # Причина, по которой обычно не звонят: пятый человек за час — уже алерт.
    w.clock.now = start + timedelta(hours=3)
    _calls(w, BORIS, 5, topic=w.no_orders, start_key=7000)
    assert [(a['title'], a['count']) for a in _alerts(w)] == [('Не приходят заказы', 5)]


def test_alert_without_recipients_is_logged_not_lost(world):
    w = world
    with w.db._get_cursor() as cursor:
        queries.save_settings(cursor, TEZ, {'alert_head': False}, by=HEAD, by_name='Глава', now=w.clock())
    _calls(w, ANNA, 5, topic=w.no_orders, start_key=0)
    log = _alerts(w)
    assert len(log) == 1 and log[0]['delivered'] is False and w.outbox.messages == []
    with pytest.raises(CardError) as error:
        w.svc.send_test_alert(w.ctx(HEAD), TEZ)
    assert error.value.code == 'ALERT_NO_RECIPIENTS'
    with pytest.raises(CardError):
        w.svc.send_test_alert(w.ctx(ANNA), TEZ)


# ─── Справочники, журнал, отчёт ──────────────────────────────────────────────

def test_categories_tree_and_protection(world):
    w = world
    ctx = w.ctx(ANNA)
    card_id = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='c1')['card']['id']
    w.svc.call_event(ctx, card_id, 'answered')
    _fill(w, ctx, card_id)
    with w.db._get_cursor() as cursor:
        tree = queries.categories(cursor, TEZ)
        assert [(node['title'], [child['title'] for child in node['children']]) for node in tree] == [
            ('Заказы', ['Не приходят заказы', 'Отмена заказа']), ('Выплаты', [])]
        assert tree[0]['children'][0]['used'] == 1 and tree[0]['used'] == 1
        assert queries.category_in_use(cursor, w.orders) and queries.category_in_use(cursor, w.no_orders)
        assert not queries.category_in_use(cursor, w.cancel) and not queries.category_in_use(cursor, w.money)
        queries.reorder_categories(cursor, TEZ, None, [w.money, w.orders], now=w.clock())
        queries.reorder_categories(cursor, TEZ, w.orders, [w.cancel, w.no_orders], now=w.clock())
        tree = queries.categories(cursor, TEZ)
        assert [node['title'] for node in tree] == ['Выплаты', 'Заказы']
        assert [child['title'] for child in tree[1]['children']] == ['Отмена заказа', 'Не приходят заказы']
        # Скрытую причину оператору не предлагают, но в старой карточке она остаётся.
        queries.update_category(cursor, w.no_orders, {'is_active': False}, now=w.clock())
        assert [child['title'] for child in queries.categories(cursor, TEZ)[1]['children']] == ['Отмена заказа']
        assert len(queries.categories(cursor, TEZ, include_inactive=True)[1]['children']) == 2
        assert queries.get_card(cursor, card_id)['topics'][0]['sub_title'] == 'Не приходят заказы'
        queries.delete_category(cursor, w.cancel)
        assert queries.get_category(cursor, w.cancel) is None
    with pytest.raises(CardError) as error:
        w.svc.save_card(ctx, card_id, {'topics': [{'category_id': w.orders, 'subcategory_id': w.no_orders}]})
    assert error.value.code == 'CARD_BAD_TOPICS'
    # Все подтемы категории скрыты — её выбирают саму.
    assert w.svc.save_card(ctx, card_id, {'topics': [{'category_id': w.orders}]})['card']['topics'][0]['sub_title'] is None


def _deep_tree(w):
    """Дерево из просьбы владельца: Запрос → Проблема с заказом → Не может завершить заказ."""
    with w.db._get_cursor() as cursor:
        def add(title, parent_id):
            return queries.create_category(cursor, TEZ, title=title, parent_id=parent_id, by=HEAD, now=w.clock())
        ask = add('Запрос', None)
        order = add('Проблема с заказом', ask)
        finish = add('Не может завершить заказ', order)
        abort = add('Не может отменить заказ', order)
        pay = add('Вопрос по оплате', ask)
    return ask, order, finish, abort, pay


def _deep_call(w, operator_id, key, topic, *, root, city='Алматы'):
    """Заполненная карточка нового человека по причине topic ветки root."""
    ctx = w.ctx(operator_id)
    card_id = w.svc.open_call(ctx, phone='7702%07d' % key, direction='in', call_key='d-%d' % key)['card']['id']
    w.svc.call_event(ctx, card_id, 'answered')
    w.svc.attach_link(ctx, card_id, 'admin.tezapp.org/admin/drivers/%d' % (200000 + key))
    w.svc.save_card(ctx, card_id, {'topics': [{'category_id': root, 'subcategory_id': topic}], 'city': city})
    w.svc.call_event(ctx, card_id, 'ended')
    w.svc.complete_card(ctx, card_id)
    w.clock.tick(minutes=1)
    return card_id


def test_reasons_tree_of_any_depth(world):
    """Причины — дерево (владелец, 13.11.2026): основная причина → подтема 1-го уровня →
    подтема 2-го уровня → …; оператор выбирает самый глубокий уровень своей ветки."""
    w = world
    ctx = w.ctx(ANNA)
    ask, order, finish, abort, pay = _deep_tree(w)
    with w.db._get_cursor() as cursor:
        tree = queries.categories(cursor, TEZ)
        node = next(item for item in tree if item['id'] == ask)
        assert [(child['title'], [leaf['title'] for leaf in child['children']]) for child in node['children']] == [
            ('Проблема с заказом', ['Не может завершить заказ', 'Не может отменить заказ']),
            ('Вопрос по оплате', [])]

    card_id = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='t1')['card']['id']
    w.svc.call_event(ctx, card_id, 'answered')
    w.svc.attach_link(ctx, card_id, 'https://admin.tezapp.org/admin/drivers/12345')
    # Середину ветки выбрать нельзя — только её последний уровень; чужая ветка тоже не проходит.
    for wrong in ({'category_id': ask}, {'category_id': ask, 'subcategory_id': order},
                  {'category_id': w.orders, 'subcategory_id': finish}, {'category_id': order, 'subcategory_id': finish}):
        with pytest.raises(CardError) as error:
            w.svc.save_card(ctx, card_id, {'topics': [wrong]})
        assert error.value.code == 'CARD_BAD_TOPICS', wrong
    topics = w.svc.save_card(ctx, card_id, {'topics': [{'category_id': ask, 'subcategory_id': finish},
                                                       {'category_id': ask, 'subcategory_id': pay}]})['card']['topics']
    assert [(t['title'], t['sub_title'], t['path']) for t in topics] == [
        ('Запрос', 'Проблема с заказом → Не может завершить заказ',
         ['Запрос', 'Проблема с заказом', 'Не может завершить заказ']),
        ('Запрос', 'Вопрос по оплате', ['Запрос', 'Вопрос по оплате'])]
    w.svc.call_event(ctx, card_id, 'ended')
    w.svc.complete_card(ctx, card_id)
    # Запрос в другой отдел несёт причину полным путём.
    detail, _error = _request(w, ctx, card_id)
    assert detail['request']['topic_title'] == 'Запрос → Проблема с заказом → Не может завершить заказ'
    assert 'Запрос → Проблема с заказом → Не может завершить заказ' in w.outbox.messages[0]['text']

    second = _deep_call(w, BORIS, 1, abort, root=ask, city='Астана')
    with w.db._get_cursor() as cursor:
        # Справочник: «в обращениях» — по всей ветке; удалить занятую ветку нельзя с любого уровня.
        node = next(item for item in queries.categories(cursor, TEZ, include_inactive=True) if item['id'] == ask)
        assert (node['used'], node['children'][0]['used'], node['children'][0]['children'][0]['used']) == (3, 2, 1)
        assert all(queries.category_in_use(cursor, item) for item in (ask, order, finish, abort, pay))
        # Журнал: причина любого уровня показывает и карточки своих подтем.
        ids = lambda **kwargs: sorted(card['id'] for card in queries.journal(cursor, TEZ, **kwargs)[0])
        assert ids(category_id=ask) == ids(category_id=order) == [card_id, second]
        assert ids(category_id=finish) == [card_id] and ids(category_id=abort) == [second]
        assert ids(category_id=pay) == [card_id] and ids(category_id=w.orders) == []
        # Поиск по названию любого уровня.
        assert ids(search='проблема с заказ') == [card_id, second] and ids(search='отменить') == [second]
        # Отчёт: число у причины — карточки всей ветки без двойного счёта.
        day = datetime(2026, 11, 12)
        data = queries.report(cursor, TEZ, date_from=day, date_to=day + timedelta(days=1))
        root = next(item for item in data['categories'] if item['id'] == ask)
        assert (root['count'], root['own']) == (2, 0)
        assert [(child['title'], child['count']) for child in root['children']] == [
            ('Проблема с заказом', 2), ('Вопрос по оплате', 1)]
        assert [(leaf['title'], leaf['count']) for leaf in root['children'][0]['children']] == [
            ('Не может завершить заказ', 1), ('Не может отменить заказ', 1)]

        # Скрыли середину ветки — оператору её нет вместе с подтемами, в старой карточке она осталась.
        queries.update_category(cursor, order, {'is_active': False}, now=w.clock())
        shown = next(item for item in queries.categories(cursor, TEZ) if item['id'] == ask)
        assert [child['title'] for child in shown['children']] == ['Вопрос по оплате']
        assert queries.get_card(cursor, card_id)['topics'][0]['path'][-1] == 'Не может завершить заказ'
    third = w.svc.open_call(ctx, phone='77019990077', direction='in', call_key='t3')['card']['id']
    w.svc.call_event(ctx, third, 'answered')
    with pytest.raises(CardError):
        w.svc.save_card(ctx, third, {'topics': [{'category_id': ask, 'subcategory_id': finish}]})
    # У причины скрыты все подтемы — её выбирают саму, и в отчёте это строка «без подтемы».
    with w.db._get_cursor() as cursor:
        queries.update_category(cursor, order, {'is_active': True}, now=w.clock())
        queries.update_category(cursor, finish, {'is_active': False}, now=w.clock())
        queries.update_category(cursor, abort, {'is_active': False}, now=w.clock())
    w.svc.attach_link(ctx, third, 'admin.tezapp.org/admin/drivers/777')
    saved = w.svc.save_card(ctx, third, {'topics': [{'category_id': ask, 'subcategory_id': order}]})['card']
    assert saved['topics'][0]['sub_title'] == 'Проблема с заказом'
    w.svc.call_event(ctx, third, 'ended')
    w.svc.complete_card(ctx, third)
    with w.db._get_cursor() as cursor:
        data = queries.report(cursor, TEZ, date_from=day, date_to=day + timedelta(days=1))
    middle = next(item for item in data['categories'] if item['id'] == ask)['children'][0]
    assert (middle['title'], middle['count'], middle['own']) == ('Проблема с заказом', 3, 1)

    from openpyxl import load_workbook
    book = load_workbook(report.build_workbook(data, department_name='Тез КЦ', date_from=day.date(),
                                               date_to=day.date(), generated_by='Глава Теза',
                                               generated_at=w.clock()))
    rows = list(book[report.SHEET_REASONS].iter_rows(values_only=True))
    assert rows[0] == (report.REASON_WHO, 'Основная причина', 'Подтема 1-го уровня', 'Подтема 2-го уровня',
                       'Карточек', 'Доля от заполненных')
    assert [row[:5] for row in rows[1:8]] == [
        ('Водитель', 'Запрос', report.ALL_SUBTOPICS, None, 3),
        ('Водитель', 'Запрос', 'Проблема с заказом', report.ALL_SUBTOPICS, 3),
        ('Водитель', 'Запрос', 'Проблема с заказом', 'Не может завершить заказ', 1),
        ('Водитель', 'Запрос', 'Проблема с заказом', 'Не может отменить заказ', 1),
        ('Водитель', 'Запрос', 'Проблема с заказом', report.NO_SUBTOPIC, 1),
        ('Водитель', 'Запрос', 'Вопрос по оплате', None, 1),
        (None, None, None, None, None)]
    assert rows[1][5] == pytest.approx(1.0)
    # Номера телефонов (владелец, 18.12.2026: «в листе причины нет номеров») — у каждой строки столько номеров,
    # сколько в ней карточек: у «все подтемы» — вся ветка, у «без подтемы» — только выбравшие саму причину.
    with w.db._get_cursor() as cursor:
        phones = queries.reason_phones(cursor, TEZ, date_from=day, date_to=day + timedelta(days=1))
    book = load_workbook(report.build_workbook(data, department_name='Тез КЦ', date_from=day.date(),
                                               date_to=day.date(), reason_phones=phones))
    rows = list(book[report.SHEET_REASONS].iter_rows(values_only=True))
    assert rows[0][-1] == report.PHONES_TITLE

    def numbers(text):
        return sum(int(part.split(' ×')[1]) if ' ×' in part else 1 for part in (text or '').split(', ') if part)

    counted = [(row[4], numbers(row[-1])) for row in rows[1:] if row[4] is not None]
    assert counted and all(count == found for count, found in counted)


def test_alert_goes_to_the_deepest_level_of_the_wave(world):
    """Волна по подтеме 2-го уровня поднимает и всё, что над ней: пишем об одном —
    о самом глубоком уровне. Размазанный по подтемам рост — о причине над ними."""
    w = world
    ask, order, finish, abort, pay = _deep_tree(w)
    for key in range(5):
        _deep_call(w, ANNA, key, finish, root=ask)
    log = _alerts(w)
    assert [(a['title'], a['parent_title'], a['count']) for a in log] == [
        ('Не может завершить заказ', 'Запрос → Проблема с заказом', 5)]
    assert 'Запрос → Проблема с заказом → Не может завершить заказ' in w.outbox.messages[0]['text']
    # Пока о подтеме уже написано, причины над ней молчат, даже если к ним добавились люди.
    _deep_call(w, ANNA, 10, abort, root=ask)
    _deep_call(w, ANNA, 11, pay, root=ask)
    assert len(_alerts(w)) == 1

    # Другой день: рост размазан по двум подтемам (3 + 2) — ни одна порог не взяла, взяла
    # причина над ними. Основная причина при этом не дублируется.
    w.clock.tick(days=1)
    for key in range(20, 23):
        _deep_call(w, BORIS, key, finish, root=ask)
    for key in range(30, 32):
        _deep_call(w, BORIS, key, abort, root=ask, city='Астана')
    log = _alerts(w)
    assert [(a['title'], a['parent_title'], a['count']) for a in log[:-1]] == [('Проблема с заказом', 'Запрос', 5)]
    text = w.outbox.messages[-1]['text']
    for part in ('Запрос → Проблема с заказом', 'Подтемы: Не может завершить заказ — 3, Не может отменить заказ — 2',
                 'Алматы — 3', 'Астана — 2'):
        assert part in text, part


def test_drivers_clients_and_third_parties_have_their_own_reasons(world):
    """Владелец, 13.11.2026: «разделение по причинам обращений — Клиент/Водитель… собственную
    ветку для каждой», и следом: «в ветку Клиент, Водитель нужно добавить 3 лицо». Карточка
    берёт причины из ветки выбранного аккаунта и из ветки «Третье лицо»."""
    w = world
    ctx = w.ctx(ANNA)
    with w.db._get_cursor() as cursor:
        trip = queries.create_category(cursor, TEZ, title='Поездка', parent_id=None, audience=rules.KIND_CLIENT,
                                       by=HEAD, now=w.clock())
        # Подтема берёт ветку у причины над собой, что бы ни прислали.
        lost = queries.create_category(cursor, TEZ, title='Забыл вещи', parent_id=trip, audience=rules.KIND_DRIVER,
                                       by=HEAD, now=w.clock())
        found = queries.create_category(cursor, TEZ, title='Нашёл чужую вещь', parent_id=None,
                                        audience=rules.AUDIENCE_THIRD, by=HEAD, now=w.clock())
        tree = queries.categories(cursor, TEZ)
        assert {node['title']: node['audience'] for node in tree} == {
            'Заказы': rules.KIND_DRIVER, 'Выплаты': rules.KIND_DRIVER, 'Поездка': rules.KIND_CLIENT,
            'Нашёл чужую вещь': rules.AUDIENCE_THIRD}
        assert next(node for node in tree if node['id'] == trip)['children'][0]['audience'] == rules.KIND_CLIENT
        index = queries.category_index(cursor, TEZ)
        assert (index[w.no_orders]['audience'], index[lost]['audience']) == (rules.KIND_DRIVER, rules.KIND_CLIENT)
    driver_topic = {'category_id': w.orders, 'subcategory_id': w.no_orders}
    client_topic = {'category_id': trip, 'subcategory_id': lost}
    third_topic = {'category_id': found}

    # Водитель: причина клиента не проходит, своя — проходит.
    card_id = w.svc.open_call(ctx, phone=PHONE, direction='in', call_key='a1')['card']['id']
    w.svc.call_event(ctx, card_id, 'answered')
    w.svc.attach_link(ctx, card_id, 'admin.tezapp.org/admin/drivers/12345')
    with pytest.raises(CardError) as error:
        w.svc.save_card(ctx, card_id, {'topics': [client_topic]})
    assert error.value.code == 'CARD_BAD_TOPICS' and 'выбран водитель' in str(error.value) and 'Клиент' in str(error.value)
    # Звонит не сам водитель, а третье лицо по его аккаунту — причина из ветки «Третье лицо» подходит.
    assert len(w.svc.save_card(ctx, card_id, {'topics': [driver_topic, {'category_id': w.money},
                                                         third_topic]})['card']['topics']) == 3
    # Другой водитель на том же звонке — причины остаются: ветка та же.
    assert len(w.svc.attach_link(ctx, card_id, 'admin.tezapp.org/admin/drivers/777')['card']['topics']) == 3
    # Оказалось, аккаунт клиента: причины водителя с карточки уходят, «Третье лицо» остаётся.
    switched = w.svc.attach_link(ctx, card_id, 'admin.tezapp.org/admin/clients/67890')
    assert switched['card']['account_kind'] == rules.KIND_CLIENT
    assert [t['title'] for t in switched['card']['topics']] == ['Нашёл чужую вещь']
    with pytest.raises(CardError):
        w.svc.save_card(ctx, card_id, {'topics': [driver_topic]})
    assert [t['path'] for t in w.svc.save_card(ctx, card_id, {'topics': [client_topic]})['card']['topics']] == [
        ['Поездка', 'Забыл вещи']]
    w.svc.call_event(ctx, card_id, 'ended')
    assert w.svc.complete_card(ctx, card_id)['card']['status'] == rules.STATUS_DONE

    # Сохранённая карточка, а аккаунт сменили на водителя (выбором из привязанных к номеру):
    # причин не осталось — карточка снова не заполнена, пока не выбрана причина водителя.
    w.clock.tick(seconds=5)
    driver_id = next(a['id'] for a in w.svc.bundle(ctx, card_id)['accounts'] if a['tez_id'] == 12345)
    reopened = w.svc.choose_account(ctx, card_id, driver_id)['card']
    assert (reopened['status'], reopened['topics'], reopened['completed_at']) == (rules.STATUS_OPEN, [], None)
    with pytest.raises(CardError) as error:
        w.svc.complete_card(ctx, card_id)
    assert error.value.code == 'CARD_INCOMPLETE'
    w.svc.save_card(ctx, card_id, {'topics': [driver_topic]})
    assert w.svc.complete_card(ctx, card_id)['card']['status'] == rules.STATUS_DONE

    # «Аккаунта нет»: оператор сам называет, кто звонит, — причина из любой ветки.
    other = w.svc.open_call(ctx, phone=OTHER_PHONE, direction='in', call_key='a2')['card']['id']
    w.svc.call_event(ctx, other, 'answered')
    w.svc.mark_no_account(ctx, other)
    assert len(w.svc.save_card(ctx, other, {'topics': [client_topic]})['card']['topics']) == 1
    assert len(w.svc.save_card(ctx, other, {'topics': [third_topic]})['card']['topics']) == 1
    assert len(w.svc.save_card(ctx, other, {'topics': [driver_topic]})['card']['topics']) == 1
    # Отметку сменили на аккаунт клиента — причина водителя уходит.
    assert w.svc.attach_link(ctx, other, 'admin.tezapp.org/admin/clients/67890')['card']['topics'] == []

    # Отчёт и лист «Причины»: три ветки по порядку — водитель, клиент, третье лицо.
    w.svc.save_card(ctx, other, {'topics': [client_topic, third_topic]})
    w.svc.call_event(ctx, other, 'ended')
    w.svc.complete_card(ctx, other)
    day = datetime(2026, 11, 12)
    with w.db._get_cursor() as cursor:
        data = queries.report(cursor, TEZ, date_from=day, date_to=day + timedelta(days=1))
    assert {node['title']: node['audience'] for node in data['categories']} == {
        'Заказы': rules.KIND_DRIVER, 'Поездка': rules.KIND_CLIENT, 'Нашёл чужую вещь': rules.AUDIENCE_THIRD}
    assert [row[0] for row in report.reason_rows(data['categories'])] == [
        'Водитель', 'Водитель', 'Клиент', 'Клиент', 'Третье лицо']


def test_client_wave_is_named_in_the_alert(world):
    """У водителей и клиентов причины могут называться одинаково — алерт говорит, чья."""
    w = world
    with w.db._get_cursor() as cursor:
        orders = queries.create_category(cursor, TEZ, title='Заказы', parent_id=None, audience=rules.KIND_CLIENT,
                                         by=HEAD, now=w.clock())
    ctx = w.ctx(ANNA)
    for index in range(5):
        card_id = w.svc.open_call(ctx, phone='7703%07d' % index, direction='in', call_key='c-%d' % index)['card']['id']
        w.svc.call_event(ctx, card_id, 'answered')
        w.svc.attach_link(ctx, card_id, 'admin.tezapp.org/admin/clients/%d' % (500 + index))
        w.svc.save_card(ctx, card_id, {'topics': [{'category_id': orders}]})
        w.svc.call_event(ctx, card_id, 'ended')
        w.svc.complete_card(ctx, card_id)
        w.clock.tick(minutes=1)
    log = _alerts(w)
    assert [(a['title'], a['audience'], a['count']) for a in log] == [('Заказы', rules.KIND_CLIENT, 5)]
    assert 'Клиент · <b>Заказы</b>' in w.outbox.messages[0]['text']


def test_audience_column_is_added_to_a_deployed_schema(db):
    """На базе, где раздел уже развёрнут без столбца audience, старт добавляет его сам;
    причины, заведённые раньше, остаются в ветке водителей."""
    with db._get_cursor() as cursor:
        old = queries.create_category(cursor, TEZ, title='Старая причина', parent_id=None, by=HEAD,
                                      now=datetime(2026, 11, 12, 10, 0))
        cursor.execute('ALTER TABLE client_card_categories DROP COLUMN audience')
        cursor.execute('ALTER TABLE client_cards DROP COLUMN operator_sip, DROP COLUMN record_call_id, '
                       'DROP COLUMN account_status, DROP COLUMN account_status_text, DROP COLUMN account_deleted_at')
        cursor.execute('ALTER TABLE client_card_accounts DROP COLUMN status_text, DROP COLUMN deleted_at, '
                       'DROP COLUMN city_from_tez')
        schema.init_client_cards_schema(cursor)
        schema.init_client_cards_schema(cursor)
        # Подпись статуса и дата удаления из ответа TEZ APP — аккаунт пишется и читается.
        account_id = queries.upsert_account(
            cursor, _driver(status='deleted', status_text='Удалён', deleted_at=datetime(2026, 10, 1, 12, 0)),
            by=ANNA, now=datetime(2026, 11, 12, 10, 0), fetched=True)
        saved = queries.get_account(cursor, account_id)
        assert (saved['status_text'], saved['deleted_at']) == ('Удалён', datetime(2026, 10, 1, 12, 0))
        # Признак «город из Тез» — не пустой, по умолчанию «нет»: старые аккаунты города не запирают.
        assert saved['city_from_tez'] is True
        cursor.execute("""SELECT is_nullable, column_default FROM information_schema.columns
                           WHERE table_schema = current_schema() AND table_name = 'client_card_accounts'
                             AND column_name = 'city_from_tez'""")
        nullable, default = cursor.fetchone()
        assert nullable == 'NO' and 'false' in default.lower()
        assert queries.category_index(cursor, TEZ)[old]['audience'] == rules.KIND_DRIVER
        # Столбцы записи разговора тоже на месте — карточка заводится и читается.
        card_id, created = queries.open_card(cursor, department_id=TEZ, operator_id=ANNA, operator_name='Анна',
                                             phone=PHONE, direction='in', call_key='m1', wrapup_sec=60,
                                             now=datetime(2026, 11, 12, 10, 0))
        card = queries.get_card(cursor, card_id)
        assert created and (card['operator_sip'], card['record_call_id']) == ('930', None)
        # Снимок статуса аккаунта в карточке пишется и читается.
        cursor.execute('UPDATE client_cards SET account_id = %s WHERE id = %s', (account_id, card_id))
        queries.snapshot_account_status(cursor, card_id)
        snap = queries.get_card(cursor, card_id)
        assert (snap['account_status'], snap['account_status_text'], snap['account_deleted_at']) == (
            'deleted', 'Удалён', datetime(2026, 10, 1, 12, 0))
        cursor.execute("""SELECT is_nullable, column_default FROM information_schema.columns
                           WHERE table_schema = current_schema() AND table_name = 'client_card_categories'
                             AND column_name = 'audience'""")
        nullable, default = cursor.fetchone()
        assert nullable == 'NO' and "'driver'" in default


def test_board_columns_are_added_to_a_deployed_schema(db):
    """База, где запросы жили до доски: старт добавляет стадию, ставит закрытые запросы в
    «Решено» и «Сделка провалена», а отвеченные — «В работе», и снимает обязательность группы."""
    now = datetime(2026, 11, 12, 10, 0)
    with db._get_cursor() as cursor:
        destination = queries.create_destination(
            cursor, TEZ, {'title': 'Финансы', 'chat_id': CHAT_FINANCE, 'chat_title': 'Тез · Финансы'}, by=HEAD, now=now)
        cursor.execute('DROP INDEX idx_client_card_requests_stage')
        cursor.execute('ALTER TABLE client_card_requests DROP COLUMN stage, DROP COLUMN stage_changed_at, '
                       'DROP COLUMN stage_changed_by, DROP COLUMN stage_changed_by_name')
        cursor.execute('ALTER TABLE client_card_requests ALTER COLUMN destination_id SET NOT NULL')
        ids = {}
        for status in ('open', 'answered', 'resolved', 'cancelled'):
            closed = status in ('resolved', 'cancelled')
            cursor.execute("""
                INSERT INTO client_card_requests (department_id, destination_id, destination_title, body, status,
                                                  created_by, last_message_at, created_at, updated_at,
                                                  resolved_at, resolved_by, resolved_by_name)
                VALUES (%s, %s, 'Финансы', 'Текст', %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id
            """, (TEZ, destination, status, ANNA, now, now, now, now if closed else None,
                  ANNA if closed else None, 'Анна Оператор' if closed else None))
            ids[status] = cursor.fetchone()[0]
        schema.init_client_cards_schema(cursor)
        schema.init_client_cards_schema(cursor)
        stages = {status: queries.get_request(cursor, request_id)['stage'] for status, request_id in ids.items()}
        assert stages == {'open': 'new', 'answered': 'in_work', 'resolved': 'resolved', 'cancelled': 'failed'}
        resolved = queries.get_request(cursor, ids['resolved'])
        assert (resolved['stage_changed_by_name'], resolved['stage_changed_at']) == ('Анна Оператор', now)
        cursor.execute("""SELECT is_nullable FROM information_schema.columns
                           WHERE table_schema = current_schema() AND table_name = 'client_card_requests'
                             AND column_name = 'destination_id'""")
        assert cursor.fetchone()[0] == 'YES'
        cursor.execute("SELECT to_regclass('idx_client_card_requests_stage') IS NOT NULL")
        assert cursor.fetchone()[0] is True
        # Запрос без группы теперь пишется — только на доску.
        request_id = queries.create_request(cursor, department_id=TEZ, card_id=None, destination=None,
                                            body='Без группы', account_id=None, phone=PHONE, topic_title=None,
                                            by=ANNA, by_name='Анна', now=now)
        fresh = queries.get_request(cursor, request_id)
        assert (fresh['delivery_status'], fresh['stage'], fresh['destination_id']) == ('none', 'new', None)


def test_journal_and_report(world):
    w = world
    anna, boris = w.ctx(ANNA), w.ctx(BORIS)
    _calls(w, ANNA, 3, topic=w.no_orders, start_key=0, city='Алматы')
    _calls(w, BORIS, 2, topic=w.cancel, start_key=10, city='Астана')
    # Карточка с двумя причинами, клиент (у клиентов своя ветка причин), без города; одна
    # незаполненная; один несостоявшийся звонок.
    with w.db._get_cursor() as cursor:
        trip = queries.create_category(cursor, TEZ, title='Поездка', parent_id=None, audience=rules.KIND_CLIENT,
                                       by=HEAD, now=w.clock())
        lost = queries.create_category(cursor, TEZ, title='Забыл вещи', parent_id=trip, by=HEAD, now=w.clock())
        refund = queries.create_category(cursor, TEZ, title='Возврат оплаты', parent_id=None,
                                         audience=rules.KIND_CLIENT, by=HEAD, now=w.clock())
    both = w.svc.open_call(anna, phone='77019990001', direction='out', call_key='j1')['card']['id']
    w.svc.call_event(anna, both, 'answered')
    w.svc.attach_link(anna, both, 'admin.tezapp.org/admin/clients/900')
    w.svc.save_card(anna, both, {'topics': [{'category_id': trip, 'subcategory_id': lost},
                                            {'category_id': refund}]})
    w.svc.call_event(anna, both, 'ended')
    w.clock.tick(seconds=90)
    w.svc.complete_card(anna, both)
    pending = w.svc.open_call(boris, phone='77019990002', direction='in', call_key='j2')['card']['id']
    w.svc.call_event(boris, pending, 'answered')
    w.svc.call_event(boris, pending, 'ended')
    missed = w.svc.open_call(boris, phone='77019990003', direction='in', call_key='j3')['card']['id']
    w.svc.call_event(boris, missed, 'ended')
    _request(w, anna, both)

    day_start = datetime(2026, 11, 12)
    with w.db._get_cursor() as cursor:
        cards, has_more = queries.journal(cursor, TEZ, date_from=day_start, date_to=day_start + timedelta(days=1))
        assert len(cards) == 7 and not has_more and missed not in [card['id'] for card in cards]
        assert [c['id'] for c in queries.journal(cursor, TEZ, state='pending')[0]] == [pending]
        assert len(queries.journal(cursor, TEZ, operator_id=BORIS)[0]) == 3
        assert len(queries.journal(cursor, TEZ, category_id=w.cancel)[0]) == 2
        assert len(queries.journal(cursor, TEZ, category_id=w.orders)[0]) == 5
        assert [c['id'] for c in queries.journal(cursor, TEZ, category_id=trip)[0]] == [both]
        assert [c['id'] for c in queries.journal(cursor, TEZ, search='9990001')[0]] == [both]
        page, more = queries.journal(cursor, TEZ, limit=3)
        assert len(page) == 3 and more is True
        assert len(queries.journal(cursor, TEZ, before_id=page[-1]['id'], limit=10)[0]) == 4
        data = queries.report(cursor, TEZ, date_from=day_start, date_to=day_start + timedelta(days=1))
        assert queries.report(cursor, TEZ, date_from=day_start - timedelta(days=5),
                              date_to=day_start)['totals']['calls'] == 0

    totals = data['totals']
    assert (totals['calls'], totals['done'], totals['pending']) == (7, 6, 1)
    assert (totals['incoming'], totals['outgoing'], totals['drivers'], totals['clients']) == (6, 1, 5, 1)
    assert totals['people'] == 7 and totals['late'] == 1
    by_title = {node['title']: node for node in data['categories']}
    # Причины водителей и клиентов — своими ветками; «Выплаты» за период никто не называл.
    assert by_title['Заказы']['count'] == 5 and 'Выплаты' not in by_title
    assert {sub['title']: sub['count'] for sub in by_title['Заказы']['children']} == {
        'Не приходят заказы': 3, 'Отмена заказа': 2}
    assert by_title['Заказы']['own'] == 0 and by_title['Возврат оплаты']['own'] == 1
    assert {title: node['audience'] for title, node in by_title.items()} == {
        'Заказы': rules.KIND_DRIVER, 'Поездка': rules.KIND_CLIENT, 'Возврат оплаты': rules.KIND_CLIENT}
    assert data['categories'][0]['title'] == 'Заказы'
    assert {city['city']: city['count'] for city in data['cities']} == {'Алматы': 3, 'Астана': 2, '': 1}
    assert data['days'] == [{'date': day_start.date(), 'calls': 7, 'done': 6}]
    operators = {item['name']: item for item in data['operators']}
    assert (operators['Анна Оператор']['calls'], operators['Анна Оператор']['late']) == (4, 1)
    assert (operators['Борис Оператор']['done'], operators['Борис Оператор']['pending']) == (2, 1)
    assert data['requests'] == {'total': 1, 'active': 1, 'avg_first_reply_sec': None}

    # Книга: доли подписаны формулой, сумма городов равна числу заполненных карточек.
    from openpyxl import load_workbook
    stream = report.build_workbook(data, department_name='Тез КЦ', date_from=day_start.date(),
                                   date_to=day_start.date(), generated_by='Глава Теза', generated_at=w.clock())
    book = load_workbook(stream)
    assert book.sheetnames == [report.SHEET_SUMMARY, report.SHEET_REASONS, report.SHEET_CITIES,
                               report.SHEET_DAYS, report.SHEET_OPERATORS, report.SHEET_NOTES]
    summary = {(row[0] or '').strip('\u2003'): row
               for row in book[report.SHEET_SUMMARY].iter_rows(min_row=3, values_only=True)}
    assert summary['Звонков'][1] == 7 and summary['Заполнено карточек'][1] == 6 and summary['Не заполнено'][1] == 1
    assert summary['Доля заполненных'][1] == pytest.approx(6 / 7)
    cities = [row for row in book[report.SHEET_CITIES].iter_rows(min_row=2, values_only=True) if row[1] is not None]
    assert sum(row[1] for row in cities) == 6 and report.CITY_UNKNOWN in [row[0] for row in cities]
    reasons = list(book[report.SHEET_REASONS].iter_rows(min_row=2, values_only=True))
    assert next(book[report.SHEET_REASONS].iter_rows(max_row=1, values_only=True))[:3] == (
        report.REASON_WHO, 'Основная причина', 'Подтема 1-го уровня')
    # Сначала причины водителей, потом клиентов — колонка «Кто обращается».
    assert [row[:4] for row in reasons[:6]] == [
        ('Водитель', 'Заказы', report.ALL_SUBTOPICS, 5),
        ('Водитель', 'Заказы', 'Не приходят заказы', 3),
        ('Водитель', 'Заказы', 'Отмена заказа', 2),
        ('Клиент', 'Возврат оплаты', None, 1),
        ('Клиент', 'Поездка', report.ALL_SUBTOPICS, 1),
        ('Клиент', 'Поездка', 'Забыл вещи', 1)]
    assert report.report_filename('Тез КЦ', day_start.date(), day_start.date()) == \
        'Карточка клиента Тез КЦ 12.11.2026–12.11.2026.xlsx'


def test_no_account_card(world):
    """«Аккаунта нет» (владелец, 12.11.2026): звонивший не зарегистрирован в Тез — карточка
    сохраняется без аккаунта, причина всё равно нужна, в отчёте такие обращения отдельно."""
    w = world
    anna = w.ctx(ANNA)
    card_id = w.svc.open_call(anna, phone='77019990011', direction='in', call_key='na1')['card']['id']
    w.svc.call_event(anna, card_id, 'answered')
    with pytest.raises(CardError) as failed:
        w.svc.complete_card(anna, card_id)
    assert 'Аккаунта нет' in str(failed.value)

    bundle = w.svc.mark_no_account(anna, card_id)
    assert bundle['card']['account_id'] is None and bundle['card']['account_kind'] == rules.KIND_NONE
    assert bundle['account'] is None and rules.has_no_account(bundle['card'])
    # Отметка аккаунт не заменяет причину: без неё карточка по-прежнему не сохраняется.
    with pytest.raises(CardError) as failed:
        w.svc.complete_card(anna, card_id)
    assert str(failed.value) == 'Выберите причину обращения'
    # Города у обращения без аккаунта нет — и указать его нельзя.
    with pytest.raises(CardError):
        w.svc.save_card(anna, card_id, {'city': 'Алматы'})

    # Аккаунт всё-таки нашёлся: выбор аккаунта снимает отметку, отметка — снимает аккаунт.
    linked = w.svc.attach_link(anna, card_id, 'admin.tezapp.org/admin/drivers/777')
    assert linked['card']['account_kind'] == rules.KIND_DRIVER and not rules.has_no_account(linked['card'])
    account_id = linked['card']['account_id']
    cleared = w.svc.mark_no_account(anna, card_id)
    assert cleared['card']['account_id'] is None and rules.has_no_account(cleared['card'])
    # Привязка номера остаётся: отметка говорит о звонке, а не о номере.
    assert [item['id'] for item in cleared['accounts']] == [account_id]
    again = w.svc.choose_account(anna, card_id, account_id)
    assert again['card']['account_id'] == account_id and not rules.has_no_account(again['card'])
    w.svc.choose_account(anna, card_id, None)
    w.svc.mark_no_account(anna, card_id)

    w.svc.save_card(anna, card_id, {'topics': [{'category_id': w.money}], 'comment': 'спрашивал про регистрацию'})
    w.svc.call_event(anna, card_id, 'ended')
    done = w.svc.complete_card(anna, card_id)
    assert done['card']['status'] == rules.STATUS_DONE and rules.has_no_account(done['card'])
    # У заполненной карточки нельзя снять и аккаунт, и отметку: она выпала бы из отчёта.
    with pytest.raises(CardError) as failed:
        w.svc.choose_account(anna, card_id, None)
    assert failed.value.code == 'CARD_INCOMPLETE'

    # Отчёт: обращение без аккаунта — отдельным числом, в города не попадает.
    _calls(w, ANNA, 2, topic=w.no_orders, start_key=40, city='Алматы')
    day_start = datetime(2026, 11, 12)
    with w.db._get_cursor() as cursor:
        data = queries.report(cursor, TEZ, date_from=day_start, date_to=day_start + timedelta(days=1))
        journal = queries.journal(cursor, TEZ, search='9990011')[0]
    totals = data['totals']
    assert (totals['done'], totals['drivers'], totals['clients'], totals['no_account']) == (3, 2, 0, 1)
    assert totals['drivers'] + totals['clients'] + totals['no_account'] == totals['done']
    assert {city['city']: city['count'] for city in data['cities']} == {'Алматы': 2}
    assert sum(city['count'] for city in data['cities']) + totals['no_account'] == totals['done']
    # Человек без аккаунта считается по номеру.
    assert totals['people'] == 3
    assert [card['account_kind'] for card in journal] == [rules.KIND_NONE]

    from openpyxl import load_workbook
    book = load_workbook(report.build_workbook(data, department_name='Тез КЦ', date_from=day_start.date(),
                                               date_to=day_start.date(), generated_at=w.clock()))
    summary = {(row[0] or '').strip('\u2003'): row
               for row in book[report.SHEET_SUMMARY].iter_rows(min_row=3, values_only=True)}
    assert summary['Без аккаунта в Тез'][1] == 1 and summary['Заполнено карточек'][1] == 3
    cities = [row for row in book[report.SHEET_CITIES].iter_rows(min_row=2, values_only=True) if row[1] is not None]
    assert [(row[0], row[1]) for row in cities] == [('Алматы', 2), (rules.NO_ACCOUNT_LABEL, 1)]
    assert sum(row[1] for row in cities) == summary['Заполнено карточек'][1]


def test_service_module_exports():
    assert service_module.HISTORY_PAGE > 0 and service_module.PENDING_DAYS >= 1


# ─── Ручки API ───────────────────────────────────────────────────────────────

@pytest.fixture()
def api(world, monkeypatch):
    """Blueprint раздела на Flask: кто вошёл и закрыт ли он замком QR — задаёт тест."""
    from flask import Flask

    w = world
    state = {'user': ANNA, 'locked': set()}
    # Ручки берут «сейчас» из rules — ведём его теми же часами, что и сервис.
    monkeypatch.setattr(rules, 'now_almaty', w.clock)
    app = Flask(__name__)
    app.register_blueprint(routes.build_client_cards_blueprint(
        db=w.db, require_api_key=lambda handler: handler,
        build_cors_preflight_response=lambda: ('', 204),
        resolve_requester=lambda: (state['user'], None, None) if state['user'] else (None, None, ('Unauthorized', 401)),
        service=w.svc, qr_locked=lambda user_id: user_id in state['locked']))
    client = app.test_client()

    class Api:
        pass

    a = Api()
    a.w, a.state = w, state

    def call(method, path, user=ANNA, **kwargs):
        state['user'] = user
        response = getattr(client, method)('/api/client_cards' + path, **kwargs)
        return response.status_code, (response.get_json() if response.is_json else response)

    a.get = lambda path, user=ANNA, **kw: call('get', path, user, **kw)
    a.post = lambda path, user=ANNA, **kw: call('post', path, user, **kw)
    a.patch = lambda path, user=ANNA, **kw: call('patch', path, user, **kw)
    a.put = lambda path, user=ANNA, **kw: call('put', path, user, **kw)
    a.delete = lambda path, user=ANNA, **kw: call('delete', path, user, **kw)
    return a


def test_api_gates(api):
    assert api.get('/phone/state', user=None)[0] == 401
    status, body = api.get('/phone/state', user=OUTSIDER)
    assert (status, body['code']) == (403, 'CLIENT_CARDS_CLOSED')
    status, body = api.get('/phone/state', user=SALES)
    assert (status, body['code']) == (403, 'CLIENT_CARDS_CLOSED')
    # Замок QR: тем же кодом, по которому страница телефона показывает QR.
    api.state['locked'].add(ANNA)
    for method, path in (('get', '/phone/state'), ('get', '/requests'), ('get', '/history')):
        status, body = getattr(api, method)(path)
        assert (status, body['code']) == (403, 'SENSITIVE_ACCESS_REQUIRED'), path
    status, body = api.post('/phone/calls', json={'phone': PHONE, 'direction': 'in', 'call_key': 'g1'})
    assert (status, body['code']) == (403, 'SENSITIVE_ACCESS_REQUIRED')
    api.state['locked'].clear()
    assert api.get('/phone/state')[0] == 200
    assert api.w.outbox.messages == []


def test_api_phone_card_flow(api):
    w = api.w
    status, state = api.get('/phone/state')
    assert status == 200 and state['enabled'] is True and state['wrapup_sec'] == 60
    assert [node['title'] for node in state['categories']] == ['Заказы', 'Выплаты']
    # Оператору — название отдела и готов ли он; id чужого чата не уходит.
    sla = {'accept_min': None, 'resolve_min': None, 'pause_on_info': True, 'types': [], 'category_ids': []}
    assert state['destinations'] == [
        dict(sla, id=w.finance, title='Финансы', is_active=True, is_ready=True, chat_title='Тез · Финансы'),
        dict(sla, id=w.no_chat, title='Модерация', is_active=True, is_ready=False, chat_title=None)]
    assert state['destination_required'] is False
    assert state['pending'] == [] and state['user'] == {'id': ANNA, 'name': 'Анна Оператор'}
    # Черновики: за сколько дней они в списке и есть ли у отдела записи разговоров.
    assert state['records'] is True and state['pending_days'] == service_module.PENDING_DAYS == 7
    assert state['link_example'] == 'https://tez-admin.tezapp.org/#/show-driver?detail=driver%3A12345&view=overview'

    status, bundle = api.post('/phone/calls', json={'phone': '+7 (701) 234-56-78', 'direction': 'in',
                                                    'call_key': 'api-1'})
    assert status == 200
    card = bundle['card']
    card_id = card['id']
    assert card['phone_text'] == '+7 701 234-56-78' and card['state'] == 'ringing'
    assert card['direction_label'] == 'Входящий' and card['created_at'].endswith('+05:00')
    assert bundle['accounts'] == [] and bundle['completion_error'].startswith('Выберите аккаунт')
    assert api.post('/phone/calls', json={'phone': '12', 'direction': 'in'})[1]['code'] == 'CARD_BAD_PHONE'

    assert api.post('/cards/%d/event' % card_id, json={'event': 'answered'})[1]['card']['state'] == 'talking'
    assert api.post('/cards/%d/event' % card_id, json={'event': 'boom'})[1]['code'] == 'CARD_BAD_EVENT'
    w.tez.by_phone_reply[PHONE] = {
        'source': SOURCE_FIRST_ORDERS, 'ok': True, 'error': None, 'accounts': [],
        'driver_hint': {'exists': True, 'registered_at': datetime(2026, 11, 5, 14, 3), 'last_order_at': None}}
    status, looked = api.post('/cards/%d/lookup' % card_id)
    assert looked['tez'] == {'source': 'first_orders', 'ok': True, 'error': None, 'driver_hint': {
        'exists': True, 'registered_at': '2026-11-05T14:03:00+05:00', 'last_order_at': None}}

    status, body = api.post('/cards/%d/account' % card_id, json={'link': 'https://ya.ru'})
    assert (status, body['code']) == (400, 'CARD_BAD_LINK') and 'tez-admin.tezapp.org' in body['error']
    status, linked = api.post('/cards/%d/account' % card_id,
                              json={'link': 'https://tez-admin.tezapp.org/#/show-driver?detail=driver%3A12345&view=overview'})
    account = linked['account']
    assert status == 200 and account['kind_label'] == 'Водитель' and account['known'] is False
    assert account['url'] == 'https://tez-admin.tezapp.org/#/show-driver?detail=driver%3A12345&view=overview'
    # Профиль из Тез ещё не приходил: ни статуса, ни дат.
    assert (account['status_text'], account['status_tone'], account['deleted_at']) == (None, 'slate', None)
    assert account['link']['origin'] == 'manual' and account['link']['can_unlink'] is True
    assert linked['completion_error'] == 'Выберите причину обращения'

    status, saved = api.patch('/cards/%d' % card_id, json={
        'topics': [{'category_id': w.orders, 'subcategory_id': w.no_orders}], 'comment': 'тишина с утра',
        'city': 'Алматы'})
    assert status == 200 and saved['completion_error'] is None and saved['card']['city'] == 'Алматы'
    assert api.patch('/cards/%d' % card_id, json={'topics': [{'category_id': w.orders}]})[1]['code'] == 'CARD_BAD_TOPICS'

    w.clock.tick(minutes=4)
    status, ended = api.post('/cards/%d/event' % card_id, json={'event': 'ended'})
    assert ended['card']['state'] == 'wrapup' and ended['card']['wrapup_left_sec'] == 60
    assert [item['id'] for item in api.get('/phone/state')[1]['pending']] == [card_id]
    w.clock.tick(seconds=20)
    status, done = api.post('/cards/%d/complete' % card_id)
    assert status == 200 and done['card']['state'] == 'done' and done['card']['late'] is False
    assert api.get('/phone/state')[1]['pending'] == []

    # Следующий звонок с того же номера: аккаунт уже привязан, история — на месте.
    status, again = api.post('/phone/calls', json={'phone': PHONE, 'direction': 'out', 'call_key': 'api-2'})
    assert [item['tez_id'] for item in again['accounts']] == [12345] and again['accounts'][0]['city'] == 'Алматы'
    second = again['card']['id']
    assert api.get('/history?card_id=%d' % second)[1]['items'][0]['id'] == card_id
    assert api.post('/cards/%d/account' % second, json={'account_id': account['id']})[1]['card']['account_kind'] == 'driver'
    assert api.post('/cards/%d/account' % second, json={'account_id': 'x'})[1]['code'] == 'CARD_BAD_ACCOUNT'
    status, history = api.get('/history?card_id=%d&q=тишина' % second)
    assert [item['id'] for item in history['items']] == [card_id] and history['has_more'] is False
    assert history['items'][0]['account'] == {'kind': 'driver', 'kind_label': 'Водитель', 'tez_id': 12345,
                                              'full_name': None}
    status, detail = api.get('/cards/%d' % card_id, user=BORIS)
    assert status == 200 and detail['can_edit'] is False and detail['card']['comment'] == 'тишина с утра'
    link_id = again['accounts'][0]['link']['id']
    assert api.delete('/cards/%d/links/%d' % (second, link_id), user=BORIS)[0] == 403
    assert api.delete('/cards/%d/links/%d' % (second, link_id))[1]['accounts'] == []


def test_api_account_shows_what_tez_says(api):
    """Строка аккаунта на экране: подпись статуса от TEZ APP, тон, дата удаления, номер из профиля."""
    w = api.w
    w.tez._source = SOURCE_ACCOUNTS
    w.tez.by_phone_reply[PHONE] = _found(
        _driver(status='car_photos_expired', status_text='Фото авто устарели'),
        _driver(11111, status='deleted', status_text='Удалён', deleted_at=datetime(2026, 10, 1, 12, 0)),
        _driver(22222, phone=OTHER_PHONE, status='blocked', status_text=None))
    card_id = api.post('/phone/calls', json={'phone': PHONE, 'direction': 'in', 'call_key': 'tz-1'})[1]['card']['id']
    status, looked = api.post('/cards/%d/lookup' % card_id)
    assert status == 200 and looked['tez'] == {'source': 'accounts', 'ok': True, 'error': None, 'driver_hint': None}
    rows = [(a['tez_id'], a['status'], a['status_text'], a['status_tone'], a['deleted_at'], a['phone'],
             a['known'], a['link']['can_unlink']) for a in looked['accounts']]
    assert rows == [
        (12345, 'car_photos_expired', 'Фото авто устарели', 'amber', None, PHONE, True, False),
        (11111, 'deleted', 'Удалён', 'red', '2026-10-01T12:00:00+05:00', PHONE, True, False),
        # Подпись не пришла — наша по коду статуса.
        (22222, 'blocked', 'Заблокирован', 'red', None, OTHER_PHONE, True, False)]
    assert looked['accounts'][0]['registered_at'] == '2026-11-05T14:03:00+05:00'
    assert looked['accounts'][0]['last_order_at'] == '2026-11-10T18:41:00+05:00'
    # Город отдал сам Тез — экрану это видно (поля «Город» у оператора не будет).
    assert looked['accounts'][0]['city_from_tez'] is True
    # Оператор выбрал удалённый; подстановка страницы (auto) его выбор не перебивает.
    deleted_id = looked['accounts'][1]['id']
    api.post('/cards/%d/account' % card_id, json={'account_id': deleted_id})
    status, kept = api.post('/cards/%d/account' % card_id, json={'account_id': looked['accounts'][0]['id'],
                                                                  'auto': True})
    assert status == 200 and kept['card']['account_id'] == deleted_id
    # Сохранили — в карточке снимок статуса: руководитель видит, каким аккаунт был при обращении.
    api.patch('/cards/%d' % card_id, json={'topics': [{'category_id': w.orders, 'subcategory_id': w.no_orders}]})
    api.post('/cards/%d/event' % card_id, json={'event': 'answered'})
    api.post('/cards/%d/event' % card_id, json={'event': 'ended'})
    assert api.post('/cards/%d/complete' % card_id)[0] == 200
    detail = api.get('/cards/%d' % card_id, user=HEAD)[1]
    assert (detail['account']['status_text'], detail['account']['status_tone']) == ('Удалён', 'red')
    assert (detail['card']['account_status'], detail['card']['account_status_text'],
            detail['card']['account_status_tone'], detail['card']['account_deleted_at']) == (
        'deleted', 'Удалён', 'red', '2026-10-01T12:00:00+05:00')


def test_api_requests_flow(api):
    w = api.w
    card_id = _ready_card(w, w.ctx(ANNA), key='q1')
    import io

    status, created = api.post('/requests', data={
        'card_id': str(card_id), 'destination_id': str(w.finance), 'body': 'Проверьте выплату за 10.11',
        'files': [(io.BytesIO(b'png'), 'Скрин.png', 'image/png'), (io.BytesIO(b''), 'пусто.txt')]},
        content_type='multipart/form-data')
    assert status == 201 and created['delivery_error'] is None and created['can_act'] is True
    assert created['can_move'] is False
    request = created['request']
    assert request['status_label'] == 'Ждёт ответа' and request['chat_title'] == 'Тез · Финансы'
    assert (request['stage'], request['stage_label'], request['closed']) == ('new', 'Новый', False)
    assert request['account']['url'].endswith('detail=driver%3A12345&view=overview') and request['unread'] == 0
    assert [(m['direction'], bool(m['file']), m['pending']) for m in created['messages']] == [
        ('out', False, False), ('out', True, False)]
    # Три байта «Скрин.png» — не картинка: в WebP не переводится, хранится как есть; ссылку на фото переписка
    # получает сразу (показывает его без нажатия), размеров у непрочитанного фото нет.
    photo = created['messages'][1]['file']
    assert {key: photo[key] for key in ('name', 'mime', 'size', 'kind', 'width', 'height')} == {
        'name': 'Скрин.png', 'mime': 'image/png', 'size': 3, 'kind': 'photo', 'width': None, 'height': None}
    assert photo['url'].startswith('https://storage.example/')
    status, body = api.post('/requests', json={'card_id': card_id, 'destination_id': w.finance, 'body': ''})
    assert (status, body['code']) == (400, 'REQUEST_EMPTY')

    root = w.outbox.messages[0]['message_id']
    w.svc.ingest_group_reply(chat_id=CHAT_FINANCE, reply_to_message_id=root, message={
        'message_id': 9001, 'caption': 'Вот выписка', 'from': {'id': 77, 'first_name': 'Айгуль'},
        'document': {'file_id': 'tg-doc-1', 'file_name': 'выписка.pdf', 'mime_type': 'application/pdf',
                     'file_size': 1024}})
    status, listing = api.get('/requests')
    assert listing['unread_requests'] == 1 and listing['items'][0]['unread'] == 1
    assert listing['items'][0]['status'] == 'answered'
    # Коллега по линии видит запрос в списке (все запросы отдела), но «есть новое» — только у автора.
    boris_list = api.get('/requests', user=BORIS)[1]['items']
    assert [row['id'] for row in boris_list] == [request['id']] and boris_list[0]['fresh'] is False
    assert boris_list[0]['can_move'] is False and boris_list[0]['can_take'] is False
    assert len(api.get('/requests', user=HEAD)[1]['items']) == 1
    assert api.get('/requests?mine=1', user=HEAD)[1]['items'] == []
    # Коллега по линии открывает запрос по ссылке (п. 10 IC-370), но статус не меняет.
    status, seen = api.get('/requests/%d' % request['id'], user=BORIS)
    assert status == 200 and seen['can_move'] is False and seen['can_take'] is False

    status, detail = api.get('/requests/%d' % request['id'])
    assert detail['request']['unread'] == 0 and api.get('/requests')[1]['unread_requests'] == 0
    incoming = detail['messages'][-1]
    assert incoming['direction'] == 'in' and incoming['author_name'] == 'Айгуль' and incoming['body'] == 'Вот выписка'
    # Документ из Telegram: ни размеров, ни ссылки заранее — открывается по нажатию.
    assert incoming['file'] == {'name': 'выписка.pdf', 'mime': 'application/pdf', 'size': 1024, 'kind': 'document',
                                'width': None, 'height': None, 'url': None}
    # Наш файл — ссылкой на хранилище; чужого сообщения в запросе нет.
    ours = detail['messages'][1]
    assert api.get('/requests/%d/files/%d' % (request['id'], ours['id']))[1]['url'].startswith('https://storage.example/')
    assert api.get('/requests/%d/files/%d' % (request['id'], 999999))[0] == 404

    status, replied = api.post('/requests/%d/reply' % request['id'],
                               json={'body': 'Спасибо!', 'reply_to': incoming['id']})
    assert status == 200 and w.outbox.messages[-1]['reply_to'] == 9001
    assert api.post('/requests/%d/reply' % request['id'], json={'body': ' '})[1]['code'] == 'REQUEST_EMPTY'
    # Закрыть запрос — переносом по доске; автору это не открыто.
    status, body = api.post('/requests/%d/stage' % request['id'], json={'stage': 'resolved'})
    assert (status, body['code']) == (403, 'REQUEST_MOVE_FORBIDDEN')
    status, moved = api.post('/requests/%d/stage' % request['id'], json={'stage': 'resolved', 'resolution': 'Готово'},
                             user=HEAD)
    assert status == 200 and moved['can_move'] is True
    assert (moved['request']['status'], moved['request']['stage_label'], moved['request']['closed']) == (
        'resolved', 'Решён', True)
    assert (moved['messages'][-1]['direction'], moved['messages'][-1]['stage_label']) == ('stage', 'Решён')
    assert api.post('/requests/%d/stage' % request['id'], json={'stage': 'bogus'}, user=HEAD)[1]['code'] == 'REQUEST_BAD_STAGE'
    assert api.post('/requests/%d/stage' % request['id'], json={'stage': 'in_work'},
                    user=HEAD)[1]['request']['status'] == 'answered'
    assert api.post('/requests/%d/status' % request['id'], json={'status': 'resolved'})[0] == 404
    assert api.post('/requests/%d/retry' % request['id'])[1]['delivery_error'] is None


def test_api_requests_list(api):
    """Вкладка «Запросы» — список строками (владелец, 07.12.2026: «переделать в формате строк
    (сейчас колонки)… с фильтрацией всей нужной»): ведущему доску — все запросы отдела и перенос,
    оператору — свои; ?counts=1 — счётчики стадий и операторы для фильтра; фильтры, порядок и
    порции — из адреса; раздел у ведущего — одна вкладка; доски больше нет."""
    w = api.w
    card_id = _ready_card(w, w.ctx(ANNA), key='bd1')
    status, created = api.post('/requests', json={'card_id': card_id, 'body': 'Не может выйти на линию'})
    assert status == 201 and created['request']['delivery_status'] == 'none' and w.outbox.messages == []
    request_id = created['request']['id']
    w.clock.tick(minutes=1)
    status, created = api.post('/requests', json={'card_id': card_id, 'destination_id': w.finance,
                                                  'body': 'Проверьте выплату за 10.11'})
    assert status == 201
    second_id = created['request']['id']

    status, screen = api.get('', user=BOARDER)
    assert status == 200 and screen['department_id'] == TEZ and screen['user_id'] == BOARDER
    assert (screen['can_manage'], screen['can_move'], screen['can_journal']) == (False, True, False)
    assert [item['label'] for item in screen['request_stages']][:3] == ['Новый', 'В работе', 'Требуется информация']
    # Промежуточные стадии Битрикс24 у отдела скрыты по умолчанию: основные статусы — пять из ТЗ.
    assert [item['value'] for item in screen['request_stages'] if item['hidden']] == ['developers', 'analysts', 'two_gis']
    # Настройки, отчёт и журнал отдела — не его.
    assert api.put('/settings', json={'department_id': TEZ, 'enabled': False}, user=BOARDER)[0] == 403
    assert api.get('/report', user=BOARDER)[0] == 403
    assert api.get('/journal', user=BOARDER)[1]['items'] == []

    def ids(query='', user=BOARDER):
        status, body = api.get('/requests' + query, user=user)
        assert status == 200, body
        return [item['id'] for item in body['items']]

    status, listing = api.get('/requests?counts=1&sort=created', user=BOARDER)
    assert status == 200 and [item['id'] for item in listing['items']] == [second_id, request_id]
    assert listing['counts'] == {stage: 2 if stage == 'new' else 0 for stage in rules.REQUEST_STAGES}
    assert listing['authors'] == [{'id': ANNA, 'name': 'Анна Оператор'}]
    row = listing['items'][1]
    assert (row['stage'], row['stage_label'], row['created_by_name']) == ('new', 'Новый', 'Анна Оператор')
    assert row['account']['tez_id'] == 12345 and row['topic_title'] == 'Заказы → Не приходят заказы'
    # Без ?counts=1 сводки нет — так отвечает и сервер до списка строками: по ней экран узнаёт новый.
    plain = api.get('/requests', user=BOARDER)[1]
    assert 'counts' not in plain and 'authors' not in plain
    # Операторы линии видят все запросы отдела; «только мои» — ?mine=1; автор — фильтром.
    own = api.get('/requests?counts=1')[1]
    assert [item['id'] for item in own['items']] == [second_id, request_id] and own['authors'] == [
        {'id': ANNA, 'name': 'Анна Оператор'}]
    assert ids('?author_id=%d' % BORIS, user=ANNA) == []
    boris = api.get('/requests?counts=1', user=BORIS)[1]
    assert [item['id'] for item in boris['items']] == [second_id, request_id]
    assert api.get('/requests?mine=1', user=BORIS)[1]['items'] == []

    # Переписка без группы: ведущий доску пишет оператору — у того «непрочитано», а запрос
    # становится свежим по переписке, но не по номеру.
    w.clock.tick(minutes=1)
    status, replied = api.post('/requests/%d/reply' % request_id, json={'body': 'Какая версия приложения?'},
                               user=BOARDER)
    assert status == 200 and replied['messages'][-1]['direction'] == 'in' and replied['messages'][-1]['pending'] is False
    assert api.get('/requests')[1]['unread_requests'] == 1
    assert ids() == [request_id, second_id] == ids('?sort=updated') == ids('?sort=bogus')
    assert ids('?sort=created') == [second_id, request_id]
    assert ids('?sort=oldest') == [request_id, second_id]
    # Порции: после последней показанной строки при каждом порядке.
    assert ids('?sort=created&before_id=%d' % second_id) == [request_id]
    assert ids('?sort=oldest&before_id=%d' % request_id) == [second_id]
    top = api.get('/requests', user=BOARDER)[1]['items'][0]
    assert ids('?before_id=%d&before_at=%s' % (top['id'], quote(top['last_message_at']))) == [second_id]
    # Без времени при порядке по свежести порцию не угадать — первая порция, а не пустота.
    assert ids('?before_id=%d' % top['id']) == [request_id, second_id]

    # Фильтры из адреса.
    assert ids('?from=2026-11-12&to=2026-11-12') == [request_id, second_id]
    assert ids('?from=2026-11-12') == [request_id, second_id]
    assert ids('?from=2026-11-13') == [] and ids('?to=2026-11-11') == []
    assert ids('?from=2026-11-12&to=2026-11-11') == [request_id, second_id]
    # 18.12.2026: день и точное время у границ периода — «с ЧЧ:ММ», «по ЧЧ:ММ» (минута «по» входит).
    created = {item['id']: item['created_at'] for item in api.get('/requests', user=BOARDER)[1]['items']}
    day, first_at, second_at = created[request_id][:10], created[request_id][11:16], created[second_id][11:16]
    assert first_at < second_at
    assert ids('?from=%s&to=%s&from_time=%s&to_time=%s' % (day, day, first_at, first_at)) == [request_id]
    assert ids('?from=%s&to=%s&from_time=%s' % (day, day, second_at)) == [second_id]
    assert ids('?from=%s&to=%s&to_time=%s' % (day, day, first_at)) == [request_id]
    # Перепутанное время того же дня — края местами; время без дня и кривое время — не фильтр.
    assert sorted(ids('?from=%s&to=%s&from_time=%s&to_time=%s' % (day, day, second_at, first_at))) == sorted([request_id, second_id])
    assert ids('?from_time=23:59&to_time=00:00') == [request_id, second_id]
    assert ids('?from=%s&from_time=25:00' % day) == [request_id, second_id]
    assert ids('?author_id=%d' % ANNA) == [request_id, second_id] and ids('?author_id=%d' % BORIS) == []
    assert ids('?kind=driver') == [request_id, second_id] and ids('?kind=client') == []
    assert ids('?kind=none') == []
    assert ids('?destination_id=none') == [request_id] and ids('?destination_id=%d' % w.finance) == [second_id]
    assert ids('?category_id=%d' % w.orders) == [request_id, second_id] and ids('?category_id=%d' % w.money) == []
    status, counted = api.get('/requests?counts=1&destination_id=none', user=BOARDER)
    assert counted['counts']['new'] == 1 and counted['authors'] == [{'id': ANNA, 'name': 'Анна Оператор'}]
    # Непонятное значение — фильтра нет, а не ошибка.
    assert ids('?kind=bogus&destination_id=x&author_id=abc&category_id=&from=вчера') == [request_id, second_id]

    # Промежуточные стадии по умолчанию скрыты (основные статусы — пять из ТЗ): перенести туда нельзя,
    # пока руководитель не вернёт стадию в «Настройках».
    status, refused = api.post('/requests/%d/stage' % request_id, json={'stage': 'developers'}, user=BOARDER)
    assert status == 400, refused
    assert api.put('/settings', user=HEAD, json={'department_id': TEZ, 'stages_hidden': []})[0] == 200
    status, moved = api.post('/requests/%d/stage' % request_id, json={'stage': 'developers'}, user=BOARDER)
    assert status == 200 and moved['request']['stage_label'] == 'Передано разработчикам'
    assert moved['request']['stage_changed_by_name'] == 'Ведущий Доски'
    status, staged = api.get('/requests?counts=1&stage=developers', user=HEAD)
    assert [item['id'] for item in staged['items']] == [request_id]
    assert (staged['counts']['new'], staged['counts']['developers']) == (1, 1)
    assert ids('?status=active') == [request_id, second_id] and ids('?stage=new') == [second_id]
    # Доски больше нет: её заменил список.
    assert api.get('/requests/board', user=BOARDER)[0] == 404


def test_api_management(api):
    w = api.w
    status, screen = api.get('', user=HEAD)
    assert status == 200 and screen['can_manage'] is True and screen['department_id'] == TEZ
    assert screen['settings']['enabled'] is True and screen['settings']['group_ids'] == [GROUP_TP]
    assert sorted(group['id'] for group in screen['groups']) == [GROUP_TP, GROUP_OP]
    assert sorted(chat['chat_id'] for chat in screen['chats']) == sorted([CHAT_FINANCE, CHAT_ALERTS])
    assert screen['head'] == {'name': 'Глава Теза', 'has_telegram': True}
    assert screen['destinations'][0]['chat_id'] == CHAT_FINANCE and 'all_departments' not in screen
    status, screen = api.get('')
    assert screen['can_manage'] is False and screen['settings'] == {'enabled': True, 'destination_required': False}
    assert 'groups' not in screen and 'chats' not in screen and 'chat_id' not in screen['destinations'][0]
    assert any(item['id'] == OP and not item['provided'] for item in api.get('', user=SUPER)[1]['all_departments'])

    # Настройки: оператору закрыты; значения приводятся к границам; чужая группа и чужой чат не проходят.
    assert api.put('/settings', json={'wrapup_sec': 30})[0] == 403
    status, body = api.put('/settings', user=HEAD, json={
        'wrapup_sec': 5000, 'group_ids': [GROUP_TP, GROUP_OP, 999], 'alert_head': False,
        'alerts': {'min_count': 1, 'window_min': 30}, 'alert_chat_id': CHAT_ALERTS})
    settings = body['settings']
    assert settings['wrapup_sec'] == rules.WRAPUP_MAX_SEC and settings['group_ids'] == [GROUP_TP, GROUP_OP]
    assert settings['alerts']['min_count'] == 2 and settings['alerts']['window_min'] == 30
    assert settings['alert_chat_title'] == 'Тез · Руководители' and settings['updated_by_name'] == 'Глава Теза'
    assert api.put('/settings', user=HEAD, json={'alert_chat_id': -555})[1]['code'] == 'CLIENT_CARDS_BAD_CHAT'
    assert api.put('/settings', user=SV, json={'alert_chat_id': None})[1]['settings']['alert_chat_id'] is None
    assert w.svc.phone_settings(SALES) == {'enabled': True, 'wrapup_sec': rules.WRAPUP_MAX_SEC}
    # Выдать раздел отделу — только администратор компании.
    assert api.post('/departments', user=HEAD, json={'department_id': OP})[0] == 403
    assert api.post('/departments', user=SUPER, json={'department_id': OP})[0] == 201
    assert api.post('/departments', user=SUPER, json={'department_id': 12345})[0] == 404
    assert sorted(item['id'] for item in api.get('', user=SUPER)[1]['departments']) == [OP, TEZ]

    # Причины: список одним вставленным текстом, подтема, правка, порядок, удаление.
    assert api.post('/categories', json={'title': 'Нельзя'})[0] == 403
    status, body = api.post('/categories', user=HEAD, json={'titles': ['Аккаунт', ' ', 'Приложение']})
    assert status == 201 and [node['title'] for node in body['categories']][-2:] == ['Аккаунт', 'Приложение']
    account_id = body['categories'][-2]['id']
    status, body = api.post('/categories', user=HEAD, json={'title': 'Блокировка', 'parent_id': account_id})
    sub_id = next(node for node in body['categories'] if node['id'] == account_id)['children'][0]['id']
    # Подтема встаёт под причину любого уровня — до потолка глубины; под чужую и под
    # несуществующую — нет.
    parent, deepest = sub_id, []
    for level in range(3, rules.CATEGORY_MAX_DEPTH + 1):
        status, body = api.post('/categories', user=HEAD, json={'title': 'Уровень %d' % level, 'parent_id': parent})
        assert status == 201, level
        with w.db._get_cursor() as cursor:
            parent = max(queries.category_subtree_ids(cursor, parent))
        deepest.append(parent)
    assert api.post('/categories', user=HEAD, json={'title': 'X', 'parent_id': parent})[1]['code'] == 'CLIENT_CARDS_TOO_DEEP'
    assert api.post('/categories', user=HEAD, json={'title': 'X', 'parent_id': 999999})[0] == 404
    assert api.get('', user=HEAD)[1]['limits']['category_depth'] == rules.CATEGORY_MAX_DEPTH
    # Удаление причины уносит всю её ветку.
    assert api.delete('/categories/%d' % deepest[0], user=HEAD)[0] == 200
    with w.db._get_cursor() as cursor:
        assert queries.category_subtree_ids(cursor, sub_id) == [sub_id]
    assert api.post('/categories', user=HEAD, json={'title': '  '})[1]['code'] == 'CLIENT_CARDS_EMPTY_TITLE'
    status, body = api.patch('/categories/%d' % sub_id, user=HEAD, json={'title': 'Блокировка аккаунта',
                                                                       'is_active': False})
    node = next(node for node in body['categories'] if node['id'] == account_id)
    assert node['children'][0] == {'id': sub_id, 'title': 'Блокировка аккаунта', 'audience': rules.KIND_DRIVER,
                                   'direction': 'in', 'is_active': False, 'position': 1, 'used': 0, 'children': []}
    # Ветка клиентов: основная причина заводится со своим признаком, подтема берёт его у неё.
    status, body = api.post('/categories', user=HEAD, json={'title': 'Поездка', 'audience': rules.KIND_CLIENT})
    trip = body['categories'][-1]
    assert status == 201 and (trip['title'], trip['audience']) == ('Поездка', rules.KIND_CLIENT)
    status, body = api.post('/categories', user=HEAD, json={'title': 'Забыл вещи', 'parent_id': trip['id'],
                                                            'audience': rules.KIND_DRIVER})
    assert next(node for node in body['categories'] if node['id'] == trip['id'])['children'][0]['audience'] == \
        rules.KIND_CLIENT
    status, body = api.post('/categories', user=HEAD, json={'title': 'Нашёл вещь', 'audience': rules.AUDIENCE_THIRD})
    assert status == 201 and body['categories'][-1]['audience'] == rules.AUDIENCE_THIRD
    assert api.delete('/categories/%d' % body['categories'][-1]['id'], user=HEAD)[0] == 200
    assert api.post('/categories', user=HEAD, json={'title': 'X', 'audience': 'partner'})[1]['code'] == \
        'CLIENT_CARDS_BAD_AUDIENCE'
    assert api.delete('/categories/%d' % trip['id'], user=HEAD)[0] == 200
    status, body = api.post('/categories/reorder', user=HEAD, json={'ids': [account_id, w.money, w.orders]})
    assert [node['id'] for node in body['categories']][:3] == [account_id, w.money, w.orders]
    card_id = _ready_card(w, w.ctx(ANNA), key='m1')
    assert api.delete('/categories/%d' % w.orders, user=HEAD)[1]['code'] == 'CLIENT_CARDS_CATEGORY_IN_USE'
    assert api.delete('/categories/%d' % account_id, user=HEAD)[0] == 200
    assert api.delete('/categories/%d' % account_id, user=HEAD)[0] == 404
    assert api.patch('/categories/%d' % w.orders, json={'title': 'Чужое'})[0] == 404

    # Адресаты: чат — только из тех, где бот состоит; с перепиской — не удалить.
    status, body = api.post('/destinations', user=HEAD, json={'title': 'Техотдел', 'chat_id': CHAT_ALERTS,
                                                              'mention_usernames': 'fin_lead, @second_lead https://t.me/third_lead'})
    created = body['destinations'][-1]
    assert status == 201 and created['chat_title'] == 'Тез · Руководители' and created['is_ready'] is True
    assert created['mention_usernames'] == ['fin_lead', 'second_lead', 'third_lead']
    assert api.post('/destinations', user=HEAD, json={'title': 'Опечатка', 'mention_usernames': 'a b!'})[1]['code'] == 'CLIENT_CARDS_BAD_USERNAME'
    assert api.post('/destinations', user=HEAD, json={'title': 'Нет чата', 'chat_id': -9})[1]['code'] == 'CLIENT_CARDS_BAD_CHAT'
    assert api.post('/destinations', user=HEAD, json={'title': ''})[1]['code'] == 'CLIENT_CARDS_EMPTY_TITLE'
    assert api.patch('/destinations/%d' % created['id'], user=HEAD, json={'is_active': False, 'chat_id': None})[0] == 200
    _request(w, w.ctx(ANNA), card_id)
    assert api.delete('/destinations/%d' % w.finance, user=HEAD)[1]['code'] == 'CLIENT_CARDS_DESTINATION_IN_USE'
    assert api.delete('/destinations/%d' % created['id'], user=HEAD)[0] == 200
    assert api.delete('/destinations/%d' % w.no_chat)[0] == 404

    # Проверочный алерт: адресатов нет — так и сказано; есть — сообщение уходит главе лично.
    assert api.post('/alerts/test', user=HEAD, json={})[1]['code'] == 'ALERT_NO_RECIPIENTS'
    api.put('/settings', user=HEAD, json={'alert_head': True})
    sent_before = len(w.outbox.messages)
    status, body = api.post('/alerts/test', user=HEAD, json={})
    assert status == 200 and body == {'sent': ['Глава Теза'], 'errors': []}
    assert w.outbox.messages[sent_before]['chat_id'] == 700300
    assert api.post('/alerts/test', json={})[0] == 403


def test_api_settings_editor(api, monkeypatch):
    """Владелец, 17.12.2026: главе ООЗ — правка всей вкладки «Настройки» Тез КЦ поимённо
    (access.SETTINGS_USER_IDS, здесь подменён на ведущего доску). Экран отдаёт ей то же, что
    руководителю для настроек, ручки настроек пускают, а «Отчёт» и журнал отдела — нет."""
    w = api.w
    # Без выдачи настроек у ведущего доску нет.
    assert api.get('', user=BOARDER)[1]['can_settings'] is False
    assert api.put('/settings', user=BOARDER, json={'wrapup_sec': 30})[0] == 403

    monkeypatch.setattr(access, 'SETTINGS_USER_IDS', {'tez': (BOARDER,)})
    status, screen = api.get('', user=BOARDER)
    assert status == 200 and screen['department_id'] == TEZ
    assert (screen['can_settings'], screen['can_manage'], screen['can_journal']) == (True, False, False)
    assert screen['settings']['group_ids'] == [GROUP_TP] and screen['settings']['wrapup_sec'] == 60
    assert sorted(group['id'] for group in screen['groups']) == [GROUP_TP, GROUP_OP]
    assert sorted(chat['chat_id'] for chat in screen['chats']) == sorted([CHAT_FINANCE, CHAT_ALERTS])
    assert screen['head'] == {'name': 'Глава Теза', 'has_telegram': True} and 'alerts_log' in screen
    assert screen['destinations'][0]['chat_id'] == CHAT_FINANCE
    assert screen['capabilities']['settings_department_ids'] == [TEZ]
    # Руководителю — как было; оператору настроек по-прежнему нет.
    head = api.get('', user=HEAD)[1]
    assert (head['can_settings'], head['can_manage']) == (True, True)
    operator = api.get('')[1]
    assert operator['can_settings'] is False
    assert operator['settings'] == {'enabled': True, 'destination_required': False}

    # Все четыре блока: карточка в телефоне, причины, адресаты, алерты.
    status, body = api.put('/settings', user=BOARDER, json={
        'department_id': TEZ, 'wrapup_sec': 90, 'group_ids': [GROUP_TP, GROUP_OP], 'alert_chat_id': CHAT_ALERTS})
    assert status == 200 and body['settings']['wrapup_sec'] == 90
    assert body['settings']['group_ids'] == [GROUP_TP, GROUP_OP]
    assert body['settings']['updated_by_name'] == 'Ведущий Доски'
    status, body = api.post('/categories', user=BOARDER, json={'title': 'Регистрация'})
    assert status == 201 and body['categories'][-1]['title'] == 'Регистрация'
    created_category = body['categories'][-1]['id']
    assert api.patch('/categories/%d' % created_category, user=BOARDER, json={'title': 'Регистрация водителя'})[0] == 200
    ids = [node['id'] for node in body['categories'] if node.get('parent_id') is None]
    assert api.post('/categories/reorder', user=BOARDER, json={'ids': ids[::-1]})[0] == 200
    assert api.delete('/categories/%d' % created_category, user=BOARDER)[0] == 200
    status, body = api.post('/destinations', user=BOARDER, json={'title': 'ООЗ', 'chat_id': CHAT_ALERTS})
    assert status == 201 and body['destinations'][-1]['title'] == 'ООЗ'
    assert api.patch('/destinations/%d' % body['destinations'][-1]['id'], user=BOARDER,
                     json={'is_active': False})[0] == 200
    sent_before = len(w.outbox.messages)
    status, body = api.post('/alerts/test', user=BOARDER, json={})
    assert status == 200 and body['errors'] == []
    assert CHAT_ALERTS in [message['chat_id'] for message in w.outbox.messages[sent_before:]]

    # Не руководитель: отчёт и журнал отдела закрыты по-прежнему.
    status, body = api.get('/report', user=BOARDER)
    assert (status, body['code']) == (403, 'CLIENT_CARDS_FORBIDDEN')
    assert api.get('/journal', user=BOARDER)[1]['own_only'] is True
    # Выдать раздел другому отделу — только администратору компании.
    assert api.post('/departments', user=BOARDER, json={'department_id': OP})[0] == 403


def test_api_reason_links_for_destination_and_type(api):
    """«Ветки причин» (владелец, 17.12.2026: «сделай выбор категорий более удобным»): отдел и тип
    привязываются к веткам дерева причин своего отдела — окно запроса подставляет их по причине
    карточки. Привязки видит и оператор (они нужны окну), править — тот, кто правит настройки."""
    w = api.w
    status, body = api.patch('/destinations/%d' % w.finance, user=HEAD, json={'category_ids': [w.money, w.money]})
    assert status == 200
    finance = next(item for item in body['destinations'] if item['id'] == w.finance)
    assert finance['category_ids'] == [w.money]
    status, body = api.post('/types', user=HEAD, json={'destination_id': w.finance, 'title': 'Не пришла выплата',
                                                       'category_ids': [w.money]})
    assert status == 201
    finance = next(item for item in body['destinations'] if item['id'] == w.finance)
    created = next(item for item in finance['types'] if item['title'] == 'Не пришла выплата')
    assert created['category_ids'] == [w.money]
    # Привязки уходят и в телефон: по ним окно запроса подставляет отдел и тип.
    state = api.get('/phone/state')[1]
    phone_finance = next(item for item in state['destinations'] if item['id'] == w.finance)
    assert phone_finance['category_ids'] == [w.money]
    assert next(item for item in phone_finance['types'] if item['id'] == created['id'])['category_ids'] == [w.money]
    # Снять привязку — пустым списком; правка других полей привязку не трогает.
    status, body = api.patch('/types/%d' % created['id'], user=HEAD, json={'title': 'Выплата'})
    assert status == 200
    status, body = api.patch('/types/%d' % created['id'], user=HEAD, json={'category_ids': []})
    finance = next(item for item in body['destinations'] if item['id'] == w.finance)
    assert next(item for item in finance['types'] if item['id'] == created['id'])['category_ids'] == []
    # Причина чужого отдела или несуществующая — отказ полем, ничего не сохраняется.
    with w.db._get_cursor() as cursor:
        foreign = queries.create_category(cursor, OP, title='Чужая', parent_id=None, by=SUPER, now=w.clock())
    for bad in ([foreign], [987654], 'x'):
        status, body = api.patch('/destinations/%d' % w.finance, user=HEAD, json={'category_ids': bad})
        assert (status, body['code']) == (400, 'CLIENT_CARDS_BAD_CATEGORIES'), bad
    status, body = api.post('/types', user=HEAD, json={'destination_id': w.finance, 'title': 'Другой',
                                                       'category_ids': [foreign]})
    assert (status, body['code']) == (400, 'CLIENT_CARDS_BAD_CATEGORIES')
    assert next(item for item in api.get('', user=HEAD)[1]['destinations']
                if item['id'] == w.finance)['category_ids'] == [w.money]
    # Оператор настроек не правит.
    assert api.patch('/destinations/%d' % w.finance, user=ANNA, json={'category_ids': []})[0] == 404


def _two_reasons(w, ctx, key):
    """Карточка с двумя причинами одной ветки: «Не приходят заказы» и «Отмена заказа»."""
    card_id = _ready_card(w, ctx, key=key)
    w.svc.save_card(ctx, card_id, {'topics': [{'category_id': w.orders, 'subcategory_id': w.no_orders},
                                              {'category_id': w.orders, 'subcategory_id': w.cancel}]})
    return card_id


def test_api_request_per_reason(api):
    """Запрос на каждую причину карточки (владелец, 17.12.2026: «отдельный запрос на каждую
    причину»): у каждого запроса своя причина; без неё — первая; не из карточки — отказ."""
    w = api.w
    card_id = _two_reasons(w, w.ctx(ANNA), 'per-reason')
    status, first = api.post('/requests', json={'card_id': card_id, 'body': 'Не приходят заказы второй день',
                                                'topic': {'category_id': w.orders, 'subcategory_id': w.no_orders}})
    assert status == 201 and first['request']['topic_title'] == 'Заказы → Не приходят заказы'
    status, second = api.post('/requests', json={'card_id': card_id, 'body': 'Отменил заказ по ошибке',
                                                 'topic': {'category_id': w.orders, 'subcategory_id': w.cancel}})
    assert status == 201 and second['request']['topic_title'] == 'Заказы → Отмена заказа'
    assert (second['request']['topic_category_id'], second['request']['topic_subcategory_id']) == (w.orders, w.cancel)
    assert first['request']['id'] != second['request']['id']
    # Карточка знает, по какой причине ушёл каждый её запрос, — второй по той же не предлагает (18.12.2026).
    status, bundle = api.get('/cards/%d' % card_id)
    assert status == 200 and [(item['topic_category_id'], item['topic_subcategory_id']) for item in bundle['requests']] == [
        (w.orders, w.no_orders), (w.orders, w.cancel)]
    # Без причины — первая причина карточки, как до 17.12.
    status, plain = api.post('/requests', json={'card_id': card_id, 'body': 'Ещё вопрос по заказу'})
    assert status == 201 and plain['request']['topic_subcategory_id'] == w.no_orders
    # Причины нет в карточке — отказ, запрос не создаётся.
    before = len(api.get('/requests?counts=1', user=HEAD)[1]['items'])
    status, body = api.post('/requests', json={'card_id': card_id, 'body': 'Выплата',
                                               'topic': {'category_id': w.money}})
    assert (status, body['code']) == (400, 'REQUEST_BAD_TOPIC')
    assert len(api.get('/requests?counts=1', user=HEAD)[1]['items']) == before


def test_api_join_request_one_thread_and_notices(api):
    """«Присоединиться к запросу» (17.12.2026): коллега по линии присоединяется — пишет в общую
    переписку и получает уведомления о новом; вышел — больше не участник. Запрос без отдела
    будит ведущих доску поимённо (ООЗ): его иначе никто не заметит."""
    w = api.w
    card_id = _ready_card(w, w.ctx(ANNA), key='join')
    status, created = api.post('/requests', json={'card_id': card_id, 'body': 'Водитель не видит заказы'})
    request_id = created['request']['id']
    with w.db._get_cursor() as cursor:
        cursor.execute("SELECT user_id, kind FROM client_card_request_notices WHERE request_id = %s", (request_id,))
        assert cursor.fetchall() == [(BOARDER, rules.NOTICE_NEW)]
    # Коллега по линии видит запрос и может присоединиться; автор — нет.
    status, detail = api.get('/requests/%d' % request_id, user=BORIS)
    assert status == 200 and (detail['can_join'], detail['joined']) == (True, False)
    assert api.get('/requests/%d' % request_id)[1]['can_join'] is False
    status, detail = api.post('/requests/%d/join' % request_id, user=BORIS)
    assert status == 200 and detail['joined'] is True and detail['can_join'] is False
    assert detail['participants'] == [{'user_id': BORIS, 'name': 'Борис Оператор'}]
    assert detail['messages'][-1]['event_label'] == rules.EVENT_LABELS[rules.EVENT_JOINED]
    # Повтор — без второй строки истории.
    assert api.post('/requests/%d/join' % request_id, user=BORIS)[1]['messages'][-1]['id'] == detail['messages'][-1]['id']
    # Ведущий доску отвечает — участнику «новое в запросе».
    assert api.post('/requests/%d/reply' % request_id, json={'body': 'Проверяем аккаунт'}, user=BOARDER)[0] == 200
    with w.db._get_cursor() as cursor:
        cursor.execute("""SELECT kind FROM client_card_request_notices
                           WHERE request_id = %s AND user_id = %s AND seen_at IS NULL""", (request_id, BORIS))
        assert [row[0] for row in cursor.fetchall()] == [rules.NOTICE_UPDATE]
    # Участник пишет в общую переписку; в списке видно, сколько участников и что он среди них.
    status, written = api.post('/requests/%d/reply' % request_id, user=BORIS,
                               json={'body': 'Водитель перезвонил — заказов всё ещё нет'})
    assert status == 200 and written['messages'][-1]['body'] == 'Водитель перезвонил — заказов всё ещё нет'
    row = next(item for item in api.get('/requests', user=BORIS)[1]['items'] if item['id'] == request_id)
    assert (row['participants_count'], row['joined']) == (1, True)
    # Вышел — не участник; запрос ему по-прежнему виден как коллеге по линии.
    status, left = api.delete('/requests/%d/join' % request_id, user=BORIS)
    assert status == 200 and (left['joined'], left['participants'], left['can_join']) == (False, [], True)
    # Чужой отдел запрос не видит и присоединиться не может.
    assert api.post('/requests/%d/join' % request_id, user=OUTSIDER)[0] == 403


def test_api_correct_topic_and_corrections_report(api, monkeypatch):
    """Исправление причины (владелец, 17.12.2026: «для ООЗ — редактирования категорий после
    выбора опера»): причина меняется у запроса и в обращении; ошибка оператора — в отчёт
    «Ошибки в категориях» руководителю. Автор себя не исправляет; правится только самый глубокий уровень."""
    monkeypatch.setattr(access, 'CATEGORY_USER_IDS', {'tez': (BOARDER,)})
    w = api.w
    anna = w.ctx(ANNA)
    card_id = _ready_card(w, anna, key='topic-fix')
    status, created = api.post('/requests', json={'card_id': card_id, 'body': 'Отмена заказа не проходит'})
    request_id = created['request']['id']
    assert api.get('/requests/%d' % request_id, user=BOARDER)[1]['can_correct_topic'] is True
    assert api.get('/requests/%d' % request_id)[1]['can_correct_topic'] is False
    assert api.post('/requests/%d/topic' % request_id,
                    json={'category_id': w.orders, 'subcategory_id': w.cancel})[0] == 403
    status, body = api.post('/requests/%d/topic' % request_id, user=BOARDER, json={'category_id': w.orders})
    assert (status, body['code']) == (400, 'REQUEST_BAD_TOPIC')
    status, fixed = api.post('/requests/%d/topic' % request_id, user=BOARDER,
                             json={'category_id': w.orders, 'subcategory_id': w.cancel})
    assert status == 200 and fixed['request']['topic_title'] == 'Заказы → Отмена заказа'
    event = fixed['messages'][-1]
    assert event['event_label'] == rules.EVENT_LABELS[rules.EVENT_TOPIC_CORRECTED]
    assert event['note'] == '«Заказы → Не приходят заказы» → «Заказы → Отмена заказа»'
    # Обращение исправлено вместе с запросом: отчёты по причинам считают исправленное.
    with w.db._get_cursor() as cursor:
        cursor.execute("SELECT category_id, subcategory_id FROM client_card_topics WHERE card_id = %s", (card_id,))
        assert cursor.fetchall() == [(w.orders, w.cancel)]
    # Та же причина ещё раз — ничего не меняется, второй строки ошибки нет.
    api.post('/requests/%d/topic' % request_id, user=BOARDER, json={'category_id': w.orders, 'subcategory_id': w.cancel})
    status, report = api.get('/report/corrections', user=HEAD)
    assert status == 200 and report['total'] == 1
    item = report['items'][0]
    assert (item['request_id'], item['operator_id'], item['operator_name']) == (request_id, ANNA, 'Анна Оператор')
    assert (item['from_title'], item['to_title'], item['corrected_by_name']) == (
        'Заказы → Не приходят заказы', 'Заказы → Отмена заказа', 'Ведущий Доски')
    assert report['operators'] == [{'operator_id': ANNA, 'name': 'Анна Оператор', 'corrections': 1, 'requests': 1,
                                    'top_error': {'from_title': 'Заказы → Не приходят заказы',
                                                  'to_title': 'Заказы → Отмена заказа', 'count': 1}}]
    assert report['pairs'] == [{'from_title': 'Заказы → Не приходят заказы', 'to_title': 'Заказы → Отмена заказа',
                                'count': 1, 'operators': [{'operator_id': ANNA, 'name': 'Анна Оператор', 'count': 1}]}]
    # «Исправлено 1 из N запросов», «ошибались M из K» (18.12.2026).
    assert (report['requests_total'], report['authors_total']) == (1, 1)
    # Отчёт — руководителю отдела; выгрузка — xlsx с тремя листами.
    assert api.get('/report/corrections', user=BOARDER)[0] == 403
    status, response = api.get('/report/corrections/export', user=HEAD)
    assert status == 200 and response.mimetype == XLSX
    book = load_workbook(BytesIO(response.get_data()))
    assert book.sheetnames == ['По операторам', 'Исправления', 'Частые ошибки']
    # Дата и время — отдельно, дальше номер; из пути — только то, что исправили.
    detail = [cell.value for cell in book['Исправления'][2]]
    assert detail[2:] == [request_id, 'Анна Оператор', 'Заказы', 'Не приходят заказы', 'Отмена заказа', 'Ведущий Доски']
    assert book['Исправления']['A2'].number_format == 'dd.mm.yyyy' and book['Исправления']['B2'].number_format == 'hh:mm'
    # Заголовок — жёлтой полосой сразу над шапкой (вид таблиц владельца, 18.12.2026): шапка — 2-я строка, данные — с 3-й.
    assert book['По операторам']['A1'].fill.fgColor.rgb == '00FFFF00' and book['По операторам']['A2'].value == 'Оператор'
    assert [cell.value for cell in book['По операторам'][3]][4:] == ['Не приходят заказы', 'Отмена заказа', 1]


def test_api_report_export_city_themes_and_card_list(api):
    """Выгрузка «Отчёта» (владелец, 18.12.2026): лист «Темы по городам» — основные темы и тематика
    запросов по городам, по убыванию, как его сводная, — и «Список обращений» с номером телефона."""
    w = api.w
    anna = w.ctx(ANNA)
    for key, city in (('th-1', 'Алматы'), ('th-2', 'Алматы'), ('th-3', 'Астана')):
        card_id = _ready_card(w, anna, key=key)
        w.svc.save_card(anna, card_id, {'city': city})
        w.svc.call_event(anna, card_id, 'ended')
        w.svc.complete_card(anna, card_id)
        assert api.post('/requests', json={'card_id': card_id, 'body': 'Нет заказов, город %s' % city})[0] == 201
    # Звонивший без аккаунта — столбцом «Аккаунта нет», как на листе «Города»; незаполненная — только в списке.
    lonely = w.svc.open_call(anna, phone='77019990011', direction='in', call_key='th-4')['card']['id']
    w.svc.call_event(anna, lonely, 'answered')
    w.svc.mark_no_account(anna, lonely)
    w.svc.save_card(anna, lonely, {'topics': [{'category_id': w.money}], 'comment': 'спрашивал про регистрацию'})
    w.svc.call_event(anna, lonely, 'ended')
    w.svc.complete_card(anna, lonely)
    pending = w.svc.open_call(anna, phone='77015550000', direction='in', call_key='th-5')['card']['id']
    w.svc.call_event(anna, pending, 'answered')
    w.svc.call_event(anna, pending, 'ended')

    status, response = api.get('/report/export?from=2026-11-12&to=2026-11-12', user=HEAD)
    assert status == 200 and response.mimetype == XLSX
    book = load_workbook(BytesIO(response.get_data()))
    # Чатов за день не было — лист сводных один, линии.
    assert book.sheetnames == [report.SHEET_SUMMARY, report.SHEET_RAW, 'Темы по городам · линия', report.SHEET_REASONS,
                               report.SHEET_CITIES, report.SHEET_DAYS, report.SHEET_OPERATORS, report.SHEET_LIST,
                               report.SHEET_NOTES]
    # «Голая сводка» — строка на обращение и причину: номер, кто, основная причина и подтема по колонкам.
    raw = [list(row) for row in book[report.SHEET_RAW].iter_rows(values_only=True)]
    assert raw[0][:4] == ['Номер телефона', 'Кто обращается', 'Основная причина', 'Подтема 1-го уровня']
    assert raw[1][:4] == ['+7 701 234-56-78', 'Водитель', 'Заказы', 'Не приходят заказы']
    assert [row[:3] for row in raw[4:6]] == [['+7 701 999-00-11', 'Водитель', 'Выплаты'],
                                            ['+7 701 555-00-00', None, report.LIST_NOT_DONE]]
    rows = [[cell for cell in row if cell is not None]
            for row in book['Темы по городам · линия'].iter_rows(values_only=True)]
    assert rows[:9] == [
        ['Основные темы (водители) за 12.11.2026'],
        ['Алматы', 'Астана', rules.NO_ACCOUNT_LABEL, 'Итог'],
        ['Заказы', 2, 1, 3], ['Выплаты', 1, 1], ['Общий итог', 2, 1, 1, 4],
        ['Тематика запросов (водители)'],
        ['Алматы', 'Астана', 'Итог'],
        ['Не приходят заказы', 2, 1, 3], ['Общий итог', 2, 1, 3]]
    # «Причины» — с номерами телефонов у каждой строки (владелец: «в листе причины нет номеров»).
    reasons = [list(row) for row in book[report.SHEET_REASONS].iter_rows(values_only=True)]
    assert reasons[0][-1] == report.PHONES_TITLE
    by_reason = {(row[1], row[2]): row[-1] for row in reasons[1:] if row[1]}
    assert by_reason[('Заказы', report.ALL_SUBTOPICS)] == '+7 701 234-56-78 ×3'
    assert by_reason[('Выплаты', None)] == '+7 701 999-00-11'

    sheet = book[report.SHEET_LIST]
    assert [cell.value for cell in sheet[1]] == [title for title, _width in report.LIST_COLUMNS]
    assert [sheet.cell(row=row, column=3).value for row in range(2, 7)] == [
        '+7 701 234-56-78', '+7 701 234-56-78', '+7 701 234-56-78', '+7 701 999-00-11', '+7 701 555-00-00']
    first = [cell.value for cell in sheet[2]]
    assert first[3:10] == ['Входящий', 'Водитель', 12345, None, 'Алматы', 'Заказы', 'Не приходят заказы']
    assert [cell.value for cell in sheet[5]][5:11] == [rules.NO_ACCOUNT_LABEL, None, None, 'Выплаты', None,
                                                       'спрашивал про регистрацию']
    assert sheet.cell(row=6, column=9).value == report.LIST_NOT_DONE
    assert sheet['A2'].number_format == 'dd.mm.yyyy' and sheet['B2'].number_format == 'hh:mm'
    assert sheet.auto_filter.ref == 'A1:L6'
    # «Какие звонки» — и на эти листы: исходящих за день не было.
    status, response = api.get('/report/export?from=2026-11-12&to=2026-11-12&direction=out', user=HEAD)
    book = load_workbook(BytesIO(response.get_data()))
    assert book[report.SHEET_CITY_THEMES]['A1'].value == 'За период заполненных карточек и запросов нет.'
    assert book[report.SHEET_LIST].max_row <= 3 and book[report.SHEET_LIST]['C2'].value is None

def test_api_topics_by_city_and_requests_export(api):
    """«Тематика по городам» (для главы Тез КЦ) и выгрузка запросов списком (для главы ООЗ),
    владелец, 17.12.2026."""
    w = api.w
    anna = w.ctx(ANNA)
    for key, city in (('city-1', 'Алматы'), ('city-2', 'Алматы'), ('city-3', 'Астана')):
        card_id = _ready_card(w, anna, key=key)
        w.svc.save_card(anna, card_id, {'city': city})
        w.svc.call_event(anna, card_id, 'ended')
        w.svc.complete_card(anna, card_id)
        api.post('/requests', json={'card_id': card_id, 'body': 'Нет заказов, город %s' % city})
    status, report = api.get('/report/cities', user=HEAD)
    assert status == 200
    cards = report['cards']
    assert [(item['city'], item['count']) for item in cards['cities']] == [('Алматы', 2), ('Астана', 1)]
    orders = cards['tree'][0]
    assert (orders['title'], orders['total'], orders['cities']) == ('Заказы', 3, {'Алматы': 2, 'Астана': 1})
    assert orders['children'][0]['title'] == 'Не приходят заказы'
    requests = report['requests']
    assert requests['total'] == 3 and requests['unknown'] == 0
    assert requests['tree'][0]['cities'] == {'Алматы': 2, 'Астана': 1}
    assert api.get('/report/cities', user=BOARDER)[0] == 403
    status, response = api.get('/report/cities/export', user=HEAD)
    assert status == 200 and response.mimetype == XLSX
    book = load_workbook(BytesIO(response.get_data()))
    assert book.sheetnames == ['Обращения', 'Запросы']
    sheet = book['Обращения']
    # «Всего» — сразу за темой, города — от частых к редким; подтема — отступом в тексте.
    # Заголовок — жёлтой полосой, сразу под ним шапка (вид таблиц владельца, 18.12.2026).
    assert sheet['A1'].fill.fgColor.rgb == '00FFFF00' and sheet['A2'].fill.fgColor.rgb == '00DCE6F1'
    assert [sheet.cell(row=2, column=column).value for column in (1, 2, 3, 4)] == ['Тематика', 'Всего', 'Алматы', 'Астана']
    assert [sheet.cell(row=3, column=column).value for column in (1, 2, 3, 4)] == ['Заказы', 3, 2, 1]
    assert sheet.cell(row=4, column=1).value == exports.LEVEL_INDENT + 'Не приходят заказы'
    assert sheet.row_dimensions[4].outlineLevel == 1
    # Выгрузка списка «Запросы» — в колонках «Реестра запросов»: ведущему доску — все запросы отдела; оператору — нельзя.
    status, response = api.get('/requests/export', user=BOARDER)
    assert status == 200 and response.mimetype == XLSX
    sheet = load_workbook(BytesIO(response.get_data()))['Реестр запросов']
    header = [cell.value for cell in sheet[1]]
    assert header == [title for title, _width in exports.REGISTRY_COLUMNS]
    column = {title: index + 1 for index, title in enumerate(header)}
    # Дерево отдела в два уровня («Заказы → Не приходят заказы»): второй уровень — отдел, как у Тез КЦ
    # («Запрос в другие отделы → L2 (ООЗ) → …»); категории и подтемы ниже него нет.
    assert sheet.max_row >= 4 and [sheet.cell(row=2, column=column[title]).value
                                   for title in ('Отдел', 'Категория', 'Тематика')] == ['Не приходят заказы', None, None]
    assert (sheet.cell(row=2, column=column['Дата обращения']).number_format,
            sheet.cell(row=2, column=column['Время обращения']).number_format) == ('dd.mm.yyyy', 'hh:mm')
    assert api.get('/requests/export')[0] == 403


def test_api_requests_registry_for_the_ooz_head(api):
    """«Реестр запросов» (владелец, 18.12.2026, для главы ООЗ): строка на запрос — кто обратился и его ID,
    отдел, категория, тематика, описание, статус и номер, город, дата и время отдельно. Отдел без
    отдела-получателя — по ветке причины («отдел по ветке причины»): дерево Тез КЦ — основная причина → отдел →
    категория → подтема. Ведущему доску (глава ООЗ) вкладка «Отчёт» — с одним реестром, руководителю — все
    отчёты, оператору — ни отчёта, ни реестра."""
    w = api.w
    anna = w.ctx(ANNA)
    with w.db._get_cursor() as cursor:
        root = queries.create_category(cursor, TEZ, title='Запрос в другие отделы', parent_id=None, by=HEAD, now=w.clock())
        l2 = queries.create_category(cursor, TEZ, title='L2 (ООЗ)', parent_id=root, by=HEAD, now=w.clock())
        money = queries.create_category(cursor, TEZ, title='Финансовые запросы', parent_id=l2, by=HEAD, now=w.clock())
        price = queries.create_category(cursor, TEZ, title='Вопросы по стоимости заказа', parent_id=money, by=HEAD,
                                        now=w.clock())
    card_id = w.svc.open_call(anna, phone=PHONE, direction='in', call_key='registry-1')['card']['id']
    w.svc.call_event(anna, card_id, 'answered')
    w.svc.attach_link(anna, card_id, 'https://tez-admin.tezapp.org/#/show-driver?detail=driver%3A12345&view=overview')
    w.svc.save_card(anna, card_id, {'topics': [{'category_id': root, 'subcategory_id': price}], 'city': 'Шымкент'})
    status, created = api.post('/requests', json={'card_id': card_id, 'body': 'Заказ дороже, чем показало приложение'})
    request_id = created['request']['id']
    assert api.get('', user=BOARDER)[1]['report_views'] == ['registry']
    assert api.get('', user=HEAD)[1]['report_views'] == ['cards', 'cities', 'registry', 'corrections']
    assert api.get('')[1]['report_views'] == []
    today = w.clock().date().isoformat()
    status, body = api.get('/report/requests?from=%s&to=%s' % (today, today), user=BOARDER)
    assert status == 200 and body['truncated'] is False and body['limit'] == rules.REGISTRY_LIMIT
    row = next(item for item in body['items'] if item['id'] == request_id)
    assert (row['kind_label'], row['department'], row['category'], row['topic'], row['body']) == (
        'Водитель', 'L2 (ООЗ)', 'Финансовые запросы', 'Вопросы по стоимости заказа', 'Заказ дороже, чем показало приложение')
    assert (row['city'], row['stage'], row['direction']) == ('Шымкент', rules.STAGE_NEW, rules.DIRECTION_IN)
    assert (row['date'], row['time']) == (today, w.clock().strftime('%H:%M'))
    # Исходящие — фильтром: этот запрос по входящему звонку.
    assert api.get('/report/requests?direction=out', user=BOARDER)[1]['items'] == []
    assert api.get('/report/requests', user=HEAD)[0] == 200
    assert api.get('/report/requests')[1]['code'] == 'REQUEST_EXPORT_FORBIDDEN'
    status, response = api.get('/report/requests/export?from=%s&to=%s' % (today, today), user=BOARDER)
    assert status == 200 and response.mimetype == XLSX
    assert 'Реестр запросов' in unquote(response.headers['Content-Disposition'])
    sheet = load_workbook(BytesIO(response.get_data()))['Реестр запросов']
    header = [cell.value for cell in sheet[1]]
    # Колонки прежней выгрузки списка с правками владельца: дата и время обращения и закрытия — отдельно,
    # отдел по ветке причины, категория и тематика — раздельно.
    assert header == ['№ запроса', 'Дата обращения', 'Время обращения', 'Кто обратился', 'ID водителя / клиента',
                      'Имя', 'Телефон', 'Город', 'Отдел', 'Категория', 'Тематика', 'Описание оператора', 'Номер заказа',
                      'Статус', 'Ответственный', 'Оператор', 'Итог / причина отмены', 'Дата закрытия', 'Время закрытия',
                      'Источник', 'Направление']
    line = dict(zip(header, next(row for row in sheet.iter_rows(min_row=2, values_only=True) if row[0] == request_id)))
    assert [line[title] for title in ('Отдел', 'Категория', 'Тематика', 'Описание оператора', 'Статус', 'Город')] == [
        'L2 (ООЗ)', 'Финансовые запросы', 'Вопросы по стоимости заказа', 'Заказ дороже, чем показало приложение',
        rules.REQUEST_STAGE_LABELS[rules.STAGE_NEW], 'Шымкент']
    assert line['Дата обращения'].date() == w.clock().date()
    assert line['Время обращения'].strftime('%H:%M') == w.clock().strftime('%H:%M')
    assert (line['Дата закрытия'], line['Время закрытия'], line['Ответственный']) == (None, None, None)
    assert (line['Источник'], line['Направление']) == ('Звонок', 'Входящий')
    assert sheet.auto_filter.ref.startswith('A1:U')
    # Закрыли сразу из «Нового», минуя «Принять в работу», — ответственный тот, кто закрыл (владелец, 18.12.2026:
    # «почему-то по первому и по 7 запросу не имеется исполнителей»); дата и время закрытия — отдельно.
    w.clock.tick(minutes=7)
    status, closed = api.post('/requests/%d/stage' % request_id, user=BOARDER,
                              json={'stage': rules.STAGE_RESOLVED, 'resolution': 'Пересчитали заказ'})
    assert status == 200 and closed['request']['assignee_name'] == 'Ведущий Доски'
    status, response = api.get('/report/requests/export?from=%s&to=%s' % (today, today), user=BOARDER)
    sheet = load_workbook(BytesIO(response.get_data()))['Реестр запросов']
    line = dict(zip(header, next(row for row in sheet.iter_rows(min_row=2, values_only=True) if row[0] == request_id)))
    assert (line['Ответственный'], line['Итог / причина отмены']) == ('Ведущий Доски', 'Пересчитали заказ')
    assert line['Дата закрытия'].date() == w.clock().date()
    assert line['Время закрытия'].strftime('%H:%M') == w.clock().strftime('%H:%M')
    # «Аналитика → По отделам»: запрос без отдела-получателя — в строке отдела по ветке причины, а не «Без отдела».
    status, analytics = api.get('/analytics', user=HEAD)
    assert status == 200 and [(item['id'], item['title'], item['received']) for item in analytics['destination']] == [
        ('branch:L2 (ООЗ)', 'L2 (ООЗ)', 1)]


def test_api_photos_are_stored_as_webp_and_shown_without_a_click(api):
    """Фото запроса хранятся в WebP (владелец, 18.12.2026: «чтобы фотки у нас хранились в вебпи и были видны без
    самого нажатия»): снимок PNG ложится в хранилище WebP с размерами, переписка сразу получает ссылку на него."""
    from PIL import Image

    w = api.w
    picture = Image.new('RGB', (3000, 1500), (30, 120, 200))
    raw = BytesIO()
    picture.save(raw, 'PNG')
    card_id = _ready_card(w, w.ctx(ANNA), key='webp-1')
    status, created = api.post('/requests', data={'card_id': str(card_id), 'body': 'Скрин с ошибкой',
                                                  'files': (BytesIO(raw.getvalue()), 'Снимок экрана.png', 'image/png')},
                               content_type='multipart/form-data')
    assert status == 201
    photo = next(item['file'] for item in created['messages'] if item['file'])
    assert (photo['name'], photo['mime'], photo['kind']) == ('Снимок экрана.webp', 'image/webp', 'photo')
    assert (photo['width'], photo['height']) == (2560, 1280) and photo['size'] < len(raw.getvalue())
    assert photo['url'].startswith('https://storage.example/')
    (_bucket, path), stored = next(iter(w.storage.blobs.items()))
    assert path.endswith('_Снимок экрана.webp') and Image.open(BytesIO(stored)).format == 'WEBP'
    # «Скачать» в просмотре — ссылка, которая отдаёт файл скачиванием.
    message_id = next(item['id'] for item in created['messages'] if item['file'])
    request_id = created['request']['id']
    assert api.get('/requests/%d/files/%d?download=1' % (request_id, message_id))[1]['url'].startswith('https://')


def test_api_internal_notes_for_ooz_and_management_only(api):
    """Внутренний комментарий (владелец, 18.12.2026: «как в чат2деск, его не видят операторы, видят суперадмины,
    руководитель Тез КЦ и весь состав ООЗ»): пишут и видят ООЗ, глава отдела и суперадмин; оператор-автор и
    старший смены — нет. «Непрочитанное» автора и версия запроса для партнёра от комментария не меняются."""
    from client_cards import partner_queries

    w = api.w
    card_id = _ready_card(w, w.ctx(ANNA), key='note-1')
    status, created = api.post('/requests', json={'card_id': card_id, 'body': 'Водитель не может сменить номер'})
    request_id = created['request']['id']
    with w.db._get_cursor() as cursor:
        version = partner_queries.request_versions(cursor, [request_id]).get(request_id)
    assert api.get('/requests/%d' % request_id)[1]['can_note'] is False
    assert api.post('/requests/%d/note' % request_id, json={'body': 'Проверьте второй аккаунт'})[1]['code'] == \
        'REQUEST_NOTE_FORBIDDEN'
    assert api.post('/requests/%d/note' % request_id, user=BOARDER, json={'body': '  '})[1]['code'] == 'REQUEST_NOTE_EMPTY'
    status, detail = api.post('/requests/%d/note' % request_id, user=BOARDER,
                              json={'body': 'На новом номере есть второй аккаунт — уточняю у Тез'})
    assert status == 200 and detail['can_note'] is True
    note = detail['messages'][-1]
    assert (note['direction'], note['author_name'], note['body']) == (
        rules.MESSAGE_NOTE, 'Ведущий Доски', 'На новом номере есть второй аккаунт — уточняю у Тез')
    for user, sees in ((BOARDER, True), (HEAD, True), (SUPER, True), (ANNA, False), (BORIS, False), (SV, False)):
        status, body = api.get('/requests/%d' % request_id, user=user)
        assert status == 200, user
        assert (rules.MESSAGE_NOTE in [item['direction'] for item in body['messages']], body['can_note']) == (sees, sees), user
    with w.db._get_cursor() as cursor:
        cursor.execute("SELECT author_unread_count FROM client_card_requests WHERE id = %s", (request_id,))
        assert cursor.fetchone()[0] == 0
        assert partner_queries.request_versions(cursor, [request_id]).get(request_id) == version
        assert partner_queries.unemitted_messages(cursor, request_id) == [] or all(
            row['direction'] != rules.MESSAGE_NOTE for row in partner_queries.unemitted_messages(cursor, request_id))


def test_api_notify_sound_and_category_editors(api, monkeypatch):
    """Звук уведомлений и мелодия — каждому свои; Telegram — только по тумблеру. ООЗ правит причины,
    но не остальные настройки (владелец, 17.12.2026)."""
    w = api.w
    state = api.get('/notify')[1]
    assert state['sound'] == {'enabled': True, 'name': 'chime',
                              'options': [{'value': name, 'label': rules.SOUND_LABELS[name]} for name in rules.SOUND_NAMES]}
    assert state['kinds'] == []
    status, saved = api.put('/notify', json={'sound': {'enabled': False, 'name': 'rise'}})
    assert status == 200 and (saved['sound']['enabled'], saved['sound']['name']) == (False, 'rise')
    assert saved['kinds'] == []
    assert api.put('/notify', json={'sound': {'name': 'гимн'}})[1]['code'] == 'NOTIFY_BAD_SOUND'
    # Новое по запросам, к которым присоединился, — в Telegram может включить любой в разделе.
    assert rules.NOTICE_UPDATE in [item['value'] for item in state['available']]

    monkeypatch.setattr(access, 'CATEGORY_USER_IDS', {'tez': (BOARDER,)})
    screen = api.get('', user=BOARDER)[1]
    assert (screen['can_categories'], screen['can_settings']) == (True, False)
    status, body = api.post('/categories', user=BOARDER, json={'department_id': TEZ, 'title': 'Регистрация'})
    assert status == 201 and body['categories'][-1]['title'] == 'Регистрация'
    assert api.put('/settings', user=BOARDER, json={'department_id': TEZ, 'wrapup_sec': 30})[0] == 403
    assert api.post('/categories', user=SALES, json={'department_id': TEZ, 'title': 'Нельзя'})[0] == 403


def test_api_card_record(api):
    w = api.w
    card_id = api.post('/phone/calls', json={'phone': PHONE, 'direction': 'in', 'call_key': 'rec-1'})[1]['card']['id']
    status, body = api.get('/cards/%d/record' % card_id)
    assert status == 404 and body['code'] == 'RECORD_NONE'
    api.post('/cards/%d/event' % card_id, json={'event': 'answered'})
    api.post('/cards/%d/event' % card_id, json={'event': 'ended'})
    status, body = api.get('/cards/%d/record' % card_id)
    assert status == 200 and body == {'card_id': card_id, 'url': w.records.link}
    # Коллега по линии запись чужого разговора не получает, руководитель — получает.
    assert api.get('/cards/%d/record' % card_id, user=BORIS)[1]['code'] == 'CARD_FORBIDDEN'
    assert api.get('/cards/%d/record' % card_id, user=HEAD)[0] == 200
    assert api.get('/cards/%d' % card_id)[1]['can_listen'] is True
    assert api.get('/cards/%d' % card_id, user=BORIS)[1]['can_listen'] is False
    # В черновиках оператора карточка есть: она не заполнена.
    assert [item['id'] for item in api.get('/phone/state')[1]['pending']] == [card_id]


def test_api_no_account(api):
    """«Аккаунта нет» ручкой: карточка отдаёт отметку, сохраняется без аккаунта, снимается выбором."""
    w = api.w
    status, bundle = api.post('/phone/calls', json={'phone': '77019990021', 'direction': 'in', 'call_key': 'api-na'})
    card_id = bundle['card']['id']
    assert status == 200 and bundle['card']['no_account'] is False
    assert 'Аккаунта нет' in bundle['completion_error']
    api.post('/cards/%d/event' % card_id, json={'event': 'answered'})

    status, marked = api.post('/cards/%d/account' % card_id, json={'none': True})
    assert status == 200 and marked['card']['no_account'] is True and marked['account'] is None
    assert marked['card']['account_id'] is None and marked['completion_error'] == 'Выберите причину обращения'
    # Чужую карточку так не отметить.
    assert api.post('/cards/%d/account' % card_id, user=BORIS, json={'none': True})[0] == 403

    status, cleared = api.post('/cards/%d/account' % card_id, json={'account_id': None})
    assert status == 200 and cleared['card']['no_account'] is False
    api.post('/cards/%d/account' % card_id, json={'none': True})
    api.patch('/cards/%d' % card_id, json={'topics': [{'category_id': w.money}]})
    api.post('/cards/%d/event' % card_id, json={'event': 'ended'})
    status, done = api.post('/cards/%d/complete' % card_id)
    assert status == 200 and done['card']['state'] == 'done' and done['card']['no_account'] is True

    # В журнале и в обращении для чтения отметка видна; в отчёте — отдельным числом.
    status, journal = api.get('/journal', user=HEAD)
    row = next(item for item in journal['items'] if item['id'] == card_id)
    assert row['no_account'] is True and row['account'] is None
    status, detail = api.get('/cards/%d' % card_id)
    assert detail['card']['no_account'] is True and detail['account'] is None
    status, body = api.get('/report?from=2026-11-12&to=2026-11-12', user=HEAD)
    assert status == 200 and body['totals']['no_account'] == 1 and body['cities'] == []


def test_api_journal_and_report(api):
    w = api.w
    _calls(w, ANNA, 2, topic=w.no_orders, start_key=0)
    _calls(w, BORIS, 1, topic=w.cancel, start_key=10, city='Астана')
    status, journal = api.get('/journal', user=HEAD)
    assert status == 200 and len(journal['items']) == 3 and journal['own_only'] is False
    assert journal['from'] == '2026-11-01' and journal['to'] == '2026-11-12'
    assert journal['items'][0]['account']['url'].startswith('https://tez-admin.tezapp.org/#/show-driver?detail=driver%3A')
    # Оператор видит в журнале только свои обращения, какой бы фильтр ни прислал.
    status, mine = api.get('/journal?operator_id=%d' % BORIS)
    assert mine['own_only'] is True and {item['operator_id'] for item in mine['items']} == {ANNA}
    assert len(api.get('/journal?operator_id=%d' % BORIS, user=HEAD)[1]['items']) == 1
    assert api.get('/journal?from=2026-10-01&to=2026-10-31', user=HEAD)[1]['items'] == []
    assert api.get('/journal?from=2020-01-01&to=2026-11-12', user=HEAD)[1]['code'] == 'CLIENT_CARDS_PERIOD_TOO_LONG'

    assert api.get('/report')[0] == 403
    status, data = api.get('/report?from=2026-11-12&to=2026-11-12', user=HEAD)
    assert status == 200 and data['totals']['done'] == 3 and data['days'] == [
        {'date': '2026-11-12', 'calls': 3, 'done': 3}]
    assert [(city['city'], city['count']) for city in data['cities']] == [('Алматы', 2), ('Астана', 1)]
    status, response = api.get('/report/export?from=2026-11-12&to=2026-11-12', user=HEAD)
    assert status == 200 and response.mimetype == routes.XLSX_MIME and response.data[:2] == b'PK'
    assert 'attachment' in response.headers['Content-Disposition']


# ─── Запросы между отделами (IC-370) ─────────────────────────────────────────

EXEC_ONE, EXEC_TWO, L2_LEAD = 70, 71, 72


def _l2(w, *, accept=15, resolve=120, pause=True, chat=None, types=True):
    """Отдел-получатель «L2»: два исполнителя и руководитель (все — из ООЗ, не из Тез КЦ),
    сроки и тип «Возврат средств» со своими полями и обязательным номером заказа."""
    with w.db._get_cursor() as cursor:
        cursor.execute("""
            INSERT INTO users (id, name, role, status, department_id, telegram_id) VALUES
                (70, 'Исполнитель Один', 'operator', 'working', 2008, 700070),
                (71, 'Исполнитель Два', 'operator', 'working', 2008, NULL),
                (72, 'Руководитель Эл-Два', 'sv', 'working', 2008, 700072)
            ON CONFLICT (id) DO NOTHING
        """)
        destination = queries.create_destination(
            cursor, TEZ, {'title': 'L2', 'chat_id': chat, 'chat_title': 'Тез · L2' if chat else None,
                          'accept_min': accept, 'resolve_min': resolve, 'pause_on_info': pause},
            by=HEAD, now=w.clock())
        queries.set_destination_members(cursor, destination, [(EXEC_ONE, 'executor'), (EXEC_TWO, 'executor'),
                                                              (L2_LEAD, 'lead')], by=HEAD, now=w.clock())
        type_id = None
        if types:
            type_id = queries.create_request_type(cursor, destination, {
                'title': 'Возврат средств', 'order_required': True,
                'fields': rules.normalize_type_fields([
                    {'label': 'Сумма', 'kind': 'number', 'required': True},
                    {'label': 'Способ', 'kind': 'choice', 'options': ['Карта', 'Наличные']}])},
                by=HEAD, now=w.clock())
    return destination, type_id


def _notices(w, request_id):
    with w.db._get_cursor() as cursor:
        cursor.execute("""
            SELECT user_id, kind, seen_at IS NULL FROM client_card_request_notices
             WHERE request_id = %s ORDER BY user_id, kind
        """, (request_id,))
        return cursor.fetchall()


def test_ic370_queue_take_assign_pause_close_reopen_transfer(world):
    w = world
    anna, boris = w.ctx(ANNA), w.ctx(BORIS)
    l2, refund = _l2(w)
    card_id = _ready_card(w, anna)
    w.svc.save_card(anna, card_id, {'city': 'Алматы'})

    # Отдел с типами: без типа нельзя; у типа — свои обязательные поля и номер заказа. Всё сразу.
    with pytest.raises(CardError) as error:
        _request(w, anna, card_id, destination_id=l2)
    assert error.value.code == 'REQUEST_EMPTY' or error.value.fields == {'type': 'Выберите тип запроса'}
    with pytest.raises(CardError) as error:
        _request(w, anna, card_id, destination_id=l2, type_id=refund, field_values={'f2': 'Чек'}, body='ок')
    assert set(error.value.fields) == {'body', 'field:f1', 'field:f2', 'order_number'}
    assert error.value.code == 'REQUEST_INVALID'

    detail, error = _request(w, anna, card_id, destination_id=l2, type_id=refund, order_number=' 55 01 ',
                             field_values={'f1': '1 500', 'f2': 'карта'})
    request = detail['request']
    assert error is None and request['stage'] == rules.STAGE_NEW and request['delivery_status'] == rules.DELIVERY_NONE
    assert (request['type_title'], request['order_number'], request['city']) == ('Возврат средств', '5501', 'Алматы')
    assert [(f['label'], f['value']) for f in request['fields']] == [('Сумма', '1500'), ('Способ', 'Карта')]
    assert request['accept_due_at'] == w.clock() + timedelta(minutes=15)
    assert request['resolve_due_at'] == w.clock() + timedelta(minutes=120)
    rid = request['id']
    # Новый запрос — всем людям отдела; в Telegram-группу не уходит (её у отдела нет).
    assert _notices(w, rid) == [(EXEC_ONE, 'new', True), (EXEC_TWO, 'new', True), (L2_LEAD, 'new', True)]
    assert w.outbox.messages == []

    one, two, lead = w.ctx(EXEC_ONE), w.ctx(EXEC_TWO), w.ctx(L2_LEAD)
    # Люди L2 видят запрос в списке (они из другого отдела портала); чужой отдел — нет; коллега по
    # линии видит все запросы отдела, но вести его не может.
    assert [row['id'] for row in w.svc.list_requests(one)[0]] == [rid]
    assert w.svc.list_requests(w.ctx(OUTSIDER))[0] == [] and [row['id'] for row in w.svc.list_requests(boris)[0]] == [rid]
    assert w.svc.request_detail(boris, rid)['can_move'] is False
    seen = w.svc.request_detail(two, rid)
    assert seen['can_take'] is True and seen['can_act'] is False and seen['can_move'] is False
    with pytest.raises(CardError):
        w.svc.reply(two, rid, body='Я посмотрю')  # сначала «Принять в работу»

    w.clock.tick(minutes=5)
    taken = w.svc.take_request(one, rid)
    assert taken['request']['assignee_id'] == EXEC_ONE and taken['request']['stage'] == rules.STAGE_IN_WORK
    assert taken['request']['accepted_at'] == w.clock()
    with pytest.raises(CardError) as error:
        w.svc.take_request(two, rid)
    assert (error.value.code, error.value.status) == ('REQUEST_TAKEN', 409) and 'Исполнитель Один' in error.value.message
    # «Новый» больше не зовёт никого: запрос уже взяли.
    assert all(not unseen for _user, kind, unseen in _notices(w, rid) if kind == 'new')
    events = [(m['body'], m['author_name']) for m in taken['messages'] if m['direction'] == rules.MESSAGE_EVENT]
    assert events == [(rules.EVENT_TAKEN, 'Исполнитель Один')]

    # Ответ исполнителя в портале — автору «непрочитано»; ответ автора — исполнителю уведомление.
    w.svc.reply(one, rid, body='Пришлите скрин выплаты')
    with w.db._get_cursor() as cursor:
        assert queries.unread_total(cursor, ANNA) == 1
    w.svc.reply(anna, rid, body='Скрин в чате водителя')
    assert (EXEC_ONE, 'reply', True) in _notices(w, rid)
    assert [row['notice'] for row in w.svc.requests_page(one)['rows']] == [True]
    w.svc.request_detail(one, rid)
    assert (EXEC_ONE, 'reply', True) not in _notices(w, rid)

    # «Требуется информация» в отделе с паузой останавливает срок решения; выход сдвигает его.
    paused = w.svc.set_request_stage(one, rid, rules.STAGE_NEEDS_INFO)['request']
    assert paused['paused_at'] == w.clock()
    w.clock.tick(minutes=40)
    resumed = w.svc.set_request_stage(one, rid, rules.STAGE_IN_WORK)['request']
    assert resumed['paused_at'] is None
    assert resumed['resolve_due_at'] == request['resolve_due_at'] + timedelta(minutes=40)

    # Руководитель отдела переназначает; назначенному — уведомление, в истории — кому.
    reassigned = w.svc.assign_request(lead, rid, EXEC_TWO)
    assert reassigned['request']['assignee_name'] == 'Исполнитель Два'
    assert (EXEC_TWO, 'assigned', True) in _notices(w, rid)
    assert [(m['body'], m['note']) for m in reassigned['messages']
            if m['direction'] == rules.MESSAGE_EVENT][-1] == (rules.EVENT_ASSIGNED, 'Исполнитель Два')
    with pytest.raises(CardError) as error:
        w.svc.assign_request(lead, rid, OUTSIDER)
    assert error.value.code == 'REQUEST_BAD_ASSIGNEE'
    # Прежний ответственный больше не ведёт запрос.
    assert w.svc.request_detail(one, rid)['can_move'] is False

    # Закрыть — только с результатом; автору «непрочитано», уведомления по запросу гаснут.
    with pytest.raises(CardError):
        w.svc.set_request_stage(two, rid, rules.STAGE_RESOLVED, resolution='ок')
    closed = w.svc.set_request_stage(two, rid, rules.STAGE_RESOLVED, resolution='Возврат 1500 ₸ проведён')
    assert closed['request']['resolution'] == 'Возврат 1500 ₸ проведён'
    stage_row = [m for m in closed['messages'] if m['direction'] == rules.MESSAGE_STAGE][-1]
    assert (stage_row['body'], stage_row['note']) == (rules.STAGE_RESOLVED, 'Возврат 1500 ₸ проведён')
    assert all(not unseen for _user, _kind, unseen in _notices(w, rid))

    # Автор возвращает в работу: к тому же ответственному, счётчик возвратов, новый срок решения.
    with pytest.raises(CardError):
        w.svc.reopen_request(boris, rid)
    w.clock.tick(minutes=10)
    reopened = w.svc.reopen_request(anna, rid, note='Деньги так и не пришли')
    assert reopened['request']['stage'] == rules.STAGE_IN_WORK and reopened['request']['assignee_id'] == EXEC_TWO
    assert reopened['request']['reopen_count'] == 1 and reopened['request']['resolution'] is None
    assert reopened['request']['resolve_due_at'] == w.clock() + timedelta(minutes=120)
    assert (EXEC_TWO, 'reply', True) in _notices(w, rid)

    # Передача в другой отдел: «Новый», без ответственного, сроки — по новому отделу; у «Финансов»
    # есть группа — запрос уходит туда, история и переписка остаются при запросе.
    moved, error = w.svc.transfer_request(two, rid, w.finance, note='Это к финансам')
    # Исполнитель L2 в «Финансах» не состоит — запрос ему больше не виден: в ответе только итог.
    assert error is None and moved['left'] is True and moved['messages'] == []
    request_after = moved['request']
    assert (request_after['destination_id'], request_after['stage'], request_after['assignee_id']) == \
        (w.finance, rules.STAGE_NEW, None)
    assert request_after['accept_due_at'] is None and request_after['delivery_status'] == 'sent'
    assert w.outbox.messages[-1]['chat_id'] == CHAT_FINANCE and 'Возврат средств' in w.outbox.messages[-1]['text']
    history = w.svc.request_detail(w.ctx(HEAD), rid)['messages']
    transferred = [m for m in history if m['direction'] == rules.MESSAGE_EVENT
                   and m['body'] == rules.EVENT_TRANSFERRED][-1]
    assert transferred['note'] == 'L2 → Финансы\nЭто к финансам'
    # L2 запрос больше не видит; ответ из группы «Финансов» находит запрос.
    with pytest.raises(CardError):
        w.svc.request_detail(two, rid)
    root = w.outbox.messages[-1]['message_id']
    assert w.svc.ingest_group_reply(chat_id=CHAT_FINANCE, reply_to_message_id=root,
                                    message={'message_id': 9001, 'text': 'Проверим', 'from': {'id': 5}}) == \
        {'request_id': rid}


def test_ic370_destination_required_and_portal_only_request(world):
    w = world
    anna = w.ctx(ANNA)
    l2, _refund = _l2(w, types=False)
    card_id = _ready_card(w, anna)
    with w.db._get_cursor() as cursor:
        queries.save_settings(cursor, TEZ, {'destination_required': True}, by=HEAD, by_name='Глава', now=w.clock())
    with pytest.raises(CardError) as error:
        _request(w, anna, card_id, destination_id=None)
    assert error.value.fields == {'destination': 'Выберите отдел, которому адресован запрос'}
    detail, error = _request(w, anna, card_id, destination_id=l2)
    assert error is None and detail['request']['type_id'] is None and detail['request']['accept_due_at'] is not None


def test_ic370_overdue_notices_once_and_telegram_copies(world):
    w = world
    anna = w.ctx(ANNA)
    l2, refund = _l2(w)
    # Исполнитель Один включил себе Telegram о новых запросах и просрочке; руководитель — о просрочке.
    w.svc.save_notify_settings(w.ctx(EXEC_ONE), ['new', 'overdue', 'answer'])
    w.svc.save_notify_settings(w.ctx(L2_LEAD), ['overdue'])
    assert w.svc.notify_settings(w.ctx(EXEC_ONE))['kinds'] == ['new', 'overdue']  # «ответы автору» — не его
    card_id = _ready_card(w, anna)
    rid = _request(w, anna, card_id, destination_id=l2, type_id=refund, order_number='1',
                   field_values={'f1': '10'})[0]['request']['id']
    sent = []
    stats = w.svc.watch(send=lambda chat_id, text: (sent.append((chat_id, text)) or ({'message_id': 1}, None)))
    assert stats == {'overdue': 0, 'sent': 1, 'failed': 0}
    assert sent[0][0] == 700070 and '🆕 Новый запрос' in sent[0][1] and '№%d' % rid in sent[0][1]

    # Срок принятия прошёл: руководителю (и только ему — ответственного ещё нет), один раз.
    w.clock.tick(minutes=16)
    sent.clear()
    stats = w.svc.watch(send=lambda chat_id, text: (sent.append((chat_id, text)) or ({'message_id': 1}, None)))
    assert stats['overdue'] == 1 and [chat for chat, _text in sent] == [700072]
    assert (L2_LEAD, 'overdue', True) in _notices(w, rid) and (EXEC_ONE, 'overdue', True) not in _notices(w, rid)
    assert w.svc.watch(send=lambda *_args: ({'message_id': 1}, None))['overdue'] == 0
    listed = w.svc.requests_page(w.ctx(L2_LEAD), filters={'overdue': True})['rows']
    assert [row['id'] for row in listed] == [rid]

    # Взяли с опозданием, срок решения тоже прошёл: ответственному и руководителю.
    w.svc.take_request(w.ctx(EXEC_ONE), rid)
    w.clock.tick(minutes=121)
    stats = w.svc.watch(send=lambda chat_id, text: (sent.append((chat_id, text)) or ({'message_id': 1}, None)))
    assert stats['overdue'] == 1
    with w.db._get_cursor() as cursor:
        cursor.execute("SELECT accept_overdue_at IS NOT NULL, resolve_overdue_at IS NOT NULL "
                       "FROM client_card_requests WHERE id = %s", (rid,))
        assert cursor.fetchone() == (True, True)
    assert (EXEC_ONE, 'overdue', True) in _notices(w, rid)
    # Бейдж колокола: у руководителя — запрос со строкой «Срок прошёл».
    from notifications import sources
    with w.db._get_cursor() as cursor:
        total, items = sources.client_cards(cursor, {'user_id': L2_LEAD}, 10)
    assert total == 1 and items[0]['tone'] == 'warning' and 'Срок прошёл' in items[0]['body']


def test_ic370_analytics_and_open_requests_of_the_client(world):
    w = world
    anna = w.ctx(ANNA)
    l2, refund = _l2(w)
    card_id = _ready_card(w, anna)
    fields = {'type_id': refund, 'order_number': '1', 'field_values': {'f1': '5'}}
    first = _request(w, anna, card_id, destination_id=l2, **fields)[0]['request']['id']
    second = _request(w, anna, card_id, destination_id=l2, **fields)[0]['request']['id']
    third = _request(w, anna, card_id, destination_id=w.finance)[0]['request']['id']
    one = w.ctx(EXEC_ONE)
    w.clock.tick(minutes=10)
    w.svc.take_request(one, first)
    w.clock.tick(minutes=50)
    w.svc.set_request_stage(one, first, rules.STAGE_RESOLVED, resolution='Готово')
    w.svc.reopen_request(anna, first)
    w.svc.set_request_stage(one, first, rules.STAGE_RESOLVED, resolution='Готово окончательно')
    w.clock.tick(minutes=30)
    w.svc.watch(send=lambda *_args: ({'message_id': 1}, None))  # second не приняли за 15 минут

    # Открытые запросы по человеку из карточки (п. 10): закрытый первый — нет.
    rows, _names, _labels = w.svc.open_requests_for_card(anna, card_id)
    assert [row['id'] for row in rows] == [third, second]

    start, end = w.clock() - timedelta(days=1), w.clock() + timedelta(days=1)
    data = w.svc.analytics(w.ctx(HEAD), TEZ, date_from=start, date_to=end)
    assert (data['total']['received'], data['total']['resolved'], data['total']['open']) == (3, 1, 2)
    assert data['total']['reopens'] == 1 and data['total']['overdue_ever'] == 1
    assert data['total']['accept_median'] == 600 and data['total']['resolve_median'] == 3600
    by_destination = {item['title']: item['received'] for item in data['destination']}
    assert by_destination == {'L2': 2, 'Финансы': 1}
    assert {item['title'] for item in data['type']} == {'Возврат средств', 'Без типа'}
    assert {item['title']: item['resolved'] for item in data['assignee']} == {'Исполнитель Один': 1, 'Не приняты': 0}
    # Руководителю L2 — только его отдел; исполнителю аналитика не открыта.
    lead_data = w.svc.analytics(w.ctx(L2_LEAD), TEZ, date_from=start, date_to=end)
    assert lead_data['total']['received'] == 2
    with pytest.raises(CardError):
        w.svc.analytics(one, TEZ, date_from=start, date_to=end)


def test_ic370_api_settings_types_and_actions(api):
    w = api.w
    _l2(w, types=False)
    status, screen = api.get('', user=HEAD)
    l2 = next(item for item in screen['destinations'] if item['title'] == 'L2')
    # Руководитель первым, дальше по имени.
    assert [m['user_id'] for m in l2['members']] == [L2_LEAD, EXEC_TWO, EXEC_ONE]
    assert screen['stage_defaults'][0] == {'value': 'new', 'label': 'Новый', 'hideable': False}
    # Руководитель видит все запросы отдела; руководитель L2 — только запросы L2: фильтр отделов у него свой.
    assert (screen['sees_all_requests'], screen['my_queue_ids']) == (True, [])
    status, lead_screen = api.get('', user=L2_LEAD)
    assert status == 200 and (lead_screen['sees_all_requests'], lead_screen['my_queue_ids']) == (False, [l2['id']])
    # Сроки и люди отдела — в одной правке; уволенных и несуществующих в отдел не берём.
    status, body = api.patch('/destinations/%d' % l2['id'], user=HEAD, json={
        'accept_min': '30', 'resolve_min': '', 'pause_on_info': False,
        'members': [{'user_id': EXEC_ONE, 'role': 'lead'}, {'user_id': 999}]})
    assert status == 200
    l2 = next(item for item in body['destinations'] if item['title'] == 'L2')
    assert (l2['accept_min'], l2['resolve_min'], l2['pause_on_info']) == (30, None, False)
    assert [(m['user_id'], m['role']) for m in l2['members']] == [(EXEC_ONE, 'lead')]
    assert api.patch('/destinations/%d' % l2['id'], user=HEAD, json={'accept_min': 'час'})[0] == 400
    assert api.patch('/destinations/%d' % l2['id'], user=ANNA, json={'accept_min': 10})[0] == 404
    # Типы: поля проверяются, по типу с запросами удалить нельзя — только скрыть.
    status, body = api.post('/types', user=HEAD, json={'destination_id': l2['id'], 'title': 'Возврат',
                                                       'fields': [{'label': 'Сумма', 'kind': 'number', 'required': True}],
                                                       'files_required': True})
    assert status == 201
    refund = next(item for item in body['destinations'] if item['id'] == l2['id'])['types'][0]
    assert refund['fields'][0]['key'] == 'f1' and refund['files_required'] is True
    status, body = api.post('/types', user=HEAD, json={'destination_id': l2['id'], 'title': 'Х',
                                                       'fields': [{'label': 'В', 'kind': 'choice', 'options': ['1']}]})
    assert status == 400 and body['code'] == 'CLIENT_CARDS_BAD_FIELDS'
    # Настройки раздела: свои названия статусов и скрытые «Передано …».
    status, body = api.put('/settings', user=HEAD, json={'stage_labels': {'new': 'Новый', 'failed': 'Отменён'},
                                                         'stages_hidden': ['developers', 'new'],
                                                         'see_all_roles': ['head'], 'destination_required': True})
    assert status == 200 and body['settings']['stages_hidden'] == ['developers']
    assert [item['label'] for item in body['request_stages']][:1] == ['Новый']
    assert body['settings']['see_all_roles'] == ['head'] and body['settings']['destination_required'] is True
    # Отдел по умолчанию: только свой и не скрытый; телефон получает его готовым.
    status, body = api.put('/settings', user=HEAD, json={'default_destination_id': l2['id']})
    assert status == 200 and body['settings']['default_destination_id'] == l2['id']
    assert api.get('/phone/state')[1]['default_destination_id'] == l2['id']
    assert api.put('/settings', user=HEAD, json={'default_destination_id': 999999})[1]['code'] == 'CLIENT_CARDS_BAD_DESTINATION'
    api.patch('/destinations/%d' % l2['id'], user=HEAD, json={'is_active': False})
    assert api.get('/phone/state')[1]['default_destination_id'] is None  # скрытый отдел не предлагается
    api.patch('/destinations/%d' % l2['id'], user=HEAD, json={'is_active': True})
    # Человек для отдела ищется по всему штату.
    status, people = api.get('/people?q=Исполнитель', user=HEAD)
    assert status == 200 and {item['id'] for item in people['items']} == {EXEC_ONE, EXEC_TWO}
    assert api.get('/people', user=ANNA)[0] == 403

    # Запрос из карточки по ручке: тип с файлом — без файла не уходит, поля красятся.
    card_id = _ready_card(w, w.ctx(ANNA))
    w.svc.save_card(w.ctx(ANNA), card_id, {'city': 'Алматы'})
    status, body = api.post('/requests', json={'card_id': card_id, 'destination_id': l2['id'],
                                               'type_id': refund['id'], 'body': 'Проверьте', 'fields': {}})
    assert status == 400 and set(body['fields']) == {'field:f1', 'files'}
    from io import BytesIO
    status, body = api.post('/requests', data={
        'card_id': str(card_id), 'destination_id': str(l2['id']), 'type_id': str(refund['id']),
        'body': 'Проверьте возврат', 'fields': '{"f1": "700"}', 'order_number': '42',
        'files': (BytesIO(b'png'), 'скрин.png')}, content_type='multipart/form-data')
    assert status == 201 and body['request']['fields'] == [{'label': 'Сумма', 'value': '700', 'kind': 'number'}]
    rid = body['request']['id']
    status, open_rows = api.get('/cards/%d/open_requests' % card_id)
    assert [row['id'] for row in open_rows['items']] == [rid]
    # Ответственный по ручкам: принять, назначить, закрыть с итогом, вернуть в работу.
    status, body = api.post('/requests/%d/take' % rid, user=EXEC_ONE)
    assert status == 200 and body['request']['assignee_id'] == EXEC_ONE and body['can_assign'] is True
    assert api.post('/requests/%d/take' % rid, user=EXEC_TWO)[0] == 403  # не в отделе после правки состава
    status, body = api.post('/requests/%d/stage' % rid, user=EXEC_ONE, json={'stage': 'failed'})
    assert status == 400 and 'resolution' in body['fields']
    status, body = api.post('/requests/%d/stage' % rid, user=EXEC_ONE, json={'stage': 'failed', 'resolution': 'Дубль'})
    assert status == 200 and body['request']['stage_label'] == 'Отменён' and body['request']['resolution'] == 'Дубль'
    status, body = api.post('/requests/%d/reopen' % rid, json={'note': 'Не дубль'})
    assert status == 200 and body['request']['reopen_count'] == 1
    status, body = api.post('/requests/%d/transfer' % rid, user=EXEC_ONE, json={'destination_id': w.no_chat})
    assert status == 200 and body['request']['destination_title'] == 'Модерация' and body['left'] is True
    # Список: исполнитель — «мои», город и тип; аналитика и уведомления.
    status, listing = api.get('/requests?counts=1&city=Алматы&type_id=%d' % refund['id'], user=HEAD)
    assert status == 200 and [row['id'] for row in listing['items']] == [rid] and listing['cities'] == ['Алматы']
    status, analytics = api.get('/analytics', user=HEAD)
    assert status == 200 and analytics['total']['received'] == 1
    assert api.get('/analytics', user=ANNA)[0] == 403
    status, notify = api.put('/notify', user=EXEC_ONE, json={'kinds': ['overdue', 'bogus']})
    # Исполнитель Один — руководитель L2: просрочка ему доступна, выдуманный вид отброшен.
    assert status == 200 and notify['kinds'] == ['overdue'] and notify['has_telegram'] is True


# ─── Входящие и исходящие (владелец, 18.12.2026) ─────────────────────────────

def test_api_outgoing_direction_is_separate(api):
    """Исходящие звонки (владелец, 18.12.2026: «такой же вид запросов только для исход направления и
    отдельный отчёт по ним», затем «без какого либо переключения, а просто пометка что это исход, так же
    фильтры нужные»): у исходящих своё дерево причин, запрос помнит направление звонка карточки; списки,
    «Аналитика» и отчёты фильтруются по направлению, без фильтра — оба вместе; в группе отдела и в
    выгрузке — пометка исходящего звонка."""
    w = api.w
    anna = w.ctx(ANNA)
    # Сайт показывает фильтр и причины исходящих только у сервера, который их понимает.
    assert api.get('', user=HEAD)[1]['directions'] == ['in', 'out']
    # Пункт «WhatsApp» фильтра «Источник» сайт показывает по этому полю (сервер его понимает).
    assert api.get('', user=HEAD)[1]['request_sources'] == ['card', 'tez_chat', 'whatsapp']
    # Своё дерево исходящих: основная причина с направлением, подтема берёт его у причины над собой.
    status, body = api.post('/categories', user=HEAD, json={'title': 'Напоминание', 'direction': 'out'})
    assert status == 201
    remind = next(node for node in body['categories'] if node['title'] == 'Напоминание')
    assert remind['direction'] == 'out'
    status, body = api.post('/categories', user=HEAD, json={'titles': ['Не вышел на линию', 'Не отвечает'],
                                                         'parent_id': remind['id'], 'direction': 'in'})
    children = next(node for node in body['categories'] if node['id'] == remind['id'])['children']
    assert [(node['title'], node['direction']) for node in children] == [('Не вышел на линию', 'out'),
                                                                          ('Не отвечает', 'out')]
    assert next(node for node in body['categories'] if node['id'] == w.orders)['direction'] == 'in'

    # Входящий и исходящий звонки — по обращению и запросу в отдел с Telegram-группой.
    inbound = _ready_card(w, anna, key='dir-in')
    outbound = w.svc.open_call(anna, phone=OTHER_PHONE, direction='out', call_key='dir-out')['card']['id']
    w.svc.call_event(anna, outbound, 'answered')
    w.svc.attach_link(anna, outbound, 'https://tez-admin.tezapp.org/#/show-driver?detail=driver%3A12345&view=overview')
    w.svc.save_card(anna, outbound, {'topics': [{'category_id': remind['id'], 'subcategory_id': children[0]['id']}]})
    for card_id in (inbound, outbound):
        w.svc.call_event(anna, card_id, 'ended')
        w.svc.complete_card(anna, card_id)
    in_request = api.post('/requests', json={'card_id': inbound, 'destination_id': w.finance,
                                             'body': 'Входящий: нет заказов'})[1]['request']
    out_request = api.post('/requests', json={'card_id': outbound, 'destination_id': w.finance,
                                              'body': 'Исходящий: не вышел на линию'})[1]['request']
    assert (in_request['direction'], out_request['direction']) == ('in', 'out')
    roots = {message['text'].split('\n')[1] for message in w.outbox.messages if 'Запрос №' in message['text']}
    assert any('Запрос №%d<' % out_request['id'] in line and line.endswith('Финансы · исходящий звонок')
               for line in roots)
    assert any('Запрос №%d<' % in_request['id'] in line and line.endswith('Финансы') for line in roots)

    def ids(path, user=HEAD):
        status, body = api.get(path, user=user)
        assert status == 200, body
        return {item['id'] for item in body['items']}

    # Списки — по направлению пункта меню; без него — оба вместе (одна доска ведущего).
    assert ids('/requests?status=active&direction=out') == {out_request['id']}
    assert ids('/requests?status=active&direction=in') == {in_request['id']}
    assert ids('/requests?status=active', user=BOARDER) == {in_request['id'], out_request['id']}
    assert ids('/journal?direction=out') == {outbound}
    assert ids('/journal?direction=in') == {inbound}
    assert ids('/journal') == {inbound, outbound}

    # Отчёты и «Аналитика» — тоже раздельно.
    report = api.get('/report?direction=out', user=HEAD)[1]
    assert (report['totals']['calls'], report['totals']['incoming'], report['totals']['outgoing']) == (1, 0, 1)
    assert [node['title'] for node in report['categories']] == ['Напоминание']
    assert report['requests']['total'] == 1
    both = api.get('/report', user=HEAD)[1]
    assert (both['totals']['incoming'], both['totals']['outgoing'], both['requests']['total']) == (1, 1, 2)
    cities = api.get('/report/cities?direction=in', user=HEAD)[1]
    assert (cities['cards']['total'], cities['requests']['total']) == (1, 1)
    assert [node['title'] for node in cities['cards']['tree']] == ['Заказы']
    assert api.get('/analytics?direction=out', user=HEAD)[1]['total']['received'] == 1
    assert api.get('/analytics', user=HEAD)[1]['total']['received'] == 2

    # Исправленная причина исходящего запроса — в «Ошибках» исходящих, не входящих.
    status, fixed = api.post('/requests/%d/topic' % out_request['id'], user=HEAD,
                             json={'category_id': remind['id'], 'subcategory_id': children[1]['id']})
    assert status == 200 and fixed['request']['topic_title'] == 'Напоминание → Не отвечает'
    assert api.get('/report/corrections?direction=out', user=HEAD)[1]['total'] == 1
    corrected_in = api.get('/report/corrections?direction=in', user=HEAD)[1]
    assert corrected_in['total'] == 0 and corrected_in['operators'] == []

    # Выгрузки: название — с направлением; у списка запросов (колонки «Реестра запросов», 18.12.2026) —
    # «Направление» и «Источник».
    status, response = api.get('/report/cities/export?direction=out', user=HEAD)
    assert status == 200 and 'исходящие' in unquote(response.headers['Content-Disposition'])
    status, response = api.get('/requests/export', user=BOARDER)
    sheet = load_workbook(BytesIO(response.get_data()))['Реестр запросов']
    column = {cell.value: index + 1 for index, cell in enumerate(sheet[1])}
    assert {'№ запроса', 'Направление', 'Источник'} <= set(column)
    calls = {sheet.cell(row=row, column=column['№ запроса']).value: sheet.cell(row=row, column=column['Направление']).value
             for row in (2, 3)}
    assert calls == {in_request['id']: 'Входящий', out_request['id']: 'Исходящий'}

# ─── Обращение по переписке («Чаты Тез») ─────────────────────────────────────

CHAT_A = 'tez:ca-72861-caWhatsApp:' + PHONE
CHAT_B = 'tez:ca-72861-caWhatsApp:' + OTHER_PHONE


def test_chat_card_follows_the_open_chat(world):
    """«Чаты Тез» (18.12.2026): открытый чат заводит карточку обращения по номеру собеседника. Пустую
    карточку переход в другой чат гасит, начатая остаётся и находится снова."""
    w = world
    anna = w.ctx(ANNA)
    first = w.svc.open_chat(anna, phone='+7 701 234-56-78', chat_key=CHAT_A)['card']
    assert first['direction'] == rules.DIRECTION_CHAT and first['phone'] == PHONE
    assert (first['answered_at'], first['ended_at'], first['wrapup_sec']) == (w.clock(), None, 0)
    assert first['call_key'].startswith('chat:' + CHAT_A + ':')
    assert rules.card_state(first, w.clock()) == rules.STATE_CHAT
    w.clock.tick(minutes=1)
    assert w.svc.open_chat(anna, phone=PHONE, chat_key=CHAT_A)['card']['id'] == first['id']
    second = w.svc.open_chat(anna, phone=OTHER_PHONE, chat_key=CHAT_B)['card']
    assert second['id'] != first['id']
    w.svc.save_card(anna, second['id'], {'comment': 'Спросил про выплату, уточняю'})
    back = w.svc.open_chat(anna, phone=PHONE, chat_key=CHAT_A)['card']
    assert back['id'] not in (first['id'], second['id'])
    assert w.svc.open_chat(anna, phone=OTHER_PHONE, chat_key=CHAT_B)['card']['id'] == second['id']
    with w.db._get_cursor() as cursor:
        statuses = {card_id: queries.get_card(cursor, card_id)['status']
                    for card_id in (first['id'], second['id'], back['id'])}
    assert statuses == {first['id']: rules.STATUS_VOID, second['id']: rules.STATUS_OPEN,
                        back['id']: rules.STATUS_VOID}
    # У другого оператора тот же чат — своя карточка.
    assert w.svc.open_chat(w.ctx(BORIS), phone=OTHER_PHONE, chat_key=CHAT_B)['card']['id'] != second['id']
    # Черновиков телефона переписка не пополняет; звонковых событий и записи разговора у неё нет.
    assert [card['id'] for card in w.svc.pending(anna)[0]] == []
    with pytest.raises(CardError) as error:
        w.svc.call_event(anna, second['id'], 'ended')
    assert error.value.code == 'CARD_BAD_EVENT'
    w.clock.tick(hours=rules.CALL_MAX_HOURS + 1)
    with pytest.raises(CardError) as error:
        w.svc.card_record(anna, second['id'])
    assert error.value.code == 'RECORD_NONE' and w.records.asked == []
    assert w.svc.card_detail(anna, second['id'])['can_listen'] is False
    # Телефон «чат» направлением звонка не заводит.
    assert w.svc.open_call(anna, phone=PHONE, direction='chat', call_key='c-1')['card']['direction'] == 'in'
    for kwargs, code in (({'phone': '105', 'chat_key': CHAT_A}, 'CARD_BAD_PHONE'),
                         ({'phone': PHONE, 'chat_key': '  '}, 'CARD_BAD_CHAT')):
        with pytest.raises(CardError) as error:
            w.svc.open_chat(anna, **kwargs)
        assert error.value.code == code
    with pytest.raises(CardError) as error:
        w.svc.open_chat(w.ctx(SALES), phone=PHONE, chat_key=CHAT_A)
    assert (error.value.code, error.value.status) == ('CARD_DISABLED', 403)


def test_chat_cards_count_once_started(world):
    """Нетронутая карточка чата — не обращение: её нет в журнале, «Обращениях» и отчёте. Начатая — есть,
    и отчёт тогда говорит «обращений» и делит их на звонки и чаты (А = Д + Е + Ё)."""
    w = world
    anna = w.ctx(ANNA)
    _calls(w, ANNA, 1, topic=w.no_orders, start_key=0)
    chat_card = w.svc.open_chat(anna, phone=PHONE, chat_key=CHAT_A)['card']['id']
    _fill(w, anna, chat_card)
    w.svc.complete_card(anna, chat_card)
    untouched = w.svc.open_chat(anna, phone=OTHER_PHONE, chat_key=CHAT_B)['card']['id']
    day_start = datetime(2026, 11, 12)
    period = dict(date_from=day_start, date_to=day_start + timedelta(days=1))

    def snapshot():
        with w.db._get_cursor() as cursor:
            journal = [card['id'] for card in queries.journal(cursor, TEZ, **period)[0]]
            history = [card['id'] for card in queries.history(cursor, TEZ, phone=OTHER_PHONE)[0]]
            return journal, history, queries.report(cursor, TEZ, **period)

    journal, history, data = snapshot()
    assert chat_card in journal and untouched not in journal and history == []
    with w.db._get_cursor() as cursor:
        inbound = [card['id'] for card in queries.journal(cursor, TEZ, direction=rules.DIRECTION_IN, **period)[0]]
        outbound = [card['id'] for card in queries.journal(cursor, TEZ, direction=rules.DIRECTION_OUT, **period)[0]]
        inbound_report = queries.report(cursor, TEZ, direction=rules.DIRECTION_IN, **period)
    # Обращение из чата — входящее: «Входящие» его показывают, «Исходящие» — нет.
    assert chat_card in inbound and chat_card not in outbound
    assert (inbound_report['totals']['calls'], inbound_report['totals']['chats']) == (2, 1)
    totals = data['totals']
    assert (totals['calls'], totals['done'], totals['pending']) == (2, 2, 0)
    assert (totals['incoming'], totals['outgoing'], totals['chats']) == (1, 0, 1)
    assert data['days'] == [{'date': day_start.date(), 'calls': 2, 'done': 2}]
    rows = {label.strip('\u2003'): value for label, value, _format, _key in report.summary_rows(data)}
    assert rows['Обращений'] == 2 and rows['из чатов'] == 1
    assert rows['входящих звонков'] + rows['исходящих звонков'] + rows['из чатов'] == rows['Обращений']
    book = load_workbook(report.build_workbook(data, department_name='Тез КЦ', date_from=day_start.date(),
                                               date_to=day_start.date()))
    assert next(book[report.SHEET_OPERATORS].iter_rows(max_row=1, values_only=True))[:2] == ('Оператор', 'Обращений')

    w.svc.save_card(anna, untouched, {'comment': 'Пишет, что не может войти'})
    journal, history, data = snapshot()
    assert untouched in journal and history == [untouched]
    assert (data['totals']['calls'], data['totals']['pending'], data['totals']['chats']) == (3, 1, 2)

    # Период без чатов — отчёт выглядит, как раньше.
    with w.db._get_cursor() as cursor:
        before = queries.report(cursor, TEZ, date_from=day_start - timedelta(days=5), date_to=day_start)
    rows = {label.strip('\u2003'): value for label, value, _format, _key in report.summary_rows(before)}
    assert 'из чатов' not in rows and 'Обращений' not in rows and 'Звонков' in rows



def test_report_channels_and_audiences(api):
    """«Линия / Чаты» и ветки «кто обращается» (владелец, 18.12.2026: «деление между клиентами, водителями и
    посторонним обращением именно по сводкам, так же чаты/линия отдельно»): отчёт и его фильтр, плитки по
    веткам, выгрузка — «Сводка» со столбцами веток и блоками линии и чатов, сводные — по каналам."""
    w = api.w
    anna = w.ctx(ANNA)
    _calls(w, ANNA, 2, topic=w.no_orders, start_key=0, city='Алматы')
    chat_card = w.svc.open_chat(anna, phone=PHONE, chat_key=CHAT_A)['card']['id']
    _fill(w, anna, chat_card)
    w.svc.complete_card(anna, chat_card)
    assert api.post('/requests', json={'card_id': chat_card, 'body': 'Из чата: нет заказов'})[0] == 201
    with w.db._get_cursor() as cursor:
        test_call = queries.create_category(cursor, TEZ, title='Тестовый звонок', parent_id=None,
                                            audience=rules.AUDIENCE_THIRD, by=HEAD, now=w.clock())
    third = w.svc.open_call(anna, phone='77019990021', direction='in', call_key='third-1')['card']['id']
    w.svc.call_event(anna, third, 'answered')
    w.svc.mark_no_account(anna, third)
    w.svc.save_card(anna, third, {'topics': [{'category_id': test_call}]})
    w.svc.call_event(anna, third, 'ended')
    w.svc.complete_card(anna, third)

    day = datetime(2026, 11, 12)
    period = dict(date_from=day, date_to=day + timedelta(days=1))
    with w.db._get_cursor() as cursor:
        both = queries.report(cursor, TEZ, **period)
        line = queries.report(cursor, TEZ, channel=rules.CHANNEL_LINE, **period)
        chat = queries.report(cursor, TEZ, channel=rules.CHANNEL_CHAT, **period)
        inbound_line = queries.report(cursor, TEZ, direction=rules.DIRECTION_IN, channel=rules.CHANNEL_LINE, **period)
    assert (both['totals']['calls'], line['totals']['calls'], chat['totals']['calls']) == (4, 3, 1)
    assert (line['totals']['chats'], chat['totals']['chats'], inbound_line['totals']['calls']) == (0, 1, 3)
    # Запрос — в канале своей карточки.
    assert (both['requests']['total'], line['requests']['total'], chat['requests']['total']) == (1, 0, 1)
    assert [item['audience'] for item in both['audiences']] == list(rules.AUDIENCES)
    by = {item['audience']: item for item in both['audiences']}
    assert [(by[key]['done'], by[key]['people'], by[key]['requests']) for key in rules.AUDIENCES] == [
        (3, 3, 1), (0, 0, 0), (1, 1, 0)]
    assert {item['audience']: item['done'] for item in chat['audiences']} == {'driver': 1, 'client': 0, 'third': 0}

    boot = api.get('', user=HEAD)[1]
    assert boot['channels'] == ['line', 'chat']
    status, data = api.get('/report?from=2026-11-12&to=2026-11-12&channel=chat', user=HEAD)
    assert status == 200 and data['totals']['calls'] == 1 and len(data['audiences']) == 3
    # «Реестр запросов», «Тематика по городам», «Ошибки в категориях» — тем же фильтром.
    assert len(api.get('/report/requests?from=2026-11-12&to=2026-11-12&channel=chat', user=HEAD)[1]['items']) == 1
    assert api.get('/report/requests?from=2026-11-12&to=2026-11-12&channel=line', user=HEAD)[1]['items'] == []
    assert api.get('/report/cities?from=2026-11-12&to=2026-11-12&channel=line', user=HEAD)[1]['requests']['total'] == 0
    assert api.get('/report/corrections?from=2026-11-12&to=2026-11-12&channel=chat', user=HEAD)[0] == 200

    status, response = api.get('/report/export?from=2026-11-12&to=2026-11-12', user=HEAD)
    assert status == 200
    book = load_workbook(BytesIO(response.get_data()))
    summary = [list(row) for row in book[report.SHEET_SUMMARY].iter_rows(values_only=True)]
    assert summary[0][0] == 'Линия и чаты — Тез КЦ за 12.11.2026'
    assert summary[1] == [None, 'Всего', 'Водители', 'Клиенты', 'Третьи лица']
    labels = [(row[0] or '').strip('\u2003') for row in summary]
    end = labels.index('', 2)  # первый блок — до пустой строки
    first = {label: row[1:] for label, row in zip(labels[2:end], summary[2:end])}
    assert first['Заполнено карточек'] == [4, 3, 0, 1] and first['Обращений'] == [4, '—', '—', '—']
    assert first['Запросов в отделы'] == [1, 1, 0, 0] and first['из чатов'][0] == 1
    line_at, chat_at = labels.index('Линия — звонки'), labels.index('Чаты — переписки')
    assert line_at < chat_at
    assert summary[line_at + 2][:2] == ['Звонков', 3] and summary[line_at + 5] == ['Заполнено карточек', 3, 2, 0, 1]
    assert summary[chat_at + 2][:2] == ['Обращений', 1] and summary[chat_at + 3] == ['Заполнено карточек', 1, 1, 0, 0]
    # У переписки нет конца звонка: срока и времени на карточку в блоке чатов нет.
    assert not {'Сохранено позже срока', 'Время на карточку, в среднем'} & set(labels[chat_at:])
    # Сводные — лист на канал; у линии — и третьи лица, у чатов — тематика запроса из переписки.
    assert [name for name in book.sheetnames if name.startswith(report.SHEET_CITY_THEMES)] == [
        'Темы по городам · линия', 'Темы по городам · чаты']
    line_rows = [[cell for cell in row if cell is not None] for row in book['Темы по городам · линия'].iter_rows(values_only=True)]
    assert ['Основные темы (третьи лица) за 12.11.2026'] in line_rows
    chat_rows = [[cell for cell in row if cell is not None] for row in book['Темы по городам · чаты'].iter_rows(values_only=True)]
    at = chat_rows.index(['Тематика запросов (водители)'])
    assert chat_rows[at + 2] == ['Не приходят заказы', 1, 1]

    # Выгрузка одного канала — в названии файла и одним блоком.
    status, response = api.get('/report/export?from=2026-11-12&to=2026-11-12&channel=chat', user=HEAD)
    assert 'Тез КЦ · чаты 12.11.2026' in unquote(response.headers['Content-Disposition'])
    book = load_workbook(BytesIO(response.get_data()))
    summary = [list(row) for row in book[report.SHEET_SUMMARY].iter_rows(values_only=True)]
    assert summary[0][0] == 'Сводка — Тез КЦ · чаты за 12.11.2026' and summary[2][:2] == ['Обращений', 1]
    assert 'Линия — звонки' not in [row[0] for row in summary]
    assert [name for name in book.sheetnames if name.startswith(report.SHEET_CITY_THEMES)] == ['Темы по городам · чаты']

def test_request_from_chat_card_is_whatsapp_not_a_call(world):
    """Запрос из карточки переписки: в базе и в API партнёра источник — 'card', а группа отдела, выгрузка
    и фильтр списка называют его «WhatsApp», не «Звонок» и не «Чат Тез»."""
    w = world
    anna = w.ctx(ANNA)
    chat_card = w.svc.open_chat(anna, phone=PHONE, chat_key=CHAT_A)['card']['id']
    _fill(w, anna, chat_card)
    from_chat, error = _request(w, anna, chat_card)
    assert error is None and from_chat['request']['source'] == rules.SOURCE_CARD
    # Клиент написал сам — запрос входящий (фильтр «Входящие», без пометки «Исход»).
    assert from_chat['request']['direction'] == rules.DIRECTION_IN
    assert '<b>Источник:</b> WhatsApp' in w.outbox.messages[-1]['text']
    from_call, error = _request(w, anna, _ready_card(w, anna, key='src-1'))
    assert error is None
    assert 'Источник' not in w.outbox.messages[-1]['text']
    chat_id, call_id = from_chat['request']['id'], from_call['request']['id']
    head = w.ctx(HEAD)

    def listed(source):
        rows, _more, _names = w.svc.list_requests(head, department_id=TEZ, filters={'source': source})
        return {row['id'] for row in rows} & {chat_id, call_id}

    assert listed(rules.SOURCE_WHATSAPP) == {chat_id}
    assert listed(rules.SOURCE_CARD) == {call_id}
    assert listed(rules.SOURCE_TEZ_CHAT) == set()
    items, _truncated = w.svc.requests_registry(head, TEZ)
    assert {item['id']: item['card_direction'] for item in items if item['id'] in (chat_id, call_id)} == {
        chat_id: rules.DIRECTION_CHAT, call_id: rules.DIRECTION_IN}
    sheet = load_workbook(exports.build_registry_workbook(items)).active
    header = next(row for row in sheet.iter_rows(values_only=True) if row and 'Источник' in row)
    column, number = header.index('Источник'), header.index('№ запроса')
    by_id = {row[number]: row[column] for row in sheet.iter_rows(values_only=True)
             if row and isinstance(row[number], int)}
    assert (by_id.get(chat_id), by_id.get(call_id)) == ('WhatsApp', 'Звонок')

def test_chat_card_for_super_admin_and_head(world):
    """«Чаты Тез»: карточку переписки заводят и супер-админ — он не числится в Тез КЦ, и телефон ему
    карточку не открывает, — и глава отдела (владелец, 18.12.2026: «открыть доступ к карточкам для
    суперадминов и Главы отдела»). Карточка — отдела переписки, со всем, что у карточки есть."""
    w = world
    sup = w.ctx(SUPER)
    assert not access.phone_card_enabled(sup)
    card = w.svc.open_chat(sup, phone=PHONE, chat_key=CHAT_A)['card']
    assert (card['department_id'], card['operator_id'], card['direction']) == (TEZ, SUPER, rules.DIRECTION_CHAT)
    _fill(w, sup, card['id'])
    assert w.svc.complete_card(sup, card['id'])['card']['status'] == rules.STATUS_DONE
    detail, error = _request(w, sup, card['id'])
    assert error is None and detail['request']['department_id'] == TEZ
    head_card = w.svc.open_chat(w.ctx(HEAD), phone=OTHER_PHONE, chat_key=CHAT_B)['card']
    assert (head_card['department_id'], head_card['operator_id']) == (TEZ, HEAD)
    # Продавец Тез вне группы карточки и оператор чужого отдела — как в телефоне, без карточки.
    for user_id in (SALES, OUTSIDER):
        with pytest.raises(CardError) as error:
            w.svc.open_chat(w.ctx(user_id), phone=PHONE, chat_key=CHAT_A)
        assert error.value.code == 'CARD_DISABLED'


def test_api_chat_card(api):
    w = api.w
    status, bundle = api.post('/phone/chats', json={'phone': '+7 701 234-56-78', 'chat_key': CHAT_A})
    assert status == 200
    card = bundle['card']
    assert (card['direction'], card['direction_label'], card['state']) == ('chat', 'Чат', 'chat')
    assert bundle['completion_error'].startswith('Выберите аккаунт')
    assert api.post('/phone/chats', json={'phone': PHONE, 'chat_key': CHAT_A})[1]['card']['id'] == card['id']
    status, body = api.post('/phone/chats', json={'phone': PHONE})
    assert (status, body['code']) == (400, 'CARD_BAD_CHAT')
    status, body = api.post('/cards/%d/event' % card['id'], json={'event': 'ended'})
    assert (status, body['code']) == (400, 'CARD_BAD_EVENT')
    status, body = api.post('/phone/chats', user=SALES, json={'phone': PHONE, 'chat_key': CHAT_A})
    assert status == 403
    # Панель карточки «Чатов Тез» стартует с ?chat=1: супер-админу — причины Тез КЦ, телефон ему — нет.
    status, state = api.get('/phone/state?chat=1', user=SUPER)
    assert status == 200 and state['enabled'] is True
    assert [node['title'] for node in state['categories']] == ['Заказы', 'Выплаты']
    assert api.get('/phone/state', user=SUPER)[1] == {'enabled': False}
    assert api.get('/phone/state?chat=1', user=SALES)[1]['code'] == 'CLIENT_CARDS_CLOSED'
    status, bundle = api.post('/phone/chats', user=SUPER, json={'phone': PHONE, 'chat_key': CHAT_A})
    assert status == 200 and bundle['card']['direction'] == 'chat'
    api.state['locked'].add(ANNA)
    status, body = api.post('/phone/chats', json={'phone': PHONE, 'chat_key': CHAT_A})
    assert (status, body['code']) == (403, 'SENSITIVE_ACCESS_REQUIRED')
    api.state['locked'].clear()
    assert w.outbox.messages == []
