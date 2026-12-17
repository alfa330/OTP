# -*- coding: utf-8 -*-
"""Раздел «АТС» на настоящем SQL: PBX_TEST_PORT — порт локального Postgres (пользователь postgres,
вход без пароля). Своя база со случайным именем, в конце удаляется; номера выдуманы.

    PBX_TEST_PORT=55446 python -m pytest tests/test_pbx_postgres.py

Что закреплено:
  * строка звонка переписывается и получает новую ревизию, только если что-то изменилось:
    повтор той же пачки (полный снимок раз в минуту) ничего не трогает;
  * законченный звонок не оживает от старой пачки, пришедшей после обрыва;
  * снимок закрывает звонки, которых в нём нет, — с новой ревизией, чтобы зрители узнали;
  * лента «новее моей ревизии» — по порядку; отметка коннектора возвращает прежнее
    «станция видна», а пульс канала команд это состояние не затирает;
  * слушатель реалтайма: NOTIFY после коммита → звонки в памяти процесса и событие потокам;
    команда будит канал коннектора; «board» и «conn» доходят как есть.
"""
import json
import os
import sys
import threading
import time
import uuid
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

PORT = os.environ.get('PBX_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (PBX_TEST_PORT)')

if PORT:
    import psycopg2

    from pbx import queries, realtime, schema


def _connect(dbname):
    return psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname=dbname)


@pytest.fixture(scope='module')
def dbname():
    name = 'pbx_test_%s' % uuid.uuid4().hex[:10]
    admin = _connect('postgres')
    admin.autocommit = True
    admin.cursor().execute('CREATE DATABASE %s' % name)
    conn = _connect(name)
    with conn, conn.cursor() as cursor:
        cursor.execute("""
            CREATE TABLE users (id integer PRIMARY KEY, name text, sip_number text);
            CREATE TABLE operator_profiles (user_id integer PRIMARY KEY, sip_number text);
            INSERT INTO users VALUES (1, 'Оператор', '6726'), (2, 'Без номера', '');
            INSERT INTO operator_profiles VALUES (2, '6727');
        """)
        schema.init_pbx_schema(cursor)
        schema.init_pbx_schema(cursor)          # идемпотентно
        assert schema.schema_is_ready(cursor)
        assert schema.queues_ready(cursor)
    conn.close()
    yield name
    admin.cursor().execute('DROP DATABASE %s WITH (FORCE)' % name)
    admin.close()


@pytest.fixture
def conn(dbname):
    connection = _connect(dbname)
    with connection, connection.cursor() as cursor:
        cursor.execute('TRUNCATE pbx_calls, pbx_commands, pbx_connector_state, pbx_queue_members, pbx_queue_log')
    yield connection
    connection.close()


def call(**over):
    base = {
        'linkedid': '1.100', 'direction': 'in', 'phone': '7015550001', 'did': '7475550033', 'queue': '3034',
        'ext': '', 'peer_ext': '', 'ringing': [], 'state': 'queued', 'started_at': '2026-10-22T12:00:00',
        'queued_at': '2026-10-22T12:00:05', 'ringing_at': '', 'answered_at': '', 'ended_at': '',
        'wait_seconds': None, 'hangup_cause': None, 'hangup_side': '', 'dial_prefix': '', 'dial_status': '',
        'channel': 'PJSIP/+77475550033_jana-1', 'agent_channel': '', 'recording_file': '', 'origin': '',
        'command_id': None, 'seq': 1,
    }
    base.update(over)
    return queries.clean_call(base)


