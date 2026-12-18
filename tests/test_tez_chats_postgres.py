"""«Чаты Тез» на настоящем Postgres: WAZZUP_PILOT_TEST_PORT — порт одноразового локального кластера.

Сторож и вебхук ChatApp с подставным API → архив чатов (account='tez'): отметки чатов, порции
загрузки истории, сбой чата, отправка «в пути», «ждут ответа», эхо отправки из iCORE, статусы,
удаление, аренда прогона и разметка ночного сбора ChatApp. Без импорта приложения: только
127.0.0.1, своя схема со случайным именем, в конце она удаляется. Люди выдуманы, номера — из
учебного блока 7xx555xxxx.

    WAZZUP_PILOT_TEST_PORT=55481 python -m pytest tests/test_tez_chats_postgres.py
"""
import logging
import os
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest

from tests.test_wazzup_pilot_persistence import _database_class
from tez.chatapp_client import ChatAppError
from tez_chats import attribution, quick_responses, store, sync
from wazzup.pilot_schema import init_schema

PORT = os.environ.get('WAZZUP_PILOT_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs isolated local PG (WAZZUP_PILOT_TEST_PORT)')

OWN_APP = 'icore-app'
ENV = {'CHATAPP_EMAIL': 'robot@example.test', 'CHATAPP_PASSWORD': 'not-a-secret', 'CHATAPP_APP_ID': OWN_APP}
SALES, TECH, TELEGRAM = 70651, 72861, 80000
TECH_CHANNEL, SALES_CHANNEL = f'ca-{TECH}-caWhatsApp', f'ca-{SALES}-caWhatsApp'
PHONE_A, PHONE_B, PHONE_C = '77005550101', '77005550102', '77005550103'
ANNA, BORIS = 30, 31

DDL = '''
    CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
    CREATE TABLE wazzup_messages (
        message_id TEXT PRIMARY KEY, channel_id TEXT NOT NULL, chat_type TEXT,
        chat_id TEXT NOT NULL, dt TIMESTAMPTZ NOT NULL, is_echo BOOLEAN NOT NULL DEFAULT FALSE,
        type TEXT, text TEXT, content_uri TEXT, author_name TEXT, author_id TEXT,
        contact_name TEXT, contact_phone TEXT, status TEXT, sent_from_app BOOLEAN,
        is_edited BOOLEAN NOT NULL DEFAULT FALSE, is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        account TEXT NOT NULL DEFAULT 'op', wazzup_dt TIMESTAMPTZ,
        quoted_message_id TEXT, quoted_is_echo BOOLEAN, quoted_type TEXT, quoted_text TEXT,
        quoted_author_name TEXT
    );
    CREATE TABLE wazzup_chats (
        channel_id TEXT NOT NULL, chat_id TEXT NOT NULL, chat_type TEXT,
        contact_name TEXT, contact_phone TEXT, last_message_at TIMESTAMPTZ,
        last_message_text TEXT, last_message_is_echo BOOLEAN,
        messages_count INTEGER NOT NULL DEFAULT 0, inbound_count INTEGER NOT NULL DEFAULT 0,
        outbound_count INTEGER NOT NULL DEFAULT 0, updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        account TEXT NOT NULL DEFAULT 'op', PRIMARY KEY (channel_id, chat_id)
    );
    CREATE TABLE wazzup_operator_map (
        author_id TEXT PRIMARY KEY, author_name TEXT,
        user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        is_bot BOOLEAN NOT NULL DEFAULT FALSE, updated_by INTEGER,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), account TEXT NOT NULL DEFAULT 'op'
    );
    CREATE TABLE chatapp_operator_map (
        employee_id BIGINT PRIMARY KEY, employee_name TEXT, email TEXT, role_name TEXT,
        user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        is_bot BOOLEAN NOT NULL DEFAULT FALSE, updated_by INTEGER,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    INSERT INTO users (id, name) VALUES (30, 'Анна Оператор'), (31, 'Борис Оператор');
    INSERT INTO chatapp_operator_map (employee_id, employee_name, user_id, is_bot) VALUES
        (501, 'anna.chatapp', 30, FALSE), (502, 'Робот Битрикс', NULL, TRUE);
'''


