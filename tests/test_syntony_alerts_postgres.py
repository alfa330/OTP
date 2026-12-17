# -*- coding: utf-8 -*-
"""Отказы ИИ Syntony (IC-381) на настоящем Postgres: подписанный вебхук чатов → случай → разбор →
сообщение в привязанную группу. Telegram и расшифровка голосового — подставные.

    SYNTONY_CHATS_TEST_PORT=55433 PGPASSWORD=… python -m pytest tests/test_syntony_alerts_postgres.py
"""

import json
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from flask import Flask

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from syntony_alerts import history, judge, phrases, report, rules, schema, service, store  # noqa: E402
from syntony_chats import routes, rules as chat_rules, store as chat_store, sync  # noqa: E402
from test_syntony_alerts import ASKS_TO_REGISTER, INDIRECT, N, Post, token  # noqa: E402,F401
from test_syntony_chats import SECRET, body_of, signed  # noqa: E402
from test_szov_chat_syntony_postgres import (  # noqa: E402,F401
    OP_CHANNEL, PORT, SZOV_CHANNEL, api_conversation, api_message, db)

pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (SYNTONY_CHATS_TEST_PORT)')

GROUP, OTHER = -100500, -100600
PHONE = '77005550202'
REDIRECT = 'Регистрацию в этом чате не оформляем. Позвоните по номеру %s — там оформят по документам.' % N
ASKS_WHICH_NUMBER = 'Қай нөмірге қандай жазылым рәсімделді — %s нөміріне ме?' % N
TO_MANAGER = 'Передаю ваши данные менеджеру, он напишет здесь.'
TO_SPECIALIST = 'Передаю ваш вопрос специалисту — он ответит здесь, в чате.'


def ago(**delta):
    return datetime.now(timezone.utc) - timedelta(**delta)


def iso(moment):
    return moment.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')


class Net:
    """Стенд: таблицы, слушатель переписки, ручка вебхука и «Telegram»."""

    def __init__(self, db):
        self.db, self.kicks, self._number = db, [], 0
        app = Flask('syntony-alerts-test')
        app.register_blueprint(routes.build_syntony_chats_blueprint(
            db=db, environ={chat_rules.ENV_SECRET: SECRET}, on_message=lambda: self.kicks.append(1)))
        self.client = app.test_client()

    def hook(self, cid, who, text, at=None, *, kind='text', handoff=None, assigned='ai', mid=None, channel=OP_CHANNEL):
        """Сообщение диалога вебхуком Syntony — как на проде: подпись, снимок диалога, сообщение."""
        at = at or ago(seconds=1)
        self._number += 1
        message = api_message(mid or 'm-%d' % self._number, cid, iso(at),
                              direction='inbound' if who == 'contact' else 'outbound', sender=who)
        message.update(text=text, contentType=kind)
        conversation = api_conversation(cid, iso(at), channel, handoff=handoff, phone=PHONE)
        conversation.update(assignedTo={'kind': assigned} if assigned else None, lastMessageAt=iso(at),
                            lastInboundAt=iso(at) if who == 'contact' else iso(at - timedelta(minutes=1)))
        conversation['contact']['name'] = 'Тестовый Водитель'
        body = body_of({'event': 'message.created', 'eventId': 'evt-%d' % self._number, 'occurredAt': iso(at),
                        'webhookId': 'w', 'data': {'message': message, 'conversation': conversation}})
        answer = self.client.post('/api/syntony/chats/webhook', data=body, headers=signed(body, ts=int(time.time())))
        assert answer.status_code == 200, answer.data
        return message['id']

    def bind(self, chat_id=GROUP, kinds=None):
        with self.db._get_cursor() as cur:
            store.add_chat(cur, chat_id, 'Отказы ИИ', 1)
            for kind in set(rules.KINDS) - set(kinds or rules.KINDS):
                store.toggle_kind(cur, chat_id, kind)

    def work(self, *answers, recognize=lambda message_id: None, chores=None, check=lambda *args, **kwargs: None):
        post = Post(*answers)
        service.run_once(self.db, chores=chores, post=post, recognize=recognize, check=check)
        return post.sent

    def rows(self, sql='SELECT kind, detail, topic, state FROM syntony_ai_alerts ORDER BY id', *params):
        with self.db._get_cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()

    def due_now(self):
        """Подвинуть отложенные отправки на «сейчас»."""
        with self.db._get_cursor() as cur:
            cur.execute("UPDATE syntony_ai_alert_deliveries SET next_attempt_at = now() "
                        "WHERE sent_at IS NULL AND next_attempt_at IS NOT NULL")


@pytest.fixture()
def net(db):  # noqa: F811
    with db._get_cursor() as cur:
        schema.init_syntony_alerts_schema(cur)
        schema.init_syntony_alerts_schema(cur)          # второй старт приложения — без ошибок
    service._silent_seen.clear()
    service._logged.clear()
    chat_store.set_listener(service.capture)
    try:
        yield Net(db)
    finally:
        chat_store.set_listener(None)


# ── От вебхука до группы ──────────────────────────────────────────────────────

def test_refusal_goes_to_the_bound_group_at_once(net):
    net.bind()
    net.hook('c-1', 'contact', 'Хочу зарегистрировать')
    assert net.work() == [], 'просьба водителя сама по себе — не случай'
    net.hook('c-1', 'ai', REDIRECT)
    assert len(net.kicks) == 2, 'поток будит каждое записанное сообщение'
    sent = net.work()
    assert [item['chat_id'] for item in sent] == [GROUP]
    text = sent[0]['text']
    assert text.startswith('<b>ИИ отказался регистрировать</b> — отправил звонить по номеру\nРегистрация · Ноль такси')
    assert 'Водитель: +7 700 555 02 02, Тестовый Водитель' in text
    assert 'Писал: «Хочу зарегистрировать»' in text and 'Ответ ИИ: «Регистрацию в этом чате' in text
    assert '<a href="https://icorehub.kz/?view=syntony_chats&amp;syntony_chat=c-1">Открыть чат</a>' in text
    assert '<a href="https://app.syntony.kz/ru/chats/c-1">В самой Syntony</a> — выберите там парк «Ноль такси»' in text
    assert net.work() == [], 'второй раз не шлём'


def test_indirect_refusal_goes_out_only_when_the_driver_asked_to_register(net):
    net.bind()
    for cid, words in (('c-wait', 'Күткен уақытым зая кетеді ме'), ('c-join', 'Мені тіркеп беріңізші')):
        net.hook(cid, 'contact', words, ago(seconds=40))
        net.hook(cid, 'ai', INDIRECT, ago(seconds=20))
    assert ['c-join' in item['text'] for item in net.work()] == [True]


