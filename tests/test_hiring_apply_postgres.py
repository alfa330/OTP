# -*- coding: utf-8 -*-
"""Анкета кандидата по QR (задача IC-373) на настоящем Postgres (HIRING_TEST_PORT) через Flask test client: ручки
/api/hiring/apply, приём в пул «Воронки найма», пометка «не подходит» и все слои защиты от спама (hiring/apply.py).

Правила без базы — tests/test_hiring_apply.py. Только 127.0.0.1, своя схема со случайным именем, в конце она удаляется.
Люди и номера выдуманы.

    HIRING_TEST_PORT=55432 python -m pytest tests/test_hiring_apply_postgres.py
"""

import contextlib
import hashlib
import os
import threading
import uuid
from datetime import datetime, timedelta

import pytest
from flask import Flask

from hiring import apply, queries, routes, rules, schema
from hiring.service import HiringService

PORT = os.environ.get('HIRING_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (HIRING_TEST_PORT)')

SUPER, REC1, REC2, REMOTE = 1, 10, 11, 12
ORIGIN = 'https://icorehub.kz'
SECRET = 'test-secret-' + 'x' * 32
START_UNIX = 1_796_900_000
START = datetime(2026, 12, 10, 12, 0)
FORM = {'name': 'Алия Серикова', 'phone': '+7 777 123 45 67', 'age': '19', 'languages': 'both',
        'shifts': ['morning', 'evening'], 'consent': True}

BASE_DDL = '''
    CREATE TABLE departments (id integer PRIMARY KEY, code text UNIQUE, name text NOT NULL,
                              head_user_id integer, is_active boolean NOT NULL DEFAULT TRUE);
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, role text NOT NULL,
                        status text NOT NULL DEFAULT 'working', department_id integer, phone text, telegram_id bigint);
    CREATE TABLE daily_hours (id serial PRIMARY KEY, operator_id integer NOT NULL, day date NOT NULL,
                              work_time double precision NOT NULL DEFAULT 0, auto_aggregated boolean NOT NULL DEFAULT TRUE,
                              UNIQUE (operator_id, day));
    CREATE TABLE dial_list_line_members (id bigserial PRIMARY KEY, user_id integer NOT NULL, department_id integer NOT NULL,
                                         internal_number varchar(64) NOT NULL, assigned_at timestamptz NOT NULL DEFAULT now(),
                                         released_at timestamptz);
    INSERT INTO departments (id, code, name, head_user_id) VALUES (1499, 'hr', 'HR', NULL), (1, 'szov', 'СЗоВ', NULL);
    INSERT INTO users (id, name, role, status, department_id, phone) VALUES
        (1, 'Супер Админов', 'super_admin', 'working', 1, NULL),
        (10, 'Первый Рекрутер', 'operator', 'working', 1, NULL),
        (11, 'Второй Рекрутер', 'operator', 'working', 1, NULL),
        (12, 'Удалённый Рекрутер', 'operator', 'working', 1, NULL),
        (50, 'Действующий Сотрудник', 'operator', 'working', 1, '+7 (777) 999 88 77');
'''


class _Db:
    def __init__(self, name):
        self.name = name

    def connect(self):
        import psycopg2
        conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user=os.environ.get('HIRING_TEST_USER', 'postgres'),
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


class Clock:
    """Одно время на ручку (unix) и на сервис (Алматы без пояса)."""

    def __init__(self):
        self.offset = 0.0

    def unix(self):
        return START_UNIX + self.offset

    def almaty(self):
        return START + timedelta(seconds=self.offset)

    def advance(self, seconds):
        self.offset += seconds


