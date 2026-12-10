# -*- coding: utf-8 -*-
"""«Отчёты → Источники» (просьба HR 10.12.2026) на настоящем Postgres: кто попадает в период, этапы по источникам,
конверсия, причины отказов и отсева, отбор источников, отчёт рекрутера, список за цифрой и книга Excel.

    HIRING_TEST_PORT=55432 python -m pytest tests/test_hiring_source_report_postgres.py
"""

from datetime import date, datetime, timedelta
from io import BytesIO

import pytest

from hiring import queries, source_report as sr
from tests.test_hiring_postgres import (  # noqa: F401 — фикстуры раздела: своя схема, люди, вакансия, группа
    LEAD_GRANT, NOW, PORT, REC1, REC2, TRAINER, add_response, ctx_of, db, interview_online, take_and_touch, trainee, world,
)

pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (HIRING_TEST_PORT)')

PERIOD = (date(2026, 10, 12), date(2026, 10, 20))


def _wa_answer(world, card, at, from_me=False):
    """Сообщение в чате номера найма: кандидат пишет (from_me False) или мы."""
    with world['db']._get_cursor() as cur:
        cur.execute("""
            INSERT INTO hiring_wa_chats (key, jid, phone, card_id, first_at, last_at, messages, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, 1, %s, %s) ON CONFLICT (key) DO NOTHING
        """, (card['phone'], card['phone'] + '@s.whatsapp.net', card['phone'], card['id'], at, at, at, at))
        cur.execute("""
            INSERT INTO hiring_wa_messages (chat_key, wa_id, from_me, sent_at, kind, body, created_at)
            VALUES (%s, %s, %s, %s, 'text', 'Здравствуйте', %s)
        """, (card['phone'], 'm-%s-%s' % (card['id'], at.isoformat()), from_me, at, at))


def _build(world, **kwargs):
    with world['db']._get_cursor() as cur:
        return sr.build(cur, *PERIOD, now=world['clock'].now, **kwargs)


def _column(data, source_id):
    return next(column for column in data['columns'] if column['source_id'] == source_id)


@pytest.fixture
def report(world):
    """Пять кандидатов периода (15.10) в двух источниках и один — раньше периода.

    HeadHunter: A — дозвон, собеседование онлайн, обучение, «Сдал», линия; B — без связи, отказ кандидата «Не выходит на
    связь»; F — дозвон, собеседование онлайн, обучение, отсев «Личные обстоятельства».
    «Таргет»: C — без звонков, но кандидат ответил в WhatsApp после взятия; D — «Дозвон» руками, пришёл в офис, наш отказ
    «Не прошел собеседование в офисе». WhatsApp: E — взят в работу 10.10, вне периода."""
    service, clock = world['service'], world['clock']
    rec, trainer = ctx_of(world, REC1), ctx_of(world, TRAINER)
    src = world['sources']
    hh, target, wa = src['hh']['id'], src['target']['id'], src['whatsapp']['id']
    with world['db']._get_cursor() as cur:
        reasons = {(row['kind'], row['name']): row['id'] for row in queries.list_reasons(cur)}
    clock.now = datetime(2026, 10, 10, 12, 0)
    e = take_and_touch(world, REC1, '8 705 900 00 01', source_id=wa)
    clock.now = NOW
    a = take_and_touch(world, REC1, '8 705 900 00 02', source_id=hh)
    interview_online(world, REC1, a['id'])
    service.move(rec, a['id'], 'invited_training', trainee(world['group_id'], 'Асанова Айгерим'))
    _outcome, b = add_response(world, REC1, '8 705 900 00 03', source_id=hh)
    service.take(rec, b['id'])
    service.touch(rec, b['id'], {'kind': 'call', 'result': 'no_answer'})      # недозвон — не связь
    service.move(rec, b['id'], 'refused', {'initiator': 'candidate',
                                          'reason_id': reasons[('refusal_candidate', 'Не выходит на связь')]})
    f = take_and_touch(world, REC1, '8 705 900 00 04', source_id=hh)
    interview_online(world, REC1, f['id'])
    service.move(rec, f['id'], 'invited_training', trainee(world['group_id'], 'Беков Ерлан'))
    _outcome, c = add_response(world, REC1, '8 705 900 00 05', source_id=target)
    c = service.take(rec, c['id'])
    _wa_answer(world, c, NOW - timedelta(hours=2))               # до взятия — это отклик, не ответ
    _outcome, d = add_response(world, REC1, '8 705 900 00 06', source_id=target)
    service.take(rec, d['id'])
    service.set_substage(rec, d['id'], 'dial')
    service.move(rec, d['id'], 'invited_office', {'office_visit_at': '2026-10-15T09:00:00'})
    service.set_substage(rec, d['id'], 'came')
    service.move(rec, d['id'], 'refused', {'initiator': 'ours',
                                          'reason_id': reasons[('refusal_ours', 'Не прошел собеседование в офисе')]})
    # Обучение 20.10: A и F пришли; A сдал аттестацию и вышел на линию, F отсеялся.
    clock.now = datetime(2026, 10, 20, 12, 0)
    for card in (a, f):
        service.mark_attendance(trainer, world['group_id'], {'card_id': card['id'], 'day': '2026-10-20', 'present': True})
    service.set_attestation(trainer, world['group_id'], {'card_id': a['id'], 'result': 'passed'})
    service.move(trainer, a['id'], 'on_line', {'line_started_at': '2026-10-21'})
    service.move(trainer, f['id'], 'dropped', {'initiator': 'self', 'reason_id': reasons[('drop_self', 'Личные обстоятельства')],
                                               'day': 1})
    clock.now = datetime(2026, 10, 22, 12, 0)
    return {'a': a, 'b': b, 'c': c, 'd': d, 'e': e, 'f': f, 'hh': hh, 'target': target, 'wa': wa}


