# -*- coding: utf-8 -*-
"""Разбор нецелевых (IC-365) на настоящем Postgres: проход дня от выгрузки Syntony до вердикта,
сводка и срочные в Telegram, кнопки реакции, ручки вкладки «Маркетинг».

Таблицы «Касаний» и чатов Syntony — их настоящие схемы (cdr.schema, syntony_chats.schema), свои —
call_qa.nontarget.schema. Внешний мир (API Syntony, мост записей, Soniox, модель, Telegram)
подменён. Люди, номера и заявки выдуманы; номера — учебный блок 7xx555xxxx.

    NONTARGET_TEST_PORT=55493 python -m pytest tests/test_ai_qa_nontarget_postgres.py
"""

import contextlib
import io
import json
import os
import sys
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from call_qa.nontarget import notify, pipeline, report, rules, schema, store, tick  # noqa: E402

PORT = os.environ.get('NONTARGET_TEST_PORT') or os.environ.get('SYNTONY_CHATS_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (NONTARGET_TEST_PORT)')

ALMATY = timezone(timedelta(hours=5))
DAY = date(2026, 12, 13)
PHONE_A = '77015550011'      # заявка звонком: номер найдётся по заводящему звонку
PHONE_B = '77015550022'      # заявка из WhatsApp: номер — из переписки Syntony
LEAD_A = 'aaaaaaaa-0000-4000-8000-000000000001'
LEAD_B = 'bbbbbbbb-0000-4000-8000-000000000002'
LEAD_C = 'cccccccc-0000-4000-8000-000000000003'
LEAD_D = 'dddddddd-0000-4000-8000-000000000004'    # другой исход — только в знаменателе


class _Db:
    def __init__(self, name):
        self.name = name

    def connect(self):
        import psycopg2
        conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user=os.environ.get('NONTARGET_TEST_USER', 'postgres'),
                                dbname=os.environ.get('NONTARGET_TEST_DB', 'postgres'), connect_timeout=3)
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
    from cdr import schema as cdr_schema
    from syntony_chats import schema as chats_schema
    name = 'nontarget_' + uuid.uuid4().hex[:10]
    admin = _Db('public')
    with admin._get_cursor() as cur:
        cur.execute('CREATE SCHEMA ' + name)
    handle = _Db(name)
    with handle._get_cursor() as cur:
        cdr_schema.init_cdr_schema(cur)
        chats_schema.init_syntony_chats_schema(cur)
        schema.init_qa_nontarget_schema(cur)
        cur.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, telegram_id BIGINT)")
        cur.execute("INSERT INTO users VALUES (21, 'Тестова Айгерим', 9000021), (5, 'Глава ОП', 9000005)")
    try:
        yield handle
    finally:
        with admin._get_cursor() as cur:
            cur.execute('DROP SCHEMA %s CASCADE' % name)


def _utc(text):
    return datetime.fromisoformat(text.replace('Z', '+00:00'))


def _item(lead_id, **over):
    item = {
        'id': lead_id, 'createdAt': '2026-12-13T05:10:00Z', 'updatedAt': '2026-12-13T06:00:00Z',
        'park': {'id': 'p1', 'name': 'Парк Тест'}, 'pipeline': {'id': 'pl', 'name': 'Продажи', 'kind': 'sales'},
        'stage': {'name': 'Закрыт / не состоялся', 'code': 'closed_lost', 'stageType': 'lost',
                  'enteredAt': '2026-12-13T05:40:00Z', 'movedBy': 'human'},
        'phoneMasked': '+7 (***) ***-**-11', 'source': 'phone', 'createdByChannel': 'phone',
        'assignedUser': {'id': 'syn-u21', 'fullName': 'Тестова Айгерим'}, 'tags': [],
        'attribution': {'utmSource': 'google', 'utmCampaign': 'promo_almaty'},
        'stagesReached': [], 'driverRegistered': False, 'driverFirstRide': False,
        'statusCategory': 'non_target', 'statusName': 'Нецелевой: Пассажир', 'isActive': False,
        'lostReason': 'Нецелевой: Пассажир',
    }
    item.update(over)
    return item