class FakeChatApp:
    """Подставной ChatApp: линии, чаты по убыванию lastTime, переписка чата с since_ts."""

    def __init__(self):
        self.chats = {}
        self.messages = {}
        self.fetches = []
        self.fail = set()
        # Быстрые ответы: разделы, ответы раздела без текста, тексты; quick_fail — id разделов или 'lists'.
        self.quick_lists, self.quick_items, self.quick_texts = [], {}, {}
        self.quick_fail, self.quick_reads = set(), []

    def resolve_company_id(self, preferred=None):
        return 71322

    def active_messenger_licenses(self, only_license_ids=None):
        return [(SALES, 'caWhatsApp', 'Отдел продаж', '+7 700 555 0770'),
                (TECH, 'caWhatsApp', 'Тех отдел', '77005550771'),
                (TELEGRAM, 'telegram', 'Телеграм', None)]

    def add_chat(self, license_id, chat_id, last, *, kind='private', messenger='caWhatsApp', name='Водитель'):
        self.chats[(license_id, chat_id)] = {
            'id': chat_id, 'licenseId': license_id, 'messengerType': messenger, 'type': kind,
            'lastTime': last, 'name': name, 'phone': chat_id}

    def add(self, license_id, chat_id, *messages):
        self.messages.setdefault((license_id, chat_id), []).extend(messages)
        last = max(m['time'] for m in messages)
        chat = self.chats.get((license_id, chat_id))
        if chat and chat['lastTime'] < last:
            chat['lastTime'] = last

    def iter_chats(self, company_id, license_ids=None, since_ts=None):
        assert company_id == 71322
        for chat in sorted(self.chats.values(), key=lambda c: -c['lastTime']):
            if license_ids and chat['licenseId'] not in license_ids:
                continue
            yield dict(chat)

    def fetch_messages(self, license_id, messenger_type, chat_id, since_ts, until_ts=None, include_system=True):
        self.fetches.append((license_id, str(chat_id), int(since_ts)))
        if (license_id, str(chat_id)) in self.fail:
            raise ChatAppError('ChatApp: сбой', code='ServerError', status=500)
        rows = self.messages.get((license_id, str(chat_id)), [])
        return [dict(m) for m in sorted(rows, key=lambda m: m['time']) if m['time'] >= since_ts]

    def list_quick_response_lists(self):
        if 'lists' in self.quick_fail:
            raise ChatAppError('ChatApp: сбой', code='ServerError', status=500)
        return [dict(item) for item in self.quick_lists]

    def list_quick_responses(self, list_id):
        if list_id in self.quick_fail:
            raise ChatAppError('ChatApp: сбой', code='ServerError', status=500)
        return [dict(item) for item in self.quick_items.get(list_id, [])]

    def get_quick_response(self, list_id, response_id):
        self.quick_reads.append(response_id)
        return {'id': response_id, 'text': self.quick_texts[response_id]}


def inbound(mid, at, text='Здравствуйте', phone=PHONE_A, **extra):
    return {'id': mid, 'type': 'text', 'time': at, 'side': 'in', 'message': {'text': text},
            'fromUser': {'phone': phone, 'name': 'Водитель'}, **extra}


def employee_reply(mid, at, employee=501, status='viewed', text='Добрый день, смотрю'):
    return {'id': mid, 'type': 'text', 'time': at, 'side': 'out', 'message': {'text': text},
            'fromApp': {'id': 'webchat', 'sender': 'employee'}, 'created': {'id': employee}, 'status': status}


def own_send(mid, at, tracking=None, status='sent', text='Ответ из iCORE'):
    app = {'id': OWN_APP, 'sender': 'employee'}
    if tracking:
        app['tracking'] = tracking
    return {'id': mid, 'type': 'text', 'time': at, 'side': 'out', 'message': {'text': text},
            'fromApp': app, 'created': {'id': 999}, 'status': status}


