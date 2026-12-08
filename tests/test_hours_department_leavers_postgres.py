# -*- coding: utf-8 -*-
"""«Учёт часов» отдела помнит ушедших в другой отдел — настоящий Postgres и настоящий database.py.

Случай прода (08.12.2026). Дәрібаеву Дәмелі (uid 521) 20.11 перевели из СЗоВ в HR и вывели из группы
«Масутова Амина группа Основа». Вид отдела у главы СЗоВ (без выбранной группы) и «Общий» отчёт брали
людей по нынешнему users.department_id — она пропала из сентября, октября и ноября, где работала в СЗоВ.
Владелец: «нужно было сделать так, чтобы она отображалась в переведённых, даже если её перевели в другой
отдел». Теперь вид отдела берёт и тех, чьё членство в группах отдела пересекло месяц: дни, тренинги, тех.
сбои, офлайн и итоги — только за время в группах отдела, ушедшему в этом месяце — department_leave.
И перевод в другой отдел через карточку (update_user) выводит из групп прежнего отдела.

Opt-in: HOURS_DEPT_LEAVERS_TEST_PORT — порт локального кластера (пароль — PGPASSWORD). Тест заводит свою
базу, разворачивает схему импортом database.py и удаляет базу в конце.

    HOURS_DEPT_LEAVERS_TEST_PORT=55737 python -m pytest tests/test_hours_department_leavers_postgres.py
"""
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

psycopg2 = pytest.importorskip('psycopg2')

PORT = os.environ.get('HOURS_DEPT_LEAVERS_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (HOURS_DEPT_LEAVERS_TEST_PORT)')
ROOT = Path(__file__).resolve().parents[1]

