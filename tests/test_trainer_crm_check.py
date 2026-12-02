# -*- coding: utf-8 -*-
"""Тренажёр, 02.12.2026: оценка, насколько верно стажёр оформил обращение в CRM.

Владелец: «добавь просто оценку, насколько правильно заполнил CRM». Здесь держится:
  — оценка — доля верных пунктов из 100; обращения на водителя звонка нет — 0;
  — категорию, комментарий и запрос в Яндекс проверяет модель (по стенограмме,
    сути дела и тому, что заполнено), её вердикт ложится на тот же пункт;
    ошибку, найденную правилом, модель не отменяет;
  — нечего проверять моделью — оценка сразу, модель не зовётся;
  — сбой модели виден, оценки нет, проверку можно повторить; готовую — не повторяет;
  — журнал отдаёт оценку в списке и в разборе.
"""

import json
import unittest
from unittest import mock

from voice_trainer import crm_check, scenarios
from voice_trainer.routes import crm_work_record
from tests.test_trainer_cut import history_row
from tests.test_trainer_qa import build as build_any, model_says, updates


def build():
    # Только Vertex: при сбое цепочка пошла бы в AI Studio настоящим запросом.
    return build_any({'TRAINER_LLM_CHAIN': 'vertex'})

ITEMS = [
    {'key': 'driver_found', 'title': 'Нашёл водителя', 'ok': True, 'detail': 'поиск «77015550142»'},
    {'key': 'card_opened', 'title': 'Открыл карточку водителя', 'ok': True, 'detail': ''},
    {'key': 'request', 'title': 'Оформил обращение по звонку', 'ok': True, 'detail': '№12'},
    {'key': 'source', 'title': '«Звонок/Чат» — «Звонок»', 'ok': True, 'detail': ''},
    {'key': 'license', 'title': 'Номер В/У — водителя', 'ok': True, 'detail': 'AB123'},
    {'key': 'park_city', 'title': 'Таксопарк и город', 'ok': False, 'detail': 'чужой парк'},
    {'key': 'category', 'title': 'Категория', 'ok': None, 'detail': 'Водитель › Обычный водитель › Выплаты'},
    {'key': 'comment', 'title': '«Комментарий» заполнен', 'ok': True, 'detail': '«Не пришла выплата»'},
    {'key': 'ticket', 'title': 'Тикет', 'ok': None, 'detail': '№9 → ООЗ'},
]
FORM = [['Звонок/Чат', 'Звонок'], ['Категория', 'Водитель › Обычный водитель › Выплаты'],
        ['Комментарий', 'Не пришла выплата']]
VERDICTS = {'category': {'ok': True, 'why': 'Выплата — да.'},
            'comment': {'ok': False, 'why': 'Нет того, что перевод вернулся из-за смены номера.'},
            'summary': 'Допишите в комментарий причину возврата.'}


def record(items=ITEMS, **extra):
    return {'items': [dict(item) for item in items], **extra}


class RecordTest(unittest.TestCase):
    def test_keys_form_and_yandex_are_kept_and_cut(self):
        got = crm_work_record({
            'items': [{**ITEMS[0]}, {'key': 'Плохой ключ!', 'title': 'Пункт', 'ok': None}],
            'form': [['Комментарий', 'К' * 3000], ['', 'пусто'], ['Пусто', ''], 'не пара'] + [['П', 'з']] * 40,
            'yandex': {'topics': 'Выплаты › Не пришли', 'park': 'iTaxi', 'text': 'Т' * 5000,
                       'fields': [['order', '118']]},
        })
        self.assertEqual('driver_found', got['items'][0]['key'])
        self.assertIsNone(got['items'][1]['key'], 'произвольная строка стала ключом пункта')
        self.assertEqual(1000, len(got['form'][0][1]))
        # Берутся первые 30 записей запроса, негодные (пустые, не пары) выпадают.
        self.assertEqual(27, len(got['form']), 'длинная форма не обрезана')
        self.assertEqual(2000, len(got['yandex']['text']))
        self.assertEqual([['order', '118']], got['yandex']['fields'])

    def test_old_payload_without_keys_still_works(self):
        got = crm_work_record({'items': [{'title': 'Пункт', 'ok': True}]})
        self.assertEqual((1, 1), (got['done'], got['total']))
        self.assertNotIn('form', got)