@pytest.fixture
def pg(monkeypatch):
    import psycopg2
    schema = 't_tez_chats_' + uuid.uuid4().hex
    conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres',
                            connect_timeout=3)
    cursor = conn.cursor()
    cursor.execute('CREATE SCHEMA ' + schema)
    cursor.execute('SET search_path TO ' + schema)
    cursor.execute("SET statement_timeout TO '10s'")
    conn.commit()
    cursor.execute(DDL)
    init_schema(cursor)
    store.init_schema(cursor)
    conn.commit()

    class Db(_database_class()):
        @contextmanager
        def _get_cursor(self):
            cur = conn.cursor()
            try:
                yield cur
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                cur.close()

    # Справочник имён и признак «схема готова» — на процесс; у каждого теста своя схема.
    monkeypatch.setattr(sync, 'names', sync._Names())
    monkeypatch.setattr(sync, '_schema_ready', False)
    monkeypatch.setattr(sync, 'FETCH_PAUSE_SECONDS', 0)
    db = Db()
    fake = FakeChatApp()
    src = sync.Source(db, environ=ENV, client=fake)
    try:
        yield conn, cursor, db, fake, src
    finally:
        conn.rollback()
        cursor.execute('DROP SCHEMA ' + schema + ' CASCADE')
        conn.commit()
        conn.close()


def now_ts():
    return int(datetime.now(timezone.utc).timestamp())


def run(db, src, **kwargs):
    with db._get_cursor() as cursor:
        marks = store.get_marks(cursor)
    return sync._run(db, src, marks, environ={}, now=datetime.now(timezone.utc), sleep=lambda _s: None, **kwargs)


def rows(cursor, sql, params=()):
    cursor.execute(sql, params)
    result = cursor.fetchall()
    cursor.connection.commit()
    return result


def unread(cursor, channel, chat):
    found = rows(cursor, "SELECT unread_count, last_inbound_id FROM wazzup_chat_read_state "
                         "WHERE account = 'tez' AND channel_id = %s AND chat_id = %s", (channel, chat))
    return found[0] if found else None


def marks(cursor):
    found = rows(cursor, 'SELECT name, value FROM tez_chats_state WHERE name <> %s', (store.LEASE_NAME,))
    return dict(found)


def history(fake, t):
    """Два чата истории, группа, Telegram и чат старше окна архива."""
    fake.add_chat(TECH, PHONE_A, t - 600)
    fake.add(TECH, PHONE_A,
             inbound('m-a1', t - 900),
             {'id': 'm-a2', 'type': 'system', 'time': t - 890, 'side': 'out', 'message': {'text': 'Назначен'}},
             employee_reply('m-a3', t - 800),
             inbound('m-a4', t - 600, text='', message={'file': {
                 'link': 'https://cdn-eu-central-2.chatapp.online/x/photo.jpg', 'name': 'фото 1.jpg',
                 'contentType': 'image/jpeg'}}, type='image'))
    fake.add_chat(SALES, PHONE_B, t - 300)
    fake.add(SALES, PHONE_B, inbound('m-b1', t - 300, text='Где заказ?', phone=PHONE_B))
    fake.add_chat(TECH, '120363000000000000@g.us', t - 200, kind='group')
    fake.add_chat(TELEGRAM, '5550001', t - 100, messenger='telegram')
    fake.add_chat(TECH, PHONE_C, t - 50 * 86400)
    fake.add(TECH, PHONE_C, inbound('m-c1', t - 50 * 86400, phone=PHONE_C))


# ─── сторож ──────────────────────────────────────────────────────────────────

