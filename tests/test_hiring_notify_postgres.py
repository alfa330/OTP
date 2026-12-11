# -*- coding: utf-8 -*-
"""Отбивка о новом отклике в Telegram (задача IC-373) на настоящем Postgres (HIRING_TEST_PORT): «Уведомления» рекрутера
(/api/hiring/notify) и кому она уходит, когда отклик попадает в пул.

Тексты без базы — tests/test_hiring_notify.py. Только 127.0.0.1, своя схема со случайным именем, в конце она удаляется.
Люди и номера выдуманы.

    HIRING_TEST_PORT=55432 python -m pytest tests/test_hiring_notify_postgres.py
"""

import contextlib
import os
import uuid
from datetime import datetime, timedelta
from functools import wraps
from types import SimpleNamespace

import pytest
from flask import Flask, request

from hiring import apply, notices, queries, routes, rules, schema
from hiring.service import HiringService

PORT = os.environ.get('HIRING_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (HIRING_TEST_PORT)')

SUPER, HR_HEAD, REC1, REC2, REMOTE, NO_TG, FIRED, REVOKED, TRAINER, STRANGER = 1, 2, 10, 11, 12, 13, 14, 15, 20, 40
NOW = datetime(2026, 12, 11, 12, 0)

BASE_DDL = '''
    CREATE TABLE departments (id integer PRIMARY KEY, code text UNIQUE, name text NOT NULL,
                              head_user_id integer, is_active boolean NOT NULL DEFAULT TRUE);
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, role text NOT NULL,
                        status text NOT NULL DEFAULT 'working', department_id integer, phone text, telegram_id bigint);
    CREATE TABLE daily_hours (id serial PRIMARY KEY, operator_id integer NOT NULL, day date NOT NULL,
                              work_time double precision NOT NULL DEFAULT 0, UNIQUE (operator_id, day));
    INSERT INTO departments (id, code, name, head_user_id) VALUES
        (1499, 'hr', 'HR', 2), (367, 'op', 'Отдел продаж', NULL), (1, 'szov', 'СЗоВ', NULL);
    INSERT INTO users (id, name, role, status, department_id, telegram_id) VALUES
        (1, 'Супер Админов', 'super_admin', 'working', 1, 1001),
        (2, 'Глава HR', 'admin', 'working', 1499, 1002),
        (10, 'Первый Рекрутер', 'operator', 'working', 1, 1010),
        (11, 'Второй Рекрутер', 'operator', 'working', 1, 1011),
        (12, 'Удалённый Рекрутер', 'operator', 'working', 1, 1012),
        (13, 'Рекрутер Без Телеграма', 'operator', 'working', 1, NULL),
        (14, 'Уволенный Рекрутер', 'operator', 'fired', 1, 1014),
        (15, 'Бывший Рекрутер', 'operator', 'working', 1, 1015),
        (20, 'Тренер Групп', 'trainer', 'working', 367, 1020),
        (40, 'Чужой Оператор', 'operator', 'working', 1, 1040);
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


class _Ok:
    status_code = 200


@pytest.fixture
def world():
    name = 't_hiring_notify_' + uuid.uuid4().hex
    db = _Db(name)
    admin = db.connect()
    with admin.cursor() as cur:
        cur.execute('CREATE SCHEMA ' + name)
        cur.execute('SET search_path TO ' + name)
        cur.execute(BASE_DDL)
        schema.init_hiring_schema(cur)
        schema.init_hiring_schema(cur)   # рестарт прода: идемпотентно, и таблица отбивок тоже
        for user_id, kind in ((REC1, 'staff'), (REC2, 'staff'), (REMOTE, 'remote'), (NO_TG, 'staff'), (FIRED, 'staff'),
                              (REVOKED, 'staff')):
            queries.upsert_person(cur, user_id, kind, SUPER, NOW)
        cur.execute('UPDATE hiring_people SET is_active = FALSE WHERE user_id = %s', (REVOKED,))
        vacancy_id = queries.create_vacancy(cur, 'Оператор продаж', 367, True, SUPER, NOW)
        sources = {row['code']: row['id'] for row in queries.list_sources(cur)}
    admin.commit()

    sent, spawned = [], []

    def send_telegram(chat_id, text, parse_mode='HTML', reply_markup=None):
        # Подпись прода: _send_telegram_text_message(chat_id, text, parse_mode='HTML', reply_markup=None).
        assert parse_mode == 'HTML'
        sent.append({'chat_id': chat_id, 'text': text, 'markup': reply_markup})
        return _Ok()

    def spawn(target, *args):
        spawned.append(target.__name__)
        target(*args)

    clock = SimpleNamespace(now=NOW)
    service = HiringService(cursor_factory=db._get_cursor, now=lambda: clock.now, send_telegram=send_telegram,
                            web_app_base_url='https://portal.test', spawn=spawn)
    app = Flask('hiring-notify-test')

    def require_api_key(handler):
        @wraps(handler)
        def wrapper(*args, **kwargs):
            return handler(*args, **kwargs)
        return wrapper

    def resolve_requester():
        raw = request.headers.get('X-User-Id')
        if not raw:
            return None, None, ('Не авторизован', 401)
        return int(raw), SimpleNamespace(id=int(raw)), None

    app.register_blueprint(routes.build_hiring_blueprint(
        db=db, require_api_key=require_api_key, build_cors_preflight_response=lambda: ('', 204),
        resolve_requester=resolve_requester, service=service, bot_username=lambda: '@icore_test_bot'))
    try:
        yield SimpleNamespace(db=db, service=service, client=app.test_client(), sent=sent, spawned=spawned,
                              sources=sources, vacancy_id=vacancy_id, clock=clock)
    finally:
        admin.close()
        cleanup = db.connect()
        with cleanup.cursor() as cur:
            cur.execute('DROP SCHEMA %s CASCADE' % name)
        cleanup.commit()
        cleanup.close()


def as_user(user_id):
    return {'X-User-Id': str(user_id)}


def choose(world, user_id, code, enabled=True):
    response = world.client.put('/api/hiring/notify', json={'source_id': world.sources[code], 'enabled': enabled},
                                headers=as_user(user_id))
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def subscribe_directly(world, user_id, code):
    """Строка настройки мимо ручки — у тех, кому ручка её бы не дала (уволенный, чужой, снятая выдача)."""
    with world.db._get_cursor() as cur:
        queries.set_notify_source(cur, user_id, world.sources[code], True, NOW)


def application(world, phone='+7 777 123 45 67', **answers):
    raw = {'name': 'Алия Серикова', 'phone': phone, 'age': 17, 'languages': 'ru', 'shifts': ['morning', 'evening'],
           'consent': True}
    raw.update(answers)
    form, errors = apply.clean_form(raw)
    assert not errors, errors
    return world.service.apply_form(form, phone_key='pk-' + uuid.uuid4().hex[:8], client_key=None,
                                    nonce=uuid.uuid4().hex, expires=4_102_444_800)


def to(world, chat_id):
    return [item for item in world.sent if item['chat_id'] == chat_id]


# ─── «Уведомления» рекрутера ──────────────────────────────────────────────────

def test_settings_start_empty_and_switch_one_source_at_a_time(world):
    first = world.client.get('/api/hiring/notify', headers=as_user(REC1))
    assert first.status_code == 200
    assert first.get_json() == {'sources': [], 'telegram_linked': True, 'bot_username': 'icore_test_bot'}
    qr, hh = world.sources['qr_form'], world.sources['hh']
    assert choose(world, REC1, 'qr_form')['sources'] == [qr]
    assert choose(world, REC1, 'qr_form')['sources'] == [qr]          # повтор того же — без дубля
    assert set(choose(world, REC1, 'hh')['sources']) == {qr, hh}
    assert choose(world, REC1, 'qr_form', enabled=False)['sources'] == [hh]
    # Чужие настройки не видны и не меняются: у второго рекрутера свой пустой список.
    assert world.client.get('/api/hiring/notify', headers=as_user(REC2)).get_json()['sources'] == []
    # Без Telegram настройку сохранить можно (привяжет — заработает), экран скажет, что пока не дойдёт.
    no_tg = choose(world, NO_TG, 'qr_form')
    assert no_tg['telegram_linked'] is False and no_tg['sources'] == [qr]


def test_only_response_sources_and_clean_input_are_accepted(world):
    put = lambda body: world.client.put('/api/hiring/notify', json=body, headers=as_user(REC1))
    contacts = put({'source_id': world.sources['base_bought'], 'enabled': True})
    assert contacts.status_code == 400 and contacts.get_json()['code'] == 'HIRING_BAD_SOURCE'
    assert put({'source_id': 999999, 'enabled': True}).get_json()['code'] == 'HIRING_BAD_SOURCE'
    for body in ({'source_id': world.sources['qr_form'], 'enabled': 'yes'}, {'enabled': True},
                 {'source_id': 'qr', 'enabled': True}, {}):
        bad = put(body)
        assert bad.status_code == 400 and bad.get_json()['code'] == 'HIRING_BAD_NOTIFY', body
    assert world.client.get('/api/hiring/notify', headers=as_user(REC1)).get_json()['sources'] == []


def test_settings_are_for_those_who_see_the_pool(world):
    assert world.client.get('/api/hiring/notify', headers=as_user(HR_HEAD)).status_code == 200      # руководитель
    assert world.client.get('/api/hiring/notify', headers=as_user(SUPER)).status_code == 200
    trainer = world.client.get('/api/hiring/notify', headers=as_user(TRAINER))
    assert trainer.status_code == 403 and trainer.get_json()['code'] == 'HIRING_FORBIDDEN'
    stranger = world.client.put('/api/hiring/notify', json={'source_id': world.sources['qr_form'], 'enabled': True},
                                headers=as_user(STRANGER))
    assert stranger.status_code == 403 and stranger.get_json()['code'] == 'HIRING_SECTION_CLOSED'


# ─── Кому уходит отбивка ──────────────────────────────────────────────────────

def test_qr_application_goes_only_to_those_who_chose_the_qr_form(world):
    choose(world, REC1, 'qr_form')
    choose(world, REC2, 'hh')                 # другой источник — молчит
    choose(world, REMOTE, 'qr_form')
    choose(world, NO_TG, 'qr_form')           # без Telegram — некуда
    choose(world, HR_HEAD, 'qr_form')         # руководитель рекрутинга — тоже рекрутер
    # Ручка их не пустит (уволен, выдача снята, пула не видят) — строка настройки осталась с прошлого или легла мимо.
    for user_id in (FIRED, REVOKED, STRANGER, TRAINER):
        subscribe_directly(world, user_id, 'qr_form')

    outcome, card_id = application(world)
    assert outcome == 'created'
    assert sorted(item['chat_id'] for item in world.sent) == [1002, 1010, 1012]
    [mine] = to(world, 1010)
    assert mine['text'].split('\n') == [
        '🆕 <b>Новая анкета</b> · QR-анкета',
        '<b>Алия Серикова</b>',
        '17 лет · только русский · утро, вечер',
        '⚠️ Не подходит: младше 18, нет казахского',
    ]
    assert mine['markup'] == {'inline_keyboard': [[{'text': 'Открыть карточку',
                                                     'url': 'https://portal.test/?view=hiring&card=%s' % card_id}]]}
    [remote] = to(world, 1012)
    assert '17' not in remote['text'] and 'только русский · утро, вечер' in remote['text']
    assert all('777' not in item['text'] for item in world.sent)          # телефона в отбивке нет ни у кого
    assert world.spawned == ['_send_news']                                 # одна фоновая отправка на транзакцию
    # Колокол — как был: новый отклик в пуле видят все рекрутеры, а не только выбравшие источник.
    with world.db._get_cursor() as cur:
        cur.execute("SELECT user_id FROM hiring_notifications WHERE kind = 'new_response' ORDER BY user_id")
        assert [row[0] for row in cur.fetchall()] == [REC1, REC2, REMOTE, NO_TG]


def test_revoked_grant_and_dismissal_silence_old_settings(world):
    choose(world, REC1, 'qr_form')
    with world.db._get_cursor() as cur:
        cur.execute('UPDATE hiring_people SET is_active = FALSE WHERE user_id = %s', (REC1,))
    assert application(world)[0] == 'created'
    assert world.sent == []
    with world.db._get_cursor() as cur:
        cur.execute('UPDATE hiring_people SET is_active = TRUE WHERE user_id = %s', (REC1,))
        cur.execute("UPDATE users SET status = 'fired' WHERE id = %s", (REC1,))
    assert application(world, phone='+7 777 123 45 68')[0] == 'created'
    assert world.sent == []


def test_own_manual_response_is_not_echoed_to_its_author(world):
    choose(world, REC1, 'manual')
    choose(world, REC2, 'manual')
    outcome, card = world.service.add_response(world.service.context(REC1), {
        'phone': '+7 701 555 00 11', 'source_id': world.sources['manual'], 'full_name': 'Ерлан Тестов',
        'vacancy_id': world.vacancy_id, 'city': 'Алматы'})
    assert outcome == 'created'
    assert [item['chat_id'] for item in world.sent] == [1011]
    assert world.sent[0]['text'].split('\n') == ['🆕 <b>Новый отклик</b> · Вручную', '<b>Ерлан Тестов</b>',
                                                 'Оператор продаж · Алматы']


def test_a_batch_becomes_one_digest_and_a_small_one_stays_one_by_one(world):
    choose(world, REC1, 'kaspi')
    items = [{'phone': '+7 702 000 00 %02d' % n, 'full_name': 'Кандидат %d' % n} for n in range(5)]
    results = world.service.external_intake(items, source_code='kaspi', actor_label='Kaspi')
    assert [r['status'] for r in results] == ['created'] * 5
    assert len(world.sent) == 1
    assert world.sent[0]['text'].split('\n') == ['🆕 <b>Новых откликов: 5</b>', 'Kaspi — 5']
    assert world.sent[0]['markup'] == {'inline_keyboard': [[{'text': 'Открыть воронку',
                                                             'url': 'https://portal.test/?view=hiring'}]]}
    world.sent.clear()
    few = [{'phone': '+7 702 000 01 %02d' % n, 'full_name': 'Ещё %d' % n} for n in range(notices.NEWS_ONE_BY_ONE)]
    world.service.external_intake(few, source_code='kaspi', actor_label='Kaspi')
    assert [item['text'].split('\n')[1] for item in world.sent] == ['<b>Ещё 0</b>', '<b>Ещё 1</b>', '<b>Ещё 2</b>']


def test_repeat_application_and_unsubscribed_sources_send_nothing(world):
    assert application(world)[0] == 'created'
    assert world.sent == [] and world.spawned == []      # никто не подписан — фоновой отправки нет вовсе
    choose(world, REC1, 'qr_form')
    world.clock.now = NOW + timedelta(days=2)
    assert application(world)[0] == 'repeat'             # тот же телефон, карточка открыта — не новый отклик
    assert world.sent == []


def test_rolled_back_intake_sends_nothing(world):
    choose(world, REC1, 'manual')
    source = {'id': world.sources['manual'], 'code': 'manual'}
    with pytest.raises(RuntimeError):
        with world.service._cursor() as cursor:
            outcome, _card_id = world.service._intake_one(cursor, phone='+77015550099', kind=rules.KIND_RESPONSE,
                                                          source=source, now=NOW, full_name='Откат Откатов')
            assert outcome == 'created'
            raise RuntimeError('сбой после приёма')
    assert world.sent == [] and world.spawned == []
    with world.db._get_cursor() as cur:
        cur.execute('SELECT COUNT(*) FROM hiring_cards')
        assert cur.fetchone()[0] == 0


def test_failed_commit_sends_nothing(world):
    """Отклик принят в транзакции, но сам коммит не прошёл (обрыв связи на фиксации) — отбивки нет: её шлют только
    после коммита, а не по ходу транзакции."""
    choose(world, REC2, 'manual')
    sent = []

    @contextlib.contextmanager
    def commit_fails():
        conn = world.db.connect()
        cur = conn.cursor()
        try:
            yield cur
            conn.rollback()
            raise RuntimeError('связь оборвалась на коммите')
        finally:
            cur.close()
            conn.close()

    shaky = HiringService(cursor_factory=commit_fails, now=lambda: NOW, web_app_base_url='https://portal.test',
                          send_telegram=lambda chat_id, text, parse_mode='HTML', reply_markup=None: sent.append(chat_id) or _Ok(),
                          spawn=lambda target, *args: target(*args))
    with pytest.raises(RuntimeError):
        shaky.add_response(world.service.context(REC1), {'phone': '+7 701 555 00 12', 'source_id': world.sources['manual'],
                                                         'full_name': 'Обрыв Коммитов'})
    assert sent == []
