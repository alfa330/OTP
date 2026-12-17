# -*- coding: utf-8 -*-
"""«Дисциплина», дополнение к ТЗ IC-389 — на настоящем Postgres.

Сверка записей системы (опоздание из «Учета часов», отсутствие на смене по
статусам), предупреждение, которое закрывается сразу и открывается снова при
сдвиге ступени, счёт по типу, уведомление СВ группы, фильтры журнала «Моя
группа» и «Автоматически», отчёт «Штрафы за месяц».

Запуск: DISCIPLINE_TEST_PORT=<порт> pytest tests/test_discipline_ic389_postgres.py
"""

from datetime import date, datetime, timedelta

import pytest

from discipline import auto, catalog, queries, report, service
from tests.test_discipline_postgres import (  # noqa: F401 — фикстуры db и section_open_for_all
    DESCRIPTION, HEAD_SZOV, OP, OP_A, OP_B, OP_OP, PORT, SUPER, SV_A, SV_B, SZOV, bell_titles, ctx_of, db,
    section_open_for_all, type_id, use_sample_ladder)
from tests.test_discipline_routes_postgres import client, h  # noqa: F401 — фикстура client

pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (DISCIPLINE_TEST_PORT)')

NOW = datetime(2026, 12, 17, 12, 0)
TODAY = NOW.date()

HOURS_DDL = '''
    ALTER TABLE work_shifts ADD COLUMN IF NOT EXISTS shift_type varchar(32) NOT NULL DEFAULT 'regular';
    CREATE TABLE shift_breaks (id serial PRIMARY KEY, shift_id integer, start_minutes integer, end_minutes integer);
    CREATE TABLE daily_hours (id serial PRIMARY KEY, operator_id integer, day date, late_minutes integer DEFAULT 0,
                              late_status text, late_fine_id integer, UNIQUE (operator_id, day));
    CREATE TABLE daily_fines (id serial PRIMARY KEY, daily_hours_id integer, operator_id integer, day date,
                              amount numeric(12, 2), reason text, comment text);
    CREATE TABLE operator_status_segments (id bigserial PRIMARY KEY, operator_id integer, status_date date,
                                           start_at timestamp, end_at timestamp, duration_sec integer,
                                           status_key varchar(128));
'''


def use_ic389_ladder(cur, department=SZOV):
    """Лестница ТЗ IC-389: предупреждение → объясн. №1 → объясн. №2 → объясн. + акт."""
    queries.save_settings(cur, department, catalog.normalize_settings({'ladder': list(catalog.LADDER_IC389)}),
                          HEAD_SZOV)


def _prepare(cur, *, sample=True):
    cur.execute(HOURS_DDL)
    # Записи тестов — после перехода на счёт по типу; система фиксирует с октября.
    cur.execute("UPDATE discipline_switches SET since = '2026-12-01' WHERE key = 'count_by_type'")
    queries.set_switch(cur, auto.AUTO_SWITCH, since=datetime(2026, 10, 1))
    if sample:
        use_ic389_ladder(cur)


def _late(cur, operator_id, day, minutes, amount=None, status='confirmed'):
    cur.execute('DELETE FROM daily_fines WHERE operator_id = %s AND day = %s', (operator_id, day))
    cur.execute('DELETE FROM daily_hours WHERE operator_id = %s AND day = %s', (operator_id, day))
    cur.execute('INSERT INTO daily_hours (operator_id, day, late_minutes, late_status) VALUES (%s, %s, %s, %s) '
                'RETURNING id', (operator_id, day, minutes, status))
    daily_id = cur.fetchone()[0]
    if amount is not None:
        cur.execute("INSERT INTO daily_fines (daily_hours_id, operator_id, day, amount, reason) "
                    "VALUES (%s, %s, %s, %s, 'Опоздание') RETURNING id", (daily_id, operator_id, day, amount))
        cur.execute('UPDATE daily_hours SET late_fine_id = %s WHERE id = %s', (cur.fetchone()[0], daily_id))


def _shift(cur, operator_id, day, start, end, breaks=()):
    cur.execute('INSERT INTO work_shifts (operator_id, shift_date, start_time, end_time) VALUES (%s, %s, %s, %s) '
                'RETURNING id', (operator_id, day, start, end))
    shift_id = cur.fetchone()[0]
    for start_minutes, end_minutes in breaks:
        cur.execute('INSERT INTO shift_breaks (shift_id, start_minutes, end_minutes) VALUES (%s, %s, %s)',
                    (shift_id, start_minutes, end_minutes))
    return shift_id