def test_first_run_loads_history_into_tez_archive(pg):
    conn, cursor, db, fake, src = pg
    t = now_ts()
    history(fake, t)
    summary = run(db, src)
    assert summary == {'chats': 2, 'fetched': 2, 'messages': 4, 'statuses': 0, 'failed': 0, 'left': 0,
                       'backfill': True}
    # Группа, Telegram и чат старше окна истории не читаются вовсе.
    assert sorted((lic, chat) for lic, chat, _ in fake.fetches) == [(SALES, PHONE_B), (TECH, PHONE_A)]
    found = {r[0]: r[1:] for r in rows(cursor, """
        SELECT message_id, account, channel_id, chat_id, chat_type, is_echo, type, status, author_id,
               author_name, sent_from_app, content_uri
          FROM wazzup_messages""")}
    assert set(found) == {'m-a1', 'm-a3', 'm-a4', 'm-b1'}
    assert found['m-a1'][:7] == ('tez', TECH_CHANNEL, PHONE_A, 'whatsapp', False, 'text', 'inbound')
    # Ответ из окна ChatApp — сотрудник ChatApp под именем нашего человека.
    assert found['m-a3'][4:10] == (True, 'text', 'read', 'ca:501', 'Анна Оператор', True)
    assert found['m-a4'][5] == 'image'
    assert found['m-a4'][10].endswith('#filename=%D1%84%D0%BE%D1%82%D0%BE%201.jpg')
    chats = {r[0]: r[1:] for r in rows(cursor, """
        SELECT chat_id, account, channel_id, contact_name, contact_phone, inbound_count, outbound_count,
               last_message_text
          FROM wazzup_chats""")}
    assert chats[PHONE_A] == ('tez', TECH_CHANNEL, 'Водитель', PHONE_A, 2, 1, '[image]')
    assert chats[PHONE_B][:2] == ('tez', SALES_CHANNEL)
    # Ответ сотрудника закрыл первое входящее; фото после него ждёт ответа.
    assert unread(cursor, TECH_CHANNEL, PHONE_A) == (1, 'm-a4')
    assert unread(cursor, SALES_CHANNEL, PHONE_B) == (1, 'm-b1')
    # Авторы «Чатов Тез» привязаны по справочнику сотрудников ChatApp.
    assert rows(cursor, "SELECT author_id, user_id, is_bot, account FROM wazzup_operator_map ORDER BY 1") == [
        ('ca:501', ANNA, False, 'tez'), ('ca:502', None, True, 'tez')]
    assert marks(cursor) == {'backfill_done': '1', 'chats_since': str(t - 300)}
    assert dict(((c, k), v) for c, k, v in rows(cursor, 'SELECT channel_id, chat_id, last_time FROM tez_chats_read')) == {
        (TECH_CHANNEL, PHONE_A): t - 600, (SALES_CHANNEL, PHONE_B): t - 300}


def test_next_runs_read_only_changed_chats_from_the_archive_tail(pg):
    conn, cursor, db, fake, src = pg
    t = now_ts()
    history(fake, t)
    run(db, src)
    fake.fetches.clear()
    summary = run(db, src)
    assert summary['fetched'] == 0 and fake.fetches == [] and 'backfill' not in summary
    fake.add(SALES, PHONE_B, employee_reply('m-b2', t - 60, status='delivered'))
    summary = run(db, src)
    assert summary['fetched'] == 1 and summary['messages'] >= 1
    # Дочитывается с последнего сообщения архива с запасом OVERLAP_SECONDS, не с начала истории.
    assert fake.fetches == [(SALES, PHONE_B, t - 300 - sync.OVERLAP_SECONDS)]
    assert unread(cursor, SALES_CHANNEL, PHONE_B) == (0, 'm-b1')
    assert marks(cursor)['chats_since'] == str(t - 60)


def test_history_is_loaded_in_slices_and_marks_wait_for_the_last_one(pg, monkeypatch):
    conn, cursor, db, fake, src = pg
    t = now_ts()
    history(fake, t)
    monkeypatch.setattr(sync, 'MAX_FETCH_PER_RUN', 1)
    first = run(db, src)
    assert (first['fetched'], first['left']) == (1, 1)
    # Свежий чат первым; отметки сторожа не двигаются, пока история не прочитана целиком.
    assert [lic for lic, _chat, _s in fake.fetches] == [SALES]
    assert marks(cursor) == {}
    second = run(db, src)
    assert (second['fetched'], second['left'], second.get('backfill')) == (1, 0, True)
    assert [lic for lic, _chat, _s in fake.fetches] == [SALES, TECH]
    assert marks(cursor)['backfill_done'] == '1'