ITEMS = [
    # A — звонок на линию, менеджер поговорил, причина «Пассажир»; ИИ: клиент целевой → 🔴.
    _item(LEAD_A),
    # B — WhatsApp, клиент ответил в переписке «я пассажир» → 🟢.
    _item(LEAD_B, createdByChannel='mcp', source='whatsapp', phoneMasked='+7 (***) ***-**-22',
          createdAt='2026-12-13T07:00:00Z',
          stage={'stageType': 'lost', 'enteredAt': '2026-12-13T07:20:00Z', 'movedBy': 'human', 'name': 'Закрыт'}),
    # C — форма сайта, номер известен, но ни звонков, ни переписки → 🔴 без контакта.
    _item(LEAD_C, createdByChannel='web_form', source='website', phoneMasked='+7 (***) ***-**-99',
          phone='+77015550099',
          lostReason='Нецелевой: Не оставлял заявку', statusName='Нецелевой: Не оставлял заявку',
          createdAt='2026-12-13T08:00:00Z',
          stage={'stageType': 'lost', 'enteredAt': '2026-12-13T08:30:00Z', 'movedBy': 'human', 'name': 'Закрыт'}),
    # D — согласился: в разбор не идёт, но считается в знаменателе «закрытых за день».
    _item(LEAD_D, statusCategory='agreed', lostReason=None,
          stage={'stageType': 'won', 'enteredAt': '2026-12-13T09:00:00Z', 'movedBy': 'human', 'name': 'Первая поездка'}),
]


def _seed_contacts(db):
    with db._get_cursor() as cur:
        # A: входящий, которым заведена заявка (10:10 по Алматы), и разговор с записью.
        cur.execute("""
            INSERT INTO cdr_touches (linkedid, phone, call_day, started_at, ext, call_type, result, talk_seconds,
                                     recording_url)
            VALUES ('1765602600.1', '7015550011', '2026-12-13', '2026-12-13 10:10:05', '6701', 'Входящий',
                    'Разговор', 95, 'http://pbx/recordings/2026/12/13/external-6701-7015550011-20261213-101005-1765602600.1.wav'),
                   ('1765603000.2', '7015550011', '2026-12-13', '2026-12-13 10:16:40', '6701', 'Исходящий',
                    'Не ответил', 0, NULL)
        """)
        cur.execute("""INSERT INTO cdr_operators (ext, periods) VALUES ('6701', %s)""",
                    (json.dumps([{'since': None, 'name': 'Тестова Айгерим', 'direction': 'Основа ОП'}]),))
        # B: диалог Syntony с id заявки и номером, клиент ответил «я пассажир».
        cur.execute("""
            INSERT INTO syntony_chat_conversations (id, contact_phone, lead_id, channel_name, created_at, last_message_at)
            VALUES ('conv-b', '+77015550022', %s, 'Парк Тест WA', '2026-12-13T06:59:00Z', '2026-12-13T07:15:00Z')
        """, (LEAD_B,))
        for mid, at, direction, sender, text in (
                ('mb1', '2026-12-13T07:00:01Z', 'inbound', 'contact', 'Здравствуйте, хочу работать'),
                ('mb2', '2026-12-13T07:01:00Z', 'outbound', 'human', 'Здравствуйте! Вы водитель?'),
                ('mb3', '2026-12-13T07:03:00Z', 'inbound', 'contact', 'Нет, я пассажир, такси хотел заказать')):
            cur.execute("""INSERT INTO syntony_chat_messages (id, conversation_id, direction, sender_type, text,
                                                             content_type, created_at)
                           VALUES (%s, 'conv-b', %s, %s, %s, 'text', %s)""", (mid, direction, sender, text, at))
        cur.execute("""INSERT INTO syntony_operator_statuses (id, operator_id, partner_user_ids, started_at)
                       VALUES ('st1', 'syn-u21', ARRAY['21'], '2026-12-13T03:00:00Z')""")