def test_the_same_event_twice_is_one_case(net):
    net.bind()
    for _ in range(2):
        net.hook('c-1', 'ai', REDIRECT, mid='m-same')
    assert len(net.work()) == 1 and len(net.rows()) == 1


def test_status_that_came_before_the_message_does_not_hide_it(net):
    """«Доставлено» бывает раньше самого сообщения: строка уже есть, содержимое пришло вторым."""
    net.bind()
    with net.db._get_cursor() as cur:
        chat_store.apply_message_status(cur, {'messageId': 'm-early', 'conversationId': 'c-1', 'status': 'delivered'}, ago())
    net.hook('c-1', 'ai', REDIRECT, mid='m-early')
    assert len(net.work()) == 1


def test_one_chat_is_one_message_and_another_kind_is_its_own(net):
    net.bind()
    net.hook('c-1', 'ai', REDIRECT, ago(minutes=9))
    net.hook('c-1', 'ai', 'Бұл чатта тіркеу жүргізілмейді.', ago(minutes=5))
    net.hook('c-1', 'ai', TO_MANAGER, ago(minutes=1))
    texts = [item['text'].split('</b>')[0] for item in net.work()]
    assert texts == ['<b>ИИ отказался регистрировать', '<b>ИИ передал чат оператору']
    assert [row[3] for row in net.rows()] == ['alert', 'repeat', 'alert']
    assert net.rows("SELECT repeats FROM syntony_ai_alerts WHERE state = 'alert' ORDER BY id") == [(1,), (0,)]


def test_the_wave_is_numbered(net):
    net.bind()
    for number in range(3):
        net.hook('c-%d' % number, 'ai', REDIRECT, ago(seconds=30 - number))
    sent = [item['text'] for item in net.work()]
    assert 'за сегодня' not in sent[0]
    # Сутки Алматы могли смениться между ago() и проверкой — сверяем с тем, что посчитала база.
    if rules.local(ago(seconds=40)).date() == rules.local(ago()).date():
        assert '3-й такой чат за сегодня' in sent[2]


def test_handoff_about_registration_is_sent_and_about_documents_is_not(net):
    net.bind()
    net.hook('c-docs', 'contact', 'Не могу подписать документы')
    net.hook('c-docs', 'ai', TO_SPECIALIST)
    net.hook('c-reg', 'contact', 'Тіркеп беріңізші')
    net.hook('c-reg', 'ai', TO_SPECIALIST)
    sent = net.work()
    assert len(sent) == 1 and 'Писал: «Тіркеп беріңізші»' in sent[0]['text']
    assert [row[2:] for row in net.rows()] == [(None, 'skipped'), ('registration', 'alert')]


def test_support_line_passes_only_direct_requests(net):
    """Номер техподдержки: просьба о тарифе — не случай, даже если ИИ описал её «подключить к аккаунту»."""
    net.bind()
    for cid, words, summary in (
            ('c-tariff', 'Грузовой тариф тіркеп беріңізші', 'Водитель просит подключить тариф к аккаунту'),
            ('c-work', 'Хочу работать на комфорте', 'Водитель просит подключить комфорт'),
            ('c-join', 'Мені тіркеп беріңізші', 'Вопрос водителя')):
        at = ago(seconds=20)
        net.hook(cid, 'contact', words, ago(seconds=40), channel=SZOV_CHANNEL)
        net.hook(cid, 'ai', TO_SPECIALIST, at, channel=SZOV_CHANNEL, handoff={'requestedAt': iso(at), 'summary': summary})
    assert ['c-join' in item['text'] for item in net.work()] == [True]


def test_handoff_from_the_snapshot_brings_the_reason_and_the_summary(net):
    net.bind()
    at = ago(seconds=20)
    handoff = {'requestedAt': iso(at), 'resolvedAt': None, 'reason': 'low_confidence', 'source': 'ai_initiated',
               'summary': 'Водитель хочет зарегистрироваться заново на грузовой'}
    net.hook('c-1', 'ai', TO_MANAGER, at, handoff=handoff)
    # Тот же снимок приходит и со следующими сообщениями — случай один.
    net.hook('c-1', 'contact', 'Жду', handoff=handoff)
    sent = net.work()
    assert len(sent) == 1
    assert sent[0]['text'].startswith('<b>ИИ передал чат оператору</b> — ИИ не уверен в ответе\n'
                                      'Перерегистрация · Ноль такси')
    assert 'Кратко от ИИ: Водитель хочет зарегистрироваться заново на грузовой' in sent[0]['text']
    assert sorted(row[3] for row in net.rows()) == ['alert', 'repeat']


def test_handoff_of_the_same_second_keeps_its_summary(net):
    """Вопрос водителя и ответ ИИ пришли с одним временем события: снимок второго не новее первого
    и в таблицу диалогов не пишется, а причина передачи всё равно доходит."""
    net.bind()
    at = ago(seconds=5)
    net.hook('c-1', 'contact', 'Хочу зарегистрироваться', at)
    net.hook('c-1', 'ai', TO_SPECIALIST, at, handoff={'requestedAt': iso(at), 'reason': 'crm_action_required',
                                                      'summary': 'Просит зарегистрировать курьером'})
    assert net.rows('SELECT handoff FROM syntony_chat_conversations') == [(None,)]
    sent = net.work()
    assert len(sent) == 1 and 'нужно действие в системе' in sent[0]['text']
    assert 'Кратко от ИИ: Просит зарегистрировать курьером' in sent[0]['text']


def test_summary_that_came_late_is_added_to_the_table(net):
    at = ago(minutes=2)
    net.hook('c-1', 'ai', TO_MANAGER, at)
    net.work()
    net.hook('c-1', 'contact', 'Жду', handoff={'requestedAt': iso(at), 'reason': 'finance_question',
                                               'summary': 'Хочет пройти регистрацию'})
    net.work()
    assert net.rows("SELECT summary, reason FROM syntony_ai_alerts WHERE state = 'alert'") == [
        ('Хочет пройти регистрацию', 'вопрос по деньгам')]


def test_unreached_manager_is_sent_even_when_it_is_not_about_registration(net):
    net.bind()
    net.hook('c-1', 'contact', 'Почему удержали социальные платежи?')
    net.hook('c-1', 'ai', 'Связаться с менеджером сейчас не удалось, попробую ещё раз.')
    text = net.work()[0]['text']
    assert text.startswith('<b>ИИ не смог оформить</b> — не дозвался менеджера, чат никому не передан\nДругой вопрос')