def _segment(cur, operator_id, start, end, key='Перерыв'):
    cur.execute('INSERT INTO operator_status_segments (operator_id, status_date, start_at, end_at, duration_sec, '
                'status_key) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id',
                (operator_id, start.date(), start, end, int((end - start).total_seconds()), key))
    return cur.fetchone()[0]


def _run(cur, now=NOW):
    return auto.run(cur, now=now, today=now.date(), break_keys_for=lambda _c, ids: {i: {'перерыв'} for i in ids},
                    fine_rate=50)


def _auto_rows(cur, source):
    cur.execute('SELECT id, operator_id, type_title, created_by, auto_key, auto_minutes, auto_amount, description, '
                'cancelled_at, cancelled_by, cancel_reason, closed_at, auto_closed, occurred_at, shift_label '
                'FROM discipline_records WHERE auto_source = %s ORDER BY id', (source,))
    columns = [c[0] for c in cur.description]
    return [dict(zip(columns, row)) for row in cur.fetchall()]


def _create(cur, actor, operator, at, title='Сон на рабочем месте', department=SZOV, now=NOW):
    payload = {'operator_id': operator, 'type_id': type_id(cur, department, title),
               'occurred_at': at.strftime('%Y-%m-%d %H:%M'), 'description': DESCRIPTION,
               'shift_label': '09:00–18:00'}
    return service.create_record(cur, ctx_of(cur, actor), payload, [], now=now, today=now.date())


def _item(cur, actor, record_id, now=NOW):
    ctx = ctx_of(cur, actor)
    record = service.load_record(cur, ctx, record_id, now.date())
    return service.enrich(cur, ctx, [record], now)[0]


# ── Справочник отдела ────────────────────────────────────────────────────────

def test_szov_gets_tz_types_once_and_lateness_is_automatic(db):
    with db.cursor() as cur:
        queries.ensure_department_defaults(cur, SZOV)
        types = {t['title']: t for t in queries.list_types(cur, [SZOV], include_archived=True)}
        assert types['Опоздание к началу смены']['auto_source'] == 'late'
        assert types['Отсутствие на смене']['auto_source'] == 'absence'
        assert types['Без телефона / на исходе / без входа']['auto_source'] is None
        # «Иное» — по-прежнему последним.
        assert queries.list_types(cur, [SZOV])[-1]['title'] == 'Иное'
        # Руководитель убрал тип в архив — дополнение не возвращает его и не дублирует.
        cur.execute("UPDATE discipline_types SET is_archived = TRUE WHERE department_id = %s "
                    "AND title = 'Без телефона / на исходе / без входа'", (SZOV,))
        queries.ensure_department_defaults(cur, SZOV)
        cur.execute("SELECT COUNT(*) FROM discipline_types WHERE department_id = %s "
                    "AND title = 'Без телефона / на исходе / без входа'", (SZOV,))
        assert cur.fetchone()[0] == 1
        # ОП — без автоматической фиксации: опоздание остаётся ручным, новых видов нет.
        queries.ensure_department_defaults(cur, OP)
        op_types = {t['title']: t for t in queries.list_types(cur, [OP])}
        assert op_types['Опоздание к началу смены']['auto_source'] is None
        assert 'Отсутствие на смене' not in op_types


def test_manual_form_hides_types_the_system_records(db):
    with db.cursor() as cur:
        queries.ensure_department_defaults(cur, SZOV)
        titles = [t['title'] for t in service.fixable_types(cur, SZOV)]
        assert 'Опоздание к началу смены' not in titles and 'Отсутствие на смене' not in titles
        assert 'Без телефона / на исходе / без входа' in titles
        with pytest.raises(service.DisciplineError) as error:
            _create(cur, SV_A, OP_A, NOW - timedelta(hours=2), title='Опоздание к началу смены')
        assert error.value.code == 'TYPE_AUTO'
        # В ОП опоздание по-прежнему фиксируют вручную.
        assert _create(cur, HEAD_SZOV if False else SUPER, OP_OP, NOW - timedelta(hours=2),
                       title='Опоздание к началу смены', department=OP)