class _Deps(pipeline.Deps):
    def __init__(self, items):
        super().__init__()
        self.items = items
        self.analyzed = []
        self.fetch = lambda updated_since: list(self.items)
        self.lock = lambda: contextlib.nullcontext(True)
        self.now = lambda: datetime(2026, 12, 14, 6, 5, tzinfo=ALMATY)
        self.download = lambda path: b'RIFF-fake'
        self.transcribe_call = lambda data, suffix: {
            'transcript': [{'spk': '1', 'role': 'client', 'start_ms': 0, 'end_ms': 900, 'text': 'Алло'},
                           {'spk': '2', 'role': 'manager', 'start_ms': 1000, 'end_ms': 4000,
                            'text': 'Здравствуйте, таксопарк, меня зовут Айгерим'},
                           {'spk': '1', 'role': 'client', 'start_ms': 4200, 'end_ms': 9000,
                            'text': 'У меня права есть и машина, хочу работать'}],
            'meta': {'audio_duration_ms': 95000}}

        def analyze(lead, facts, timeline, settings):
            self.analyzed.append(lead['lead_id'])
            if lead['lead_id'] == LEAD_A:
                return ({'manager_voices': {'1': ['2']}, 'client_is_target': 'yes', 'target_evidence': 'права и машина',
                         'actual_reason': 'unknown', 'reason_evidence': '', 'data_sufficient': True,
                         'criteria': [{'code': 'alternative', 'status': 'violated', 'evidence': 'не предложили'}],
                         'summary': 'Клиент с правами и машиной закрыт пассажиром', 'action': 'Вернуть в работу'},
                        {'model': 'stub'})
            return ({'manager_voices': {}, 'client_is_target': 'no', 'actual_reason': 'Нецелевой: Пассажир',
                     'reason_evidence': '«я пассажир»', 'data_sufficient': True,
                     'criteria': [{'code': code, 'status': 'met', 'evidence': 'ок'} for code in rules.AI_CRITERIA],
                     'summary': 'Пассажир', 'action': ''}, {'model': 'stub'})
        self.analyze = analyze


def _rows(db):
    with db._get_cursor() as cur:
        cur.execute("SELECT lead_id, state, verdict, phone, phone_source, operator_id FROM qa_nt_leads ORDER BY lead_id")
        return {row[0]: row[1:] for row in cur.fetchall()}