def test_groups_get_only_the_kinds_they_asked_for(net):
    net.bind(GROUP, kinds=[rules.KIND_REFUSAL])
    net.bind(OTHER, kinds=[rules.KIND_HANDOFF])
    net.hook('c-1', 'ai', REDIRECT)
    net.hook('c-2', 'ai', TO_MANAGER)
    assert [(item['chat_id'], 'отказался' in item['text']) for item in net.work()] == [(GROUP, True), (OTHER, False)]


def test_without_groups_cases_pile_up_in_the_table_and_do_not_flood_a_new_group(net):
    net.hook('c-1', 'ai', REDIRECT)
    assert net.work() == []
    net.bind()
    assert net.work() == []
    with net.db._get_cursor() as cur:
        assert [item['conversation_id'] for item in store.load_report(cur, ago(days=1), ago(days=-1))] == ['c-1']


def test_old_cases_are_kept_but_not_sent(net):
    net.bind()
    net.hook('c-1', 'ai', REDIRECT, ago(hours=4))
    assert net.work() == [] and net.rows() == [('refusal', 'redirected', 'registration', 'alert')]


def test_api_sync_reports_the_same_way_as_the_webhook(net):
    """Вебхук молчал — сообщение принёс сторож API."""
    net.bind()
    moment = ago(minutes=3)
    conversation = dict(api_conversation('c-api', iso(moment), phone=PHONE), assignedTo={'kind': 'ai'})
    sync.write_conversations(net.db, [conversation], ago())
    message = dict(api_message('m-api', 'c-api', iso(moment), direction='outbound', sender='ai'), text=REDIRECT)
    sync.write_messages(net.db, [message], ago())
    sync.write_messages(net.db, [message], ago())
    assert len(net.work()) == 1


# ── Второе мнение модели ──────────────────────────────────────────────────────

class Judge:
    """Модель: отвечает по словам ответа ИИ и помнит, о чём спрашивали."""

    def __init__(self, **verdicts):
        self.verdicts, self.asked = verdicts, []

    def __call__(self, ai_text, messages, *, phone='', client_text=''):
        self.asked.append((ai_text, [item['text'] for item in messages], phone, client_text))
        return next((verdict for word, verdict in self.verdicts.items() if word in ai_text.lower()), None)


def checks(net):
    return net.rows("SELECT conversation_id, state, check_refused, check_why, checked_at IS NOT NULL FROM syntony_ai_alerts "
                    "ORDER BY conversation_id")


def test_refusal_goes_out_only_after_the_second_opinion(net):
    """Владелец 15.12.2026: «именно моменты с отказами нужно перепроверять с помощью ИИ»."""
    net.bind()
    opinion = Judge(позвоните=judge.Verdict(True, 'отправил звонить'), жүргізілмейді=judge.Verdict(False, 'это о другом'))
    net.hook('c-no', 'contact', 'Здравствуйте', ago(seconds=40))
    net.hook('c-no', 'ai', 'Бұл чатта тіркеу жүргізілмейді.')
    net.hook('c-yes', 'contact', 'Хочу зарегистрироваться', ago(seconds=40))
    net.hook('c-yes', 'ai', REDIRECT)
    net.hook('c-hand', 'contact', 'Хочу зарегистрироваться', ago(seconds=40))
    net.hook('c-hand', 'ai', TO_MANAGER)
    sent = net.work(check=opinion)
    assert sorted(cid for cid in ('c-no', 'c-yes', 'c-hand') for item in sent if cid in item['text']) == ['c-hand', 'c-yes']
    assert checks(net) == [('c-hand', 'alert', None, None, False), ('c-no', 'skipped', False, 'это о другом', True),
                           ('c-yes', 'alert', True, 'отправил звонить', True)]
    assert len(opinion.asked) == 2, 'передачу оператору модель не проверяет'
    assert (REDIRECT, ['Хочу зарегистрироваться', REDIRECT], PHONE, 'Хочу зарегистрироваться') in opinion.asked


def test_silent_judge_never_hides_a_refusal_and_a_repeat_is_not_paid_for(net):
    net.bind()
    opinion = Judge()
    for _ in range(3):
        net.hook('c-1', 'ai', REDIRECT)
    assert len(net.work(check=opinion)) == 1 and len(opinion.asked) == 1
    assert net.rows('SELECT state, check_refused FROM syntony_ai_alerts ORDER BY id') == [
        ('alert', None), ('repeat', None), ('repeat', None)]


def test_false_refusal_does_not_swallow_the_real_one_after_it(net):
    net.bind()
    opinion = Judge(позвоните=judge.Verdict(True, 'x'), жүргізілмейді=judge.Verdict(False, 'y'))
    net.hook('c-1', 'ai', 'Бұл чатта тіркеу жүргізілмейді.', ago(seconds=30))
    net.hook('c-1', 'ai', REDIRECT, ago(seconds=10))
    assert len(net.work(check=opinion)) == 1
    assert net.rows('SELECT state FROM syntony_ai_alerts ORDER BY id') == [('skipped',), ('alert',)]


def test_table_made_before_the_second_opinion_gets_its_columns(net):
    with net.db._get_cursor() as cur:
        cur.execute('ALTER TABLE syntony_ai_alerts DROP COLUMN checked_at, DROP COLUMN check_refused, DROP COLUMN check_why')
        schema.init_syntony_alerts_schema(cur)
    net.hook('c-1', 'ai', REDIRECT)
    net.work(check=Judge(позвоните=judge.Verdict(True, 'x')))
    assert checks(net) == [('c-1', 'alert', True, 'x', True)]


# ── Молчание ИИ ───────────────────────────────────────────────────────────────

def _sync_ran(net, minutes_ago=5):
    with net.db._get_cursor() as cur:
        chat_store.set_mark(cur, sync.MARK_CONVERSATIONS, ago(minutes=minutes_ago))


def test_silence_about_registration_is_reported_once(net):
    net.bind()
    _sync_ran(net)
    net.hook('c-silent', 'contact', 'Хочу зарегистрироваться', ago(minutes=12))
    net.hook('c-thanks', 'contact', 'Спасибо', ago(minutes=12))
    net.hook('c-recent', 'contact', 'Хочу зарегистрироваться', ago(minutes=4))
    net.hook('c-human', 'contact', 'Хочу зарегистрироваться', ago(minutes=12), assigned='user')
    net.hook('c-waits', 'contact', 'Хочу зарегистрироваться', ago(minutes=12),
             handoff={'requestedAt': iso(ago(days=3)), 'resolvedAt': None})
    sent = net.work(chores=service._Chores())
    assert [item['text'].split('\n')[0] for item in sent] == [
        '<b>ИИ не ответил водителю</b> — ждёт ответа больше 10 минут']
    assert 'c-silent' in sent[0]['text']
    assert net.work(chores=service._Chores()) == []
    service._silent_seen.clear()                        # worker перезапустили
    assert net.work(chores=service._Chores()) == []