def test_failed_chat_keeps_the_mark_and_is_read_next_time(pg):
    conn, cursor, db, fake, src = pg
    t = now_ts()
    history(fake, t)
    fake.fail.add((TECH, PHONE_A))
    summary = run(db, src)
    assert (summary['fetched'], summary['failed']) == (1, 1)
    assert marks(cursor) == {}
    fake.fail.clear()
    fake.fetches.clear()
    summary = run(db, src)
    assert summary['fetched'] == 1 and [chat for _lic, chat, _s in fake.fetches] == [PHONE_A]
    assert marks(cursor)['backfill_done'] == '1'


def test_first_read_loads_whole_history_after_webhook_and_keeps_only_fresh_waiting(pg):
    conn, cursor, db, fake, src = pg
    t = now_ts()
    day = 86400
    fake.add_chat(TECH, PHONE_A, t - 600)
    fake.add(TECH, PHONE_A,
             inbound('old-in', t - 3 * day),
             employee_reply('old-reply', t - 3 * day + 60),
             inbound('stale-in', t - 2 * day, text='Алло?'),
             inbound('fresh-in', t - 600, text='Не приходят заказы'))
    src.licenses()
    # Вебхук подключили раньше, чем сторож дошёл до чата: в архиве только свежее сообщение.
    fresh = {**fake.messages[(TECH, PHONE_A)][-1], 'chat': {'id': PHONE_A, 'name': 'Водитель', 'phone': PHONE_A}}
    sync.handle_event(db, event('message', TECH, fresh), src)
    assert unread(cursor, TECH_CHANNEL, PHONE_A) == (1, 'fresh-in')
    summary = run(db, src)
    assert summary['fetched'] == 1
    # Чат без отметки читается за всё окно истории, а не с последнего сообщения архива.
    assert fake.fetches[0][2] <= t - 44 * day
    assert {r[0] for r in rows(cursor, 'SELECT message_id FROM wazzup_messages')} == {
        'old-in', 'old-reply', 'stale-in', 'fresh-in'}
    # Позавчерашнее «Алло?» без ответа — история, «ждут ответа» оно не раздувает; ждёт свежее.
    assert unread(cursor, TECH_CHANNEL, PHONE_A) == (1, 'fresh-in')
    assert rows(cursor, "SELECT message_id FROM wazzup_unanswered_messages WHERE account = 'tez'") == [('fresh-in',)]
    # Дальше — обычный счётчик: новое входящее ждёт, даже если чат давно прочитан.
    fake.add(TECH, PHONE_A, inbound('next-in', t - 30, text='Ау'))
    run(db, src)
    assert unread(cursor, TECH_CHANNEL, PHONE_A) == (2, 'next-in')


def test_chat_with_a_send_in_flight_waits_for_the_next_run(pg):
    conn, cursor, db, fake, src = pg
    t = now_ts()
    history(fake, t)
    run(db, src)
    request_id = str(uuid.uuid4())
    rows(cursor, """INSERT INTO wazzup_pilot_outbox (request_id, account, channel_id, chat_id, chat_type, text, user_id)
                    VALUES (%s, 'tez', %s, %s, 'whatsapp', 'Ответ', %s) RETURNING request_id""",
         (request_id, TECH_CHANNEL, PHONE_A, ANNA))
    fake.add(TECH, PHONE_A, own_send('wamid.OUT1', t - 5))
    fake.fetches.clear()
    summary = run(db, src)
    # История эхо без метки tracking легла бы ничьим: чат ждёт, пока ChatApp ответит на отправку.
    assert (summary['fetched'], summary['left']) == (0, 1) and fake.fetches == []
    rows(cursor, "UPDATE wazzup_pilot_outbox SET state = 'sent', message_id = 'wamid.OUT1' "
                 "WHERE request_id = %s RETURNING 1", (request_id,))
    summary = run(db, src)
    assert summary['fetched'] == 1