# ── Опоздание из «Учета часов» ───────────────────────────────────────────────

def test_confirmed_lateness_becomes_a_record_and_follows_the_source(db):
    with db.cursor() as cur:
        _prepare(cur)
        _shift(cur, OP_A, date(2026, 12, 15), '09:00', '18:00')
        _late(cur, OP_A, date(2026, 12, 15), 12, amount=600)
        _late(cur, OP_B, date(2026, 12, 15), 7, status='pending')        # ещё не подтверждено — не в счёт
        assert _run(cur)['created'] == 1
        (row,) = _auto_rows(cur, 'late')
        assert (row['operator_id'], row['type_title'], row['created_by'], row['auto_key']) == (
            OP_A, 'Опоздание к началу смены', None, 'late:2026-12-15')
        assert (row['auto_minutes'], float(row['auto_amount']), row['occurred_at'], row['shift_label']) == (
            12, 600.0, datetime(2026, 12, 15, 9, 0), '09:00–18:00')
        assert 'Опоздание к началу смены 09:00–18:00 — 12 минут. Штраф 600 ₸' in row['description']
        # Первое опоздание — предупреждение: запись закрыта сразу.
        item = _item(cur, HEAD_SZOV, row['id'])
        assert (item['step_title'], item['state'], item['created_by_name']) == ('Предупреждение', 'closed',
                                                                              'Автоматически')
        assert row['auto_closed'] is True
        # СВ группы — о записи; оператору — «зафиксировано».
        assert 'Оператор Анна — Предупреждение' in bell_titles(cur, SV_A)
        assert bell_titles(cur, OP_A) == ['Зафиксировано нарушение']
        cur.execute("SELECT actor_id, actor_name FROM discipline_audit WHERE action = 'create_record'")
        assert cur.fetchall() == [(None, 'Автоматически')]

        # Повторная сверка ничего не дублирует.
        assert _run(cur) == {'created': 0, 'updated': 0, 'cancelled': 0, 'failed': 0}
        # Минуты пересчитали — запись уточнилась, лестница не двигается.
        _late(cur, OP_A, date(2026, 12, 15), 15, amount=750)
        assert _run(cur)['updated'] == 1
        (row,) = _auto_rows(cur, 'late')
        assert (row['auto_minutes'], float(row['auto_amount'])) == (15, 750.0)
        assert '15 минут. Штраф 750 ₸' in row['description']

        # Опоздание сняли в «Учете часов» — запись отменяет система.
        _late(cur, OP_A, date(2026, 12, 15), 15, status='rejected')
        assert _run(cur)['cancelled'] == 1
        (row,) = _auto_rows(cur, 'late')
        assert row['cancelled_at'] is not None and row['cancelled_by'] is None
        assert row['cancel_reason'] == auto.LATE_GONE_REASON
        # Снова подтвердили — новая запись.
        _late(cur, OP_A, date(2026, 12, 15), 15, amount=750)
        assert _run(cur)['created'] == 1
        fresh = _auto_rows(cur, 'late')[-1]
        assert fresh['cancelled_at'] is None
        # Руководитель отменил сам — система её больше не заводит.
        head = ctx_of(cur, HEAD_SZOV)
        service.cancel_record(cur, head, service.load_record(cur, head, fresh['id'], TODAY, for_update=True),
                              'Опоздание по уважительной причине', now=NOW)
        assert _run(cur)['created'] == 0
        assert len(_auto_rows(cur, 'late')) == 2


def test_lateness_without_fine_row_uses_the_rate_and_minute_counts(db):
    with db.cursor() as cur:
        _prepare(cur, sample=False)
        _late(cur, OP_B, date(2026, 12, 16), 1)
        _run(cur)
        (row,) = _auto_rows(cur, 'late')
        assert (row['auto_minutes'], float(row['auto_amount']), row['occurred_at']) == (
            1, 50.0, datetime(2026, 12, 16, 0, 0))
        # Лестница по умолчанию — объяснительная первой: запись открыта, оператору — объяснительная.
        item = _item(cur, HEAD_SZOV, row['id'])
        assert (item['step_title'], item['state']) == ('Объясн. №1', 'explanation_requested')
        assert bell_titles(cur, OP_B) == ['Нужна объяснительная']


