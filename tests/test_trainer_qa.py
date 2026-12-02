# -*- coding: utf-8 -*-
"""Тренажёр, 02.12.2026: ИИ-оценка звонка по шкале отдела и водитель, который ждёт.

Тренер: «он не дожидается ответа, и получается так, будто оператор его
перебивает»; владелец: после звонка — ИИ-оценка «по шкале ИИ-оценки», чтобы
тренер видел, как этот звонок оценили бы на линии. Здесь держится:

  — «Минутку, сейчас посмотрю» — водитель молчит, модель не зовётся; ответ
    модели «…» (правило 11 промпта) — тоже молчание;
  — после молчания две реплики оператора уходят модели одной;
  — стенограмма для оценки — то, что прозвучало: непрозвучавший ответ водителя
    и его молчание в неё не попадают;
  — оценка идёт тем же движком, что звонок из АТС линии СЗоВ, балл — той же
    формулой (критическая ошибка обнуляет);
  — после звонка оценка запускается в фоне, итог и сбой — в строке сессии,
    зависшую и упавшую можно запустить ещё раз, готовую — нет;
  — журнал отдаёт оценку в списке и в разборе разговора.
"""

import contextlib
import datetime
import json
import unittest
from unittest import mock

from voice_trainer import qa, scenarios
from tests.test_trainer_cut import Cursor, Db, FakeCreds, history_row


class QaCursor(Cursor):
    """Заглушка курсора с ответами на запросы оценки."""

    def __init__(self):
        super().__init__()
        self.claim = True
        self.mode = 'driver'
        self.qa_state = {'started_at': '2026-12-02T10:00:00+00:00', 'ended_by': 'operator'}
        self.qa_row = None
        self.list_rows = []
        self.crm_row = None

    def fetchone(self):
        sql = self._last
        if sql.startswith('SELECT mode, scenario_key, driver_seed, crm_work'):
            return self.crm_row
        if "SET qa_status = 'pending'" in sql:
            return (1,) if self.claim else None
        if sql.startswith('SELECT qa FROM trainer_sessions'):
            return (self.qa_state,)
        if sql.startswith('SELECT mode FROM trainer_sessions'):
            return (self.mode,)
        if sql.startswith('SELECT qa_status, qa_score, qa,'):
            return self.qa_row
        return super().fetchone()

    def fetchall(self):
        if 'FROM trainer_sessions s' in self._last:
            return self.list_rows
        return super().fetchall()


class QaDb(Db):
    def __init__(self):
        self.cursor = QaCursor()


def build(env_map=None):
    from flask import Flask

    from voice_trainer.routes import build_trainer_blueprint

    base = {'SONIOX_API_KEY': 's',
            'GOOGLE_APPLICATION_CREDENTIALS_CONTENT': '{"type": "service_account"}'}
    base.update(env_map or {})
    db = QaDb()
    app = Flask(__name__)
    app.register_blueprint(build_trainer_blueprint(
        db=db,
        require_api_key=lambda f: f,
        build_cors_preflight_response=lambda: ('', 204),
        resolve_requester=lambda: (7, None, None),
        is_super_admin_role=lambda value: str(value).strip().lower() == 'super_admin',
        env=lambda key, default=None: base.get(key, default),
        # Фоновая оценка — сразу, в том же потоке: тест видит её итог.
        run_job=lambda fn, *args: fn(*args),
    ))
    return app.test_client(), db


class ModelReply:
    status_code = 200

    def __init__(self, text):
        self.text = ''
        self._text = text

    def json(self):
        return {'candidates': [{'content': {'parts': [{'text': self._text}]}}],
                'usageMetadata': {'promptTokenCount': 10, 'candidatesTokenCount': 2}}


@contextlib.contextmanager
def model_says(text):
    """Модель водителя отвечает text; тела запросов — в calls."""
    calls = []

    def post(_self, _url, **kwargs):
        calls.append(kwargs.get('json'))
        return ModelReply(text)

    with mock.patch('google.oauth2.service_account.Credentials.from_service_account_info',
                    FakeCreds.from_service_account_info), \
            mock.patch('httpx.Client.post', post):
        yield calls