def test_rev_moves_only_when_the_row_changes(conn):
    with conn, conn.cursor() as cursor:
        assert queries.upsert_calls(cursor, [call()]) == ['1.100']
        first = queries.call_by_linkedid(cursor, '1.100')['rev']
        # Тот же звонок полным снимком (другой seq коннектора) — ничего не изменилось.
        assert queries.upsert_calls(cursor, [call(seq=7)]) == []
        assert queries.call_by_linkedid(cursor, '1.100')['rev'] == first
        assert queries.upsert_calls(cursor, [call(state='talking', ext='6726', answered_at='2026-10-22T12:00:09',
                                                  agent_channel='PJSIP/6726-2', ringing=['6726'])]) == ['1.100']
        row = queries.call_by_linkedid(cursor, '1.100')
        assert row['rev'] > first
        assert (row['state'], row['ext'], row['ringing']) == ('talking', '6726', ['6726'])
        assert row['answered_at'] == '2026-10-22T12:00:09'


def test_ended_call_does_not_come_back_to_life(conn):
    with conn, conn.cursor() as cursor:
        queries.upsert_calls(cursor, [call(state='ended', ended_at='2026-10-22T12:01:00', hangup_cause=16)])
        rev = queries.call_by_linkedid(cursor, '1.100')['rev']
        assert queries.upsert_calls(cursor, [call(state='talking', ext='6726')]) == []
        row = queries.call_by_linkedid(cursor, '1.100')
        assert (row['state'], row['rev']) == ('ended', rev)
        # Уточнение законченного (причина отбоя дошла позже) — принимается.
        assert queries.upsert_calls(cursor, [call(state='ended', ended_at='2026-10-22T12:01:00',
                                                  hangup_cause=17)]) == ['1.100']


def test_snapshot_closes_missing_calls_with_a_new_rev(conn):
    now = datetime(2026, 10, 22, 12, 5, 0)
    with conn, conn.cursor() as cursor:
        queries.upsert_calls(cursor, [call(), call(linkedid='1.200', phone='7015550002')])
        before = queries.max_rev(cursor)
        assert queries.close_missing(cursor, ['1.100'], now=now) == 1
        gone = queries.call_by_linkedid(cursor, '1.200')
        assert gone['state'] == 'ended' and gone['ended_at'] == '2026-10-22T12:05:00'
        assert gone['rev'] > before
        assert [c['linkedid'] for c in queries.calls_since(cursor, before)] == ['1.200']
        assert [c['linkedid'] for c in queries.active_calls(cursor, now=now)] == ['1.100']


def test_calls_since_is_ordered_by_rev(conn):
    with conn, conn.cursor() as cursor:
        queries.upsert_calls(cursor, [call(linkedid='a.1'), call(linkedid='b.1')])
        queries.upsert_calls(cursor, [call(linkedid='a.1', state='ringing', ringing=['6726'])])
        revs = [(c['linkedid'], c['rev']) for c in queries.calls_since(cursor, 0)]
        assert [lid for lid, _rev in revs] == ['b.1', 'a.1']
        assert revs[0][1] < revs[1][1]


def test_connector_seen_reports_the_previous_station_state(conn):
    with conn, conn.cursor() as cursor:
        assert queries.connector_seen(cursor, version='pbx/2.0.0', ami={'connected': True, 'host': 'x'}) is None
        assert queries.connector_seen(cursor, ami={'connected': False, 'error': 'down'}) is True
        # Пульс канала команд не знает о станции — и не затирает то, что прислала пачка.
        assert queries.connector_seen(cursor, stream=True) is False
        state = queries.connector_state(cursor)
        assert state['ami_connected'] is False and state['ami_error'] == 'down'
        assert state['stream_at'] is not None
        assert state['version'] == 'pbx/2.0.0'


