# -*- coding: utf-8 -*-
"""Связь iCORE Phone с сервером — настоящим SQL и настоящими ручками (phone_control/).

PHONE_CONTROL_TEST_PORT — порт локального Postgres: своя схема со случайным именем, в конце удаляется; ни
боевых учёток, ни импорта монолита. Запуск:

    PHONE_CONTROL_TEST_PORT=55731 python -m pytest tests/test_phone_control_postgres.py

Что сторожится (владелец 03.12.2026: «при открытии icore phone с одного устройства с других устройств просто
выкидывало», «удаленно менять статусы операторов и разлогиневать их», «Пуш но максимально безопасный вариант»):
* вход на втором компьютере вытесняет первый: тот получает тычок канала (NOTIFY в той же транзакции) и
  узнаёт об этом сверкой; его события статуса после вытеснения не пускаются, досланные до — пускаются;
* перезапуск телефона самим собой (resume) уступает рабочему компьютеру на связи — на связи и тот, кто часами
  молча держит поток, — и забирает работу у замолчавшего;
* команда руководителя — тычок её компьютеру; отдаётся телефону один раз, ответ закрывает её, просрочка и
  новый вход — отменяют;
* «на связи» — открытый поток (или недавняя сверка телефона без потока), закрытый поток — ещё 30 с;
* права: чужой отдел — 403, телефон не на связи или не обновлён — 409, статуса нет в наборе — 400;
* рубильники: связь выключена, «один компьютер» выключен, канал выключен (откат на опрос).

Люди выдуманы.
"""
import contextlib
import os
import select
import uuid
from datetime import timedelta

import pytest

PORT = os.environ.get('PHONE_CONTROL_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (PHONE_CONTROL_TEST_PORT)')

DEV_A = '{AAAAAAAA-0000-4000-8000-000000000001}'
DEV_B = '{BBBBBBBB-0000-4000-8000-000000000002}'
OP, OTHER_OP, SV, STRANGER = 11, 12, 21, 31


class _Db:
    def __init__(self, schema):
        self.schema = schema

    def connect(self):
        import psycopg2
        conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres',
                                connect_timeout=10)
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

    def rows(self, sql, params=()):
        with self._get_cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()

    def run(self, sql, params=()):
        with self._get_cursor() as cur:
            cur.execute(sql, params)


class _Listener:
    """Настоящий LISTEN icore_phone на своём соединении — что увидел бы слушатель пода realtime."""

    def __init__(self, db):
        from phone_control import live
        self.conn = db.connect()
        self.conn.autocommit = True
        with self.conn.cursor() as cur:
            cur.execute('LISTEN %s' % live.CHANNEL)

    def take(self, timeout=2.0):
        from phone_control import live
        out = []
        if select.select([self.conn], [], [], timeout)[0]:
            self.conn.poll()
            while self.conn.notifies:
                out.append(live.parse_payload(self.conn.notifies.pop(0).payload))
        return out

    def close(self):
        self.conn.close()


@pytest.fixture()
def env(monkeypatch):
    import psycopg2
    from flask import Flask, g, request

    from phone_control import routes, schema

    name = 'phone_control_%s' % uuid.uuid4().hex[:10]
    admin = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres')
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute('CREATE SCHEMA ' + name)
    db = _Db(name)
    db.run('CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, department_id integer)')
    db.run("INSERT INTO users (id, name, department_id) VALUES (11, 'Выдуманная Алия', 5), "
           "(12, 'Придуманный Ерлан', 5), (21, 'Сочинённая Дана', 5), (31, 'Небывалый Марат', 9)")
    schema._reset_for_tests()
    for key in ('ICORE_PHONE_CONTROL', 'ICORE_PHONE_SINGLE_DEVICE', 'ICORE_PHONE_STREAM', 'ICORE_PHONE_POLL_SEC',
                'ICORE_PHONE_COMMAND_TTL_SEC'):
        monkeypatch.delenv(key, raising=False)

    app = Flask(__name__)

    def require_api_key(fn):
        def wrapper(*args, **kwargs):
            g.user_id = int(request.headers.get('X-Test-User') or 0)
            g.auth_session_id = 'sess-%s' % g.user_id
            return fn(*args, **kwargs)
        wrapper.__name__ = fn.__name__
        return wrapper

    def resolve_requester():
        uid = int(getattr(g, 'user_id', 0) or 0)
        if not uid:
            return None, None, ('Unauthorized', 401)
        return uid, (uid, 'name', 'login', 'sv' if uid == SV else 'operator'), None

    # СВ отдела 5 управляет операторами отдела 5; сам себя и чужой отдел — нет.
    def can_control(requester_id, _requester, user_id):
        return requester_id == SV and user_id in (OP, OTHER_OP)

    for bp in routes.build_phone_control_blueprints(
            db=db, require_api_key=require_api_key, preflight=lambda: ('', 204),
            resolve_requester=resolve_requester, can_control=can_control, stream_available=True):
        app.register_blueprint(bp)
    client = app.test_client()
    try:
        yield {'db': db, 'client': client, 'routes': routes}
    finally:
        schema._reset_for_tests()
        with admin.cursor() as cur:
            cur.execute('DROP SCHEMA %s CASCADE' % name)
        admin.close()