def updates(db, needle):
    return [(sql, params) for sql, params in db.cursor.executed if needle in sql]


# ── просьба подождать ────────────────────────────────────────────────────────

class WaitRequestTest(unittest.TestCase):
    def test_wait_requests_are_recognised_in_both_languages(self):
        for text in ('Минутку.', 'Одну минуту, я посмотрю.', 'Хорошо, сейчас посмотрю.',
                     'Сейчас посмотрю и скажу', 'Оставайтесь на линии, я переведу вас на специалиста',
                     'Секундочку', 'Подождите, пожалуйста, я проверю', 'Так, дайте мне минуту',
                     'Бір минут күте тұрыңыз', 'Жақсы, қазір қарап өтем.', 'Күте тұрыңыз'):
            self.assertTrue(scenarios.is_wait_request(text), text)

    def test_a_question_or_a_request_after_it_is_answered(self):
        for text in ('Минутку, назовите ваш номер', 'Минутку, повторите фамилию',
                     'Подождите, скажите номер заказа', 'Подождите, я не понял',
                     'Вы можете подождать?', 'Бір минут күте тұрасыз ба?',
                     'Бір минут күте тұрасыз ба',          # вопрос без знака — по частице
                     'Сейчас объясню, как вывести деньги', 'Здравствуйте, чем могу помочь'):
            self.assertFalse(scenarios.is_wait_request(text), text)

    def test_long_speech_with_a_wait_word_is_not_a_wait(self):
        text = ('Смотрите, у вас удержали комиссию парка за заказ, это сто двадцать семь '
                'тенге, это по условиям договора, вы с ними согласились при регистрации, '
                'сейчас посмотрю ещё раз что там по выводу')
        self.assertFalse(scenarios.is_wait_request(text))

    def test_silence_reply_is_only_dots(self):
        for reply in ('…', '...', ' … ', '', '. . .'):
            self.assertTrue(scenarios.is_silence_reply(reply), repr(reply))
        for reply in ('Ага.', '…ага', 'Мхм'):
            self.assertFalse(scenarios.is_silence_reply(reply), repr(reply))


class SilentTurnTest(unittest.TestCase):
    def test_wait_request_gets_silence_without_calling_the_model(self):
        client, db = build()
        with model_says('Ага.') as calls:
            response = client.post('/api/trainer/sessions/1/turn',
                                   json={'text': 'Одну минуту, сейчас посмотрю.'})
        body = response.get_json()
        self.assertEqual(200, response.status_code, body)
        self.assertTrue(body['silent'])
        self.assertEqual('', body['text'])
        self.assertEqual('wait', body['kind'])
        self.assertEqual([], calls, 'модель позвали, хотя водитель должен молчать')
        # Молчание лежит в журнале строкой водителя: видно, что он ждал.
        inserts = [params for sql, params in db.cursor.executed if 'INSERT INTO trainer_turns' in sql]
        self.assertEqual('driver', inserts[-1][2])
        self.assertEqual('', inserts[-1][3])
        self.assertIn('wait', inserts[-1])

    def test_model_answering_dots_is_silence_too(self):
        client, _db = build()
        with model_says('…'):
            body = client.post('/api/trainer/sessions/1/turn',
                               json={'text': 'Так, у вас списали'}).get_json()
        self.assertTrue(body['silent'])
        self.assertEqual('silence', body['kind'])
        self.assertEqual('', body['text'])

    def test_ordinary_answer_is_not_silent(self):
        client, _db = build()
        with model_says('Ага.'):
            body = client.post('/api/trainer/sessions/1/turn',
                               json={'text': 'Вы можете назвать номер?'}).get_json()
        self.assertFalse(body['silent'])
        self.assertEqual('Ага.', body['text'])

    def test_after_silence_two_operator_lines_reach_the_model_as_one(self):
        """«Минутку, сейчас посмотрю» + «Так, вижу ваш аккаунт» — одна мысль."""
        client, db = build()
        db.cursor.history = [
            history_row('driver', 'Алло, здравствуйте.'),
            history_row('trainee', 'Минутку, сейчас посмотрю.'),
            history_row('driver', ''),                       # водитель молча ждал
        ]
        with model_says('Ну и что там?') as calls:
            client.post('/api/trainer/sessions/1/turn', json={'text': 'Так, вижу ваш аккаунт.'})
        contents = calls[-1]['contents']
        self.assertEqual(['model', 'user'], [item['role'] for item in contents])
        said = contents[-1]['parts'][0]['text']
        self.assertIn('Минутку, сейчас посмотрю.', said)
        self.assertIn('Так, вижу ваш аккаунт.', said)
        self.assertFalse([item for item in contents if not item['parts'][0]['text'].strip()],
                         'пустая реплика ушла модели')

    def test_reply_cancelled_because_operator_went_on_is_named_unheard(self):
        """Ответ, отменённый продолжением фразы, модель видит непрозвучавшим."""
        client, db = build()
        db.cursor.history = [
            history_row('trainee', 'Я вижу, что у вас списали'),
            history_row('driver', 'Что списали?', cut=True, chars=0),
        ]
        with model_says('Ага.') as calls:
            client.post('/api/trainer/sessions/1/turn', json={'text': 'комиссию за заказ.'})
        said = json.dumps(calls[-1]['contents'], ensure_ascii=False)
        self.assertIn('НЕ ПРОЗВУЧАЛА ВООБЩЕ', said)