def test_stages_by_source_conversion_and_reasons(world, report):
    data = _build(world)
    hh, target = report['hh'], report['target']
    # Источники — по числу взятых в работу; E (10.10) вне периода; один столбец на источник и «Итого».
    assert [column['source_id'] for column in data['columns']] == [hh, target]
    assert data['title'] == '12 — 20 октября 2026'
    assert _column(data, hh)['counts'] == {
        'taken': 3, 'contact': 2, 'interview': 2, 'interview_online': 2, 'interview_office': 0, 'invited': 2, 'training': 2,
        'completed': 1, 'attested': 1, 'line': 1, 'working': 1, 'refused': 1, 'dropped': 1}
    # C: ответ в WhatsApp пришёл до взятия — это отклик, связи ещё нет.
    assert _column(data, target)['counts'] == {
        'taken': 2, 'contact': 1, 'interview': 1, 'interview_online': 0, 'interview_office': 1, 'invited': 0, 'training': 0,
        'completed': 0, 'attested': 0, 'line': 0, 'working': 0, 'refused': 1, 'dropped': 0}
    total = data['total']
    assert (total['key'], total['counts']['taken'], total['counts']['contact'], total['counts']['refused']) == ('all', 5, 3, 2)
    # Процент — от базы строки; у потерь — от взятых и от приступивших к обучению.
    conv = _column(data, hh)['conversions']
    assert (conv['taken'], conv['contact'], conv['interview'], conv['interview_office'], conv['invited'], conv['completed'],
            conv['attested'], conv['line'], conv['working'], conv['refused'], conv['dropped']) == (
        None, 66.7, 100.0, 0.0, 100.0, 50.0, 100.0, 100.0, 100.0, 33.3, 50.0)
    assert _column(data, target)['conversions']['training'] is None     # от нуля приглашённых — делить не на что
    assert _column(data, hh)['through']['line'] == 33.3
    # Причины — группами справочника, строкой на причину; группа и строка раскрываются списком карточек.
    assert [(group['kind'], group['counts']['all'], [row['reason'] for row in group['rows']]) for group in data['reasons']] == [
        ('refusal_ours', 1, ['Не прошел собеседование в офисе']),
        ('refusal_candidate', 1, ['Не выходит на связь']),
        ('drop_self', 1, ['Личные обстоятельства'])]
    assert data['reasons'][0]['rows'][0]['counts'] == {str(hh): 0, str(target): 1, 'all': 1}
    ids = data['ids']
    assert ids['all:contact'] == sorted([report['a']['id'], report['f']['id'], report['d']['id']])
    assert ids['%s:refused' % hh] == [report['b']['id']]
    assert ids['all:reason:refusal_ours:Не прошел собеседование в офисе'] == [report['d']['id']]
    assert ids['%s:reason:drop_self:*' % hh] == [report['f']['id']]
    # Список за цифрой — тем же расчётом.
    with world['db']._get_cursor() as cur:
        assert sr.card_ids_for(cur, *PERIOD, '%s:line' % hh) == [report['a']['id']]
        assert sr.card_ids_for(cur, *PERIOD, 'nope') == []
    # Строки отчёта — с подписью базы и пометкой «из них» и потерь.
    rows = {row['code']: row for row in data['rows']}
    assert (rows['invited']['base'], rows['invited']['base_label']) == ('contact', 'от установивших контакт')
    assert rows['interview_online']['part'] and rows['refused']['loss'] and not rows['line']['loss']
    assert 'ids' not in sr.public(data)