# ── Отсутствие на смене ──────────────────────────────────────────────────────

def test_absence_over_allowed_breaks_on_a_night_shift(db):
    with db.cursor() as cur:
        _prepare(cur)
        _shift(cur, OP_A, date(2026, 12, 15), '21:00', '07:00')
        _segment(cur, OP_A, datetime(2026, 12, 15, 23, 30), datetime(2026, 12, 16, 0, 10))
        second = _segment(cur, OP_A, datetime(2026, 12, 16, 3, 0), datetime(2026, 12, 16, 3, 31))
        _segment(cur, OP_A, datetime(2026, 12, 16, 4, 0), datetime(2026, 12, 16, 5, 0), key='Готов')
        assert _run(cur)['created'] == 1
        (row,) = _auto_rows(cur, 'absence')
        assert (row['type_title'], row['auto_minutes'], row['occurred_at'], row['shift_label'], row['auto_key']) == (
            'Отсутствие на смене', 11, datetime(2026, 12, 15, 21, 0), '21:00–07:00', 'absence:2026-12-15 21:00')
        assert 'сверх положенного 11 минут' in row['description']
        # Статусы пересчитали — перерывы уложились: запись отменяет система.
        cur.execute('DELETE FROM operator_status_segments WHERE id = %s', (second,))
        assert _run(cur)['cancelled'] == 1
        assert _auto_rows(cur, 'absence')[0]['cancel_reason'] == auto.ABSENCE_GONE_REASON


def test_absence_follows_a_changed_shift_and_waits_for_the_end(db):
    with db.cursor() as cur:
        _prepare(cur)
        shift_id = _shift(cur, OP_A, date(2026, 12, 16), '09:00', '15:00')
        _segment(cur, OP_A, datetime(2026, 12, 16, 11, 0), datetime(2026, 12, 16, 11, 45))
        # Смена ещё не закончилась (час на доезд статусов) — не считаем.
        assert _run(cur, now=datetime(2026, 12, 16, 15, 30))['created'] == 0
        assert _run(cur)['created'] == 1
        assert _auto_rows(cur, 'absence')[0]['auto_minutes'] == 15
        # Смену сдвинули — прежняя запись отменена, новая — по новой смене.
        cur.execute("UPDATE work_shifts SET start_time = '10:00', end_time = '16:00' WHERE id = %s", (shift_id,))
        totals = _run(cur)
        assert (totals['cancelled'], totals['created']) == (1, 1)
        old, new = _auto_rows(cur, 'absence')
        assert old['cancel_reason'] == auto.SHIFT_GONE_REASON
        assert (new['auto_key'], new['cancelled_at']) == ('absence:2026-12-16 10:00', None)


def test_planned_breaks_rule_for_other_shift_lengths(db):
    with db.cursor() as cur:
        _prepare(cur)
        _shift(cur, OP_B, date(2026, 12, 16), '08:00', '16:00', breaks=[(600, 615), (720, 750)])
        _segment(cur, OP_B, datetime(2026, 12, 16, 10, 0), datetime(2026, 12, 16, 10, 50))
        _shift(cur, OP_A, date(2026, 12, 16), '08:00', '16:00')         # 8 часов без плана — правила нет
        _segment(cur, OP_A, datetime(2026, 12, 16, 10, 0), datetime(2026, 12, 16, 12, 0))
        _run(cur)
        rows = _auto_rows(cur, 'absence')
        assert [(r['operator_id'], r['auto_minutes']) for r in rows] == [(OP_B, 5)]


# ── Предупреждение и счёт по типу ────────────────────────────────────────────