_SCENARIO = r'''
import json, time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
time.tzset = getattr(time, 'tzset', lambda: None)
import database

db = database.db
out = {}


def one(sql, params=()):
    with db._get_cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def user(name, role, dept, login, direction=None):
    return one("""INSERT INTO users (name, role, department_id, login, is_active, direction_id)
                  VALUES (%s, %s, %s, %s, TRUE, %s) RETURNING id""", (name, role, dept, login, direction))[0]


def member(group, op, start, end=None):
    one("""INSERT INTO group_operator_memberships (group_id, operator_id, start_date, end_date)
           VALUES (%s, %s, %s, %s) RETURNING id""", (group, op, start, end))


def day(op, iso, hours, calls, group, fines=None):
    db.insert_or_update_daily_hours(op, iso, work_time=hours, break_time=0.25, talk_time=hours / 2,
                                    calls=calls, efficiency=hours / 2, group_id=group, fines=fines or [])


szov = one("SELECT id FROM departments WHERE code = 'szov'")[0]
hr = one("INSERT INTO departments (name, code, slug) VALUES ('HR тест', 'hr_leavers_test', 'hr-leavers-test') RETURNING id")[0]
op_dept = one("INSERT INTO departments (name, code, slug) VALUES ('ОП тест', 'op_leavers_test', 'op-leavers-test') RETURNING id")[0]
osnova = one("""INSERT INTO directions (name, department_id, calculation_model_code)
                VALUES ('Основа тест', %s, 'operator') RETURNING id""", (szov,))[0]
sales = one("""INSERT INTO directions (name, department_id, calculation_model_code)
               VALUES ('Продажи тест', %s, 'operator') RETURNING id""", (op_dept,))[0]

admin = user('Админ Тест', 'super_admin', szov, 'leavers_admin')
sv_a = user('СВ Амина', 'sv', szov, 'leavers_sv_a')
sv_b = user('СВ Жанис', 'sv', szov, 'leavers_sv_b')
group_a = one("""INSERT INTO groups (name, department_id, direction_id) VALUES ('Группа Амины', %s, %s)
                 RETURNING id""", (szov, osnova))[0]
group_b = one("""INSERT INTO groups (name, department_id, direction_id) VALUES ('Группа Жанис', %s, %s)
                 RETURNING id""", (szov, osnova))[0]
group_sales = one("""INSERT INTO groups (name, department_id, direction_id) VALUES ('Группа продаж', %s, %s)
                     RETURNING id""", (op_dept, sales))[0]
one("""INSERT INTO group_supervisor_memberships (group_id, supervisor_id, start_date)
       VALUES (%s, %s, '2026-01-01') RETURNING id""", (group_a, sv_a))
one("""INSERT INTO group_supervisor_memberships (group_id, supervisor_id, start_date)
       VALUES (%s, %s, '2026-01-01') RETURNING id""", (group_b, sv_b))

# Ушла в HR 20.11 (как Дамели): в группе Амины с 12.10 по 20.11; после — дни, штраф, тренинг,
# офлайн и тех. сбой уже не СЗоВ (их считает новый отдел).
dameli = user('Дамели Ушедшая', 'operator', szov, 'leavers_dameli', osnova)
member(group_a, dameli, '2026-10-12', '2026-11-20')
day(dameli, '2026-10-20', 6.0, 100, group_a)
day(dameli, '2026-11-02', 4.0, 27, group_a)
day(dameli, '2026-11-04', 5.0, 45, group_a, fines=[{'amount': 400, 'reason': 'Другое'}])
day(dameli, '2026-11-20', 3.5, 30, group_a)
day(dameli, '2026-11-25', 2.0, 9, None, fines=[{'amount': 900, 'reason': 'Другое'}])
db.add_training(dameli, '2026-11-05', '10:00', '11:00', 'Тренинг по продукту', '', admin, count_in_hours=True)
db.add_training(dameli, '2026-11-26', '10:00', '12:00', 'Тренинг по продукту', '', admin, count_in_hours=True)
with db._get_cursor() as cur:
    cur.execute("""INSERT INTO operator_offline_activities (batch_id, operator_id, activity_date, start_time, end_time,
                                                            comment, created_by)
                   VALUES (gen_random_uuid(), %s, '2026-11-16', '10:00', '10:45', 'встреча', %s),
                          (gen_random_uuid(), %s, '2026-11-27', '10:00', '13:00', 'после перевода', %s)""",
                (dameli, admin, dameli, admin))
    cur.execute("""INSERT INTO operator_technical_issues (batch_id, operator_id, issue_date, start_time, end_time, reason,
                                                          created_by)
                   VALUES (gen_random_uuid(), %s, '2026-11-03', '10:00', '10:30', 'Другое', %s),
                          (gen_random_uuid(), %s, '2026-11-28', '10:00', '11:00', 'Другое', %s)""",
                (dameli, admin, dameli, admin))
for month in ('2026-10', '2026-11'):
    db.aggregate_month_from_daily(dameli, month)
db.update_user(dameli, 'department_id', hr, changed_by=admin)   # карточка: отдел → HR

# Осталась в СЗоВ — строка как была (агрегаты из work_hours, все дни).
stays = user('Айгерим Оставшаяся', 'operator', szov, 'leavers_stays', osnova)
member(group_a, stays, '2026-09-01')
day(stays, '2026-11-10', 7.0, 80, group_a)
db.aggregate_month_from_daily(stays, '2026-11')

# Вывели из группы 10.11, но из отдела — нет: это не перевод в другой отдел, строка как была
# (все дни месяца, итоги из work_hours, без отметки об уходе).
no_group = user('Сауле Без группы', 'operator', szov, 'leavers_no_group', osnova)
member(group_a, no_group, '2026-11-01', '2026-11-10')
day(no_group, '2026-11-05', 6.0, 40, group_a)
day(no_group, '2026-11-20', 2.0, 5, None)
db.aggregate_month_from_daily(no_group, '2026-11')

# Весь ноябрь в СЗоВ, переведён в HR 01.12 — в ноябре «Активный», в декабре его у СЗоВ нет.
late = user('Бекзат Позже', 'operator', szov, 'leavers_late', osnova)
member(group_b, late, '2026-09-01', '2026-11-30')
day(late, '2026-11-15', 5.0, 60, group_b)
day(late, '2026-12-03', 4.0, 10, None)
db.aggregate_month_from_daily(late, '2026-11')
one("UPDATE users SET department_id = %s WHERE id = %s RETURNING id", (hr, late))

# Как uid 180: числился в СЗоВ, вернулся из увольнения сразу в группу ОП 15.11 — дней в СЗоВ в
# ноябре нет, в виде СЗоВ его быть не должно.
kel = user('Азамат Вернувшийся', 'operator', szov, 'leavers_kel', sales)
member(group_sales, kel, '2026-11-15')
day(kel, '2026-11-16', 6.0, 50, group_sales)
one("UPDATE users SET department_id = %s WHERE id = %s RETURNING id", (op_dept, kel))

# Ушёл в ОП 18.11 в группу продаж: в СЗоВ — дни до 17.11, «Переведённые»; модель/направление/СВ —
# группы СЗоВ, а не новой.
moved = user('Ерлан Перешедший', 'operator', szov, 'leavers_moved', osnova)
member(group_b, moved, '2026-11-01')
day(moved, '2026-11-10', 8.0, 70, group_b)
db.add_operator_to_group(group_sales, moved, start_date='2026-11-18', assigned_by=admin)
day(moved, '2026-11-20', 7.5, 40, group_sales)
db.aggregate_month_from_daily(moved, '2026-11')
db.update_user(moved, 'department_id', op_dept, changed_by=admin)


def view(month, **kwargs):
    rows = db.get_daily_hours_for_all_month(month, department_id=szov, **kwargs)['operators']
    return {row['name']: row for row in rows}


nov = view('2026-11')
out['nov_names'] = sorted(nov)
d = nov.get('Дамели Ушедшая') or {}
out['dameli'] = {
    'days': sorted(int(k) for k in (d.get('daily') or {})),
    'regular': d.get('aggregates', {}).get('regular_hours'),
    'calls': d.get('aggregates', {}).get('total_calls'),
    'fines': d.get('aggregates', {}).get('fines'),
    'calls_per_hour': d.get('aggregates', {}).get('calls_per_hour'),
    'training': d.get('training_hours'),
    'offline': d.get('offline_activity_hours'),
    'technical': d.get('technical_issue_hours'),
    'accounted': d.get('accounted_hours'),
    'offline_days': sorted(int(k) for k in (d.get('offline_activities_by_day') or {})),
    'technical_days': sorted(int(k) for k in (d.get('technical_issues_by_day') or {})),
    'supervisor_id': d.get('supervisor_id'),
    'direction': d.get('direction'),
    'department_id': d.get('department_id'),
    'department_leave': d.get('department_leave'),
}
s = nov.get('Айгерим Оставшаяся') or {}
out['stays'] = {'days': sorted(int(k) for k in (s.get('daily') or {})), 'regular': s['aggregates']['regular_hours'],
                'has_leave': 'department_leave' in s}
ng = nov.get('Сауле Без группы') or {}
out['no_group'] = {'days': sorted(int(k) for k in (ng.get('daily') or {})),
                   'regular': ng.get('aggregates', {}).get('regular_hours'), 'has_leave': 'department_leave' in ng}
lt = nov.get('Бекзат Позже') or {}
out['late_nov'] = {'days': sorted(int(k) for k in (lt.get('daily') or {})), 'has_leave': 'department_leave' in lt,
                   'regular': lt.get('aggregates', {}).get('regular_hours'), 'supervisor_id': lt.get('supervisor_id')}
mv = nov.get('Ерлан Перешедший') or {}
out['moved'] = {'days': sorted(int(k) for k in (mv.get('daily') or {})), 'regular': mv.get('aggregates', {}).get('regular_hours'),
                'leave': mv.get('department_leave'), 'supervisor_id': mv.get('supervisor_id'),
                'direction': mv.get('direction')}
out['dec_names'] = sorted(view('2026-12'))
octo = view('2026-10')
od = octo.get('Дамели Ушедшая') or {}
out['dameli_oct'] = {'days': sorted(int(k) for k in (od.get('daily') or {})), 'has_leave': 'department_leave' in od,
                     'regular': od.get('aggregates', {}).get('regular_hours')}
out['scoped'] = sorted(view('2026-11', user_ids=[dameli]))
out['supervisors_mode'] = sorted(row['name'] for row in db.get_daily_hours_for_all_month(
    '2026-11', department_id=szov, people='supervisors')['operators'])
out['ids'] = {'sv_a': sv_a, 'sv_b': sv_b, 'hr': hr, 'op_dept': op_dept}

# Перевод через карточку выводит из групп прежнего отдела.
today = datetime.now(ZoneInfo('Asia/Almaty')).date()
card = user('Карточка Переводимая', 'operator', szov, 'leavers_card', osnova)
member(group_a, card, '2026-11-01')
db.add_operator_to_group(group_a, card, assigned_by=admin)  # уже в группе — СВ проставится
future = user('Будущая Заведённая', 'operator', szov, 'leavers_future', osnova)
member(group_b, future, (today + timedelta(days=10)).isoformat())
sv_user = user('СВ Переводимый', 'sv', szov, 'leavers_sv_move')
one("""INSERT INTO group_supervisor_memberships (group_id, supervisor_id, start_date)
       VALUES (%s, %s, '2026-01-01') RETURNING id""", (group_b, sv_user))
out['card_sv_before'] = one("SELECT supervisor_id FROM users WHERE id = %s", (card,))[0]
db.update_user(card, 'department_id', hr, changed_by=admin)
db.update_user(future, 'department_id', hr, changed_by=admin)
db.update_user(sv_user, 'department_id', hr, changed_by=admin)
with db._get_cursor() as cur:
    cur.execute("SELECT end_date FROM group_operator_memberships WHERE operator_id = %s", (card,))
    out['card_memberships'] = [str(r[0]) for r in cur.fetchall()]
    cur.execute("SELECT supervisor_id FROM users WHERE id = %s", (card,))
    out['card_sv_after'] = cur.fetchone()[0]
    cur.execute("SELECT count(*) FROM group_operator_memberships WHERE operator_id = %s", (future,))
    out['future_memberships'] = cur.fetchone()[0]
    cur.execute("SELECT end_date FROM group_supervisor_memberships WHERE supervisor_id = %s", (sv_user,))
    out['sv_memberships'] = [str(r[0]) for r in cur.fetchall()]
    cur.execute("SELECT end_date FROM group_operator_memberships WHERE operator_id = %s ORDER BY start_date",
                (moved,))
    out['moved_memberships'] = [str(r[0]) for r in cur.fetchall()]
out['today'] = today.isoformat()
# Тот же отдел ещё раз — ничего не закрывает.
again = user('Повтор Отдела', 'operator', szov, 'leavers_again', osnova)
member(group_a, again, '2026-11-01')
db.update_user(again, 'department_id', szov, changed_by=admin)
out['again_open'] = one("SELECT end_date IS NULL FROM group_operator_memberships WHERE operator_id = %s",
                        (again,))[0]
print('RESULT_JSON:' + json.dumps(out, default=str, ensure_ascii=False), flush=True)
'''