def test_commands_claim_and_finish(conn):
    with conn, conn.cursor() as cursor:
        first = queries.enqueue_command(cursor, 'originate', {'ext': '6726', 'dial': '3333*77015550001'}, 1)
        second = queries.enqueue_command(cursor, 'hangup', {'channel': 'PJSIP/6726-1'}, 1)
        claimed = queries.claim_commands(cursor)
        assert [c['id'] for c in claimed] == [first, second]
        assert claimed[0]['dial'] == '3333*77015550001'
        assert queries.claim_commands(cursor) == []
        assert queries.finish_command(cursor, first, 'done', 'телефон ответил', '9.9')
        assert not queries.finish_command(cursor, first, 'accepted'), 'конечный итог не откатывается'
        assert queries.command(cursor, first)['status'] == 'done'
        assert queries.user_ext(cursor, 1) == '6726'
        assert queries.user_ext(cursor, 2) == '6727'
        # Ушла в оборванный канал: подтверждения нет дольше SENT_ACK_SECONDS — протухла, повтора нет.
        cursor.execute("UPDATE pbx_commands SET sent_at = NOW() - interval '31 seconds' WHERE id = %s", (second,))
        assert queries.claim_commands(cursor) == []
        lost = queries.command(cursor, second)
        assert lost['status'] == 'expired' and 'связь оборвалась' in lost['message']


def test_listener_delivers_changes_after_commit(dbname, conn):
    hub = realtime.Hub(local_now=lambda: datetime(2026, 10, 22, 12, 0, 30))
    thread = threading.Thread(target=realtime._run_listener, args=(lambda: _connect(dbname), hub), daemon=True)
    thread.start()
    assert realtime.wait_ready(hub, timeout=10), 'слушатель не прочитал базу'
    cursor_seq = hub.current_seq()

    with conn, conn.cursor() as cursor:
        queries.upsert_calls(cursor, [call(state='talking', ext='6726', answered_at='2026-10-22T12:00:09')])
        realtime.notify(cursor, 'calls')
        # До коммита слушатель ничего не видит: NOTIFY уходит вместе с транзакцией.
        events, _ = hub.wait(cursor_seq, timeout=0.3)
        assert events == []
    events, cursor_seq = hub.wait(cursor_seq, timeout=5)
    calls = [c for e in events if e['kind'] == 'calls' for c in e['calls']]
    assert [c['linkedid'] for c in calls] == ['1.100']
    assert hub.active_calls()[0]['ext'] == '6726'

    cmd_before = hub.current_cmd_seq()
    with conn, conn.cursor() as cursor:
        realtime.notify(cursor, 'cmd')
        realtime.notify(cursor, 'board', why='status', op=42)
        realtime.notify(cursor, 'conn', seen=time.time(), ami=True, err=None, ver='pbx/2.0.0')
    deadline = time.monotonic() + 5
    board = []
    while time.monotonic() < deadline and not (board and hub.current_cmd_seq() > cmd_before):
        events, cursor_seq = hub.wait(cursor_seq, timeout=0.5)
        board += [e for e in events if e['kind'] == 'board']
    assert hub.current_cmd_seq() > cmd_before, 'команда будит канал коннектора'
    assert board == [{'kind': 'board', 'why': 'status', 'operator_id': 42}]
    view = hub.connector_view()
    assert view['online'] is True and view['version'] == 'pbx/2.0.0'

    # Две записи коммитятся не по порядку ревизий: меньшая становится видна позже большей.
    slow = _connect(dbname)
    slow_cursor = slow.cursor()
    queries.upsert_calls(slow_cursor, [call(linkedid='2.1', phone='7015550002')])     # меньшая ревизия, без коммита
    with conn, conn.cursor() as cursor:
        queries.upsert_calls(cursor, [call(linkedid='2.2', phone='7015550003')])      # большая — коммит первой
        realtime.notify(cursor, 'calls')
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and '2.2' not in {c['linkedid'] for c in hub.active_calls()}:
        hub.wait(hub.current_seq(), timeout=0.2)
    realtime.notify(slow_cursor, 'calls')
    slow.commit()
    slow.close()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and '2.1' not in {c['linkedid'] for c in hub.active_calls()}:
        hub.wait(hub.current_seq(), timeout=0.2)
    assert {'2.1', '2.2'} <= {c['linkedid'] for c in hub.active_calls()}, 'запоздавший коммит не потерян'