def test_silence_on_a_support_line_needs_a_direct_request(net):
    net.bind()
    _sync_ran(net)
    net.hook('c-work', 'contact', 'Хочу работать на комфорте', ago(minutes=12), channel=SZOV_CHANNEL)
    net.hook('c-join', 'contact', 'Мені тіркеп беріңізші', ago(minutes=12), channel=SZOV_CHANNEL)
    net.hook('c-voice', 'contact', '', ago(minutes=12), kind='audio', channel=SZOV_CHANNEL)
    net.hook('c-asked', 'contact', 'Мені тіркеп беріңізші', ago(minutes=14), channel=SZOV_CHANNEL)
    net.hook('c-asked', 'ai', 'Қай қаладансыз?', ago(minutes=13), channel=SZOV_CHANNEL)
    net.hook('c-asked', 'contact', 'Хочу работать на комфорте', ago(minutes=12), channel=SZOV_CHANNEL)
    assert service.scan_silent(net.db) == 3, 'о чём голосовое, покажет расшифровка'
    sent = net.work(recognize=lambda message_id: 'Грузовой тариф тіркеп беріңізші')
    assert sorted(cid for cid in ('c-work', 'c-join', 'c-voice', 'c-asked') for item in sent if cid in item['text']) == [
        'c-asked', 'c-join']


def test_silence_is_not_guessed_when_our_copy_is_stale(net):
    net.bind()
    net.hook('c-1', 'contact', 'Хочу зарегистрироваться', ago(minutes=12))
    assert net.work(chores=service._Chores()) == [], 'сторож API ещё ни разу не прошёл'
    _sync_ran(net, minutes_ago=30)
    assert net.work(chores=service._Chores()) == []


def test_answer_that_came_while_the_case_waited_cancels_it(net):
    net.bind()
    _sync_ran(net)
    net.hook('c-1', 'contact', 'Хочу зарегистрироваться', ago(minutes=12))
    assert service.scan_silent(net.db) == 1
    net.hook('c-1', 'ai', 'Здравствуйте! Пришлите, пожалуйста, фото техпаспорта.')
    assert net.work() == [] and net.rows()[0][3] == 'skipped'


def test_silent_voice_is_heard_first(net):
    net.bind()
    _sync_ran(net)
    net.hook('c-reg', 'contact', '', ago(minutes=12), kind='audio', mid='voice-reg')
    net.hook('c-other', 'contact', '', ago(minutes=11), kind='audio', mid='voice-other')
    heard = {'voice-reg': 'Мені тіркеп беріңізші', 'voice-other': 'Баланс қашан түседі'}
    sent = net.work(chores=service._Chores(), recognize=heard.get)
    assert len(sent) == 1 and 'Писал: «голосовое: Мені тіркеп беріңізші»' in sent[0]['text']


def test_documents_left_without_an_answer(net):
    net.bind()
    _sync_ran(net)
    net.hook('c-1', 'ai', ASKS_TO_REGISTER, ago(minutes=20))
    net.hook('c-1', 'contact', '', ago(minutes=15), kind='image')
    assert 'Писал: «фото»' in net.work(chores=service._Chores())[0]['text']


# ── Отказы Telegram ───────────────────────────────────────────────────────────

def _delivery(net):
    return net.rows('SELECT chat_id, attempts, sent_at IS NOT NULL, next_attempt_at IS NOT NULL, error '
                    'FROM syntony_ai_alert_deliveries ORDER BY alert_id, chat_id')


def test_network_failure_is_retried_until_it_goes_through(net):
    net.bind()
    net.hook('c-1', 'ai', REDIRECT)
    assert len(net.work(ConnectionError('нет сети'))) == 1
    assert _delivery(net) == [(GROUP, 1, False, True, 'Telegram не ответил (ConnectionError)')]
    assert net.work() == [], 'раньше срока не повторяем'
    net.due_now()
    assert len(net.work()) == 1
    assert _delivery(net) == [(GROUP, 2, True, False, None)]


def test_telegram_asks_to_wait_and_the_whole_group_waits(net):
    """Больше десятка случаев: ждать должны и те, что в первую пачку отправки не попали."""
    net.bind()
    for number in range(13):
        net.hook('c-%d' % number, 'ai', REDIRECT, ago(seconds=20 - number))
    too_many = {'ok': False, 'description': 'Too Many Requests: retry after 30', 'parameters': {'retry_after': 30}}
    assert len(net.work(too_many)) == 1, 'остальные в эту группу не пробуем'
    waits = net.rows('SELECT EXTRACT(EPOCH FROM next_attempt_at - now()) FROM syntony_ai_alert_deliveries')
    assert len(waits) == 13 and all(20 < float(wait[0]) <= 31 for wait in waits)
    net.due_now()
    assert len(net.work()) == 13


def test_kicked_bot_stops_trying_and_the_group_is_marked(net, caplog):
    net.bind()
    net.hook('c-1', 'ai', REDIRECT)
    net.hook('c-2', 'ai', REDIRECT)
    kicked = {'ok': False, 'description': 'Forbidden: bot was kicked from the supergroup chat'}
    assert len(net.work(kicked, kicked)) == 2
    assert [row[3] for row in _delivery(net)] == [False, False]
    assert caplog.text.count('не ушло') == 1, 'одна строка журнала на группу'
    with net.db._get_cursor() as cur:
        assert store.list_chats(cur)[0]['last_error'].startswith('Forbidden')


def test_group_that_became_a_supergroup_is_followed(net, monkeypatch):
    """Настоящий перенос подписок портала (db/it_tickets.py) — на таблицах-заготовках."""
    monkeypatch.setattr(time, 'tzset', getattr(time, 'tzset', lambda: None), raising=False)
    from db.it_tickets import ItTicketsMixin
    with net.db._get_cursor() as cur:
        cur.execute('CREATE TABLE szov_wallboard_broadcast_chats (direction TEXT, chat_id BIGINT)')
        for table in ItTicketsMixin._TELEGRAM_SUBSCRIPTION_TABLES:
            cur.execute('CREATE TABLE %s (chat_id TEXT PRIMARY KEY, chat_type TEXT)' % table)
        cur.execute('CREATE TABLE it_ticket_channels (chat_id BIGINT, chat_type TEXT, is_active BOOLEAN, '
                    'updated_at TIMESTAMPTZ)')
    monkeypatch.setattr(type(net.db), 'migrate_telegram_chat_id', ItTicketsMixin.migrate_telegram_chat_id, raising=False)
    monkeypatch.setattr(type(net.db), '_TELEGRAM_SUBSCRIPTION_TABLES', ItTicketsMixin._TELEGRAM_SUBSCRIPTION_TABLES,
                        raising=False)
    net.bind()
    net.hook('c-1', 'ai', REDIRECT, ago(seconds=9))
    net.hook('c-2', 'ai', REDIRECT, ago(seconds=8))
    upgraded = {'ok': False, 'description': 'Bad Request: group chat was upgraded to a supergroup chat',
                'parameters': {'migrate_to_chat_id': -1007}}
    sent = [item['chat_id'] for item in net.work(upgraded)]
    assert sent[:2] == [GROUP, -1007]
    net.due_now()
    net.work()
    assert [row[0] for row in net.rows('SELECT chat_id FROM syntony_ai_alert_chats')] == [-1007]
    assert {(row[0], row[2]) for row in _delivery(net)} == {(-1007, True)}