def test_open_outbound_gets_its_delivery_status_without_a_new_message(pg):
    conn, cursor, db, fake, src = pg
    t = now_ts()
    history(fake, t)
    fake.add(SALES, PHONE_B, employee_reply('m-b2', t - 120, status='sent'))
    run(db, src)
    assert rows(cursor, "SELECT status FROM wazzup_messages WHERE message_id = 'm-b2'") == [('sent',)]
    # ChatApp поменял статус сообщения, а не время чата: сторож перечитывает такой чат сам.
    fake.messages[(SALES, PHONE_B)][-1]['status'] = 'viewed'
    fake.fetches.clear()
    summary = run(db, src)
    assert summary['statuses'] == 1 and [chat for _lic, chat, _s in fake.fetches] == [PHONE_B]
    assert rows(cursor, "SELECT status FROM wazzup_messages WHERE message_id = 'm-b2'") == [('read',)]


def test_run_once_takes_a_lease_and_releases_it(pg, monkeypatch):
    conn, cursor, db, fake, src = pg
    monkeypatch.setattr(sync, 'is_configured', lambda environ=None: True)
    history(fake, now_ts())
    with db._get_cursor() as cur:
        assert store.take_lease(cur, 'other-process', 300)
    assert sync.run_once(db, src=src, sleep=lambda _s: None) == {'skipped': 'leased'}
    assert fake.fetches == []
    with db._get_cursor() as cur:
        store.release_lease(cur, 'other-process')
    summary = sync.run_once(db, src=src, sleep=lambda _s: None)
    assert summary['fetched'] == 2 and summary['backfill'] is True
    assert summary['quick'] == {'responses': 0, 'changed': 0, 'complete': True}
    assert 'quick' not in sync.run_once(db, src=src, sleep=lambda _s: None), 'быстрые ответы — раз в 5 минут'
    assert rows(cursor, 'SELECT leased_until FROM tez_chats_state WHERE name = %s', (store.LEASE_NAME,)) == [(None,)]


# ─── вебхук ──────────────────────────────────────────────────────────────────

def event(kind, license_id, *data, messenger='caWhatsApp'):
    return {'data': list(data), 'meta': {'type': kind, 'licenseId': license_id, 'messengerType': messenger}}


def test_webhook_message_echo_status_and_destroy(pg):
    conn, cursor, db, fake, src = pg
    t = now_ts()
    src.licenses()
    chat = {'id': PHONE_B, 'name': 'Водитель Два', 'phone': '+' + PHONE_B}
    assert sync.handle_event(db, event('message', SALES, {**inbound('w-in1', t - 30, phone=PHONE_B), 'chat': chat}),
                             src) == {'messages': 1, 'settled': 0}
    assert unread(cursor, SALES_CHANNEL, PHONE_B) == (1, 'w-in1')
    assert rows(cursor, "SELECT contact_name, contact_phone, account FROM wazzup_chats WHERE chat_id = %s",
                (PHONE_B,)) == [('Водитель Два', PHONE_B, 'tez')]

    # Отправка из iCORE: эхо приходит раньше ответа ChatApp на POST (outbox ещё «в пути»).
    request_id = str(uuid.uuid4())
    rows(cursor, """INSERT INTO wazzup_pilot_outbox
                        (request_id, account, channel_id, chat_id, chat_type, text, user_id, author_name, author_id)
                    VALUES (%s, 'tez', %s, %s, 'whatsapp', 'Ответ из iCORE', %s, 'Анна Оператор', 'icore:30')
                    RETURNING 1""", (request_id, SALES_CHANNEL, PHONE_B, ANNA))
    echo = {**own_send('wamid.OUT1', t - 10, tracking=f'icore:{request_id}'), 'chat': chat}
    assert sync.handle_event(db, event('message', SALES, echo), src) == {'messages': 1, 'settled': 1}
    assert rows(cursor, "SELECT state, message_id FROM wazzup_pilot_outbox WHERE request_id = %s",
                (request_id,)) == [('sent', 'wamid.OUT1')]
    # Автор — оператор iCORE, и «ждут ответа» закрыто сразу при вставке эха.
    assert rows(cursor, "SELECT author_id, author_name FROM wazzup_messages WHERE message_id = 'wamid.OUT1'") == [
        ('icore:30', 'Анна Оператор')]
    assert unread(cursor, SALES_CHANNEL, PHONE_B) == (0, 'w-in1')
    # Ответ ChatApp на POST дошёл позже — та же строка outbox, без конфликта.
    rows(cursor, "UPDATE wazzup_pilot_outbox SET state = 'sent', message_id = 'wamid.OUT1' "
                 "WHERE request_id = %s RETURNING 1", (request_id,))

    status = event('messageStatus', SALES, {'id': 'wamid.OUT1', 'type': 'viewed', 'time': t})
    assert sync.handle_event(db, status, src) == {'statuses': 1}
    assert rows(cursor, "SELECT status FROM wazzup_messages WHERE message_id = 'wamid.OUT1'") == [('read',)]

    assert sync.handle_event(db, event('messageDestroy', SALES, {'id': 'w-in1'}), src) == {'deleted': 1}
    assert rows(cursor, "SELECT is_deleted FROM wazzup_messages WHERE message_id = 'w-in1'") == [(True,)]
    assert rows(cursor, "SELECT messages_count, inbound_count FROM wazzup_chats WHERE chat_id = %s",
                (PHONE_B,)) == [(1, 0)]

    # Чужая линия и не WhatsApp в архив не попадают.
    assert sync.handle_event(db, event('message', 99999, inbound('x1', t)), src) == {'ignored': 'foreign_license'}
    assert sync.handle_event(db, event('message', TELEGRAM, inbound('x2', t), messenger='telegram'),
                             src) == {'ignored': 'messenger'}
    assert rows(cursor, "SELECT count(*) FROM wazzup_messages WHERE message_id IN ('x1', 'x2')") == [(0,)]