@pytest.fixture
def world(monkeypatch):
    # Задача полегче: перебор в тесте — питоном, а сложность проверяется отдельно (test_difficulty_follows_the_flow).
    monkeypatch.setattr(apply, 'BASE_MAXNUMBER', 500)
    name = 't_hiring_apply_' + uuid.uuid4().hex
    db = _Db(name)
    admin = db.connect()
    with admin.cursor() as cur:
        cur.execute('CREATE SCHEMA ' + name)
        cur.execute('SET search_path TO ' + name)
        cur.execute(BASE_DDL)
        schema.init_hiring_schema(cur)
        schema.init_hiring_schema(cur)   # рестарт прода: идемпотентно
        for user_id, kind in ((REC1, 'staff'), (REC2, 'staff'), (REMOTE, 'remote')):
            queries.upsert_person(cur, user_id, kind, SUPER, START)
    admin.commit()
    clock = Clock()
    service = HiringService(cursor_factory=db._get_cursor, now=clock.almaty)
    address = {'ip': '10.42.0.7'}   # как на проде: внутренний адрес шлюза
    # Потолки потока процесса здесь не мешают: тесты шлют сотни задач подряд; их проверяет test_flood_*.
    roomy = apply.FloodGuard(get=(10 ** 6, 10 ** 6), post=(10 ** 6, 10 ** 6), db_slots=64)
    app = _apply_app(service, clock, address, roomy)
    try:
        yield {'db': db, 'service': service, 'client': app.test_client(), 'clock': clock, 'address': address}
    finally:
        admin.close()
        cleanup = db.connect()
        with cleanup.cursor() as cur:
            cur.execute('DROP SCHEMA %s CASCADE' % name)
        cleanup.commit()
        cleanup.close()


def _apply_app(service, clock, address, guard):
    app = Flask('hiring-apply-test')
    app.register_blueprint(routes.build_hiring_apply_blueprint(
        service=service, secret=SECRET, is_allowed_origin=lambda origin: origin == ORIGIN,
        build_cors_preflight_response=lambda: ('', 204), clock=clock.unix, remote_addr=lambda: address['ip'],
        guard=guard))
    return app


def strict_client(world, guard):
    """Та же база и сервис, но со своими потолками потока."""
    return _apply_app(world['service'], world['clock'], world['address'], guard).test_client()


def challenge(world):
    response = world['client'].get('/api/hiring/apply')
    assert response.status_code == 200, response.get_json()
    data = response.get_json()
    assert data['open'] is True and data['min_fill'] == apply.MIN_FILL_SECONDS
    return data['challenge']


def solved(world, wait=True):
    task = challenge(world)
    for number in range(task['maxnumber'] + 1):
        if hashlib.sha256((task['salt'] + str(number)).encode()).hexdigest() == task['challenge']:
            break
    else:
        raise AssertionError('решение не найдено')
    if wait:
        world['clock'].advance(apply.MIN_FILL_SECONDS + 1)
    return {'salt': task['salt'], 'challenge': task['challenge'], 'signature': task['signature'], 'number': number}


def post(world, form=None, proof=None, origin=ORIGIN, client=None):
    body = {'form': dict(FORM) if form is None else form, 'proof': solved(world) if proof is None else proof}
    headers = {'Origin': origin} if origin else {}
    return (client or world['client']).post('/api/hiring/apply', json=body, headers=headers)


def rows(world, sql, params=()):
    with world['db']._get_cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def cards(world):
    with world['db']._get_cursor() as cur:
        cur.execute('SELECT id FROM hiring_cards ORDER BY id')
        return [queries.get_card(cur, card_id) for (card_id,) in cur.fetchall()]


def journal(world):
    return [row[0] for row in rows(world, 'SELECT outcome FROM hiring_apply_log ORDER BY id')]


def settle_cache(world):
    world['service']._apply_cache = None


# ─── Приём ────────────────────────────────────────────────────────────────────