def test_partial_call_from_the_channel_list_does_not_erase_what_is_known(conn):
    """Коннектор перезапустился посреди разговора: звонок восстановлен из списка каналов, где нет
    ни входа в очередь, ни момента ответа, ни DID. Запись такого звонка не затирает известное."""
    with conn, conn.cursor() as cursor:
        queries.upsert_calls(cursor, [call(state='talking', ext='6726', answered_at='2026-10-22T12:00:09',
                                           queued_at='2026-10-22T12:00:05', wait_seconds=4)])
        rev = queries.call_by_linkedid(cursor, '1.100')['rev']
        restored = call(state='talking', ext='6726', did='', queue='3034', queued_at='',
                        answered_at='2026-10-22T12:05:00', started_at='2026-10-22T12:00:01', partial=True)
        assert queries.upsert_calls(cursor, [restored]) == [], 'нового в восстановленном нет'
        row = queries.call_by_linkedid(cursor, '1.100')
        assert row['answered_at'] == '2026-10-22T12:00:09', 'момент ответа — прежний, точный'
        assert row['queued_at'] == '2026-10-22T12:00:05'
        assert row['did'] == '7475550033', 'пустое из списка не затирает DID'
        assert row['wait_seconds'] == 4
        assert row['started_at'] == '2026-10-22T12:00:00', 'начало — известное'
        assert row['rev'] == rev
        # Новое в восстановленном (оператор сменился переводом) — принимается.
        assert queries.upsert_calls(cursor, [dict(restored, ext='6727')]) == ['1.100']
        assert queries.call_by_linkedid(cursor, '1.100')['ext'] == '6727'
        # А конец звонка частичный звонок передаёт как есть.
        assert queries.upsert_calls(cursor, [dict(restored, state='ended', ended_at='2026-10-22T12:06:00',
                                                  hangup_side='client')]) == ['1.100']
        row = queries.call_by_linkedid(cursor, '1.100')
        assert (row['state'], row['ended_at'], row['hangup_side']) == ('ended', '2026-10-22T12:06:00', 'client')


# ── сторож очередей ──────────────────────────────────────────────────────────

def queue_member(queue, ext, **over):
    base = {'queue': queue, 'interface': 'Local/%s@from-queue/n' % ext, 'ext': ext, 'name': ext,
            'membership': 'dynamic', 'status': 1, 'paused': False, 'paused_reason': '', 'calls_taken': 3,
            'last_call': 1796000000, 'in_call': False, 'on_station': True}
    base.update(over)
    return base


def test_queue_report_replaces_the_composition_and_keeps_first_seen(conn):
    report = {'at': '2026-12-06T16:00:00', 'members': [queue_member('3010', '6764', on_station=False, status=4),
                                                      queue_member('3010', '6739'), queue_member('3001', '6764')],
              'params': {'3010': {'strategy': 'leastrecent', 'calls': 2}}, 'directory': 419, 'directory_error': ''}
    with conn, conn.cursor() as cursor:
        assert queries.save_queue_report(cursor, report) == 3
    with conn, conn.cursor() as cursor:
        cursor.execute("SELECT first_seen_at FROM pbx_queue_members WHERE queue = '3010' AND ext = '6739'")
        first_seen = cursor.fetchone()[0]
    # Следующий отчёт: 6764 убран из обеих очередей, 6739 остался, пришёл новый 6741.
    with conn, conn.cursor() as cursor:
        assert queries.save_queue_report(cursor, {'members': [queue_member('3010', '6739', paused=True),
                                                              queue_member('3010', '6741')],
                                                  'params': {}, 'directory': 420}) == 2
        members = queries.queue_members(cursor)
        assert [(m['queue'], m['ext']) for m in members] == [('3010', '6739'), ('3010', '6741')]
        assert members[0]['paused'] is True
        assert members[0]['last_call_at'] == '2026-11-30T05:53:20', 'LastCall — секунды эпохи → местное время станции'
        cursor.execute("SELECT first_seen_at FROM pbx_queue_members WHERE queue = '3010' AND ext = '6739'")
        assert cursor.fetchone()[0] == first_seen, 'впервые замечен — не переписывается'
        state = queries.queue_state(cursor)
        assert state['directory'] == 420 and state['error'] is None and state['at']