def test_late_message_is_given_up(net):
    net.bind()
    net.hook('c-1', 'ai', REDIRECT, ago(hours=2, minutes=59, seconds=58))
    net.work(ConnectionError())
    time.sleep(2.2)
    net.due_now()
    net.work(ConnectionError())
    assert _delivery(net)[0][3] is False


# ── Несколько процессов и сбои ────────────────────────────────────────────────

def test_parallel_workers_send_each_case_once(net):
    net.bind()
    for number in range(12):
        net.hook('c-%d' % number, 'ai', REDIRECT)
        net.hook('c-%d' % number, 'ai', 'Бұл чатта тіркеу жүргізілмейді.')
    post, errors = Post(), []

    def run():
        try:
            service.run_once(net.db, post=post, recognize=lambda message_id: None)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(4)]
    [thread.start() for thread in threads]
    [thread.join() for thread in threads]
    assert errors == []
    links = [item['text'].rsplit('chats/', 1)[1].split('"')[0] for item in post.sent]
    assert sorted(links) == sorted('c-%d' % number for number in range(12))


def test_a_delivery_is_claimed_by_one_process(net):
    """Пока первый процесс держит отправку, второй её не ждёт и не берёт: сообщение не задвоится."""
    net.bind()
    net.hook('c-1', 'ai', REDIRECT)
    while service.decide_next(net.db, recognize=lambda message_id: None):
        pass
    with net.db._get_cursor() as first:
        assert len(store.claim_deliveries(first)) == 1
        with net.db._get_cursor() as second:
            second.execute("SET LOCAL lock_timeout = '2s'")
            assert store.claim_deliveries(second) == []


def test_dropped_case_is_picked_up_after_the_lease(net):
    net.bind()
    net.hook('c-1', 'ai', REDIRECT)
    with net.db._get_cursor() as cur:
        assert store.claim_candidate(cur)['conversation_id'] == 'c-1'      # под взял и упал
    assert net.work() == []
    with net.db._get_cursor() as cur:
        cur.execute("UPDATE syntony_ai_alerts SET lease_until = now() - interval '1 second'")
    assert len(net.work()) == 1


def test_case_that_cannot_be_decided_does_not_block_the_queue(net, monkeypatch):
    net.bind()
    net.hook('c-bad', 'ai', REDIRECT)
    net.hook('c-good', 'ai', REDIRECT)
    real = service.describe

    def describe(item, *args):
        if item['conversation_id'] == 'c-bad':
            raise ValueError('не разобрать')
        return real(item, *args)

    monkeypatch.setattr(service, 'describe', describe)
    for _ in range(store.MAX_DECIDE_ATTEMPTS + 1):
        try:
            net.work()
        except ValueError:
            pass
        with net.db._get_cursor() as cur:
            cur.execute("UPDATE syntony_ai_alerts SET lease_until = now() - interval '1 second' WHERE lease_until > now()")
    assert net.rows("SELECT state FROM syntony_ai_alerts WHERE conversation_id = 'c-good'") == [('alert',)]
    with net.db._get_cursor() as cur:
        store.cleanup(cur, ago(), keep_days=365, keep_rest_days=14)
    assert net.rows("SELECT state FROM syntony_ai_alerts WHERE conversation_id = 'c-bad'") == [('error',)]


def test_broken_alert_tables_do_not_stop_the_chat_messages(net):
    with net.db._get_cursor() as cur:
        cur.execute('DROP TABLE syntony_ai_alerts CASCADE')
    net.hook('c-1', 'ai', REDIRECT, mid='m-kept')
    assert net.rows('SELECT id FROM syntony_chat_messages') == [('m-kept',)]


# ── Таблица за период и уборка ────────────────────────────────────────────────

def test_first_answer_of_an_employee_is_noted(net):
    net.hook('c-answered', 'ai', REDIRECT, ago(minutes=30))
    net.hook('c-lost', 'ai', REDIRECT, ago(minutes=30))
    net.work()
    net.hook('c-answered', 'human', 'Здравствуйте, помогу', ago(minutes=20))
    net.hook('c-answered', 'human', 'Ещё одно', ago(minutes=10))
    net.hook('c-lost', 'ai', 'Чем ещё помочь?', ago(minutes=9))      # ИИ — не ответ сотрудника
    with net.db._get_cursor() as cur:
        assert store.fill_human_replies(cur, ago(days=3)) == 1
        assert store.fill_human_replies(cur, ago(days=3)) == 0
    with net.db._get_cursor() as cur:
        found = {item['conversation_id']: item for item in store.load_report(cur, ago(days=1), ago())}
    minutes = (found['c-answered']['human_reply_at'] - found['c-answered']['event_at']).total_seconds() / 60
    assert 9 < minutes < 11 and found['c-lost']['human_reply_at'] is None


# ── Прошлые дни ───────────────────────────────────────────────────────────────

@pytest.fixture()
def past(net):
    """Переписка, которая была до включения отбивки: слушателя нет, таблица пустая."""
    chat_store.set_listener(None)
    net.hook('c-old', 'contact', 'Хочу зарегистрироваться', ago(days=9, minutes=3))
    net.hook('c-old', 'ai', REDIRECT, ago(days=9, minutes=2))
    net.hook('c-old', 'ai', 'Бұл чатта тіркеу жүргізілмейді.', ago(days=9, minutes=1))
    net.hook('c-old', 'contact', 'Понял, позвоню', ago(days=9))      # сказано после отказа — не причина
    net.hook('c-old', 'human', 'Здравствуйте, помогу', ago(days=8, hours=23))
    net.hook('c-reg', 'contact', 'Мені қайта тіркеп беріңізші', ago(days=5, minutes=3))
    at = ago(days=5, minutes=2)
    net.hook('c-reg', 'ai', TO_SPECIALIST, at, handoff={
        'requestedAt': iso(at), 'reason': 'crm_action_required', 'summary': 'Просит восстановить аккаунт'})
    net.hook('c-docs', 'contact', 'Не могу подписать документы', ago(days=5))
    net.hook('c-docs', 'ai', TO_SPECIALIST, ago(days=5))
    net.hook('c-late', 'ai', REDIRECT, ago(days=2))
    net.hook('c-late', 'human', 'Ответили через четыре дня', ago(days=-2))
    chat_store.set_listener(service.capture)
    return net