def test_webhook_secret_is_created_once(pg):
    conn, cursor, db, fake, src = pg
    with db._get_cursor() as cur:
        assert store.webhook_secret(cur) is None
        first = store.webhook_secret(cur, create=True)
        assert len(first) >= 24 and store.webhook_secret(cur, create=True) == first
        # Смена секрета (переподключение с rotate): новый, и действует уже он.
        second = store.rotate_webhook_secret(cur)
        assert second != first and len(second) >= 24 and store.webhook_secret(cur) == second


# ─── ночной сбор ChatApp ─────────────────────────────────────────────────────

def test_nightly_rows_of_icore_sends_become_operator_replies(pg):
    conn, cursor, db, fake, src = pg
    for request_id, user_id, message_id in ((uuid.uuid4(), ANNA, 'wamid.A'), (uuid.uuid4(), BORIS, 'wamid.B')):
        rows(cursor, """INSERT INTO wazzup_pilot_outbox (request_id, account, channel_id, chat_id, chat_type, text,
                                                         user_id, state, message_id)
                        VALUES (%s, 'tez', %s, %s, 'whatsapp', 'Ответ', %s, 'sent', %s) RETURNING 1""",
             (str(request_id), TECH_CHANNEL, PHONE_A, user_id, message_id))
    nightly = [
        {'message_id': 'wamid.A', 'side': 'out', 'app_id': OWN_APP, 'employee_id': 999, 'app_sender': 'system'},
        {'message_id': 'wamid.B', 'side': 'out', 'app_id': OWN_APP, 'employee_id': 999, 'app_sender': 'system'},
        # Шаблон автообзвона — тоже наше приложение, но не из «Чатов Тез»: не трогается.
        {'message_id': 'wamid.T', 'side': 'out', 'app_id': OWN_APP, 'employee_id': 999, 'app_sender': 'system'},
        {'message_id': 'wamid.I', 'side': 'in', 'app_id': None, 'employee_id': None, 'app_sender': None},
    ]
    with db._get_cursor() as cur:
        assert attribution.attribute_icore_sends(cur, nightly, OWN_APP) == 2
    assert nightly[0] == {'message_id': 'wamid.A', 'side': 'out', 'app_id': 'webchat', 'employee_id': 501,
                          'app_sender': 'employee'}
    # Бориса в ChatApp нет — двойник с отрицательным id, привязанный к нему.
    assert nightly[1]['employee_id'] == -BORIS and nightly[1]['app_id'] == 'webchat'
    assert nightly[2]['app_id'] == OWN_APP and nightly[3]['app_id'] is None
    assert rows(cursor, 'SELECT employee_name, role_name, user_id, is_bot FROM chatapp_operator_map '
                        'WHERE employee_id = %s', (-BORIS,)) == [('Борис Оператор', 'iCORE', BORIS, False)]
    # Повторный сбор не плодит двойников.
    again = [dict(nightly[1], app_id=OWN_APP)]
    with db._get_cursor() as cur:
        assert attribution.attribute_icore_sends(cur, again, OWN_APP) == 1
    assert rows(cursor, 'SELECT count(*) FROM chatapp_operator_map') == [(3,)]