def test_application_becomes_a_pool_card_with_answers_and_a_bell(world):
    response = post(world)
    assert response.status_code == 200 and response.get_json() == {'ok': True}
    [card] = cards(world)
    assert card['stage'] == rules.RESPONSES and card['kind'] == rules.KIND_RESPONSE and not card['recruiter_id']
    assert card['source_code'] == 'qr_form' and card['source_name'] == 'QR-анкета' and card['source_color'] == 'violet'
    assert card['full_name'] == 'Алия Серикова' and card['phone'] == '+77771234567'
    assert card['vacancy_text'] == 'Оператор контакт-центра'
    assert card['form_answers'] == {'age': 19, 'languages': 'both', 'shifts': ['morning', 'evening'], 'unfit': []}
    # «Новый отклик» в колокол всем рекрутерам — как у любого отклика в пул.
    bells = rows(world, "SELECT user_id, title FROM hiring_notifications WHERE card_id = %s ORDER BY user_id", (card['id'],))
    assert [user for user, _title in bells] == [REC1, REC2, REMOTE]
    assert all(title == 'Новый отклик: Алия Серикова' for _user, title in bells)
    stage_by = rows(world, 'SELECT by_user_name FROM hiring_card_stages WHERE card_id = %s', (card['id'],))
    assert stage_by == [(apply.ACTOR,)]
    # Журнал без номера и адреса: только отпечаток телефона, адреса шлюза нет вовсе.
    [(outcome, phone_key, client_key, card_id)] = rows(
        world, 'SELECT outcome, phone_key, client_key, card_id FROM hiring_apply_log')
    assert (outcome, client_key, card_id) == ('created', None, card['id'])
    assert phone_key == apply.phone_key(apply.Keys(SECRET), '+77771234567') and '1234567' not in phone_key


def test_unfit_candidate_lands_in_the_same_pool_with_the_mark(world):
    assert post(world, dict(FORM, age='16', languages='ru')).status_code == 200
    [card] = cards(world)
    assert card['stage'] == rules.RESPONSES
    assert card['form_answers']['unfit'] == ['age', 'no_kk']


def test_remote_recruiter_sees_the_mark_but_not_the_age(world):
    post(world, dict(FORM, age='17'))
    [card] = cards(world)
    remote = routes.public_card(card, world['service'].context(REMOTE))
    assert remote['phone'] is None and remote['form_answers'] == {
        'age': None, 'languages': 'both', 'shifts': ['morning', 'evening'], 'unfit': ['age']}
    staff = routes.public_card(card, world['service'].context(REC1))
    assert staff['form_answers']['age'] == 17


def test_replayed_challenge_changes_nothing(world):
    proof = solved(world)
    assert post(world, proof=proof).status_code == 200
    assert post(world, dict(FORM, phone='+7 701 000 00 01'), proof=proof).get_json() == {'ok': True}
    assert len(cards(world)) == 1 and journal(world) == ['created']


def test_same_phone_within_a_day_is_quiet_then_a_repeat_with_fresh_answers(world):
    post(world)
    [card] = cards(world)
    assert post(world, dict(FORM, age='20')).get_json() == {'ok': True}
    assert journal(world) == ['created', 'quiet']
    assert rows(world, 'SELECT count(*) FROM hiring_touches')[0][0] == 0
    assert cards(world)[0]['form_answers']['age'] == 19      # тихий повтор ничего не меняет
    world['clock'].advance(apply.PHONE_QUIET_HOURS * 3600)
    assert post(world, dict(FORM, age='20', languages='kk')).status_code == 200
    assert journal(world) == ['created', 'quiet', 'repeat']
    [again] = cards(world)
    assert again['id'] == card['id'] and again['form_answers'] == {
        'age': 20, 'languages': 'kk', 'shifts': ['morning', 'evening'], 'unfit': ['no_ru']}
    [(kind, body)] = rows(world, 'SELECT kind, body FROM hiring_touches')
    assert kind == rules.TOUCH_REPEAT and body == 'Повторный отклик · QR-анкета · Оператор контакт-центра'