class ScoreTest(unittest.TestCase):
    def test_model_verdicts_land_on_their_items(self):
        rec = record(check={'status': 'done', 'verdicts': crm_check.verdicts_from(VERDICTS)})
        merged = {item['key']: item for item in crm_check.merge(rec)}
        self.assertIs(True, merged['category']['ok'])
        self.assertIs(False, merged['comment']['ok'])
        self.assertIn('смены номера', merged['comment']['detail'])
        # 6 верных (нашёл, открыл, обращение, звонок, В/У, категория) из 8 оценённых.
        self.assertEqual(round(100 * 6 / 8), crm_check.score(rec))

    def test_rule_error_is_not_overturned_by_the_model(self):
        items = [dict(item) for item in ITEMS]
        items[6] = {'key': 'category', 'title': 'Ветка категорий', 'ok': False, 'detail': 'не та ветка'}
        rec = record(items, check={'status': 'done', 'verdicts': {'category': {'ok': True, 'why': ''}}})
        merged = {item['key']: item for item in crm_check.merge(rec)}
        self.assertIs(False, merged['category']['ok'])

    def test_no_request_is_zero(self):
        items = [ITEMS[0], ITEMS[1], {'key': 'request', 'title': 'Оформил обращение', 'ok': False}]
        self.assertEqual(0, crm_check.score(record(items)))
        self.assertFalse(crm_check.needs_check(record(items)))

    def test_no_score_until_the_model_answers(self):
        self.assertTrue(crm_check.needs_check(record()))
        self.assertIsNone(crm_check.score(record(check={'status': 'pending'})))
        self.assertIsNone(crm_check.score(record(check={'status': 'error', 'error': 'x'})))

    def test_nothing_for_the_model_means_score_at_once(self):
        items = [item for item in ITEMS if item['key'] not in ('category', 'comment')]
        rec = record(items)
        self.assertFalse(crm_check.needs_check(rec))
        self.assertEqual(round(100 * 5 / 6), crm_check.score(rec))

    def test_model_answer_outside_schema_is_ignored(self):
        self.assertEqual({}, crm_check.verdicts_from({'category': {'ok': 'да'}, 'comment': 'верно'}))

    def test_form_text_shows_what_the_trainee_filled(self):
        text = crm_check.form_text(record(form=FORM, yandex={'topics': 'Выплаты', 'park': 'iTaxi',
                                                             'text': 'Не пришла', 'fields': []}))
        self.assertIn('Комментарий: Не пришла выплата', text)
        self.assertIn('Тема: Выплаты', text)
        self.assertIn('не писал', crm_check.form_text(record(form=FORM)))

    def test_prompt_knows_the_truth_of_the_case(self):
        prompt = scenarios.crm_review_prompt('payout_angry')
        self.assertIn('сменил номер телефона', prompt)
        self.assertIn('«Не пришла выплата · раздражённый водитель»', prompt)