# ── стенограмма для оценки ───────────────────────────────────────────────────

def turn(role, text, *, heard=None):
    """Реплика в том виде, в каком её отдаёт _load_history."""
    heard = text if heard is None else heard
    return {'role': role, 'text': text, 'kind': None, 'cut': heard != text,
            'heard': heard, 'unsaid': text[len(heard):].strip()}


class TranscriptTest(unittest.TestCase):
    def test_only_what_was_said_aloud_is_in_the_transcript(self):
        lines = qa.transcript_lines([
            turn('driver', 'Алло?'),
            turn('trainee', 'Здравствуйте, служба поддержки.'),
            turn('driver', 'Деньги не пришли, я ждал неделю.', heard='Деньги не пришли,'),
            turn('trainee', 'Минутку, сейчас посмотрю.'),
            turn('driver', ''),                                  # молча ждал
            turn('trainee', 'Так, вижу ваш аккаунт.'),
            turn('driver', 'Что там?', heard=''),                # не прозвучал вовсе
            turn('trainee', 'Вывод был вчера.'),
        ])
        self.assertEqual(qa.transcript_text(lines), '\n'.join([
            '[S1] Алло?',
            '[S2] Здравствуйте, служба поддержки.',
            '[S1] Деньги не пришли,',
            '[S2] Минутку, сейчас посмотрю. Так, вижу ваш аккаунт. Вывод был вчера.',
        ]))
        self.assertEqual(['client', 'operator', 'client', 'operator'],
                         [line['who'] for line in lines])

    def test_scale_defaults_to_szov_line_and_is_configurable(self):
        self.assertEqual(70, qa.direction_id(lambda _k, d=None: d))
        self.assertEqual(73, qa.direction_id(lambda k, d=None: '73' if k == 'TRAINER_QA_DIRECTION_ID' else d))
        self.assertEqual(70, qa.direction_id(lambda k, d=None: 'abc' if k == 'TRAINER_QA_DIRECTION_ID' else d))

    def test_end_party_is_from_the_telephony_dictionary(self):
        self.assertEqual('operator', qa.end_party('operator'))
        self.assertEqual('transfer', qa.end_party('Transfer'))
        self.assertIsNone(qa.end_party('кто-то'))
        self.assertIsNone(qa.end_party(None))


DIRECTION = {
    'id': 70, 'row_id': 70, 'name': 'Основа', 'scale_hash': 'h', 'guidance': '', 'wiki': [],
    'criteria': [
        {'idx': 0, 'criterion_id': 'a', 'name': 'Приветствие', 'description': 'Поздоровался',
         'weight': 40, 'is_critical': False, 'deficiency': None},
        {'idx': 1, 'criterion_id': 'b', 'name': 'Решение вопроса', 'description': 'Решил',
         'weight': 60, 'is_critical': False,
         'deficiency': {'weight': 30, 'description': 'частично'}},
        {'idx': 2, 'criterion_id': 'c', 'name': 'Достоверность', 'description': 'Не врал',
         'weight': 0, 'is_critical': True, 'deficiency': None},
    ],
}