def sync(env, user, device, claim=None, status='outbound', statuses=('active', 'outbound', 'break'), acks=None,
         machine=None, bye=False):
    body = {'device_id': device, 'machine': machine or ('PC-' + device[1]), 'win_user': 'op', 'version': '3.22.75',
            'status': status, 'statuses': list(statuses), 'in_call': False, 'claim': claim, 'bye': bye}
    if acks is not None:
        body['acks'] = acks
    response = env['client'].post('/api/operator/phone/sync', json=body, headers={'X-Test-User': str(user)})
    return response.status_code, response.get_json()


def command(env, user_id, kind='set_status', status='break', requester=SV):
    response = env['client'].post('/api/phone_control/commands', json={'user_id': user_id, 'kind': kind,
                                                                         'status': status},
                                  headers={'X-Test-User': str(requester)})
    return response.status_code, response.get_json()


def command_state(env, command_id, requester=SV):
    response = env['client'].get('/api/phone_control/commands/%s' % command_id, headers={'X-Test-User': str(requester)})
    return response.status_code, response.get_json()


def age_device(env, device, seconds):
    env['db'].run("UPDATE icore_phone_devices SET last_seen_at = NOW() - make_interval(secs => %s) "
                  "WHERE device_id = %s", (seconds, device))


def open_stream(env, user, device, stream_id=None):
    from phone_control import store
    stream_id = stream_id or 's-%s' % uuid.uuid4().hex[:8]
    with env['db']._get_cursor() as cur:
        return store.stream_open(cur, user, device, stream_id), stream_id


def close_stream(env, user, device, stream_id):
    from phone_control import store
    with env['db']._get_cursor() as cur:
        return store.stream_close(cur, user, device, stream_id)


def operator_device(env, user=OP):
    response = env['client'].get('/api/phone_control/operators?ids=%d' % user, headers={'X-Test-User': str(SV)})
    return response.get_json()['operators'][0]['device']


def gate(env, user, device, event_at):
    return env['routes'].device_gate(env['db'], user, device, event_at)


def almaty_now(env):
    return env['db'].rows("SELECT (NOW() AT TIME ZONE 'Asia/Almaty')")[0][0]


def test_second_computer_kicks_the_first_and_pokes_it(env):
    code, body = sync(env, OP, DEV_A, claim='open')
    assert code == 200 and body['enabled'] and 'superseded' not in body and body['poll_s'] == 60
    # Канал предлагается — путь колокола с ?client=icore-phone; опрос — только запасной.
    assert body['stream'] == {'path': '/api/notifications/stream?client=icore-phone', 'hb_s': 25, 'max_s': 600}
    listener = _Listener(env['db'])
    try:
        before_b = almaty_now(env)
        code, body = sync(env, OP, DEV_B, claim='open', machine='RM-NEW')
        assert code == 200 and 'superseded' not in body and body['replaced_devices'] == 1
        # Тычок — только вытесненному компьютеру, и пришёл после коммита.
        assert listener.take() == [(OP, frozenset({DEV_A}))]
    finally:
        listener.close()
    # Первый компьютер узнаёт об этом сверкой — и от кого, и как давно (по часам базы); канал ему больше не
    # предлагается.
    code, body = sync(env, OP, DEV_A)
    assert code == 200 and body['superseded']['machine'] == 'RM-NEW' and body['commands'] == []
    assert 0 <= body['superseded']['age_s'] < 10
    assert 'stream' not in body
    # Его события после вытеснения не пускаются, досланные из очереди события до — пускаются.
    assert gate(env, OP, DEV_A, almaty_now(env) + timedelta(seconds=1)) == (False, gate(env, OP, DEV_A, None)[1])
    assert gate(env, OP, DEV_A, before_b - timedelta(seconds=5))[0] is True
    # Новый компьютер, старый телефон без заголовка и чужой оператор — как раньше.
    assert gate(env, OP, DEV_B, almaty_now(env))[0] is True
    assert gate(env, OP, None, almaty_now(env))[0] is True
    assert gate(env, OTHER_OP, DEV_A, almaty_now(env))[0] is True
    payload = env['routes'].replaced_payload(gate(env, OP, DEV_A, None)[1])
    assert payload['error'] == 'device_replaced' and 'RM-NEW' in payload['message']


