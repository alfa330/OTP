# -*- coding: utf-8 -*-
"""«Отчёт по сменам» · «Чат» на переписке Syntony (IC-3, владелец 02.12.2026: «подправь»).

Что закреплено:
  * с дня перехода (verifiers.first_day) чаты — из Syntony, раньше — из Wazzup; смены — по-прежнему
    кнопка смены «Чатов ОП»;
  * первый ответ — правило «Чатов ОП» (у чата за день одно значение, засчитано ответившему), а для ИИ —
    правила табло 26.11.2026: ответ ИИ закрывает ожидание и ничей, передача человеку открывает его
    заново, «передаю оператору» после передачи его не закрывает, новый диалог ИИ ведёт заново;
    у строк Wazzup результат прежний;
  * ИИ и передача — не сотрудники: разговор «закончить» не могут;
  * Syntony хранит переписку 30 суток: когда чистка срежет начало её истории, отчёт начинается с
    первых полных суток Syntony, а месяц целиком раньше — отказ, а не смены с нулями.
Люди и номера выдуманы.
"""

import unittest
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import Flask

from op_wallboard import chat_shifts as S
from op_wallboard import chat_shifts_routes as R

ALMATY = ZoneInfo('Asia/Almaty')
NAMES = {7: 'Оператор Семь', 8: 'Оператор Восемь'}
AUTHORS = {'Оператор Семь': 7, 'Семь Оператор': 7, 'Оператор Восемь': 8}


def at(text):
    return datetime.strptime(text, '%Y-%m-%d %H:%M:%S')


def ev(text, key, note=None):
    return (at(text), key, note)


def _row(text, chat, conversation, **fields):
    base = {'channel_id': 'ch', 'chat_id': chat, 'at': at(text), 'is_echo': False, 'user_id': None,
            'is_bot': False, 'message_id': '%s-%s-%s' % (fields.get('kind', 'm'), chat, text),
            'author_id': None, 'type': None, 'conversation_id': conversation}
    fields.pop('kind', None)
    base.update(fields)
    return base


def client(text, chat='s1', conversation='d1'):
    return _row(text, chat, conversation, kind='in')


def staff(text, user, chat='s1', conversation='d1'):
    return _row(text, chat, conversation, kind='out-%s' % user, is_echo=True, user_id=user,
                author_id=NAMES.get(user, 'Чужой'))


def ai(text, chat='s1', conversation='d1'):
    return _row(text, chat, conversation, kind='ai', is_echo=True, is_ai=True)


def handoff(text, chat='s1', conversation='d1'):
    return _row(text, chat, conversation, kind='handoff', is_handoff=True,
                message_id='handoff-%s' % conversation)


def mailing(text, chat='s1'):
    return _row(text, chat, None, kind='mail', is_echo=True)


def first_replies(rows, verifiers=(7, 8)):
    days = {}
    for _row_ in S._tap_first_reply_days(rows, days):
        pass
    return {user: sorted(delay for _at, delay in values)
            for user, values in S.first_reply_days(days, set(verifiers)).items()}


