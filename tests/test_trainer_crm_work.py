# -*- coding: utf-8 -*-
"""«Работа в CRM» звонка учебного рабочего места — в журнале тренажёра.

Проверка готовности 30.11.2026: стажёр видел разбор своей работы в CRM в окне
после звонка, но окно закрывалось — и в «Журнале» от неё не оставалось ничего.
Тренеру смотреть было нечего. Здесь держится:
  — пункты разбора сохраняются в сессии звонка, счёт сервер считает сам;
  — пишет только хозяин сессии и в любом её статусе (CRM оформляют после того,
    как трубку положили, а разбор разговора сессию к этому времени закрыл);
  — журнал отдаёт счёт в списке и пункты в разборе разговора.
"""

import json
import unittest

from voice_trainer.routes import CRM_WORK_ITEMS, crm_work_record

from tests.test_trainer_cut import build

ITEMS = [
    {'title': 'Нашёл водителя в «Учетных записях водителей»', 'ok': True, 'detail': 'поиск «77775551234»'},
    {'title': 'Открыл карточку водителя', 'ok': False, 'detail': 'кнопка «Подробнее»'},
    {'title': 'Оформил обращение по звонку', 'ok': True, 'detail': '№12'},
    {'title': 'Категория', 'ok': None, 'detail': 'Водитель › Обычный водитель › Выплаты'},
]


def updates(db):
    return [(sql, params) for sql, params in db.cursor.executed if 'SET crm_work' in sql]


def session_is(db, row):
    """Сессия в базе — эта строка; остальные запросы отвечают как раньше."""
    original = db.cursor.fetchone

    def fetchone():
        if 'FROM trainer_sessions WHERE id' in db.cursor._last:
            return row
        return original()
    db.cursor.fetchone = fetchone


class RecordTest(unittest.TestCase):
    def test_score_is_counted_here_and_unrated_items_do_not_count(self):
        record = crm_work_record({'items': ITEMS, 'done': 99, 'total': 99})
        self.assertEqual((2, 3), (record['done'], record['total']))
        self.assertEqual(4, len(record['items']))
        self.assertIsNone(record['items'][3]['ok'])

    def test_only_true_false_or_null_marks(self):
        for bad in (1, 0, 'да', 'true', [], {}):
            self.assertIsNone(crm_work_record({'items': [{'title': 'Пункт', 'ok': bad}]}), repr(bad))
        for bad_body in (None, {}, {'items': []}, {'items': 'строка'}, {'items': ['строка']},
                         {'items': [{'ok': True}]}):
            self.assertIsNone(crm_work_record(bad_body), repr(bad_body))

    def test_long_text_and_long_lists_are_cut(self):
        record = crm_work_record({'items': [{'title': 'Т' * 500, 'ok': True, 'detail': 'Д' * 900}] * 80})
        self.assertEqual(CRM_WORK_ITEMS, len(record['items']))
        self.assertEqual(160, len(record['items'][0]['title']))
        self.assertEqual(300, len(record['items'][0]['detail']))


class RouteTest(unittest.TestCase):
    def test_owner_saves_crm_work_into_the_session(self):
        client, db = build()
        response = client.post('/api/trainer/sessions/1/crm', json={'items': ITEMS})
        self.assertEqual(200, response.status_code, response.get_json())
        body = response.get_json()
        self.assertEqual((True, 2, 3), (body['ok'], body['done'], body['total']))
        # Оценка CRM из 100 приходит сразу в ответе: окно разбора её и покажет.
        self.assertEqual(67, body['crm']['score'])
        (sql, params), = updates(db)
        # Время сохранения ставит база — по нему видно, сколько шла постобработка.
        self.assertIn("jsonb_build_object('at', NOW())", sql)
        saved = json.loads(params[0])
        self.assertEqual(ITEMS[0]['title'], saved['items'][0]['title'])
        self.assertEqual(1, params[1])

    def test_finished_session_still_takes_crm_work(self):
        """Трубку положили — /finish закрыл сессию; CRM оформляют после."""
        client, db = build()
        session_is(db, (1, 'driver', 'payout_angry', 'finished', 7, 42))
        self.assertEqual(200, client.post('/api/trainer/sessions/1/crm', json={'items': ITEMS}).status_code)
        self.assertEqual(1, len(updates(db)))

    def test_someone_elses_session_is_404_and_untouched(self):
        client, db = build()
        session_is(db, (1, 'driver', 'payout_angry', 'finished', 8, 42))
        response = client.post('/api/trainer/sessions/1/crm', json={'items': ITEMS})
        self.assertEqual(404, response.status_code)
        self.assertEqual([], updates(db))

    def test_bad_body_is_400_and_untouched(self):
        client, db = build()
        response = client.post('/api/trainer/sessions/1/crm', json={'items': [{'title': 'x', 'ok': 'да'}]})
        self.assertEqual(400, response.status_code)
        self.assertEqual([], updates(db))

    def test_journal_list_shows_the_score(self):
        client, db = build()
        import datetime
        row = (5, 'driver', 'Не пришла выплата', 6, 'ru', 'finished',
               datetime.datetime(2026, 11, 30, 10, 0), 240000, 12, 81,
               1900, 3200, 0.0071, 'vertex', 'gemini', 'Стажёр Тестовый', 0, 4, 6)
        empty = row[:-2] + (None, None)
        db.cursor.fetchall = lambda: [row, empty]
        got = client.get('/api/trainer/sessions').get_json()['sessions']
        self.assertEqual({'done': 4, 'total': 6, 'score': None, 'check': None}, got[0]['crm'])
        self.assertEqual('Стажёр Тестовый', got[0]['user'])
        self.assertIsNone(got[1]['crm'], 'не дошёл до постобработки — не «0 из 0»')


if __name__ == '__main__':
    unittest.main()