def test_reopening_on_the_first_computer_takes_work_back(env):
    sync(env, OP, DEV_A, claim='open', machine='RM-OLD')
    sync(env, OP, DEV_B, claim='open', machine='RM-NEW')
    code, body = sync(env, OP, DEV_A, claim='open', machine='RM-OLD')
    assert 'superseded' not in body and body['replaced_devices'] == 1
    code, body = sync(env, OP, DEV_B)
    assert body['superseded']['machine'] == 'RM-OLD'


def test_self_restart_yields_to_the_live_computer(env):
    sync(env, OP, DEV_B, claim='open', machine='RM-NEW')
    # Рабочий компьютер держит поток и давно не сверялся — он на связи: опроса нет, а поток открыт.
    open_stream(env, OP, DEV_B)
    age_device(env, DEV_B, 3600)
    # Забытый на старом компьютере телефон обновился и перезапустился сам: перезапуск уступает и вытесняется.
    code, body = sync(env, OP, DEV_A, claim='resume', machine='RM-OLD')
    assert body['superseded']['machine'] == 'RM-NEW' and body['replaced_devices'] == 0
    code, body = sync(env, OP, DEV_B)
    assert 'superseded' not in body


def test_self_restart_takes_work_from_a_silent_computer(env):
    sync(env, OP, DEV_B, claim='open', machine='RM-NEW')
    _opened, stream_id = open_stream(env, OP, DEV_B)
    close_stream(env, OP, DEV_B, stream_id)
    # Поток закрылся 40 с назад и не вернулся, сверок не было 4 минуты — компьютер выключили.
    env['db'].run("UPDATE icore_phone_devices SET stream_closed_at = NOW() - INTERVAL '40 seconds' "
                  "WHERE device_id = %s", (DEV_B,))
    age_device(env, DEV_B, 240)
    code, body = sync(env, OP, DEV_A, claim='resume', machine='RM-OLD')
    assert 'superseded' not in body and body['replaced_devices'] == 1


def test_online_is_the_open_stream(env):
    sync(env, OP, DEV_A, claim='open', machine='RM87')
    age_device(env, DEV_A, 3600)
    device = operator_device(env)
    assert device['online'] is False and device['live'] is False
    opened, stream_id = open_stream(env, OP, DEV_A)
    assert opened == {'known': True, 'sync': False}, 'ничего не ждёт — поток молчит'
    age_device(env, DEV_A, 3600)
    device = operator_device(env)
    assert device['online'] is True and device['live'] is True
    # Чужой поток (старый, переподключение раньше, чем сервер заметил обрыв) закрытие не отмечает.
    assert close_stream(env, OP, DEV_A, 'not-mine') == 0
    assert operator_device(env)['live'] is True
    assert close_stream(env, OP, DEV_A, stream_id) == 1
    assert operator_device(env)['online'] is True, '30 с на переподключение'
    env['db'].run("UPDATE icore_phone_devices SET stream_closed_at = NOW() - INTERVAL '40 seconds'")
    device = operator_device(env)
    assert device['online'] is False and device['live'] is False
    # Команда такому — 409, а не «отправлено» в никуда.
    assert command(env, OP)[0] == 409