def test_failed_queue_check_keeps_the_last_composition(conn):
    with conn, conn.cursor() as cursor:
        queries.save_queue_report(cursor, {'members': [queue_member('3010', '6739')], 'params': {}})
        queries.save_queue_report(cursor, {'at': '2026-12-06T16:01:00', 'error': 'QueueStatus: AMI не ответил'})
        assert [m['ext'] for m in queries.queue_members(cursor)] == ['6739']
        assert queries.queue_state(cursor)['error'] == 'QueueStatus: AMI не ответил'
        # Удачный отчёт снимает ошибку.
        queries.save_queue_report(cursor, {'members': [queue_member('3010', '6739')], 'params': {}})
        assert queries.queue_state(cursor)['error'] is None


def test_queue_report_rejects_garbage_rows_but_keeps_the_rest(conn):
    with conn, conn.cursor() as cursor:
        stored = queries.save_queue_report(cursor, {'members': [
            queue_member('3010', '6739'), {'queue': '30 10; DROP', 'interface': 'x'}, 'мусор',
            queue_member('3010', '6740', interface='Local/6740@from-queue/n\r\nAction: Originate'),
        ], 'params': {'3010': 'не объект'}})
        assert stored == 1
        assert [m['ext'] for m in queries.queue_members(cursor)] == ['6739']


def test_queue_events_and_guard_mode(conn):
    with conn, conn.cursor() as cursor:
        assert queries.queue_guard_mode(cursor)[0] == 'auto', 'по умолчанию — убирать'
        assert queries.add_queue_events(cursor, [
            {'action': 'removed', 'queue': '3010', 'interface': 'Local/6764@from-queue/n', 'ext': '6764',
             'name': 'Uchebnyi Operator', 'membership': 'dynamic', 'message': 'номера 6764 нет на станции — убран',
             'at': '2026-12-07T09:01:00'},
            {'action': 'manual', 'queue': '3010', 'interface': 'Local/6772@from-queue/n', 'ext': '6772', 'by': 1,
             'at': '2026-12-07T09:05:00'},
            {'action': 'выдуманное', 'queue': '3010'},
        ]) == 2
        rows = queries.queue_log(cursor, days=36500)
        assert [(r['action'], r['ext'], r['requested_by']) for r in rows] == [('manual', '6772', 1),
                                                                             ('removed', '6764', None)]
        queries.set_queue_guard_mode(cursor, 'report', 1)
        mode, by, at = queries.queue_guard_mode(cursor)
        assert (mode, by) == ('report', 1) and at
        with pytest.raises(ValueError):
            queries.set_queue_guard_mode(cursor, 'remove-everything', 1)
        assert queries.queue_member(cursor, '3010', 'Local/6764@from-queue/n') is False


# ── статусы телефонов для паузы по iCORE (сторож очередей 2.2) ───────────────