def test_answer_after_take_is_contact_and_fired_account_is_not_working(world, report):
    hh, target = report['hh'], report['target']
    # Кандидат C ответил в WhatsApp после взятия — связь есть; наше сообщение связью не считается.
    _wa_answer(world, report['c'], NOW + timedelta(hours=1), from_me=True)
    assert _column(_build(world), target)['counts']['contact'] == 1
    _wa_answer(world, report['c'], NOW + timedelta(hours=3))
    assert _column(_build(world), target)['counts']['contact'] == 2
    # «Переписка в WhatsApp», отмеченная руками, — тоже связь, даже без звонков и сообщений в портале.
    service, rec = world['service'], ctx_of(world, REC1)
    world['clock'].now = NOW
    _outcome, g = add_response(world, REC1, '8 705 900 00 07', source_id=target)
    service.take(rec, g['id'])
    counts = _column(_build(world), target)['counts']
    assert (counts['taken'], counts['contact']) == (3, 2)
    service.set_substage(rec, g['id'], 'whatsapp')
    assert _column(_build(world), target)['counts']['contact'] == 3
    world['clock'].now = datetime(2026, 10, 22, 12, 0)
    # Учётку сотрудника A уволили — «Вышли на линию» остаётся, «Работают сейчас» — нет.
    with world['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_cards SET employee_user_id = 51 WHERE id = %s", (report['a']['id'],))   # 51 — уволен
    counts = _column(_build(world), hh)['counts']
    assert (counts['line'], counts['working']) == (1, 0)
    # «Не сдал», а на линии — на линии значит прошёл: цепочка не рвётся.
    with world['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_cards SET attestation = 'failed' WHERE id = %s", (report['a']['id'],))
    counts = _column(_build(world), hh)['counts']
    assert (counts['completed'], counts['attested'], counts['line']) == (1, 1, 1)


def test_period_source_filter_and_recruiter_scope(world, report):
    hh, target, wa = report['hh'], report['target'], report['wa']
    only = _build(world, sources=[target])
    assert [column['source_id'] for column in only['columns']] == [target]
    assert only['total']['counts']['taken'] == 2 and only['sources'] == [target]
    # Источник без карточек в периоде — столбца нет; два источника — оба.
    assert [column['source_id'] for column in _build(world, sources=[wa])['columns']] == []
    assert len(_build(world, sources=[hh, target])['columns']) == 2
    # Рекрутеру — только его кандидаты.
    assert _build(world, recruiter_id=REC2)['total']['counts']['taken'] == 0
    assert _build(world, recruiter_id=REC1)['total']['counts']['taken'] == 5
    # Период — по дню первого взятия в работу: 10.10 — один E.
    with world['db']._get_cursor() as cur:
        early = sr.build(cur, date(2026, 10, 10), date(2026, 10, 10))
    assert [(column['source_id'], column['counts']['taken']) for column in early['columns']] == [(wa, 1)]
    assert early['title'].startswith('10 октября 2026')


def test_export_workbook(world, report):
    from openpyxl import load_workbook
    data = _build(world)
    book = load_workbook(BytesIO(sr.export(data, ['HeadHunter', 'Таргет'])))
    assert book.sheetnames == ['По источникам', 'Причины', 'Как считается']
    sheet = book['По источникам']
    assert sheet['A1'].value == 'Воронка найма — кандидаты по источникам'
    assert 'источники: HeadHunter, Таргет' in sheet['A2'].value
    assert [sheet.cell(row=4, column=col).value for col in (1, 2, 4, 6)] == ['Показатель', 'HeadHunter', 'Таргет', 'Итого']
    assert [sheet.cell(row=5, column=col).value for col in (2, 3)] == ['Кол-во', '%']
    rows = {str(sheet.cell(row=row, column=1).value or '').strip(): row for row in range(6, sheet.max_row + 1)}
    taken, contact = rows['Взяты в работу'], rows['Установлен контакт']
    assert [sheet.cell(row=taken, column=col).value for col in (2, 4, 6)] == [3, 2, 5]
    assert sheet.cell(row=contact, column=3).value == pytest.approx(0.667)
    assert sheet.cell(row=contact, column=3).number_format == '0.0%'
    assert sheet.cell(row=taken, column=3).value is None
    assert sheet.cell(row=rows['онлайн'], column=2).value == 2
    assert sheet.cell(row=rows['Отказы'], column=6).value == 2
    reasons = book['Причины']
    values = [[cell.value for cell in row] for row in reasons.iter_rows(min_row=3)]
    assert values[0] == ['Причина', 'HeadHunter', 'Таргет', 'Итого']
    assert ['Отказ — наш', 0, 1, 1] in values and ['    Не прошел собеседование в офисе', 0, 1, 1] in values
    notes = [row[0].value for row in book['Как считается'].iter_rows(min_row=5)]
    assert 'Работают сейчас' in notes and 'Собеседование онлайн' in notes
    # Один источник — без столбца «Итого» (он бы повторил тот же столбец).
    single = load_workbook(BytesIO(sr.export(_build(world, sources=[report['target']]))))
    assert [cell.value for cell in single['По источникам'][4] if cell.value] == ['Показатель', 'Таргет']