def test_form_answers_reach_a_card_from_another_source(world):
    service = world['service']
    with world['db']._get_cursor() as cur:
        manual = queries.source_by_code(cur, 'manual')
    outcome, card = service.add_response(service.context(REC1), {'phone': '8 777 123 45 67', 'full_name': 'Алия',
                                                                 'source_id': manual['id']})
    assert outcome == 'created' and card['form_answers'] is None
    post(world)
    [again] = cards(world)
    assert again['id'] == card['id'] and again['source_code'] == 'manual'
    assert again['form_answers']['languages'] == 'both' and journal(world) == ['repeat']


def test_employee_phone_answers_the_same_and_creates_nothing(world):
    response = post(world, dict(FORM, phone='8 777 999 88 77'))
    assert response.get_json() == {'ok': True}
    assert cards(world) == [] and journal(world) == ['employee']


# ─── Боты ─────────────────────────────────────────────────────────────────────

def test_honeypot_and_instant_submit_look_accepted_but_store_nothing(world):
    trapped = post(world, dict(FORM, **{apply.HONEYPOT_FIELD: 'https://spam.example'}))
    instant = post(world, proof=solved(world, wait=False))
    assert trapped.get_json() == {'ok': True} and instant.get_json() == {'ok': True}
    assert cards(world) == [] and journal(world) == []
    assert rows(world, 'SELECT count(*) FROM hiring_apply_nonces')[0][0] == 0


def test_refusals_say_what_to_do(world):
    proof = solved(world)
    assert post(world, proof=proof, origin=None).status_code == 403
    assert post(world, proof=proof, origin='https://evil.example').status_code == 403
    bad = post(world, proof=dict(proof, number=proof['number'] + 1))
    assert bad.status_code == 400 and bad.get_json()['code'] == 'APPLY_BAD_PROOF'
    assert post(world, proof=None, form=dict(FORM), origin=ORIGIN).status_code == 200   # своё решение — принято
    old = solved(world)
    world['clock'].advance(apply.CHALLENGE_TTL + 1)
    expired = post(world, proof=old)
    assert expired.status_code == 409 and expired.get_json()['code'] == 'APPLY_EXPIRED'
    raw = world['client'].post('/api/hiring/apply', data='form=1', headers={'Origin': ORIGIN})
    assert raw.status_code == 400 and raw.get_json()['code'] == 'APPLY_BAD_REQUEST'
    huge = world['client'].post('/api/hiring/apply', json={'form': {'name': 'А' * 9000}}, headers={'Origin': ORIGIN})
    assert huge.status_code == 413
    # Без длины тела (передача частями) — отказ до чтения: страница длину шлёт всегда.
    chunked = world['client'].post('/api/hiring/apply', data=b'{}', content_type='application/json',
                                   headers={'Origin': ORIGIN, 'Transfer-Encoding': 'chunked'})
    assert chunked.status_code == 413
    # Вложенность глубже стека разбора JSON — отказ, а не ошибка сервера.
    deep = world['client'].post('/api/hiring/apply', data='[' * 4000 + ']' * 4000, content_type='application/json',
                                headers={'Origin': ORIGIN})
    assert deep.status_code == 400 and deep.get_json()['code'] == 'APPLY_BAD_REQUEST'


def test_invalid_answers_keep_the_challenge_for_the_corrected_form(world):
    proof = solved(world)
    response = post(world, dict(FORM, phone='+7 916 123 45 67', shifts=[]), proof=proof)
    assert response.status_code == 400
    assert response.get_json()['fields'] == {'phone': apply.ERRORS['phone'], 'shifts': apply.ERRORS['shifts']}
    assert rows(world, 'SELECT count(*) FROM hiring_apply_nonces')[0][0] == 0
    assert post(world, proof=proof).get_json() == {'ok': True} and len(cards(world)) == 1


# ─── Потолки и сложность ──────────────────────────────────────────────────────