def test_stream_open_asks_for_sync_only_when_needed(env):
    from phone_control import schema
    assert schema.ensure_schema(env['db'])  # ручка потока делает это до открытия
    assert open_stream(env, OP, DEV_A)[0] == {'known': False, 'sync': True}, 'незнакомый компьютер — сверка'
    sync(env, OP, DEV_A, claim='open')
    assert open_stream(env, OP, DEV_A)[0] == {'known': True, 'sync': False}
    # Команда легла, пока потока не было (переподключение, выкладка) — сверка сразу после открытия.
    command(env, OP, status='break')
    assert open_stream(env, OP, DEV_A)[0]['sync'] is True
    sync(env, OP, DEV_A)  # забрал
    assert open_stream(env, OP, DEV_A)[0]['sync'] is False
    sync(env, OP, DEV_B, claim='open')
    assert open_stream(env, OP, DEV_A)[0]['sync'] is True, 'вытесненный узнает сразу'


def test_command_pokes_its_computer_and_is_delivered_once(env):
    sync(env, OP, DEV_A, claim='open')
    listener = _Listener(env['db'])
    try:
        code, body = command(env, OP, status='break')
        assert listener.take() == [(OP, frozenset({DEV_A}))]
    finally:
        listener.close()
    assert code == 200, body
    cid = body['command']['id']
    assert body['command']['state'] == 'pending' and body['command']['label'] == 'Статус «Перерыв»'
    assert body['command']['by'] == 'Сочинённая Дана' and body['poll_s'] == 60
    code, body = sync(env, OP, DEV_A)
    assert body['commands'] == [{'id': cid, 'kind': 'set_status', 'status': 'break', 'by': 'Сочинённая Дана'}]
    assert command_state(env, cid)[1]['command']['state'] == 'delivered'
    # Вторая сверка до ответа команду не повторяет.
    assert sync(env, OP, DEV_A)[1]['commands'] == []
    sync(env, OP, DEV_A, acks=[{'id': cid, 'ok': True}])
    assert command_state(env, cid)[1]['command']['state'] == 'ok'


def test_rejected_and_expired_commands(env):
    sync(env, OP, DEV_A, claim='open')
    cid = command(env, OP, status='break')[1]['command']['id']
    sync(env, OP, DEV_A)
    sync(env, OP, DEV_A, acks=[{'id': cid, 'ok': False, 'text': 'Нет статуса в наборе'}])
    state = command_state(env, cid)[1]['command']
    assert state['state'] == 'rejected' and state['text'] == 'Нет статуса в наборе'
    cid = command(env, OP, status='outbound')[1]['command']['id']
    env['db'].run("UPDATE icore_phone_commands SET expires_at = NOW() - INTERVAL '1 second' WHERE id = %s", (cid,))
    assert sync(env, OP, DEV_A)[1]['commands'] == []
    state = command_state(env, cid)[1]['command']
    assert state['state'] == 'expired' and state['text'] == 'Телефон не вышел на связь'


def test_new_command_replaces_old_and_new_login_cancels(env):
    sync(env, OP, DEV_A, claim='open')
    first = command(env, OP, status='break')[1]['command']['id']
    second = command(env, OP, kind='logout', status=None)[1]['command']['id']
    assert command_state(env, first)[1]['command']['state'] == 'cancelled'
    # «Выйти», не дошедшее до телефона, новому входу не достаётся.
    sync(env, OP, DEV_A, claim='open')
    assert command_state(env, second)[1]['command']['state'] == 'superseded'
    assert sync(env, OP, DEV_A)[1]['commands'] == []


def test_superseded_computer_gets_no_commands(env):
    sync(env, OP, DEV_A, claim='open')
    cid = command(env, OP, status='break')[1]['command']['id']
    sync(env, OP, DEV_B, claim='open')
    # Команда была для прежнего сеанса — отменена входом на другом компьютере, и вытесненному не выдаётся.
    assert command_state(env, cid)[1]['command']['state'] == 'superseded'
    assert sync(env, OP, DEV_A)[1]['commands'] == []