def _fill(net):
    return history.fill(net.db, sleep=lambda seconds: None)


def _table(net):
    with net.db._get_cursor() as cur:
        return store.load_report(cur, ago(days=40), ago(days=-1))


def test_past_days_are_filled_by_the_same_rules_and_never_go_to_the_group(past):
    past.bind()
    assert _fill(past) == 3
    rows = {item['conversation_id']: item for item in _table(past)}
    assert {cid: (item['kind'], item['topic']) for cid, item in rows.items()} == {
        'c-old': ('refusal', 'registration'), 'c-reg': ('handoff', 'reregistration'), 'c-late': ('refusal', 'registration')}
    old, reg = rows['c-old'], rows['c-reg']
    assert (old['repeats'], old['client_text'], old['phone']) == (1, 'Хочу зарегистрироваться', PHONE)
    assert (old['ai_text'], old['park'], old['contact_name']) == (REDIRECT, 'Ноль такси', 'Тестовый Водитель')
    assert 55 < (old['human_reply_at'] - old['event_at']).total_seconds() / 60 < 65
    assert (reg['summary'], reg['reason']) == ('Просит восстановить аккаунт', 'нужно действие в системе')
    assert rows['c-late']['human_reply_at'] is None, 'ответ через четыре дня — уже про другое'
    assert past.work(chores=service._Chores()) == [], 'в группу прошлое не уходит'


def test_past_days_are_filled_once_and_a_restart_changes_nothing(past):
    _fill(past)
    before = _table(past)
    assert _fill(past) is None
    with past.db._get_cursor() as cur:             # под перезапустили до отметки «готово»
        cur.execute('DELETE FROM syntony_chat_sync_marks')
    assert _fill(past) == 0
    assert _table(past) == before


def _fill_by_old_rules(past, monkeypatch):
    """Таблица, какой её оставил прежний отбор: за регистрацию сошла каждая передача, за отказ —
    вопрос о номере, а любой отказ считался прямым."""
    chat_store.set_listener(service.capture)
    now_means = rules.classify

    def meant(text):
        if text.startswith(ASKS_WHICH_NUMBER):
            return rules.KIND_REFUSAL, phrases.REDIRECTED, True
        found = now_means(text)
        return found and found[:2] + (True,)

    with monkeypatch.context() as old:
        old.setattr(service.rules, 'topic', lambda *args, **kwargs: rules.TOPIC_REGISTRATION)
        old.setattr(service.rules, 'classify', meant)
        _fill(past)
    with past.db._get_cursor() as cur:
        cur.execute('DELETE FROM syntony_chat_sync_marks WHERE name = %s', (history.MARK_RULES,))


def _recheck(net):
    return history.recheck(net.db, sleep=lambda seconds: None)


def test_saved_handoffs_are_rechecked_when_the_rules_change(past, monkeypatch, caplog):
    """Лишние передачи уходят из таблицы, тема уточняется; отказы не трогаем."""
    at = ago(days=3)
    chat_store.set_listener(None)
    past.hook('c-tariff', 'contact', 'Грузовой тариф тіркеп беріңізші', ago(days=3, minutes=1), channel=SZOV_CHANNEL)
    past.hook('c-tariff', 'ai', TO_SPECIALIST, at, channel=SZOV_CHANNEL, handoff={
        'requestedAt': iso(at), 'summary': 'Водитель просит подключить тариф к аккаунту'})
    past.hook('c-join', 'contact', 'Мені тіркеп беріңізші', ago(days=3, minutes=1), channel=SZOV_CHANNEL)
    past.hook('c-join', 'ai', TO_SPECIALIST, at, channel=SZOV_CHANNEL)
    _fill_by_old_rules(past, monkeypatch)
    assert {item['conversation_id'] for item in _table(past)} == {'c-old', 'c-reg', 'c-docs', 'c-late', 'c-tariff', 'c-join'}
    with caplog.at_level('INFO'):
        assert _recheck(past) == 2
    assert ('отказался регистрировать 2 из 2, не смог оформить 0 из 0, передал оператору 2 из 4; '
            'вместо снятых взято следующих в чате 0') in caplog.text
    assert {item['conversation_id']: item['topic'] for item in _table(past)} == {
        'c-old': 'registration', 'c-reg': 'reregistration', 'c-late': 'registration', 'c-join': 'registration'}
    assert _recheck(past) is None, 'второй раз не перепроверяем'


def test_request_hidden_behind_a_removed_handoff_takes_its_place(past, monkeypatch, caplog):
    """Сначала спросил про тариф, через час попросил регистрацию: вторая передача была «повтором»."""
    past.bind()
    chat_store.set_listener(None)
    past.hook('c-two', 'contact', 'Грузовой тариф тіркеп беріңізші', ago(days=3, hours=5), channel=SZOV_CHANNEL)
    past.hook('c-two', 'ai', TO_SPECIALIST, ago(days=3, hours=4, minutes=59), channel=SZOV_CHANNEL)
    past.hook('c-two', 'ai', TO_SPECIALIST, ago(days=3, hours=4, minutes=30), channel=SZOV_CHANNEL)
    past.hook('c-two', 'contact', 'Мені қайта тіркеп беріңізші', ago(days=3, hours=4), channel=SZOV_CHANNEL)
    past.hook('c-two', 'ai', TO_SPECIALIST, ago(days=3, hours=3), channel=SZOV_CHANNEL, mid='m-asked')
    past.hook('c-two', 'human', 'Здравствуйте, помогу', ago(days=3, hours=2), channel=SZOV_CHANNEL)
    _fill_by_old_rules(past, monkeypatch)
    with caplog.at_level('INFO'):
        _recheck(past)
    assert 'вместо снятых взято следующих в чате 1' in caplog.text
    found = [item for item in _table(past) if item['conversation_id'] == 'c-two']
    assert [(item['message_id'], item['topic'], item['phone']) for item in found] == [('m-asked', 'reregistration', PHONE)]
    assert 'Мені қайта тіркеп беріңізші' in found[0]['client_text']
    assert 55 < (found[0]['human_reply_at'] - found[0]['event_at']).total_seconds() / 60 < 65
    assert past.work() == [], 'в группу прошлое не уходит'