def _fill_journal(world, count, minutes_ago=5, client=None, outcome='created'):
    with world['db']._get_cursor() as cur:
        for index in range(count):
            apply.journal(cur, world['clock'].almaty() - timedelta(minutes=minutes_ago), outcome,
                          'filled%026d' % index, client, None)


def test_hourly_cap_turns_new_applications_away(world):
    _fill_journal(world, apply.HOURLY_CAP - 1, minutes_ago=50)
    assert post(world).status_code == 200
    nonces = rows(world, 'SELECT count(*) FROM hiring_apply_nonces')[0][0]
    proof = solved(world)
    busy = post(world, dict(FORM, phone='+7 701 000 00 02'), proof=proof)
    assert busy.status_code == 429 and busy.get_json()['code'] == 'APPLY_BUSY'
    assert busy.headers['Retry-After'] == '600'
    # На потолке база не пишет ничего: ни карточки, ни журнала, ни отметки задачи.
    assert len(cards(world)) == 1 and len(journal(world)) == apply.HOURLY_CAP
    assert rows(world, 'SELECT count(*) FROM hiring_apply_nonces')[0][0] == nonces
    world['clock'].advance(15 * 60)       # заполненный час уходит — приём снова открыт, то же решение годно
    assert post(world, dict(FORM, phone='+7 701 000 00 02'), proof=proof).status_code == 200
    assert len(cards(world)) == 2


def test_quiet_repeats_and_employee_phones_do_not_spend_the_cap(world):
    # Тихие повторы и телефоны сотрудников в воронку ничего не кладут — бот не закроет ими анкету людям.
    _fill_journal(world, apply.HOURLY_CAP, outcome='quiet')
    _fill_journal(world, apply.HOURLY_CAP, outcome='employee')
    assert post(world).status_code == 200 and len(cards(world)) == 1


def test_client_cap_counts_only_a_public_address(world):
    world['address']['ip'] = '95.56.12.4'
    client = apply.client_key(apply.Keys(SECRET), '95.56.12.4')
    _fill_journal(world, apply.CLIENT_CAP, client=client)
    assert post(world).status_code == 429
    world['address']['ip'] = '95.56.12.5'
    assert post(world).status_code == 200
    # Внутренний адрес шлюза общий у всех — по нему потолка нет.
    world['address']['ip'] = '10.42.0.7'
    _fill_journal(world, apply.CLIENT_CAP)
    assert post(world, dict(FORM, phone='+7 701 000 00 04')).status_code == 200


def test_difficulty_follows_the_flow(world):
    assert challenge(world)['maxnumber'] == apply.BASE_MAXNUMBER
    _fill_journal(world, 25)
    # Состояние кэшируется на apply.STATE_CACHE_SECONDS: поток запросов задач базу не трогает.
    assert challenge(world)['maxnumber'] == apply.BASE_MAXNUMBER
    settle_cache(world)
    assert challenge(world)['maxnumber'] == apply.BASE_MAXNUMBER * 2
    _fill_journal(world, 200)
    settle_cache(world)
    assert challenge(world)['maxnumber'] == apply.BASE_MAXNUMBER * 32