def test_command_guards(env):
    # Связи не было ни разу (старый телефон или выключен).
    code, body = command(env, OP)
    assert code == 409 and 'не выходил на связь' in body['error']
    sync(env, OP, DEV_A, claim='open', statuses=('outbound', 'break'))
    # Чужой отдел и сам себе.
    assert command(env, OP, requester=STRANGER)[0] == 403
    assert command(env, SV, requester=SV)[0] == 403
    # Статуса нет в наборе оператора (удалённый КЦ без «Активного»), а «Офлайн» — можно всегда.
    code, body = command(env, OP, status='active')
    assert code == 400 and 'Активный' in body['error']
    assert command(env, OP, status='offline')[0] == 200
    # Автодозвон и мусор удалённо не ставятся.
    assert command(env, OP, status='autodial')[0] == 400
    assert command(env, OP, kind='reboot')[0] == 400
    # Телефон без потока замолчал дольше двух пауз запасного опроса.
    age_device(env, DEV_A, 200)
    code, body = command(env, OP, status='break')
    assert code == 409 and 'не на связи' in body['error']
    # Вышел из аккаунта.
    sync(env, OP, DEV_A, bye=True)
    assert command(env, OP, status='break')[0] == 409
    # Чужую команду не посмотреть.
    assert command_state(env, 1, requester=STRANGER)[0] == 404


def test_operators_list_only_controllable(env):
    sync(env, OP, DEV_A, claim='open', status='outbound', machine='RM87')
    response = env['client'].get('/api/phone_control/operators?ids=%d,%d,%d,%d' % (OP, OTHER_OP, STRANGER, SV),
                                 headers={'X-Test-User': str(SV)})
    body = response.get_json()
    assert response.status_code == 200 and body['poll_s'] == 60
    assert [item['user_id'] for item in body['operators']] == [OP, OTHER_OP]
    first = body['operators'][0]['device']
    assert first['machine'] == 'RM87' and first['online'] and first['active']
    assert first['statuses'] == ['active', 'outbound', 'break']
    # Снимок статуса последней сверки не отдаётся: он врал бы — статус руководитель видит на табло.
    assert 'status' not in first and 'in_call' not in first
    assert body['operators'][1]['device'] is None
    assert [s['code'] for s in body['statuses']] == ['active', 'outbound', 'break', 'training', 'tech_break',
                                                     'offline']
    assert env['client'].get('/api/phone_control/operators?ids=x', headers={'X-Test-User': str(SV)}).status_code == 400


def test_switches(env, monkeypatch):
    monkeypatch.setenv('ICORE_PHONE_SINGLE_DEVICE', '0')
    sync(env, OP, DEV_A, claim='open')
    code, body = sync(env, OP, DEV_B, claim='open')
    assert body['replaced_devices'] == 0
    assert 'superseded' not in sync(env, OP, DEV_A)[1]
    assert gate(env, OP, DEV_A, almaty_now(env))[0] is True
    # Канал выключен — телефоны сверяются сами раз в poll_s (откат на опрос без выпуска телефона).
    monkeypatch.setenv('ICORE_PHONE_STREAM', '0')
    monkeypatch.setenv('ICORE_PHONE_POLL_SEC', '45')
    code, body = sync(env, OP, DEV_A)
    assert 'stream' not in body and body['poll_s'] == 45
    monkeypatch.setenv('ICORE_PHONE_CONTROL', '0')
    code, body = sync(env, OP, DEV_A)
    assert code == 200 and body['enabled'] is False and body['poll_s'] == 300 and 'stream' not in body
    assert command(env, OP)[0] == 503


def test_kill_switch_keeps_claims(env, monkeypatch):
    """Разбор 03.12.2026: при ICORE_PHONE_CONTROL=0 заявки пропадали, и после включения рабочий телефон был
    «не заявлен» (без команд и вне правила одного компьютера) или «вытеснен» прошлым днём и выходил."""
    sync(env, OP, DEV_A, claim='open', machine='RM-A')
    sync(env, OP, DEV_B, claim='open', machine='RM-B')  # A вытеснен (вчера)
    monkeypatch.setenv('ICORE_PHONE_CONTROL', '0')
    # Сегодня оператор снова вошёл на A, пока рубильник выключен: никого не выкидываем, но заявку пишем.
    code, body = sync(env, OP, DEV_A, claim='open', machine='RM-A')
    assert code == 200 and body == {'status': 'success', 'enabled': False, 'poll_s': 300, 'commands': []}
    # Вытеснения нет ни у кого: B тоже не выкинут.
    assert 'superseded' not in sync(env, OP, DEV_B)[1]
    monkeypatch.setenv('ICORE_PHONE_CONTROL', '1')
    code, body = sync(env, OP, DEV_A)
    assert 'superseded' not in body, 'заявка, сделанная при выключенном рубильнике, сняла вчерашнее вытеснение'
    assert operator_device(env)['active'] is True