def evaluated(verdicts):
    return {'per_criterion': [
        {'idx': idx, 'name': DIRECTION['criteria'][idx]['name'], 'source': 'transcript',
         'verdict': verdict, 'confidence': 0.9, 'evidence_quote': 'цитата',
         'comment': f'комментарий {idx}', 'model': 'glm'}
        for idx, verdict in enumerate(verdicts)],
        'overall_comment': 'Итог.',
        '_llm_meta': {'calls': [{'model': 'glm-5.3-flash',
                                 'usage': {'input_tokens': 1000, 'output_tokens': 200}}]}}


class EvaluateTest(unittest.TestCase):
    """Оценка — тем же движком и той же формулой, что у звонка линии."""

    def run_evaluate(self, verdicts, *, rag=False):
        seen = {}

        def fake_evaluate(transcript, direction, **kwargs):
            seen['transcript'] = transcript
            seen['kwargs'] = kwargs
            return evaluated(verdicts)

        def apply(direction):
            for criterion in direction['criteria']:
                criterion['eval_source'] = 'transcript'
            return direction

        history = [turn('driver', 'Алло?'), turn('trainee', 'Здравствуйте.')]
        with mock.patch('call_qa.evaluation.criteria.load_direction',
                        lambda _id: json.loads(json.dumps(DIRECTION))), \
                mock.patch('call_qa.evaluation.criterion_config.apply_to_direction', apply), \
                mock.patch('call_qa.api._direction_department_code', lambda _id: 'szov'), \
                mock.patch('call_qa.api._rag_rollout', lambda *_a: {'rag_enabled': rag}), \
                mock.patch('call_qa.evaluation.evaluator.evaluate', fake_evaluate):
            outcome = qa.evaluate(history, scale_id=70, session_id=5, ended_by='operator')
        return outcome, seen

    def test_line_engine_gets_a_line_transcript(self):
        outcome, seen = self.run_evaluate(['Correct', 'Correct', 'Correct'])
        self.assertEqual('[S1] Алло?\n[S2] Здравствуйте.', seen['transcript'])
        self.assertEqual('imported_call', seen['kwargs']['subject_kind'])
        self.assertEqual('szov', seen['kwargs']['department'])
        self.assertEqual('operator', seen['kwargs']['call_end_party'])
        self.assertFalse(seen['kwargs']['use_rag'])
        self.assertEqual(100, outcome['score'])
        self.assertEqual({'id': 70, 'name': 'Основа', 'department': 'szov'}, outcome['scale'])
        self.assertEqual(['glm-5.3-flash'], outcome['models'])
        self.assertEqual({'in': 1000, 'out': 200}, outcome['tokens'])
        self.assertEqual('Итог.', outcome['overall'])
        self.assertTrue(outcome['criteria'][2]['critical'])

    def test_score_is_the_line_formula(self):
        outcome, _ = self.run_evaluate(['Correct', 'Deficiency', 'Correct'])
        self.assertEqual(70, outcome['score'])                 # 40 + недочёт 30
        outcome, _ = self.run_evaluate(['Incorrect', 'Correct', 'Correct'])
        self.assertEqual(60, outcome['score'])
        outcome, _ = self.run_evaluate(['Correct', 'Correct', 'Incorrect'])
        self.assertEqual(0, outcome['score'], 'критическая ошибка обязана обнулять балл')

    def test_silent_trainee_is_not_evaluated(self):
        with self.assertRaises(ValueError):
            qa.evaluate([turn('driver', 'Алло?'), turn('trainee', '')], scale_id=70)


# ── после звонка: фоновая оценка ─────────────────────────────────────────────

REVIEW = json.dumps({'score': 72, 'criteria': [], 'done': [], 'missed': [], 'critical': [],
                     'recommendation': 'ok'}, ensure_ascii=False)