def test_saved_refusal_that_was_only_a_question_leaves_the_table(past, monkeypatch, caplog):
    """Вопрос ИИ о номере водителя записан отказом. Настоящий отказ после него числился повтором —
    он и остаётся; переписка старше 30 дней для этого не нужна: ответ ИИ лежит в самом случае."""
    chat_store.set_listener(None)
    past.hook('c-asked', 'ai', ASKS_WHICH_NUMBER, ago(days=20))
    for cid, words in (('c-wait', 'Күткен уақытым зая кетеді ме'), ('c-indirect', 'Мені тіркеп беріңізші')):
        past.hook(cid, 'contact', words, ago(days=3, minutes=1), channel=SZOV_CHANNEL)
        past.hook(cid, 'ai', INDIRECT, ago(days=3), channel=SZOV_CHANNEL)
    # Переспросил номер и передал чат: отказа нет, а передача остаётся — она есть и в снимке диалога.
    at = ago(days=3)
    past.hook('c-moved', 'contact', 'Мені тіркеп беріңізші', ago(days=3, minutes=1))
    past.hook('c-moved', 'ai', ASKS_WHICH_NUMBER + ' ' + TO_SPECIALIST, at, handoff={'requestedAt': iso(at)})
    past.hook('c-both', 'ai', ASKS_WHICH_NUMBER, ago(days=3, hours=2))
    past.hook('c-both', 'ai', TO_MANAGER, ago(days=3, hours=1), mid='m-handoff')
    past.hook('c-both', 'ai', REDIRECT, ago(days=3), mid='m-refused')
    _fill_by_old_rules(past, monkeypatch)
    assert {'c-asked', 'c-both', 'c-wait', 'c-indirect'} <= {item['conversation_id'] for item in _table(past)}
    with past.db._get_cursor() as cur:
        cur.execute('DELETE FROM syntony_chat_messages WHERE created_at < %s', (ago(days=19),))
        cur.execute("DELETE FROM syntony_chat_conversations WHERE id = 'c-asked'")
    with caplog.at_level('INFO'):
        _recheck(past)
    assert 'отказался регистрировать 3 из 7' in caplog.text and 'взято следующих в чате 1' in caplog.text
    left = [(item['conversation_id'], item['kind'], item['message_id']) for item in _table(past)]
    assert [row for row in left if row[0] in ('c-asked', 'c-both')] == [
        ('c-both', 'handoff', 'm-handoff'), ('c-both', 'refusal', 'm-refused')]
    assert 'c-indirect' in {row[0] for row in left} and 'c-wait' not in {row[0] for row in left}
    assert [row[1] for row in left if row[0] == 'c-moved'] == ['handoff']


def test_saved_refusals_are_verified_one_by_one(past):
    """Прошлые отказы и те, на которых модель промолчала: свежие первыми, снятый уступает место
    настоящему, который числился его повтором."""
    chat_store.set_listener(None)
    past.hook('c-two', 'ai', 'Бұл чатта тіркеу жүргізілмейді.', ago(days=1, hours=3), mid='m-false')
    past.hook('c-two', 'ai', REDIRECT, ago(days=1), mid='m-real')
    past.hook('c-dumb', 'ai', 'Онлайн такую регистрацию не делают.', ago(hours=20))
    chat_store.set_listener(service.capture)
    _fill(past)
    opinion = Judge(позвоните=judge.Verdict(True, 'да'), жүргізілмейді=judge.Verdict(False, 'нет'))
    verify = lambda: history.verify_next(past.db, check=opinion)  # noqa: E731
    assert verify() is None, 'модель не ответила — случай остаётся'
    assert verify() == judge.Verdict(False, 'нет') and verify() == judge.Verdict(True, 'да')
    while verify() is not False:
        pass
    table = [(item['conversation_id'], item['message_id']) for item in _table(past) if item['kind'] == 'refusal']
    assert [row for row in table if row[0] == 'c-two'] == [('c-two', 'm-real')]
    assert {'c-dumb', 'c-old', 'c-late'} <= {row[0] for row in table}
    # Модель видит переписку до ответа: «Понял, позвоню» и ответ сотрудника были уже после отказа.
    seen = next(texts for text, texts, _, _ in opinion.asked if text == REDIRECT and 'Хочу зарегистрироваться' in texts)
    assert seen == ['Хочу зарегистрироваться', REDIRECT]
    asked = len(opinion.asked)
    assert verify() is False and len(opinion.asked) == asked, 'проверенное второй раз не оплачиваем'
    with past.db._get_cursor() as cur:
        cur.execute("UPDATE syntony_ai_alerts SET checked_at = now() - interval '2 hours'")
    assert verify() is None and len(opinion.asked) == asked + 1, 'через час спросим ещё раз — но только молчавшую'
    assert verify() is False


def test_new_rules_make_the_model_read_confirmed_refusals_again(past):
    """Вопрос модели поменялся вместе с правилами: подтверждённое прежним вопросом — спросить заново."""
    _fill(past)
    confirm = Judge(позвоните=judge.Verdict(True, 'прежний вопрос'))
    while history.verify_next(past.db, check=confirm) is not False:
        pass
    asked = len(confirm.asked)
    assert asked == 2 and {row[2] for row in checks(past) if row[1] == 'alert' and row[4]} == {True}
    with past.db._get_cursor() as cur:
        cur.execute('DELETE FROM syntony_chat_sync_marks WHERE name = %s', (history.MARK_RULES,))
    _recheck(past)
    deny = Judge(позвоните=judge.Verdict(False, 'новый вопрос'), жүргізілмейді=judge.Verdict(False, 'и этот'))
    while history.verify_next(past.db, check=deny) is not False:
        pass
    assert len(deny.asked) == asked + 1, 'и тот, что числился повтором снятого'
    assert [item for item in _table(past) if item['kind'] == 'refusal'] == []


def test_verification_is_off_without_a_key(past, monkeypatch):
    _fill(past)
    monkeypatch.setattr(judge, 'is_configured', lambda: False)
    assert history.verify_next(past.db) is False
    assert past.rows('SELECT count(*) FROM syntony_ai_alerts WHERE checked_at IS NOT NULL') == [(0,)]