def test_warning_closes_and_reopens_when_an_earlier_record_appears(db):
    with db.cursor() as cur:
        _prepare(cur)
        phone = 'Использование личного телефона на линии'
        sleep_1 = _create(cur, SV_A, OP_A, NOW - timedelta(days=10))
        _create(cur, SV_A, OP_A, NOW - timedelta(days=8), title=phone)
        sleep_2 = _create(cur, SV_A, OP_A, NOW - timedelta(days=6))
        first, second = _item(cur, SV_A, sleep_1), _item(cur, SV_A, sleep_2)
        # Телефон не двигает лестницу сна: сон 2 — второй сон, объясн. №1.
        assert (first['step_title'], first['state']) == ('Предупреждение', 'closed')
        assert (second['ordinal'], second['step_title'], second['by_type']) == (2, 'Объясн. №1', True)
        # Сон задним числом раньше первого: первый ушёл на объясн. №1 и открылся снова.
        _create(cur, SV_A, OP_A, NOW - timedelta(days=12))
        first, second = _item(cur, SV_A, sleep_1), _item(cur, SV_A, sleep_2)
        assert (first['step_title'], first['state'], first['auto_closed']) == (
            'Объясн. №1', 'explanation_requested', False)
        assert second['step_title'] == 'Объясн. №2'
        cur.execute("SELECT changes->>'reason' FROM discipline_audit WHERE action = 'reopen_record' AND record_id = %s",
                    (sleep_1,))
        assert cur.fetchone()[0] == service.WARNING_REOPEN_REASON
        # Закрытую человеком запись сдвиг не открывает.
        head = ctx_of(cur, HEAD_SZOV)
        phone_first = _create(cur, SV_A, OP_A, NOW - timedelta(days=5), title=phone)
        assert _item(cur, SV_A, phone_first)['step_title'] == 'Объясн. №1'


def test_records_before_switch_keep_old_steps(db):
    with db.cursor() as cur:
        cur.execute(HOURS_DDL)
        use_ic389_ladder(cur)
        cur.execute("UPDATE discipline_switches SET since = %s WHERE key = 'count_by_type'", (NOW - timedelta(days=7),))
        phone = 'Использование личного телефона на линии'
        old_sleep = _create(cur, SV_A, OP_A, NOW - timedelta(days=12), now=NOW - timedelta(days=12))
        old_phone = _create(cur, SV_A, OP_A, NOW - timedelta(days=10), title=phone, now=NOW - timedelta(days=10))
        new_phone = _create(cur, SV_A, OP_A, NOW - timedelta(days=2), title=phone)
        # До перехода — все виды вместе: телефон шёл вторым, объясн. №1.
        assert _item(cur, SV_A, old_phone)['step_title'] == 'Объясн. №1'
        assert _item(cur, SV_A, old_sleep)['step_title'] == 'Предупреждение'
        # После — свой тип: второй телефон.
        assert (_item(cur, SV_A, new_phone)['ordinal'], _item(cur, SV_A, new_phone)['by_type']) == (2, True)


# ── Уведомления и журнал ─────────────────────────────────────────────────────

def test_group_supervisor_hears_of_records_made_by_others(db):
    with db.cursor() as cur:
        _prepare(cur)
        _create(cur, HEAD_SZOV, OP_A, NOW - timedelta(hours=3))
        assert 'Оператор Анна — Предупреждение' in bell_titles(cur, SV_A)
        assert bell_titles(cur, SV_B) == []
        cur.execute("SELECT body FROM discipline_notifications WHERE user_id = %s AND kind = 'group_recorded'", (SV_A,))
        assert 'зафиксировал(а): Глава Сзовова' in cur.fetchone()[0]
        # Свою запись СВ себе не присылает.
        _create(cur, SV_B, OP_B, NOW - timedelta(hours=2))
        assert bell_titles(cur, SV_B) == []


def test_journal_my_group_and_automatic_author(db):
    with db.cursor() as cur:
        _prepare(cur)
        cur.execute('INSERT INTO group_supervisor_memberships (group_id, supervisor_id, start_date) '
                    "VALUES (11, %s, '2026-01-01')", (HEAD_SZOV,))
        _create(cur, HEAD_SZOV, OP_A, NOW - timedelta(hours=5))
        manual_b = _create(cur, HEAD_SZOV, OP_B, NOW - timedelta(hours=4))
        _late(cur, OP_B, date(2026, 12, 16), 3, amount=150)
        _run(cur)
        head = ctx_of(cur, HEAD_SZOV)
        assert service.access.capabilities(head)['my_group_filter']
        mine = queries.list_records(cur, head, TODAY, {'my_group': True})
        assert {r['operator_id'] for r in mine} == {OP_B}
        automatic = queries.list_records(cur, head, TODAY, {'created_by': queries.AUTO_CREATOR})
        assert [r['auto_source'] for r in automatic] == ['late']
        creators = queries.journal_choices(cur, head, TODAY)['creators']
        assert {'id': 'auto', 'name': 'Автоматически'} in creators
        assert manual_b in {r['id'] for r in mine}