OUTCOME = {'score': 85, 'scale': {'id': 70, 'name': 'Основа', 'department': 'szov'},
           'criteria': [{'idx': 0, 'name': 'Приветствие', 'verdict': 'Correct'}],
           'overall': 'Хорошо.', 'models': ['glm-5.3-flash'], 'tokens': {'in': 1, 'out': 1},
           'llm_calls': 1, 'rag': False, 'elapsed_ms': 10}


class FinishTest(unittest.TestCase):
    def finish(self, history, *, body=None, outcome=None, fails=None):
        client, db = build()
        db.cursor.history = history
        seen = {}

        def fake_evaluate(history_arg, **kwargs):
            seen['history'] = history_arg
            seen['kwargs'] = kwargs
            if fails:
                raise fails
            return outcome or OUTCOME

        with model_says(REVIEW), mock.patch('voice_trainer.qa.evaluate', fake_evaluate):
            response = client.post('/api/trainer/sessions/1/finish', json=body or {})
        return response, db, seen

    def test_finished_call_is_graded_in_the_background(self):
        response, db, seen = self.finish(
            [history_row('driver', 'Алло?'), history_row('trainee', 'Здравствуйте.')],
            body={'ended_by': 'operator'})
        body = response.get_json()
        self.assertEqual(200, response.status_code, body)
        self.assertEqual({'status': 'pending'}, body['qa'])
        self.assertEqual(1, body['session_id'])
        (claim_sql, claim_params), = updates(db, "SET qa_status = 'pending'")
        self.assertEqual('operator', claim_params[0])
        self.assertEqual('operator', seen['kwargs']['ended_by'])
        self.assertEqual(70, seen['kwargs']['scale_id'])
        (done_sql, done_params), = updates(db, "SET qa_status = 'done'")
        self.assertEqual(85, done_params[0])
        self.assertEqual(OUTCOME, json.loads(done_params[1]))

    def test_nothing_to_grade_when_the_trainee_never_spoke(self):
        response, db, seen = self.finish([history_row('driver', 'Алло?')])
        self.assertIsNone(response.get_json()['qa'])
        self.assertFalse(updates(db, 'qa_status'))
        self.assertEqual({}, seen)

    def test_already_graded_call_is_not_claimed_again(self):
        client, db = build()
        db.cursor.claim = False
        db.cursor.history = [history_row('trainee', 'Здравствуйте.')]
        with model_says(REVIEW), mock.patch('voice_trainer.qa.evaluate') as evaluate:
            body = client.post('/api/trainer/sessions/1/finish', json={}).get_json()
        self.assertIsNone(body['qa'])
        evaluate.assert_not_called()

    def test_failure_is_written_into_the_session_and_the_log(self):
        _response, db, _seen = self.finish(
            [history_row('trainee', 'Здравствуйте.')], fails=RuntimeError('модель молчит'))
        (sql, params), = updates(db, "SET qa_status = 'error'")
        self.assertIn('модель молчит', params[0])
        events = [params for sql, params in db.cursor.executed if 'INSERT INTO trainer_events' in sql]
        self.assertTrue(any('qa_failed' in (params or ()) for params in events), events)

    def test_bad_ended_by_is_dropped(self):
        _response, db, _seen = self.finish([history_row('trainee', 'Алло.')],
                                           body={'ended_by': 'хакер'})
        (_sql, params), = updates(db, "SET qa_status = 'pending'")
        self.assertIsNone(params[0])