@pytest.fixture()
def icore_conn():
    name = 'pbx_icore_%s' % uuid.uuid4().hex[:10]
    admin = _connect('postgres')
    admin.autocommit = True
    admin.cursor().execute('CREATE DATABASE %s' % name)
    conn = _connect(name)
    with conn, conn.cursor() as cursor:
        cursor.execute("""
            CREATE TABLE users (id integer PRIMARY KEY, name text, sip_number text, department_id integer,
                                status text);
            CREATE TABLE departments (id integer PRIMARY KEY, code text);
            CREATE TABLE sip_department_config (department_id integer PRIMARY KEY, provider text);
            CREATE TABLE operator_status_events (id bigserial PRIMARY KEY, operator_id integer,
                                                 event_at timestamp, status_key text, client_event_id text);
            INSERT INTO departments VALUES (367, 'op'), (560, 'tez'), (1, 'szov');
            INSERT INTO sip_department_config VALUES (367, 'asterisk'), (560, 'binotel'), (999, NULL), (1, 'asterisk');
            INSERT INTO users VALUES
                (1, 'ОП, перерыв после старта', '6752', 367, 'working'),
                (2, 'ОП, готов', '6739', 367, 'working'),
                (3, 'Тез, Binotel', '925', 560, 'working'),
                (4, 'без номера', '', 367, 'working'),
                (5, 'статус старше 16 часов', '6740', 367, 'working'),
                (6, 'тот же номер, событие новее', '6739', 367, 'fired'),
                (7, 'отдел без провайдера — локальная АТС', '6800', 999, 'working'),
                (8, 'только импорт, без события телефона', '6801', 367, 'working'),
                (9, 'СЗоВ, номер станции', '1001', 1, 'working'),
                (10, 'СЗоВ, в карточке ещё логин Oktell — на станции это номер продавца', '6752', 1, 'working');
            INSERT INTO operator_status_events (operator_id, event_at, status_key, client_event_id) VALUES
                (1, '2026-12-07 00:53:01', 'готов', 'a1'), (1, '2026-12-07 00:53:04', 'Перерыв', 'a2'),
                (2, '2026-12-07 00:30:00', 'готов', 'b1'),
                (3, '2026-12-07 00:59:00', 'перерыв', 'c1'),
                (4, '2026-12-07 00:59:00', 'перерыв', 'd1'),
                (5, '2026-12-06 08:00:00', 'перерыв', 'e1'),
                (6, '2026-12-07 00:59:00', 'тренинг', 'f1'),
                (7, '2026-12-07 00:40:00', 'исход', 'g1'),
                (8, '2026-12-07 00:58:00', 'перерыв', NULL),
                (9, '2026-12-07 00:50:00', 'готов', 'h1'),
                (10, '2026-12-07 00:59:30', 'исход', 'i1'),
                (2, '2026-12-07 02:00:00', 'выключен', 'b2');
        """)
    yield conn
    conn.close()
    admin.cursor().execute('DROP DATABASE %s' % name)
    admin.close()


def test_icore_statuses_for_the_queue_guard(icore_conn):
    now = datetime(2026, 12, 7, 1, 0, 0)
    with icore_conn, icore_conn.cursor() as cursor:
        statuses = queries.icore_statuses(cursor, now=now)
    assert statuses == {
        '6752': ['перерыв', 416],      # последнее событие телефона, ключ — строчными
        '6739': ['тренинг', 60],       # один номер у двоих — самое свежее событие
        '6800': ['исход', 1200],       # отдел без провайдера — локальная АТС
        '1001': ['готов', 600],        # СЗоВ на станции (12.2026)
    }, ('Binotel, без номера, старше 16 ч, импорт без события телефона и будущее время — не в счёт; логин Oktell '
        'из карточки СЗоВ (6752) статус продавца не подменяет')


def test_inbound_queues_for_the_allow_list(icore_conn):
    """Входящие очереди ОП для сторожа «только разрешённым»: куда за 14 дней приходили входящие."""
    from datetime import date, timedelta
    today = queries.now_almaty().date()
    with icore_conn, icore_conn.cursor() as cursor:
        cursor.execute("CREATE TABLE cdr_touches (call_day date, call_type text, queue text)")
        cursor.execute("""INSERT INTO cdr_touches VALUES
            (%s, 'Входящий', '3010'), (%s, 'Входящий (не приняли)', '3034,3001'),
            (%s, 'Входящий (не дошёл до очереди)', '3041'), (%s, 'Исходящий', '3077'),
            (%s, 'Входящий', ''), (%s, 'Входящий', '7001')""",
                       (today, today, today - timedelta(days=13), today, today, today - timedelta(days=15)))
        assert queries.inbound_queues(cursor) == ['3010', '3034', '3041'],             'исходящие, пустая очередь и давние (7001 месяц назад) — не входящие очереди ОП'