def test_day_pass_end_to_end(db):
    _seed_contacts(db)
    deps = _Deps(ITEMS)
    first = pipeline.run_day(db, DAY, triggered_by='test', deps=deps)
    assert first['counts']['collect']['in_scope'] == 3
    assert first['counts']['collect']['closed_total'] == 4
    rows = _rows(db)
    assert rows[LEAD_A][:2] == ('waiting', None)                       # запись ещё едет со станции
    assert rows[LEAD_A][2:] == ('77015550011', 'call', 21)
    assert rows[LEAD_B][0] == 'done' and rows[LEAD_B][1] == rules.VERDICT_CONFIRMED
    assert rows[LEAD_B][2:4] == ('77015550022', 'chat')
    assert rows[LEAD_C][:2] == ('done', rules.VERDICT_NO_CONTACT)
    assert LEAD_C not in deps.analyzed                                # без разговора модель не зовём
    with db._get_cursor() as cur:
        cur.execute("SELECT id, linkedid, imported_call_id FROM cdr_audio_jobs")
        jobs = cur.fetchall()
        assert len(jobs) == 1 and jobs[0][1] == '1765602600.1' and jobs[0][2] is None
        # Мост принёс запись.
        cur.execute("UPDATE cdr_audio_jobs SET status = 'done', audio_path = 'bucket/freepbx-1.wav'")

    pipeline.run_day(db, DAY, triggered_by='test', deps=deps, do_collect=False)
    rows = _rows(db)
    assert rows[LEAD_A][:2] == ('done', rules.VERDICT_WRONG)
    with db._get_cursor() as cur:
        lead = store.get_lead(cur, LEAD_A)
        cur.execute("SELECT count(*) FROM cdr_audio_jobs")
        assert cur.fetchone()[0] == 1                                  # заказ не задвоился
    call = [item for item in lead['timeline'] if item['kind'] == 'call' and item.get('transcript')][0]
    assert [line['role'] for line in call['transcript']] == ['client', 'manager', 'client']   # по ответу модели
    checklist = {item['code']: item['status'] for item in lead['checklist']}
    assert checklist['alternative'] == 'violated' and checklist['first_touch'] == 'met'
    assert lead['facts']['attempts'] == 1

    # Повторный проход дня ничего не переразбирает.
    deps.analyzed.clear()
    pipeline.run_day(db, DAY, triggered_by='test', deps=deps)
    assert deps.analyzed == []

    # Сводка: числа, доля из закрытых, 🔴 со ссылками, номер — маской.
    with db._get_cursor() as cur:
        data, rows_ = report.day_summary(cur, DAY)
    assert data['total'] == 3 and data['closed_total'] == 4
    assert data['by_verdict'][rules.VERDICT_WRONG] == 1 and data['by_verdict'][rules.VERDICT_NO_CONTACT] == 1
    text = report.summary_text(DAY, data, rows_, link_for=notify.card_link, portal_link=notify.day_link(DAY))
    assert '75% из 4 закрытых' in text and '+7 7** *** 00 11' in text and '7015550011' not in text


def test_telegram_summary_urgent_and_buttons(db):
    _seed_contacts(db)
    deps = _Deps(ITEMS)
    pipeline.run_day(db, DAY, triggered_by='test', deps=deps)
    with db._get_cursor() as cur:
        cur.execute("UPDATE cdr_audio_jobs SET status = 'done', audio_path = 'bucket/freepbx-1.wav'")
    pipeline.run_day(db, DAY, triggered_by='test', deps=deps, do_collect=False)
    with db._get_cursor() as cur:
        settings = store.save_settings(cur, {'notify': {'chat_id': -100123, 'send_time': '10:00'}}, 5)

    sent = []

    class _Resp:
        def __init__(self, payload):
            self.payload, self.status_code = payload, 200

        def json(self):
            return {'ok': True, 'result': {'message_id': 700 + len(sent)}}

    def post(url, json=None, timeout=None):
        sent.append((url.rsplit('/', 1)[-1], json))
        return _Resp(json)

    os.environ.setdefault('BOT_TOKEN', 'test-token')
    with db._get_cursor() as cur:
        assert notify.due_days(cur, datetime(2026, 12, 14, 9, 59, tzinfo=ALMATY), settings) == []
        assert notify.due_days(cur, datetime(2026, 12, 14, 10, 0, tzinfo=ALMATY), settings) == [DAY]
    ok, error = notify.send_summary(db, DAY, settings, post=post)
    assert ok and error is None
    count = notify.send_urgent(db, DAY, settings, post=post)
    assert count == 2
    methods = [method for method, _payload in sent]
    assert methods == ['sendMessage', 'sendMessage', 'sendMessage']
    urgent = [payload for method, payload in sent[1:]]
    assert all(p['reply_markup']['inline_keyboard'][0][0]['callback_data'].startswith('ntl:r:') for p in urgent)
    assert any('tg://user?id=9000021' in p['text'] for p in urgent)  # упоминание ответственного
    assert notify.send_urgent(db, DAY, settings, post=post) == 0      # второй раз не шлём

    # Нажатие «Вернули в работу» сотрудником ОП; чужой — отказ.
    data = 'ntl:r:' + LEAD_A
    text, alert = notify.handle_callback(db, 1, data, resolve_actor=lambda tg: None, post=post)
    assert alert
    text, alert = notify.handle_callback(db, 9000021, data, resolve_actor=lambda tg: (21, 'Тестова Айгерим'), post=post)
    assert not alert and 'Вернули' in text
    with db._get_cursor() as cur:
        lead = store.get_lead(cur, LEAD_A)
    assert lead['reaction'] == 'returned' and lead['reaction_via'] == 'telegram' and lead['reaction_by'] == 21
    assert sent[-1][0] == 'editMessageText' and 'Вернули в работу' in sent[-1][1]['text']

    # Заявку C вернули в работу в самой Syntony — реакция ставится сама.
    with db._get_cursor() as cur:
        store.refresh_states(cur, {LEAD_C: {'is_active': True, 'current_stage': 'Принято в работу',
                                            'current_reason': None, 'driver_registered': None,
                                            'driver_first_ride': None}})
        lead_c = store.get_lead(cur, LEAD_C)
    assert lead_c['reaction'] == 'returned' and lead_c['reaction_via'] == 'syntony'