def test_journal_keeps_real_outcomes(env):
    """Разбор 03.12.2026: новая команда и новый вход переписывали итог уже отданных и просроченных команд."""
    sync(env, OP, DEV_A, claim='open')
    delivered = command(env, OP, status='break')[1]['command']['id']
    assert sync(env, OP, DEV_A)[1]['commands'][0]['id'] == delivered  # отдана, ответ в пути
    second = command(env, OP, status='outbound')[1]['command']['id']
    assert command_state(env, delivered)[1]['command']['state'] == 'delivered', 'отданная ждёт своего ответа'
    # Сверка с ответом на первую заодно отдаёт телефону вторую.
    code, body = sync(env, OP, DEV_A, acks=[{'id': delivered, 'ok': True}])
    assert command_state(env, delivered)[1]['command']['state'] == 'ok'
    assert [c['id'] for c in body['commands']] == [second]
    # Телефон завис, не ответив, и перезапустился уже после срока: «не подтвердил», а не «отменена входом».
    env['db'].run("UPDATE icore_phone_commands SET expires_at = NOW() - INTERVAL '1 second' WHERE id = %s",
                  (second,))
    sync(env, OP, DEV_A, claim='open')
    state = command_state(env, second)[1]['command']
    assert state['state'] == 'expired' and state['text'] == 'Телефон не подтвердил исполнение'
    # Не отданная и не просроченная команда новым входом отменяется, как раньше.
    third = command(env, OP, status='break')[1]['command']['id']
    sync(env, OP, DEV_A, claim='open')
    assert command_state(env, third)[1]['command']['state'] == 'superseded'


def test_working_computer_reasserts_after_a_rival_touched_the_line(env):
    """Разбор 03.12.2026: перезапуск, который уступил, и вытесненный, который проснулся, успевают занять общую
    линию и presence; рабочему компьютеру — тычок и reassert в его сверке (один раз)."""
    sync(env, OP, DEV_B, claim='open', machine='RM-NEW')
    open_stream(env, OP, DEV_B)
    listener = _Listener(env['db'])
    try:
        code, body = sync(env, OP, DEV_A, claim='resume', machine='RM-OLD')
        assert body['superseded']['machine'] == 'RM-NEW'
        assert listener.take() == [(OP, frozenset({DEV_B}))]
    finally:
        listener.close()
    code, body = sync(env, OP, DEV_B)
    assert body.get('reassert') is True
    assert 'reassert' not in sync(env, OP, DEV_B)[1], 'один раз'
    # Вытесненный A просыпается позже и сверяется — рабочему снова повторить (не чаще раза в минуту).
    env['db'].run("UPDATE icore_phone_devices SET reassert_at = NULL")
    sync(env, OP, DEV_A)
    assert sync(env, OP, DEV_B)[1].get('reassert') is True
    # Вытесненному reassert не положен.
    assert 'reassert' not in sync(env, OP, DEV_A)[1]


def test_reassert_waiting_through_a_reconnect_is_not_lost(env):
    """Разбор 03.12.2026: тычок «повтори регистрацию», пришедший, пока канал рабочего ПК переподключался (1–4 с
    раз в 10 минут), терялся — открытие канала его не перепроверяло."""
    sync(env, OP, DEV_B, claim='open', machine='RM-NEW')
    _opened, stream_id = open_stream(env, OP, DEV_B)
    close_stream(env, OP, DEV_B, stream_id)  # окно переподключения: ещё «на связи» по запасу 30 с
    code, body = sync(env, OP, DEV_A, claim='resume', machine='RM-OLD')
    assert body['superseded']['machine'] == 'RM-NEW', 'перезапуск уступил рабочему'
    assert open_stream(env, OP, DEV_B)[0]['sync'] is True, 'переподключённый канал сразу просит сверку'
    assert sync(env, OP, DEV_B)[1].get('reassert') is True
    assert open_stream(env, OP, DEV_B)[0]['sync'] is False, 'просьба выполнена — дальше тишина'


def test_bye_of_an_unaware_superseded_computer_asks_the_working_one_to_reassert(env):
    """Разбор 03.12.2026: компьютер, не узнавший о вытеснении (сон, сеть), выходит обычным путём — снимает общую
    регистрацию, ставит «Неактивен», выходит из FOP2 — и прощается. Рабочему — повторить своё."""
    sync(env, OP, DEV_A, claim='open', machine='RM-OLD')
    sync(env, OP, DEV_B, claim='open', machine='RM-NEW')  # A вытеснен, но не знает
    listener = _Listener(env['db'])
    try:
        sync(env, OP, DEV_A, bye=True)
        assert listener.take() == [(OP, frozenset({DEV_B}))]
    finally:
        listener.close()
    assert sync(env, OP, DEV_B)[1].get('reassert') is True