def _connect(dbname='postgres'):
    return psycopg2.connect(host='127.0.0.1', port=int(PORT), user=os.environ.get('PGUSER', 'postgres'),
                            password=os.environ.get('PGPASSWORD', ''), dbname=dbname, connect_timeout=5)


@pytest.fixture(scope='module')
def result():
    name = 'otp_dept_leavers_' + uuid.uuid4().hex[:10]
    admin = _connect()
    admin.autocommit = True
    admin.cursor().execute('CREATE DATABASE ' + name)
    try:
        env = dict(os.environ, POSTGRES_HOST='127.0.0.1', POSTGRES_PORT=str(PORT), POSTGRES_DB=name,
                   POSTGRES_USER=os.environ.get('PGUSER', 'postgres'),
                   POSTGRES_PASSWORD=os.environ.get('PGPASSWORD', ''),
                   POSTGRES_POOL_MIN_CONN='1', POSTGRES_POOL_MAX_CONN='4',
                   RAG_TRACE_REQUIRED='false', PYTHONUTF8='1')
        run = subprocess.run([sys.executable, '-X', 'utf8', '-c', _SCENARIO], cwd=ROOT, env=env,
                             capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=900)
        line = next((item for item in run.stdout.splitlines() if item.startswith('RESULT_JSON:')), None)
        assert run.returncode == 0 and line, (run.stdout[-2000:], run.stderr[-4000:])
        return json.loads(line[len('RESULT_JSON:'):])
    finally:
        with admin.cursor() as cur:
            cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s", (name,))
            cur.execute('DROP DATABASE IF EXISTS ' + name)
        admin.close()