def test_reclosing_resets_analysis(db):
    _seed_contacts(db)
    deps = _Deps(ITEMS[1:])
    pipeline.run_day(db, DAY, triggered_by='test', deps=deps)
    moved = dict(ITEMS[1], stage=dict(ITEMS[1]['stage'], enteredAt='2026-12-13T12:00:00Z'))
    with db._get_cursor() as cur:
        created, reopened = store.upsert_leads(cur, [__import__('call_qa.nontarget.syntony', fromlist=['x'])
                                                     .map_closure(moved, DAY, [])[0]])
        lead = store.get_lead(cur, LEAD_B)
    assert (created, reopened) == (0, 1)
    assert lead['state'] == 'new' and lead['verdict'] is None and lead['phone'] == '77015550022'


def test_tick_respects_schedule_and_chat(db):
    _seed_contacts(db)
    deps = _Deps(ITEMS)
    early = tick.tick(db, now=datetime(2026, 12, 14, 5, 30, tzinfo=ALMATY), deps=deps)
    assert DAY.isoformat() not in early                                # до 06:00 вчерашний день не трогаем
    later = tick.tick(db, now=datetime(2026, 12, 14, 6, 2, tzinfo=ALMATY), deps=deps)
    assert later[DAY.isoformat()]['counts']['collect']['in_scope'] == 3
    out = tick.deliver(db, now=datetime(2026, 12, 14, 10, 0, tzinfo=ALMATY))
    assert out['notify'] == {'skipped': 'no_chat'}