class RouteTest(unittest.TestCase):
    def post(self, body, *, reply=json.dumps(VERDICTS, ensure_ascii=False), history=None):
        client, db = build()
        db.cursor.history = history or [history_row('driver', 'Деньги не пришли.'),
                                         history_row('trainee', 'Сейчас проверю вывод.')]
        with model_says(reply) as calls:
            response = client.post('/api/trainer/sessions/1/crm', json=body)
        return response, db, calls

    def test_score_comes_back_with_the_model_check(self):
        response, db, calls = self.post({'items': ITEMS, 'form': FORM})
        crm = response.get_json()['crm']
        self.assertEqual(round(100 * 6 / 8), crm['score'])
        self.assertEqual('done', crm['check']['status'])
        self.assertEqual('Допишите в комментарий причину возврата.', crm['check']['summary'])
        self.assertEqual(1, len(calls), 'модель позвали не один раз')
        sent = json.dumps(calls[0], ensure_ascii=False)
        self.assertIn('Сейчас проверю вывод.', sent)               # стенограмма
        self.assertIn('Комментарий: Не пришла выплата', sent)        # что заполнено
        first, second = updates(db, 'SET crm_work')
        self.assertEqual('pending', json.loads(first[1][0])['check']['status'])
        self.assertEqual(round(100 * 6 / 8), json.loads(second[1][0])['score'])

    def test_no_request_is_zero_without_the_model(self):
        items = [ITEMS[0], {'key': 'request', 'title': 'Оформил обращение', 'ok': False}]
        response, _db, calls = self.post({'items': items})
        self.assertEqual(0, response.get_json()['crm']['score'])
        self.assertEqual([], calls)

    def test_model_failure_is_visible_and_can_be_retried(self):
        response, db, _calls = self.post({'items': ITEMS, 'form': FORM}, reply='не json')
        crm = response.get_json()['crm']
        self.assertEqual('error', crm['check']['status'])
        self.assertIsNone(crm['score'])
        events = [params for sql, params in db.cursor.executed if 'INSERT INTO trainer_events' in sql]
        self.assertTrue(any('crm_check_failed' in (params or ()) for params in events))

        client, db = build()
        stored = record(form=FORM, check={'status': 'error', 'error': 'x'})
        db.cursor.crm_row = ('driver', 'payout_angry', None, stored)
        with model_says(json.dumps(VERDICTS, ensure_ascii=False)) as calls:
            again = client.post('/api/trainer/sessions/1/crm/check').get_json()['crm']
        self.assertEqual('done', again['check']['status'])
        self.assertEqual(1, len(calls))

    def test_retry_of_a_finished_check_does_not_call_the_model(self):
        client, db = build()
        stored = record(form=FORM, check={'status': 'done', 'verdicts': crm_check.verdicts_from(VERDICTS)})
        db.cursor.crm_row = ('driver', 'payout_angry', None, stored)
        with model_says('{}') as calls:
            got = client.post('/api/trainer/sessions/1/crm/check').get_json()['crm']
        self.assertEqual([], calls)
        self.assertEqual(round(100 * 6 / 8), got['score'])

    def test_journal_detail_and_list_carry_the_score(self):
        import datetime
        client, db = build()
        started = datetime.datetime(2026, 12, 2, 10, 0)
        stored = record(form=FORM, check={'status': 'done', 'verdicts': crm_check.verdicts_from(VERDICTS)})
        db.cursor.detail_session = (
            1, 'driver', 'payout_angry', 'Выплата', 5, 'ru', 'finished', started, started,
            60000, 6, 0, 1000, 2000, 1200, 2400, 72, None, 0.01, None, None, None,
            'vertex', 'm', 'tts', None, 1500, stored, None, None, None, False)
        crm = client.get('/api/trainer/sessions/1').get_json()['session']['crm_work']
        self.assertEqual(round(100 * 6 / 8), crm['score'])
        self.assertIs(False, {i['key']: i for i in crm['items']}['comment']['ok'])

        base = (1, 'driver', 'Выплата', 5, 'ru', 'finished', started, 60000, 6, 72,
                1200, 2400, 0.01, 'vertex', 'm', 'Тест', 0, 6, 8)
        db.cursor.list_rows = [base + (None, None, False, 75, 'done')]
        row = client.get('/api/trainer/sessions').get_json()['sessions'][0]
        self.assertEqual({'done': 6, 'total': 8, 'score': 75, 'check': 'done'}, row['crm'])


if __name__ == '__main__':
    unittest.main()