def test_after_the_switches_the_later_claim_wins_between_two_working_computers(env, monkeypatch):
    """Разбор 03.12.2026: рубильник допускает два рабочих компьютера; после включения перезапуск (resume) того, за
    которым оператор сидит, уступал забытому. Теперь из двух рабочих побеждает более поздняя заявка."""
    sync(env, OP, DEV_B, claim='open', machine='RM-B')  # вчера работал на B, телефон там так и открыт
    monkeypatch.setenv('ICORE_PHONE_CONTROL', '0')
    sync(env, OP, DEV_A, claim='open', machine='RM-A')  # сегодня вошёл на A, пока рубильник выключен
    monkeypatch.setenv('ICORE_PHONE_CONTROL', '1')
    open_stream(env, OP, DEV_B)  # забытый B на связи
    # Телефон A держал заявку до включения, и она залежалась — пришла как resume.
    code, body = sync(env, OP, DEV_A, claim='resume', machine='RM-A')
    assert code == 200 and 'superseded' not in body, 'A заявил позже — не уступает забытому B'
    assert body['replaced_devices'] == 1
    assert sync(env, OP, DEV_B)[1]['superseded']['machine'] == 'RM-A'


def test_resume_of_the_forgotten_computer_still_yields(env, monkeypatch):
    monkeypatch.setenv('ICORE_PHONE_SINGLE_DEVICE', '0')
    sync(env, OP, DEV_B, claim='open', machine='RM-B')
    sync(env, OP, DEV_A, claim='open', machine='RM-A')  # оба рабочие, A — позже
    monkeypatch.setenv('ICORE_PHONE_SINGLE_DEVICE', '1')
    open_stream(env, OP, DEV_A)
    code, body = sync(env, OP, DEV_B, claim='resume', machine='RM-B')  # обновился забытый B
    assert body['superseded']['machine'] == 'RM-A', 'забытый уступает тому, кто заявил позже'
    # И собственная заявка A не освежается перезапуском: следующий resume A по-прежнему главнее.
    code, body = sync(env, OP, DEV_A, claim='resume', machine='RM-A')
    assert 'superseded' not in body


def test_switched_off_yesterday_is_not_an_old_version(env):
    sync(env, OP, DEV_A, claim='open', machine='RM87')
    age_device(env, DEV_A, 3 * 86400)
    device = operator_device(env)
    assert device is not None and device['online'] is False and device['last_seen_s'] >= 3 * 86400


def test_bad_sync_requests(env):
    response = env['client'].post('/api/operator/phone/sync', json={'device_id': 'не guid'},
                                  headers={'X-Test-User': str(OP)})
    assert response.status_code == 400
    response = env['client'].post('/api/operator/phone/sync', json={'device_id': DEV_A})
    assert response.status_code == 401
    # Прежний путь опроса больше не отвечает: телефонов на нём нет (выпуск 3.22.74 — без связи с сервером).
    response = env['client'].post('/api/operator/phone/heartbeat', json={'device_id': DEV_A},
                                  headers={'X-Test-User': str(OP)})
    assert response.status_code == 404


def test_schema_upgrades_a_table_from_the_polling_version(env):
    """Прод (a3412bbf) и dev 03.12.2026 уже создали таблицу первой версией (опрос) — без полей канала."""
    from phone_control import schema
    sync(env, OP, DEV_A, claim='open')
    env['db'].run('ALTER TABLE icore_phone_devices DROP COLUMN stream_id, DROP COLUMN stream_at, '
                  'DROP COLUMN stream_closed_at, DROP COLUMN reassert_at')
    with env['db']._get_cursor() as cur:
        assert schema.is_complete(cur) is False
        assert schema.apply(cur) is True
    with env['db']._get_cursor() as cur:
        assert schema.is_complete(cur) is True
        assert schema.apply(cur) is False, 'на готовой схеме DDL не исполняется'
    assert open_stream(env, OP, DEV_A)[0] == {'known': True, 'sync': False}