def test_routes(db):
    from flask import Flask, g
    from call_qa.nontarget.routes import build_nontarget_blueprint

    _seed_contacts(db)
    deps = _Deps(ITEMS)
    pipeline.run_day(db, DAY, triggered_by='test', deps=deps)
    rights = {'view': True, 'manage': True, 'review': True, 'react': True}

    def require(fn):
        def wrapper(*args, **kwargs):
            g.user_id = 5
            return fn(*args, **kwargs)
        wrapper.__name__ = fn.__name__
        return wrapper

    app = Flask(__name__)
    app.register_blueprint(build_nontarget_blueprint(
        db=db, require_api_key=require, build_cors_preflight=lambda: ('', 204),
        access=lambda uid: rights, user_names=lambda ids: {5: 'Глава ОП'},
        chat_channels=lambda: [{'chat_id': -100123, 'title': 'Контроль нецелевых'}],
        run_day=lambda day, by: None, reanalyze=lambda lead_id: None))
    client = app.test_client()

    days = client.get('/api/ai-qa/nontarget/days').get_json()
    assert days['items'][0]['day'] == DAY.isoformat() and days['items'][0]['total'] == 3
    day = client.get('/api/ai-qa/nontarget/day?day=2026-12-13').get_json()
    assert {row['lead_id'] for row in day['items']} == {LEAD_A, LEAD_B, LEAD_C}
    assert all('7015550' not in json.dumps(row) for row in day['items'])   # полного номера наружу нет
    lead = client.get('/api/ai-qa/nontarget/lead/' + LEAD_B).get_json()['lead']
    assert lead['verdict'] == rules.VERDICT_CONFIRMED and lead['phone_display'] == '+7 7** *** 00 22'
    assert [item['who'] for item in lead['timeline']] == ['client', 'manager', 'client']

    review = client.post('/api/ai-qa/nontarget/lead/%s/review' % LEAD_B, json={'verdict': 'sla_violation', 'comment': 'стаж'})
    assert review.status_code == 200
    react = client.post('/api/ai-qa/nontarget/lead/%s/reaction' % LEAD_C, json={'action': 'disputed', 'comment': 'звонили с мобильного'})
    assert react.status_code == 200 and react.get_json()['reaction'] == 'disputed'

    bad_chat = client.put('/api/ai-qa/nontarget/settings', json={'notify': {'chat_id': -999}})
    assert bad_chat.status_code == 400
    saved = client.put('/api/ai-qa/nontarget/settings', json={'notify': {'chat_id': -100123},
                                                             'sla': {'first_touch_minutes': 5}}).get_json()
    assert saved['settings']['notify']['chat_title'] == 'Контроль нецелевых'
    assert saved['settings']['sla']['first_touch_minutes'] == 5 and saved['settings']['sla']['min_attempts'] == 4

    week = client.get('/api/ai-qa/nontarget/period?from=2026-12-07&to=2026-12-13').get_json()
    assert week['stats']['total'] == 3 and len(week['stats']['days']) == 7
    assert week['stats']['marked'] == 1 and week['stats']['agreement'] == 0.0

    export = client.get('/api/ai-qa/nontarget/export?from=2026-12-13&to=2026-12-13')
    assert export.status_code == 200 and "filename*=UTF-8''" in export.headers['Content-Disposition']
    from openpyxl import load_workbook
    sheet = load_workbook(io.BytesIO(export.data)).active
    values = [[cell.value for cell in row] for row in sheet.iter_rows()]
    assert len(values) == 4 and values[0][0] == 'День'
    assert all('7015550' not in json.dumps(row, default=str) for row in values)

    rights['view'] = False
    assert client.get('/api/ai-qa/nontarget/days').status_code == 403


def test_phone_not_taken_from_chat_when_two_numbers(db):
    """У заявки два диалога с разными номерами — номер не угадывается по переписке."""
    from call_qa.nontarget import contacts, syntony as nt_syntony
    with db._get_cursor() as cur:
        for cid, phone in (('c1', '+77015550031'), ('c2', '+77015550032')):
            cur.execute("""INSERT INTO syntony_chat_conversations (id, contact_phone, lead_id, last_message_at)
                           VALUES (%s, %s, %s, now())""", (cid, phone, LEAD_B))
        lead, _why = nt_syntony.map_closure(dict(ITEMS[1]), DAY, [])
        assert contacts.resolve_phone(cur, lead, {}) == (None, None)
        cur.execute("DELETE FROM syntony_chat_conversations WHERE id = 'c2'")
        assert contacts.resolve_phone(cur, lead, {}) == ('77015550031', 'chat')