# ── «Штрафы за месяц» ────────────────────────────────────────────────────────

def test_first_run_does_not_backfill_old_lateness(db):
    with db.cursor() as cur:
        cur.execute(HOURS_DDL)
        use_ic389_ladder(cur)
        _late(cur, OP_A, date(2026, 12, 10), 12, amount=600)      # до выкладки
        _late(cur, OP_A, date(2026, 12, 17), 4, amount=200)       # в день выкладки
        assert queries.switch_since(cur, auto.AUTO_SWITCH) is None
        assert _run(cur)['created'] == 1
        assert queries.switch_since(cur, auto.AUTO_SWITCH) == NOW
        assert [r['auto_key'] for r in _auto_rows(cur, 'late')] == ['late:2026-12-17']
        # Опоздание подтвердили позже — система берёт его и следующей сверкой.
        _late(cur, OP_B, date(2026, 12, 18), 2, amount=100)
        assert _run(cur, now=NOW + timedelta(days=2))['created'] == 1


def test_month_fines_report(db):
    with db.cursor() as cur:
        cur.execute(HOURS_DDL)
        _late(cur, OP_A, date(2026, 12, 3), 12, amount=600)
        _late(cur, OP_A, date(2026, 12, 9), 5, amount=250)
        _late(cur, OP_B, date(2026, 12, 4), 30)                         # штрафа строкой нет — по ставке
        _late(cur, OP_B, date(2026, 12, 5), 9, status='rejected')       # снято — не в счёт
        _late(cur, OP_A, date(2026, 11, 30), 40, amount=2000)           # другой месяц
        _late(cur, OP_OP, date(2026, 12, 4), 10, amount=500)            # другой отдел
        rows = queries.month_fines(cur, [SZOV], date(2026, 12, 1), date(2027, 1, 1), 50)
        result, total, groups = report.report_fines(rows)
        assert [(r['operator_name'], r['group_name'], r['minutes'], r['amount']) for r in result] == [
            ('Оператор Борис', 'Группа 2', 30, 1500.0), ('Оператор Анна', 'Группа 1', 17, 850.0)]
        assert total == {'minutes': 47, 'amount': 2350.0}
        assert [g['name'] for g in groups] == ['Группа 1', 'Группа 2']


def test_month_fines_route_and_excel(client, db):
    with db.cursor() as cur:
        cur.execute(HOURS_DDL)
        _late(cur, OP_A, date(2026, 12, 3), 12, amount=600)
        _late(cur, OP_B, date(2026, 12, 4), 30, amount=1500)
    payload = client.get('/api/discipline/reports/fines?month=2026-12', headers=h(HEAD_SZOV)).get_json()
    assert payload['title'] == 'Штрафы за месяц' and payload['month'] == '2026-12'
    assert [r['operator_name'] for r in payload['rows']] == ['Оператор Борис', 'Оператор Анна']
    assert payload['total'] == {'minutes': 42, 'amount': 2100.0}
    assert payload['period'] == {'from': '2026-12-01', 'to': '2026-12-31'}
    only = client.get('/api/discipline/reports/fines?month=2026-12&group_id=10', headers=h(HEAD_SZOV)).get_json()
    assert [r['operator_name'] for r in only['rows']] == ['Оператор Анна'] and len(only['groups']) == 2
    response = client.get('/api/discipline/reports/fines?month=2026-12&format=xlsx', headers=h(HEAD_SZOV))
    assert response.status_code == 200 and response.data[:2] == b'PK'
    # Отчёт — руководителю: СВ его не открывает.
    assert client.get('/api/discipline/reports/fines', headers=h(SV_A)).status_code == 403


# ── Сочетания мероприятий (владелец, 17.12.2026) ─────────────────────────────