class QaRouteTest(unittest.TestCase):
    def test_done_grade_is_returned_as_is(self):
        client, db = build()
        db.cursor.qa_row = ('done', 85, {**OUTCOME, 'started_at': 's', 'finished_at': 'f'}, False)
        body = client.get('/api/trainer/sessions/1/qa').get_json()['qa']
        self.assertEqual('done', body['status'])
        self.assertEqual(85, body['score'])
        self.assertEqual('Основа', body['scale']['name'])
        self.assertEqual('Хорошо.', body['overall'])

    def test_grade_stuck_in_pending_reads_as_a_failure(self):
        client, db = build()
        db.cursor.qa_row = ('pending', None, {'started_at': 's'}, True)
        body = client.get('/api/trainer/sessions/1/qa').get_json()['qa']
        self.assertEqual('error', body['status'])
        self.assertIn('прервалась', body['error'])

    def test_no_grade_is_null(self):
        client, db = build()
        db.cursor.qa_row = (None, None, None, False)
        self.assertIsNone(client.get('/api/trainer/sessions/1/qa').get_json()['qa'])

    def test_retry_claims_and_runs_once(self):
        client, db = build()
        db.cursor.qa_row = ('done', 85, OUTCOME, False)
        with mock.patch('voice_trainer.qa.evaluate', return_value=OUTCOME) as evaluate:
            response = client.post('/api/trainer/sessions/1/qa')
        self.assertEqual(200, response.status_code)
        evaluate.assert_called_once()
        self.assertTrue(updates(db, "SET qa_status = 'pending'"))

    def test_retry_of_a_finished_grade_does_nothing(self):
        """Готовую оценку повтор не пересчитывает: claim не проходит."""
        client, db = build()
        db.cursor.claim = False
        db.cursor.qa_row = ('done', 85, OUTCOME, False)
        with mock.patch('voice_trainer.qa.evaluate') as evaluate:
            client.post('/api/trainer/sessions/1/qa')
        evaluate.assert_not_called()

    def test_mentor_talk_is_not_graded(self):
        client, db = build()
        db.cursor.mode = 'mentor'
        response = client.post('/api/trainer/sessions/1/qa')
        self.assertEqual(409, response.status_code)
        self.assertFalse(updates(db, 'qa_status'))

    def test_claim_lets_through_only_new_failed_or_stuck(self):
        client, db = build()
        db.cursor.qa_row = ('error', None, {}, False)
        with mock.patch('voice_trainer.qa.evaluate', return_value=OUTCOME):
            client.post('/api/trainer/sessions/1/qa')
        (sql, params), = updates(db, "SET qa_status = 'pending'")
        self.assertIn("qa_status IS NULL OR qa_status = 'error'", sql)
        self.assertIn("qa_status = 'pending'", sql)
        self.assertEqual(qa.STALE_AFTER_S, params[2])


class JournalTest(unittest.TestCase):
    def test_list_carries_the_grade(self):
        client, db = build()
        started = datetime.datetime(2026, 12, 2, 10, 0)
        base = (1, 'driver', 'Выплата', 5, 'ru', 'finished', started, 60000, 6, 72,
                1200, 2400, 0.01, 'vertex', 'm', 'Тест', 0, None, None)
        db.cursor.list_rows = [
            base + ('done', 85, False),
            (2,) + base[1:] + ('pending', None, True),     # зависла — это сбой
            (3,) + base[1:] + (None, None, False),
            (4,) + base[1:],                               # строка без колонок оценки
        ]
        sessions = client.get('/api/trainer/sessions').get_json()['sessions']
        self.assertEqual({'status': 'done', 'score': 85}, sessions[0]['qa'])
        self.assertEqual({'status': 'error', 'score': None}, sessions[1]['qa'])
        self.assertIsNone(sessions[2]['qa'])
        self.assertIsNone(sessions[3]['qa'])

    def test_detail_carries_the_grade(self):
        client, db = build()
        started = datetime.datetime(2026, 12, 2, 10, 0)
        db.cursor.detail_session = (
            1, 'driver', 'payout_angry', 'Выплата', 5, 'ru', 'finished', started, started,
            60000, 6, 0, 1000, 2000, 1200, 2400, 72, None, 0.01, None, None, None,
            'vertex', 'm', 'tts', None, 1500, None,
            'done', 85, {**OUTCOME, 'started_at': 's', 'finished_at': 'f'}, False)
        session = client.get('/api/trainer/sessions/1').get_json()['session']
        self.assertEqual('done', session['qa']['status'])
        self.assertEqual(85, session['qa']['score'])
        self.assertEqual('Приветствие', session['qa']['criteria'][0]['name'])


if __name__ == '__main__':
    unittest.main()