def test_department_view_keeps_people_who_moved_to_another_department(result):
    assert 'Дамели Ушедшая' in result['nov_names']
    assert 'Ерлан Перешедший' in result['nov_names']
    assert 'Айгерим Оставшаяся' in result['nov_names']
    assert 'Бекзат Позже' in result['nov_names']


def test_person_without_days_in_the_department_groups_is_not_pulled_in(result):
    # Поле «Отдел» помнило СЗоВ, но в ноябре он был только в группе ОП (как uid 180 в сентябре).
    assert 'Азамат Вернувшийся' not in result['nov_names']


def test_leaver_shows_only_her_days_in_the_department(result):
    dameli = result['dameli']
    assert dameli['days'] == [2, 4, 20]
    assert dameli['regular'] == pytest.approx(12.5)
    assert dameli['calls'] == 102
    assert dameli['calls_per_hour'] == pytest.approx(102 / 12.5)
    assert dameli['fines'] == pytest.approx(400.0)


def test_leaver_activities_are_cut_to_her_time_in_the_department(result):
    dameli = result['dameli']
    assert dameli['training'] == pytest.approx(1.0)
    assert dameli['offline'] == pytest.approx(0.75)
    assert dameli['offline_days'] == [16]
    assert dameli['technical'] == pytest.approx(0.5)
    assert dameli['technical_days'] == [3]
    assert dameli['accounted'] == pytest.approx(12.5 + 1.0 + 0.75 + 0.5)