class FirstReplyTests(unittest.TestCase):
    def test_wazzup_rule_is_unchanged(self):
        # Первое исходящее после первой реплики клиента за день; рассылка первой — никому.
        self.assertEqual(first_replies([client('2026-11-19 10:00:00'), client('2026-11-19 10:01:00'),
                                        staff('2026-11-19 10:03:00', 7), staff('2026-11-19 10:04:00', 8)]),
                         {7: [180.0]})
        self.assertEqual(first_replies([client('2026-11-19 10:00:00'), mailing('2026-11-19 10:01:00'),
                                        staff('2026-11-19 10:03:00', 7)]), {})
        # Ответ в ту же секунду, что реплика, первым не считается — как было.
        self.assertEqual(first_replies([client('2026-11-19 10:00:00'), staff('2026-11-19 10:00:00', 8),
                                        staff('2026-11-19 10:02:00', 7)]), {7: [120.0]})
        # Ответ до реплики клиента — не ответ.
        self.assertEqual(first_replies([staff('2026-11-19 09:00:00', 8), client('2026-11-19 10:00:00'),
                                        staff('2026-11-19 10:01:00', 7)]), {7: [60.0]})

    def test_ai_reply_closes_waiting(self):
        rows = [client('2026-11-19 10:00:00'), ai('2026-11-19 10:00:05'),
                staff('2026-11-19 10:20:00', 8),                       # вмешался без передачи — не первый
                client('2026-11-19 11:00:00'), staff('2026-11-19 11:02:00', 7)]
        # 8-й ответил, когда клиенту уже ответил ИИ, — это не первый ответ; первый — у 7-го, от новой
        # реплики клиента.
        self.assertEqual(first_replies(rows), {7: [120.0]})

    def test_handoff_starts_waiting_and_ai_after_it_does_not_close(self):
        rows = [client('2026-11-19 10:00:00'), ai('2026-11-19 10:00:05'), client('2026-11-19 10:02:00'),
                handoff('2026-11-19 10:03:00'), ai('2026-11-19 10:03:00'), staff('2026-11-19 10:05:00', 7)]
        self.assertEqual(first_replies(rows), {7: [120.0]})

    def test_new_conversation_ai_leads_again(self):
        rows = [client('2026-11-19 10:00:00', conversation='d1'), handoff('2026-11-19 10:01:00', conversation='d1'),
                client('2026-11-19 12:00:00', conversation='d2'), ai('2026-11-19 12:00:05', conversation='d2'),
                staff('2026-11-19 12:30:00', 7, conversation='d2')]
        self.assertEqual(first_replies(rows), {})

    def test_day_by_day(self):
        rows = [client('2026-11-19 23:50:00'), staff('2026-11-19 23:55:00', 7),
                client('2026-11-20 09:00:00'), staff('2026-11-20 09:01:00', 8)]
        self.assertEqual(first_replies(rows), {7: [300.0], 8: [60.0]})


class ProcessedTests(unittest.TestCase):
    EVENTS = {7: [ev('2026-11-19 09:00:00', 'готов'), ev('2026-11-19 18:00:00', 'выключен')]}

    def build(self, rows):
        report = S.build_report(events_by_operator=self.EVENTS, names=NAMES, rows=list(rows),
                                day_from=date(2026, 11, 19), day_to=date(2026, 11, 19),
                                now=at('2026-11-20 12:00:00'), phone_offs={}, verifier_ids={7, 8})
        (row,) = report['shifts']
        return row

    def test_ai_after_the_verifier_does_not_finish_the_conversation(self):
        row = self.build([client('2026-11-19 10:00:00'), staff('2026-11-19 10:01:00', 7),
                          client('2026-11-19 10:05:00'), ai('2026-11-19 10:05:05')])
        self.assertEqual((row['taken_chats'], row['processed_chats'], row['messages']), (1, 1, 1))
        self.assertEqual(row['first_reply_seconds'], 60)

    def test_colleague_still_finishes_it(self):
        row = self.build([client('2026-11-19 10:00:00'), staff('2026-11-19 10:01:00', 7),
                          client('2026-11-19 10:05:00'), staff('2026-11-19 10:06:00', 8)])
        self.assertEqual((row['taken_chats'], row['processed_chats']), (1, 0))

    def test_handoff_gives_the_lead_and_the_first_reply(self):
        row = self.build([client('2026-11-19 10:00:00'), ai('2026-11-19 10:00:05'),
                          handoff('2026-11-19 10:03:00'), ai('2026-11-19 10:03:00'),
                          staff('2026-11-19 10:05:00', 7)])
        self.assertEqual(row['first_reply_seconds'], 120)
        # Обработка — от передачи (не раньше 5 минут до ответа), а не от первой реплики клиента.
        self.assertEqual(row['handling_seconds'], 120)
        self.assertEqual((row['taken_chats'], row['processed_chats']), (1, 1))


def _aware(text):
    return at(text).replace(tzinfo=ALMATY)