class Ticks:
    """Монотонные секунды для потолков потока."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_flood_of_challenge_requests_is_turned_away_before_anything_else(world):
    ticks = Ticks()
    client = strict_client(world, apply.FloodGuard(get=(1, 2), clock=ticks))
    assert [client.get('/api/hiring/apply').status_code for _ in range(3)] == [200, 200, 429]
    busy = client.get('/api/hiring/apply')
    assert busy.get_json()['code'] == 'APPLY_BUSY' and busy.headers['Retry-After'] == str(apply.FLOOD_RETRY_AFTER)
    ticks.now += 1                         # ведро наполняется — задачи снова выдаются
    assert client.get('/api/hiring/apply').status_code == 200


def test_flood_of_solved_forms_is_turned_away_without_touching_the_database(world):
    ticks = Ticks()
    guard = apply.FloodGuard(post=(1, 1), clock=ticks)
    client = strict_client(world, guard)
    assert post(world, client=client).status_code == 200
    nonces = rows(world, 'SELECT count(*) FROM hiring_apply_nonces')[0][0]
    proof = solved(world)
    busy = post(world, dict(FORM, phone='+7 701 000 00 05'), proof=proof, client=client)
    assert busy.status_code == 429 and busy.get_json()['code'] == 'APPLY_BUSY'
    # Ни карточки, ни журнала, ни отметки задачи: поток не дошёл до базы.
    assert len(cards(world)) == 1 and len(journal(world)) == 1
    assert rows(world, 'SELECT count(*) FROM hiring_apply_nonces')[0][0] == nonces
    ticks.now += 1                         # поток спал — то же решение принимается
    assert post(world, dict(FORM, phone='+7 701 000 00 05'), proof=proof, client=client).status_code == 200
    assert len(cards(world)) == 2


def test_busy_database_places_turn_forms_away_and_free_up_after(world):
    guard = apply.FloodGuard(db_slots=1)
    client = strict_client(world, guard)
    with guard.db_slot() as got:           # место занято другой анкетой
        assert got
        busy = post(world, client=client)
        assert busy.status_code == 429 and busy.get_json()['code'] == 'APPLY_BUSY'
        assert cards(world) == [] and journal(world) == []
    assert post(world, client=client).status_code == 200 and len(cards(world)) == 1


def test_flood_of_challenges_makes_each_next_challenge_harder(world):
    ticks = Ticks()
    guard = apply.FloodGuard(clock=ticks)
    client = strict_client(world, guard)
    maxnumber = lambda: client.get('/api/hiring/apply').get_json()['challenge']['maxnumber']  # noqa: E731
    assert maxnumber() == apply.BASE_MAXNUMBER
    for _ in range(598):                   # 600 задач за минуту на процесс — это уже поток
        guard.issued()
    assert maxnumber() == apply.BASE_MAXNUMBER * 32
    ticks.now += 61                        # поток схлынул
    assert maxnumber() == apply.BASE_MAXNUMBER


def test_switched_off_source_closes_the_page(world):
    with world['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_sources SET is_active = FALSE WHERE code = 'qr_form'")
    settle_cache(world)
    assert world['client'].get('/api/hiring/apply').get_json() == {'open': False}
    with world['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_sources SET is_active = TRUE WHERE code = 'qr_form'")
    settle_cache(world)
    proof = solved(world)
    with world['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_sources SET is_active = FALSE WHERE code = 'qr_form'")
    closed = post(world, proof=proof)
    assert closed.status_code == 410 and closed.get_json()['code'] == 'APPLY_CLOSED' and cards(world) == []


def test_two_simultaneous_forms_from_one_phone_make_one_card(world):
    proofs = [solved(world, wait=False), solved(world, wait=False)]
    world['clock'].advance(apply.MIN_FILL_SECONDS + 1)
    results = []
    barrier = threading.Barrier(2)

    def send(proof):
        client = world['client'].application.test_client()   # свой клиент на поток
        barrier.wait()
        results.append(post(world, proof=proof, client=client).status_code)

    threads = [threading.Thread(target=send, args=(proof,)) for proof in proofs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == [200, 200]
    assert len(cards(world)) == 1 and sorted(journal(world)) == ['created', 'quiet']


def test_nightly_cleanup_drops_old_journal_and_dead_challenges(world):
    post(world)
    _fill_journal(world, 3, minutes_ago=(apply.LOG_KEEP_DAYS + 1) * 24 * 60)
    with world['db']._get_cursor() as cur:
        cur.execute('INSERT INTO hiring_apply_nonces (nonce, expires) VALUES (%s, %s)', ('0' * 64, START_UNIX - 1))
    removed = world['service'].apply_cleanup()
    assert removed[0] == 3 and removed[1] >= 1
    assert journal(world) == ['created']