def test_deliver_sends_summary_and_only_fresh_urgent(db, monkeypatch):
    _seed_contacts(db)
    deps = _Deps(ITEMS)
    pipeline.run_day(db, DAY, triggered_by='test', deps=deps)
    with db._get_cursor() as cur:
        cur.execute("UPDATE cdr_audio_jobs SET status = 'done', audio_path = 'bucket/freepbx-1.wav'")
    pipeline.run_day(db, DAY, triggered_by='test', deps=deps, do_collect=False)
    with db._get_cursor() as cur:
        store.save_settings(cur, {'notify': {'chat_id': -100123}}, 5)
    calls = []
    monkeypatch.setattr(notify, 'telegram', lambda method, payload, post=None: (calls.append(method) or {'message_id': 1}, None))
    # Чат выбран через три дня: сводка дня уходит, срочные по нему — уже нет.
    late = tick.deliver(db, now=datetime(2026, 12, 16, 10, 0, tzinfo=ALMATY))
    assert late['notify'] == {'summaries': 1, 'urgent': 0} and calls == ['sendMessage']
    with db._get_cursor() as cur:
        cur.execute("DELETE FROM qa_nt_summaries")
    calls.clear()
    fresh = tick.deliver(db, now=datetime(2026, 12, 14, 10, 0, tzinfo=ALMATY))
    assert fresh['notify'] == {'summaries': 1, 'urgent': 2}
    assert tick.deliver(db, now=datetime(2026, 12, 14, 10, 5, tzinfo=ALMATY))['notify'] == {'summaries': 0, 'urgent': 0}


def test_retention_purges_transcripts_but_keeps_verdicts(db):
    _seed_contacts(db)
    deps = _Deps(ITEMS)
    pipeline.run_day(db, DAY, triggered_by='test', deps=deps)
    with db._get_cursor() as cur:
        cur.execute("UPDATE cdr_audio_jobs SET status = 'done', audio_path = 'bucket/freepbx-1.wav'")
    pipeline.run_day(db, DAY, triggered_by='test', deps=deps, do_collect=False)
    with db._get_cursor() as cur:
        assert store.purge_old(cur, 90) == {'calls': 0, 'voices': 0, 'leads': 0}
        cur.execute("UPDATE qa_nt_calls SET transcribed_at = now() - interval '91 days'")
        cur.execute("UPDATE qa_nt_leads SET report_day = report_day - 120")
        purged = store.purge_old(cur, 90)
        cur.execute("SELECT count(*) FROM qa_nt_leads WHERE verdict IS NOT NULL AND timeline IS NULL")
        kept = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM qa_nt_calls WHERE transcript IS NOT NULL")
        left = cur.fetchone()[0]
    assert purged['calls'] == 1 and purged['leads'] == 3 and kept == 3 and left == 0


def test_manager_call_phone_only_soon_after_deadline(db):
    """Номер по звонку ответственного — только в час после срока первого касания: поздний звонок
    с теми же двумя цифрами чаще чужой клиент (самопроверка на живых данных 14.12)."""
    from call_qa.nontarget import contacts, syntony as nt_syntony
    _seed_contacts(db)
    form = _item('eeeeeeee-0000-4000-8000-000000000005', createdByChannel='web_form', phoneMasked='+7 (***) ***-**-77',
                 createdAt='2026-12-13T06:00:00Z',                 # 11:00 по Алматы, срок касания 11:10
                 stage={'stageType': 'lost', 'enteredAt': '2026-12-13T12:00:00Z', 'movedBy': 'human', 'name': 'Закрыт'})
    lead, _why = nt_syntony.map_closure(form, DAY, [])
    with db._get_cursor() as cur:
        directory = {'6701': {'periods': [{'since': None, 'name': 'Тестова Айгерим', 'direction': 'ОП'}]}}
        cur.execute("""INSERT INTO cdr_touches (linkedid, phone, call_day, started_at, ext, call_type, result, talk_seconds)
                       VALUES ('late.1', '7015550077', '2026-12-13', '2026-12-13 13:30:00', '6701', 'Исходящий', 'Разговор', 40)""")
        assert contacts.resolve_phone(cur, lead, directory) == (None, None)          # 13:30 — позже 12:10
        cur.execute("""INSERT INTO cdr_touches (linkedid, phone, call_day, started_at, ext, call_type, result, talk_seconds)
                       VALUES ('soon.1', '7015550077', '2026-12-13', '2026-12-13 11:05:00', '6701', 'Исходящий', 'Не ответил', 0)""")
        assert contacts.resolve_phone(cur, lead, directory) == ('77015550077', 'manager_call')