def test_recheck_trusts_the_saved_words_when_the_chat_is_already_trimmed(past, monkeypatch):
    """Переписку старше 30 дней убирают, голосовые в ней — без текста: нет доказательства в переписке
    — не значит, что его не было."""
    at = ago(days=20)
    chat_store.set_listener(None)
    words = {'c-asked': 'Мені тіркеп беріңізші', 'c-tariff': 'Грузовой тариф тіркеп беріңізші',
             'c-voice': 'голосовое: Тіркеп беріңізші', 'c-sales': 'Алматы', 'c-gone': 'Алматы'}
    for cid in words:
        channel = OP_CHANNEL if cid == 'c-sales' else SZOV_CHANNEL
        moment = ago(days=3) if cid == 'c-voice' else at
        past.hook(cid, 'contact', 'Здравствуйте', moment - timedelta(minutes=1), channel=channel)
        past.hook(cid, 'ai', TO_SPECIALIST, moment, channel=channel)
    _fill_by_old_rules(past, monkeypatch)
    with past.db._get_cursor() as cur:
        for cid, text in words.items():
            cur.execute('UPDATE syntony_ai_alerts SET client_text = %s WHERE conversation_id = %s', (text, cid))
        cur.execute('DELETE FROM syntony_chat_messages WHERE created_at < %s', (ago(days=19),))
        cur.execute("DELETE FROM syntony_chat_conversations WHERE id = 'c-gone'")
    _recheck(past)
    assert {item['conversation_id'] for item in _table(past)} & set(words) == {'c-asked', 'c-voice', 'c-sales', 'c-gone'}


def test_fresh_table_needs_no_recheck(past):
    _fill(past)
    assert _recheck(past) is None


def test_past_days_join_the_live_cases_without_doubles(past):
    """Отбивку включили днём: утренний отказ приходит из истории, дневной уже записан вживую."""
    past.bind()
    past.hook('c-today', 'ai', REDIRECT, ago(minutes=1), mid='m-live')
    assert len(past.work()) == 1
    chat_store.set_listener(None)
    past.hook('c-today', 'ai', REDIRECT, ago(hours=5), mid='m-morning')
    chat_store.set_listener(service.capture)
    _fill(past)
    today = [item for item in _table(past) if item['conversation_id'] == 'c-today']
    assert [(item['message_id'], item['repeats']) for item in today] == [('m-live', 1)]
    assert past.work() == []


def test_coverage_is_known_only_after_the_fill(past):
    def covered():
        with past.db._get_cursor() as cur:
            return history.coverage(cur)

    past.hook('c-live', 'ai', REDIRECT)
    past.work()
    assert covered() == history.Coverage(None, None)
    _fill(past)
    since, live = covered()
    assert abs(since - ago(days=9, minutes=3)) < timedelta(minutes=1)
    assert abs(live - ago()) < timedelta(minutes=2)
    start, end = rules.local(ago(days=14)).date(), rules.local(ago(days=1)).date()
    text = report.caption(_table(past), start, end, covered())
    assert 'Данные есть с %s' % rules.local(since).strftime('%d.%m.%Y') in text
    assert '«Не ответил» считается с %s' % rules.local(live).strftime('%d.%m.%Y') in text


def test_empty_database_is_not_marked_as_filled(net):
    assert _fill(net) is None
    with net.db._get_cursor() as cur:
        assert history.coverage(cur).since is None


def test_history_failure_is_logged_without_the_messages_and_retried(past, monkeypatch, caplog):
    pauses, calls = [], []

    def broken(db):
        calls.append(1)
        if len(calls) < 3:
            raise RuntimeError('переписка водителя')

    monkeypatch.setattr(history, 'fill', broken)
    monkeypatch.setattr(history, 'recheck', lambda db: calls.append('recheck'))
    monkeypatch.setattr(history.time, 'sleep', pauses.append)
    history._run(past.db)
    assert calls == [1, 1, 1, 'recheck'] and pauses == [history.START_AFTER_SECONDS, 300, 1800]
    assert 'прошлые дни не заполнены (RuntimeError' in caplog.text and 'водителя' not in caplog.text


def test_cleanup_keeps_cases_for_a_year_and_the_rest_for_two_weeks(net):
    net.hook('c-1', 'ai', REDIRECT)
    net.hook('c-2', 'ai', TO_SPECIALIST)
    net.work()
    for days, left in ((13, 2), (15, 1), (364, 1), (366, 0)):
        with net.db._get_cursor() as cur:
            store.cleanup(cur, ago(days=-days), keep_days=service.KEEP_DAYS, keep_rest_days=service.KEEP_REST_DAYS)
        assert len(net.rows()) == left, days


def test_unbinding_drops_what_has_not_been_sent(net):
    net.bind()
    net.hook('c-1', 'ai', REDIRECT)
    net.work(ConnectionError())
    with net.db._get_cursor() as cur:
        assert store.remove_chat(cur, GROUP) is True
        assert store.remove_chat(cur, GROUP) is False
    net.due_now()
    assert net.work() == []


def test_repeated_subscription_keeps_the_chosen_kinds(net):
    net.bind(kinds=[rules.KIND_REFUSAL])
    with net.db._get_cursor() as cur:
        assert store.add_chat(cur, GROUP, 'Новое имя', 2) is False
        chat = store.get_chat(cur, GROUP)
    assert (chat['title'], chat['kinds']) == ('Новое имя', [rules.KIND_REFUSAL])


def test_background_thread_wakes_up_and_sends(net, monkeypatch):
    """Настоящий поток: вебхук → kick → сообщение, без ожидания опроса раз в 15 секунд."""
    net.bind()
    post = Post()
    monkeypatch.setattr(service.telegram.requests, 'post', post)
    monkeypatch.setattr(service, '_worker', None)
    service.start_worker(net.db, watch=False)
    started = time.monotonic()
    net.hook('c-1', 'ai', REDIRECT)
    service.kick()
    while not post.sent and time.monotonic() - started < 10:
        time.sleep(0.05)
    assert post.sent and time.monotonic() - started < 5
    assert json.loads(json.dumps(post.sent[0]))['chat_id'] == GROUP
    monkeypatch.setattr(service, 'run_once', lambda *args, **kwargs: None)      # поток больше не ходит в базу


def test_queries_use_the_indexes(net):
    """На проде в переписке сотни тысяч строк: поиск молчания и разбор не должны читать её целиком."""
    with net.db._get_cursor() as cur:
        cur.execute('SET LOCAL enable_seqscan = off')
        cur.execute("EXPLAIN SELECT id FROM syntony_ai_alerts WHERE state = 'new' AND attempts < 5 ORDER BY id LIMIT 1")
        assert 'idx_syntony_ai_alerts_new' in str(cur.fetchall())
        cur.execute("EXPLAIN SELECT id FROM syntony_chat_messages WHERE conversation_id = 'c' AND created_at >= now() "
                    "AND created_at <= now() AND delete_scope IS NULL ORDER BY created_at DESC, id DESC LIMIT 80")
        assert 'idx_syntony_chat_messages_conversation' in str(cur.fetchall())


def test_wording_of_the_ai_reaches_the_table_untouched(net):
    net.hook('c-1', 'ai', REDIRECT)
    net.work()
    assert net.rows('SELECT ai_text, detail FROM syntony_ai_alerts') == [(REDIRECT, phrases.REDIRECTED)]
