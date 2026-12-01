# -*- coding: utf-8 -*-
"""Отчёт за день «Воронки найма» (HR-3) через ручки Blueprint на настоящем Postgres (HIRING_TEST_PORT).

Расчёт проверяет tests/test_hiring_day_report_postgres.py; здесь — граница: рекрутер видит только свой отчёт (чужой
recruiter_id не помогает), руководитель — команду и любого рекрутера, тренеру и главе отдела отчёта нет; «Другую работу»
пишет каждый за себя и не в будущее; выгрузка — xlsx, список за цифрой — те же карточки.

    HIRING_TEST_PORT=55432 python -m pytest tests/test_hiring_day_report_routes_postgres.py
"""

import io
from datetime import timedelta

import pytest

from hiring import day_report, rules
from tests.test_hiring_routes_postgres import (  # noqa: F401 — клиент Flask на своей схеме, люди и вакансия
    HR_HEAD, OP_HEAD, PORT, REC1, REC2, TRAINER, as_user, client,
)

pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (HIRING_TEST_PORT)')


def test_day_report_scope_notes_export_and_cards(client):
    boot = client.get('/api/hiring', headers=as_user(REC1)).get_json()
    manual = next(s for s in boot['dictionaries']['sources'] if s['code'] == 'manual')
    created = client.post('/api/hiring/cards', json={'phone': '8 705 321 00 01', 'full_name': 'Дана', 'source_id': manual['id'],
                                                     'vacancy_id': client.world['vacancy_id']}, headers=as_user(REC1)).get_json()['card']
    assert client.post('/api/hiring/cards/%s/take' % created['id'], headers=as_user(REC1)).status_code == 200
    today = rules.now_almaty().date().isoformat()

    own = client.get('/api/hiring/reports/day', headers=as_user(REC1)).get_json()
    assert own['day'] == today and own['is_today'] and own['recruiter']['id'] == REC1 and own['can_note'] is True
    done = next(row for row in own['rows'] if row['key'] == 'done')['cells']
    assert done['manual'] == 1 and done['all'] == 1
    # Рекрутер не открывает чужой отчёт подстановкой recruiter_id — сервер держит его в своём.
    forced = client.get('/api/hiring/reports/day', query_string={'recruiter_id': REC2}, headers=as_user(REC1)).get_json()
    assert forced['recruiter']['id'] == REC1
    # Будущий день — отчёт за сегодня, мусор — тоже.
    future = (rules.now_almaty().date() + timedelta(days=3)).isoformat()
    assert client.get('/api/hiring/reports/day', query_string={'day': future}, headers=as_user(REC1)).get_json()['day'] == today
    assert client.get('/api/hiring/reports/day', query_string={'day': 'вчера'}, headers=as_user(REC1)).get_json()['day'] == today

    team = client.get('/api/hiring/reports/day', headers=as_user(HR_HEAD)).get_json()
    assert team['recruiter'] is None and team['can_note'] is True and [p['id'] for p in team['people']] == [REC1]
    chosen = client.get('/api/hiring/reports/day', query_string={'recruiter_id': REC1}, headers=as_user(HR_HEAD)).get_json()
    assert chosen['recruiter']['id'] == REC1 and chosen['can_note'] is False      # чужой отчёт — только читать
    assert client.get('/api/hiring/reports/day', headers=as_user(TRAINER)).status_code == 403
    assert client.get('/api/hiring/reports/day', headers=as_user(OP_HEAD)).status_code == 403

    # «Другая работа»: своя запись за день; будущее и мусор — нет; чужой не пишет.
    saved = client.put('/api/hiring/reports/day/note', json={'day': today, 'body': 'Обновила вакансии на hh'}, headers=as_user(REC1))
    assert saved.status_code == 200 and saved.get_json()['note']['body'] == 'Обновила вакансии на hh'
    notes = client.get('/api/hiring/reports/day', headers=as_user(HR_HEAD)).get_json()['notes']
    assert [(n['user_id'], n['body'], n['mine']) for n in notes] == [(REC1, 'Обновила вакансии на hh', False)]
    assert client.get('/api/hiring/reports/day', headers=as_user(REC1)).get_json()['notes'][0]['mine'] is True
    assert client.put('/api/hiring/reports/day/note', json={'day': future, 'body': 'x'}, headers=as_user(REC1)).status_code == 400
    assert client.put('/api/hiring/reports/day/note', json={'day': 'завтра', 'body': 'x'}, headers=as_user(REC1)).status_code == 400
    assert client.put('/api/hiring/reports/day/note', json={'day': today, 'body': ['x']}, headers=as_user(REC1)).status_code == 400
    too_long = 'а' * (day_report.NOTE_MAX + 1)
    assert client.put('/api/hiring/reports/day/note', json={'day': today, 'body': too_long}, headers=as_user(REC1)).status_code == 400
    assert client.put('/api/hiring/reports/day/note', json={'day': today, 'body': 'x'}, headers=as_user(TRAINER)).status_code == 403
    cleared = client.put('/api/hiring/reports/day/note', json={'day': today, 'body': ''}, headers=as_user(REC1))
    assert cleared.status_code == 200 and cleared.get_json()['note'] is None
    assert client.get('/api/hiring/reports/day', headers=as_user(REC1)).get_json()['notes'] == []

    export = client.get('/api/hiring/reports/day/export', headers=as_user(HR_HEAD))
    assert export.status_code == 200 and export.data[:2] == b'PK'
    assert "filename*=UTF-8''" in export.headers['Content-Disposition']
    from openpyxl import load_workbook
    sheet = load_workbook(io.BytesIO(export.data))['Отчёт за день']
    assert str(sheet['A1'].value).endswith('· Все рекрутеры')

    cards = client.get('/api/hiring/reports/day/cards', query_string={'key': 'done:manual'}, headers=as_user(REC1)).get_json()
    assert cards['total'] == 1 and cards['items'][0]['id'] == created['id']
    assert client.get('/api/hiring/reports/day/cards', headers=as_user(REC1)).status_code == 400
    # Рекрутер не раскрывает чужую цифру через recruiter_id: его список — по нему самому.
    other = client.get('/api/hiring/reports/day/cards', query_string={'key': 'done:all', 'recruiter_id': REC2},
                       headers=as_user(REC1)).get_json()
    assert other['total'] == 1