def test_ladder_steps_combine_and_each_part_works(db):
    with db.cursor() as cur:
        _prepare(cur, sample=False)
        ladder = ['training+warning', ['explanation', 'training'], 'act']
        queries.save_settings(cur, SZOV, catalog.normalize_settings({'ladder': ladder}), HEAD_SZOV)
        assert queries.get_settings(cur, SZOV)['ladder'] == ['training+warning', 'explanation+training', 'act']
        first = _create(cur, SV_A, OP_A, NOW - timedelta(days=5))
        item = _item(cur, SV_A, first)
        # Тренинг + предупреждение: не закрывается сам — тренинг ещё не проведён.
        assert (item['step_title'], item['state']) == ('Тренинг + предупреждение', 'training_required')
        assert [b['code'] for b in item['close_blockers']] == ['training']
        sv = ctx_of(cur, SV_A)
        service.record_training(cur, sv, service.load_record(cur, sv, first, TODAY, for_update=True),
                                {'date': (TODAY - timedelta(days=4)).isoformat(), 'start': '10:00', 'end': '10:30'},
                                now=NOW, today=TODAY)
        assert _item(cur, SV_A, first)['state'] == 'training_done'
        second = _create(cur, SV_A, OP_A, NOW - timedelta(days=3))
        item = _item(cur, SV_A, second)
        # Объяснительная + тренинг: ждём оба, номер объяснительной — первый.
        assert (item['step_title'], item['state']) == ('Объясн. №1 + тренинг', 'explanation_requested')
        assert [b['code'] for b in item['close_blockers']] == ['explanation', 'training']
        third = _create(cur, SV_A, OP_A, NOW - timedelta(days=1))
        item = _item(cur, SV_A, third)
        assert (item['step_title'], item['act']['is_trigger']) == ('Объясн. №2 + акт', True)


def test_settings_route_saves_combinations(client, db):
    response = client.put('/api/discipline/settings', headers=h(HEAD_SZOV), json={
        'department_id': SZOV, 'settings': {'ladders': [{'id': 'main', 'name': 'Основная',
                                                         'steps': ['warning', 'explanation+training', 'act']}],
                                            'active_ladder': 'main'}})
    assert response.status_code == 200, response.get_json()
    assert response.get_json()['settings']['ladder'] == ['warning', 'explanation+training', 'act']
    catalog_steps = client.get('/api/discipline/settings?department_id=%d' % SZOV,
                               headers=h(HEAD_SZOV)).get_json()['catalog']['steps']
    assert [s['value'] for s in catalog_steps] == ['explanation', 'training', 'warning', 'act']
    bad = client.put('/api/discipline/settings', headers=h(HEAD_SZOV), json={
        'department_id': SZOV, 'settings': {'ladders': [{'id': 'main', 'name': 'Основная', 'steps': ['nap']}],
                                            'active_ladder': 'main'}})
    assert bad.status_code == 400


def test_szov_first_step_training_becomes_warning_once(db):
    with db.cursor() as cur:
        cur.execute(HOURS_DDL)
        cur.execute("UPDATE discipline_switches SET since = '2026-12-01' WHERE key = 'count_by_type'")
        use_sample_ladder(cur)                                     # тренинг первой ступенью
        use_sample_ladder(cur, department=OP)
        earlier = _create(cur, SV_A, OP_A, NOW - timedelta(days=3), now=NOW - timedelta(days=3))
        assert _item(cur, SV_A, earlier)['step_title'] == 'Тренинг'
        assert service.apply_ic389_warning_step(cur, SZOV, now=NOW)
        assert queries.get_settings(cur, SZOV)['ladder'][0] == 'warning'
        # Прежняя запись считается по правилам своего дня — по-прежнему тренинг.
        assert _item(cur, SV_A, earlier)['step_title'] == 'Тренинг'
        later = _create(cur, HEAD_SZOV, OP_B, NOW + timedelta(minutes=1), now=NOW + timedelta(minutes=2))
        assert _item(cur, HEAD_SZOV, later, now=NOW + timedelta(minutes=2))['step_title'] == 'Предупреждение'
        # Один раз: руководитель вернул тренинг — система больше не трогает.
        queries.save_settings(cur, SZOV, catalog.normalize_settings({'ladder': list(catalog.LADDER_SAMPLE)}),
                              HEAD_SZOV)
        assert not service.apply_ic389_warning_step(cur, SZOV, now=NOW + timedelta(days=1))
        # ОП — не отдел автоматической фиксации: его лестницу не трогаем.
        assert not service.apply_ic389_warning_step(cur, OP, now=NOW)
        assert queries.get_settings(cur, OP)['ladder'][0] == 'training'