class _Cursor:
    """Ответы базы по тексту запроса: Wazzup до перехода, Syntony — с него."""

    def __init__(self, data):
        self.data = data
        self.rows = []

    def execute(self, sql, params=None):
        data = self.data
        if 'FROM syntony_chat_sync_marks' in sql:
            self.rows = []
        elif 'SELECT min(created_at) FROM syntony_chat_messages' in sql:
            self.rows = [(data['earliest'],)]
        elif 'SELECT DISTINCT m.author_name' in sql:
            data['syntony_reads'].append(('authors', params['start'], params['end']))
            self.rows = [(name,) for name in sorted({m[5] for m in data['syntony'] if m[5]})]
        elif 'WITH chats AS' in sql and 'syntony_chat_messages' in sql:
            data['syntony_reads'].append(('window', tuple(params['authors'])))
            self.rows = [m for m in data['syntony'] if params['start'] <= m[7] < params['end']]
        elif 'to_regclass' in sql:
            self.rows = [(False,)]
        elif 'wazzup_messages' in sql:
            data['wazzup_reads'].append((params['since'], params['until']))
            self.rows = [(m['channel_id'], m['chat_id'], m['at'], m['is_echo'], m['user_id'], m['is_bot'],
                          m['message_id'], m['author_id'], m['type']) for m in data['wazzup']
                         if params['since'] <= m['at'] < params['until']]
        elif 'UNION' in sql:
            self.rows = [(7,)]
        elif 'NOT LIKE' in sql:
            self.rows = []
        elif 'client_event_id LIKE' in sql:
            self.rows = [(7,) + item for item in data['events']]
        elif 'FROM users' in sql:
            self.rows = [(7, NAMES[7])]
        else:
            raise AssertionError(sql)

    def fetchall(self):
        return list(self.rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None


def _syntony_message(mid, text, direction, sender, author=None, conversation='d1', contact='driver-1',
                     handoff_at=None):
    return (mid, 'ch-op', contact, direction, sender, author, None, _aware(text), conversation,
            handoff_at.astimezone(timezone.utc).isoformat() if handoff_at else None, None)


class RoutesTests(unittest.TestCase):
    def setUp(self):
        self.now = at('2026-11-20 12:00:00')
        self.data = {
            # Днём — перерыв: смена живёт и без сообщений (тишина дольше 8 часов её бы оборвала).
            'events': [ev('2026-11-17 09:00:00', 'готов'), ev('2026-11-17 18:00:00', 'выключен'),
                       ev('2026-11-19 09:00:00', 'готов'), ev('2026-11-19 13:00:00', 'перерыв'),
                       ev('2026-11-19 13:30:00', 'готов'), ev('2026-11-19 18:00:00', 'выключен')],
            'wazzup': [
                {'channel_id': 'w', 'chat_id': 'c1', 'at': at('2026-11-17 10:00:00'), 'is_echo': False,
                 'user_id': None, 'is_bot': False, 'message_id': 'w1', 'author_id': None, 'type': 'text'},
                {'channel_id': 'w', 'chat_id': 'c1', 'at': at('2026-11-17 10:02:00'), 'is_echo': True,
                 'user_id': 7, 'is_bot': False, 'message_id': 'w2', 'author_id': 'a7', 'type': 'text'},
            ],
            'syntony': [
                _syntony_message('s1', '2026-11-19 10:00:00', 'inbound', 'contact',
                                 handoff_at=_aware('2026-11-19 10:03:00')),
                _syntony_message('s2', '2026-11-19 10:00:05', 'outbound', 'ai',
                                 handoff_at=_aware('2026-11-19 10:03:00')),
                _syntony_message('s3', '2026-11-19 10:03:00', 'outbound', 'ai',
                                 handoff_at=_aware('2026-11-19 10:03:00')),
                _syntony_message('s4', '2026-11-19 10:05:00', 'outbound', 'human', 'Семь Оператор',
                                 handoff_at=_aware('2026-11-19 10:03:00')),
            ],
            'earliest': _aware('2026-11-01 00:05:00'),
            'syntony_reads': [],
            'wazzup_reads': [],
        }
        self.app_for(first_day=date(2026, 11, 18))

    def app_for(self, first_day, enabled=True):
        data = self.data

        class _Db:
            @contextmanager
            def _get_cursor(self_inner):
                yield _Cursor(data)

        app = Flask(__name__)
        app.register_blueprint(R.build_chat_shifts_blueprint(
            db=_Db(), require_api_key=lambda fn: fn, build_cors_preflight_response=lambda: ('', 204),
            guard=lambda: (10, None), now=lambda: self.now,
            syntony={'matcher': lambda names: AUTHORS.get, 'enabled': lambda: enabled,
                     'first_day': lambda: first_day, 'channels': lambda: {'ch-op'}}))
        self.client = app.test_client()

    def test_month_reads_wazzup_before_the_move_and_syntony_after(self):
        body = self.client.get('/api/op_wallboard/chat_shifts?month=2026-11').get_json()
        by_date = {row['date']: row for row in body['shifts']}
        self.assertEqual(sorted(by_date), ['2026-11-17', '2026-11-19'])
        self.assertEqual(by_date['2026-11-17']['first_reply_seconds'], 120)   # Wazzup
        self.assertEqual(by_date['2026-11-19']['first_reply_seconds'], 120)   # Syntony: от передачи
        self.assertEqual((by_date['2026-11-19']['taken_chats'], by_date['2026-11-19']['processed_chats']), (1, 1))
        # Источники делят окно по дню перехода.
        border = at('2026-11-18 00:00:00')
        self.assertTrue(all(until <= border for _since, until in self.data['wazzup_reads']))
        self.assertEqual(self.data['syntony_reads'][0][1], border.replace(tzinfo=ALMATY))
        self.assertEqual(self.data['syntony_reads'][1], ('window', ('Семь Оператор',)))

    def test_without_syntony_everything_is_wazzup(self):
        self.app_for(first_day=date(2026, 11, 18), enabled=False)
        body = self.client.get('/api/op_wallboard/chat_shifts?month=2026-11').get_json()
        by_date = {row['date']: row for row in body['shifts']}
        self.assertIsNone(by_date['2026-11-19']['first_reply_seconds'])
        self.assertEqual(by_date['2026-11-19']['taken_chats'], 0)
        self.assertEqual(by_date['2026-11-17']['first_reply_seconds'], 120)
        self.assertEqual(self.data['syntony_reads'], [])

    def test_no_verifier_wrote_in_syntony(self):
        self.data['syntony'] = [m[:5] + ('Чужой Автор',) + m[6:] if m[4] == 'human' else m
                                for m in self.data['syntony']]
        body = self.client.get('/api/op_wallboard/chat_shifts?month=2026-11').get_json()
        by_date = {row['date']: row for row in body['shifts']}
        self.assertEqual(by_date['2026-11-19']['taken_chats'], 0)
        self.assertEqual([read[0] for read in self.data['syntony_reads']], ['authors'])

    def test_syntony_cleanup_moves_the_start_of_the_report(self):
        # Через месяц: чистка Syntony срезала её историю до 26.11 — дни раньше дали бы нули.
        self.now = at('2026-12-26 12:00:00')
        self.data['earliest'] = _aware('2026-11-26 10:00:00')
        self.app_for(first_day=date(2026, 11, 18))
        body = self.client.get('/api/op_wallboard/chat_shifts?month=2026-11').get_json()
        self.assertEqual(body['day_from'], '2026-11-27')
        self.assertEqual(body['months'][-1]['value'], '2026-11')
        self.assertIn('с 27.11', body['months'][-1]['label'])
        self.data['earliest'] = _aware('2026-12-02 00:01:00')
        self.app_for(first_day=date(2026, 11, 18))
        response = self.client.get('/api/op_wallboard/chat_shifts?month=2026-11')
        self.assertEqual(response.status_code, 400)
        self.assertIn('Syntony хранится', response.get_json()['error'])

    def test_whole_history_still_kept(self):
        # Сейчас (данные Syntony целы с дня перехода) граница — прежние 45 суток Wazzup.
        self.assertIsNone(R.syntony_floor({'earliest': _aware('2026-11-17 00:01:00')}, date(2026, 11, 17)))
        self.assertEqual(R.syntony_floor({'earliest': _aware('2026-11-20 03:00:00')}, date(2026, 11, 17)),
                         date(2026, 11, 21))
        self.assertIsNone(R.syntony_floor({'earliest': None}, date(2026, 11, 17)))


class WiringTests(unittest.TestCase):
    def test_portal_passes_the_wallboard_matcher(self):
        from pathlib import Path
        source = (Path(__file__).resolve().parents[1] / 'bot_schedule2.py').read_text(encoding='utf-8-sig')
        block = source[source.index('«Отчёт по сменам» · «Чат» (SALES-1'):]
        block = block[:block.index('Отчёт по сменам · чат: Blueprint НЕ подключён')]
        self.assertIn("syntony={'matcher': _op_chat_syntony_matcher, 'is_test_sql': _op_chat_test_is_test_sql}",
                      block)


if __name__ == '__main__':
    unittest.main()