def test_period_report_and_all_cards_export(client):
    """Период в отчёте за день и голая выгрузка всех карточек (владелец 01.12.2026)."""
    from urllib.parse import unquote
    from openpyxl import load_workbook
    boot = client.get('/api/hiring', headers=as_user(REC1)).get_json()
    manual = next(s for s in boot['dictionaries']['sources'] if s['code'] == 'manual')
    created = client.post('/api/hiring/cards', json={'phone': '8 705 321 00 02', 'full_name': 'Дина', 'source_id': manual['id'],
                                                     'vacancy_id': client.world['vacancy_id']}, headers=as_user(REC1)).get_json()['card']
    assert client.post('/api/hiring/cards/%s/take' % created['id'], headers=as_user(REC1)).status_code == 200
    today = rules.now_almaty().date()
    week_ago = (today - timedelta(days=6)).isoformat()
    period = {'day': week_ago, 'day_to': today.isoformat()}

    data = client.get('/api/hiring/reports/day', query_string=period, headers=as_user(HR_HEAD)).get_json()
    assert data['period'] is True and data['days'] == 7 and data['day'] == week_ago and data['is_today']
    assert data['can_note'] is False                    # за период «Другая работа» — только читать
    assert next(r for r in data['rows'] if r['key'] == 'done')['cells'] == {'hh': 0, 'target': 0, 'whatsapp': 0, 'manual': 1, 'all': 1}
    # «По» раньше «с» — местами; будущее — сегодня; дольше года — год до «по».
    swapped = client.get('/api/hiring/reports/day', query_string={'day': today.isoformat(), 'day_to': week_ago},
                         headers=as_user(HR_HEAD)).get_json()
    assert (swapped['day'], swapped['day_to']) == (week_ago, today.isoformat())
    future = (today + timedelta(days=5)).isoformat()
    assert client.get('/api/hiring/reports/day', query_string={'day': week_ago, 'day_to': future},
                      headers=as_user(HR_HEAD)).get_json()['day_to'] == today.isoformat()
    long = client.get('/api/hiring/reports/day', query_string={'day': '2020-01-01', 'day_to': today.isoformat()},
                      headers=as_user(HR_HEAD)).get_json()
    assert long['days'] == day_report.MAX_PERIOD_DAYS
    # Рекрутеру — тоже, но только его отчёт; список за цифрой периода — те же карточки.
    own = client.get('/api/hiring/reports/day', query_string=dict(period, recruiter_id=REC2), headers=as_user(REC1)).get_json()
    assert own['recruiter']['id'] == REC1 and own['period'] is True
    cards = client.get('/api/hiring/reports/day/cards', query_string=dict(period, key='done:manual'), headers=as_user(REC1)).get_json()
    assert [item['id'] for item in cards['items']] == [created['id']]
    export = client.get('/api/hiring/reports/day/export', query_string=period, headers=as_user(HR_HEAD))
    assert export.status_code == 200
    assert unquote(export.headers['Content-Disposition']).endswith('Отчёт за период %s — %s.xlsx' % (week_ago, today.isoformat()))
    assert 'Отчёт за период' in load_workbook(io.BytesIO(export.data)).sheetnames

    # Все карточки: рекрутеру — нет (в выгрузке телефоны всех кандидатов), руководителю — строка на карточку.
    assert client.get('/api/hiring/reports/cards/export', query_string=period, headers=as_user(REC1)).status_code == 403
    assert client.get('/api/hiring/reports/cards/export', query_string=period, headers=as_user(TRAINER)).status_code == 403
    raw = client.get('/api/hiring/reports/cards/export', query_string=period, headers=as_user(HR_HEAD))
    assert raw.status_code == 200 and raw.data[:2] == b'PK'
    assert 'все карточки' in unquote(raw.headers['Content-Disposition'])
    book = load_workbook(io.BytesIO(raw.data))
    rows = list(book['Карточки'].iter_rows(values_only=True))
    line = dict(zip(rows[0], rows[1]))
    assert len(rows) == 2 and line['ID карточки'] == created['id']
    assert (line['ФИО'], line['Телефон'], line['Канал'], line['Тип']) == ('Дина', '+7 705 321 00 02', 'Вручную', 'Отклик')
    assert line['Этап'] == 'В работе' and line['Взят в работу'] is not None
    earlier = {'day': (today - timedelta(days=30)).isoformat(), 'day_to': (today - timedelta(days=20)).isoformat()}
    old = client.get('/api/hiring/reports/cards/export', query_string=earlier, headers=as_user(HR_HEAD))
    assert len(list(load_workbook(io.BytesIO(old.data))['Карточки'].iter_rows(values_only=True))) == 1