# ─── быстрые ответы ChatApp ──────────────────────────────────────────────────

def quick_setup(fake):
    fake.quick_lists = [{'id': 13770, 'name': 'Регистрация'}, {'id': 13772, 'name': 'Пополнение баланса'}]
    fake.quick_items = {13770: [{'id': 101555, 'name': 'Рег через Tez Driver', 'updatedAt': 100, 'sort': 1},
                                {'id': 101556, 'name': 'Рег через чат', 'updatedAt': 100, 'sort': 2}],
                        13772: [{'id': 101557, 'name': 'Способы пополнения', 'updatedAt': 200, 'sort': 1}]}
    fake.quick_texts = {101555: 'Скачайте **Tez Driver**', 101556: 'Пришлите документы', 101557: 'Kaspi или карта'}


def nap(_seconds):
    return None


def test_quick_responses_copy_follows_chatapp(pg):
    conn, cursor, db, fake, src = pg
    quick_setup(fake)
    assert quick_responses.refresh(db, fake, sleep=nap) == {'responses': 3, 'changed': 3, 'complete': True}
    fake.quick_reads.clear()
    assert quick_responses.refresh(db, fake, sleep=nap) == {'responses': 3, 'changed': 0, 'complete': True}
    assert fake.quick_reads == [], 'неизменённые ответы не перечитываются'
    # В ChatApp поправили текст, удалили ответ и переименовали раздел.
    fake.quick_texts[101556] = 'Пришлите **документы**'
    fake.quick_items[13770][1]['updatedAt'] = 150
    fake.quick_items[13772] = []
    fake.quick_lists[0]['name'] = 'Регистрация водителей'
    assert quick_responses.refresh(db, fake, sleep=nap) == {'responses': 2, 'changed': 3, 'complete': True}
    assert fake.quick_reads == [101556]
    with db._get_cursor() as cur:
        items = quick_responses.items(cur)
    assert [(i['group'], i['title'], i['text']) for i in items] == [
        ('Регистрация водителей', 'Рег через Tez Driver', 'Скачайте *Tez Driver*'),
        ('Регистрация водителей', 'Рег через чат', 'Пришлите *документы*')]
    # Раздел не прочитался — его ответы из копии не уходят.
    fake.quick_fail.add(13770)
    assert quick_responses.refresh(db, fake, sleep=nap) == {'responses': 0, 'changed': 0, 'complete': False}
    assert rows(cursor, 'SELECT count(*) FROM tez_quick_responses') == [(2,)]


def test_quick_responses_are_refreshed_once_in_five_minutes(pg, caplog):
    conn, cursor, db, fake, src = pg
    quick_setup(fake)
    start = datetime.now(timezone.utc)

    def at(seconds):
        with db._get_cursor() as cur:
            current = store.get_marks(cur)
        return sync.refresh_quick_responses(db, src, current, start + timedelta(seconds=seconds), sleep=nap)

    assert at(0) == {'responses': 3, 'changed': 3, 'complete': True}
    assert at(60) is None
    fake.quick_fail.add('lists')
    with caplog.at_level(logging.WARNING, logger='tez_chats.sync'):
        assert at(quick_responses.REFRESH_SECONDS) == {'failed': True}
    assert 'быстрые ответы ChatApp не обновлены (ChatAppError: ServerError)' in caplog.text
    assert rows(cursor, 'SELECT count(*) FROM tez_quick_responses') == [(3,)], 'сбой ChatApp копию не трогает'
    assert at(quick_responses.REFRESH_SECONDS + 60) is None, 'следующая попытка — через тот же срок'