def test_leaver_carries_the_move_for_the_transferred_tab(result):
    assert result['dameli']['department_leave'] == {
        'day': 21, 'date': '2026-11-21', 'last_day': '2026-11-20',
        'department_id': result['ids']['hr'], 'department_name': 'HR тест'}


def test_leaver_keeps_supervisor_and_direction_of_her_group(result):
    assert result['dameli']['supervisor_id'] == result['ids']['sv_a']
    assert result['dameli']['direction'] == 'Основа тест'
    assert result['dameli']['department_id'] == result['ids']['hr']
    # Перешёл в группу ОП 18.11: в СЗоВ дни до 17.11, СВ и направление — группы СЗоВ.
    moved = result['moved']
    assert moved['days'] == [10]
    assert moved['regular'] == pytest.approx(8.0)
    assert moved['supervisor_id'] == result['ids']['sv_b']
    assert moved['direction'] == 'Основа тест'
    assert moved['leave']['day'] == 18
    assert moved['leave']['department_id'] == result['ids']['op_dept']


def test_who_stayed_is_unchanged(result):
    assert result['stays'] == {'days': [10], 'regular': pytest.approx(7.0), 'has_leave': False}


def test_removed_from_group_but_still_in_the_department_is_not_a_move(result):
    assert result['no_group'] == {'days': [5, 20], 'regular': pytest.approx(8.0), 'has_leave': False}


def test_whole_month_in_the_department_is_active_and_gone_next_month(result):
    late = result['late_nov']
    assert late['has_leave'] is False
    assert late['days'] == [15]
    assert late['regular'] == pytest.approx(5.0)
    assert late['supervisor_id'] == result['ids']['sv_b']
    assert 'Бекзат Позже' not in result['dec_names']
    assert 'Дамели Ушедшая' not in result['dec_names']


def test_earlier_month_shows_the_leaver_as_active(result):
    october = result['dameli_oct']
    assert october['has_leave'] is False
    assert october['days'] == [20]
    assert october['regular'] == pytest.approx(6.0)


def test_scope_and_supervisor_rows_are_respected(result):
    assert result['scoped'] == ['Дамели Ушедшая']
    assert 'Дамели Ушедшая' not in result['supervisors_mode']


def test_card_department_change_takes_operator_out_of_old_groups(result):
    assert result['card_memberships'] == [result['today']]
    assert result['card_sv_before'] == result['ids']['sv_a']
    assert result['card_sv_after'] is None


def test_card_department_change_cancels_a_membership_that_never_started(result):
    assert result['future_memberships'] == 0


def test_card_department_change_leaves_supervisors_and_same_department_alone(result):
    assert result['sv_memberships'] == ['None']
    assert result['again_open'] is True
    # Перевод в группу ОП уже закрыл группу СЗоВ (17.11) — смена отдела после него ничего не трогает.
    assert result['moved_memberships'] == ['2026-11-17', 'None']
