# -*- coding: utf-8 -*-
"""Стажёр → оператор через окно «Добавить оператора» — на настоящем Postgres.

Владелец 17.12.2026: «у тренера накопились стажерские аккаунты которых супервайзеры не перевели в полноценный операторский,
надо сделать так что бы в моменте когда СВ хотят открыть ещё один аккаунт выходило окно с аккаунтами стажеров у данного
отдела и что бы среди них можно было выбрать, дозаполнить данные и перевести его на операторский аккаунт».

Здесь всё настоящее: методы Database (db/users.py, db/groups.py, db/supervisors.py, db/departments.py) на схеме теста,
«Воронка найма», ручки окна (employees/routes.py) через Flask и add_user, вынутая из монолита. Подменены вход и отзыв
сессий. Люди выдуманы, телефоны — учебный блок.

    HIRING_TEST_PORT=55432 python -m pytest tests/test_trainee_settlement_postgres.py
"""

import ast
import logging
import re
import time
import uuid
from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

time.tzset = getattr(time, 'tzset', lambda: None)   # db/core.py зовёт его при импорте; на Windows его нет
psycopg2 = pytest.importorskip('psycopg2')

from db.departments import DepartmentsMixin  # noqa: E402
from db.groups import GroupsMixin  # noqa: E402
from db.supervisors import SupervisorsMixin  # noqa: E402
from db.users import UsersMixin  # noqa: E402
from db.work_hours import WorkHoursMixin  # noqa: E402
from employees import trainees  # noqa: E402
from employees.routes import build_employees_blueprint  # noqa: E402
from hiring import accounts, queries, rules  # noqa: E402
from tests import source_cache, test_analytics_department_direction as add_user_harness  # noqa: E402
from hiring.service import HiringError  # noqa: E402
from tests.test_hiring_accounts_postgres import old_line  # noqa: E402
from tests.test_hiring_postgres import (  # noqa: E402,F401 — фикстуры раздела: своя схема, люди, вакансия, группа
    LEAD_GRANT, OP_HEAD, PORT, REC1, STRANGER, SUPER, TRAINER, ctx_of, db, ready_for_training, trainee, world,
)

pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (HIRING_TEST_PORT)')

SALES, SUPPORT, HR = 367, 1, 1499
SV_SALES, SV_SUPPORT, HR_STAFF, HEAD_OF_TWO = 60, 61, 62, 63
SALES_GROUP, SUPPORT_GROUP, SALES_LINE, SUPPORT_LINE = 100, 101, 10, 11

PORTAL_DDL = '''
    CREATE SEQUENCE portal_user_id START 1000;
    ALTER TABLE users ALTER COLUMN id SET DEFAULT nextval('portal_user_id');
    ALTER TABLE users ADD CONSTRAINT unique_name_role UNIQUE (name, role);
    ALTER TABLE users
        ADD COLUMN login text UNIQUE, ADD COLUMN password_hash text, ADD COLUMN hire_date date, ADD COLUMN rate numeric DEFAULT 1,
        ADD COLUMN supervisor_id integer, ADD COLUMN direction_id integer, ADD COLUMN hours_table_url text, ADD COLUMN gender text,
        ADD COLUMN birth_date date, ADD COLUMN avatar_bucket text, ADD COLUMN avatar_blob_path text, ADD COLUMN avatar_updated_at timestamp,
        ADD COLUMN email text, ADD COLUMN personal_email text, ADD COLUMN instagram text, ADD COLUMN telegram_nick text,
        ADD COLUMN company_name text, ADD COLUMN employment_type text, ADD COLUMN has_proxy boolean, ADD COLUMN proxy_card_number text,
        ADD COLUMN proxy_status text, ADD COLUMN has_driver_license boolean, ADD COLUMN sip_number text, ADD COLUMN study_place text,
        ADD COLUMN study_specialty text, ADD COLUMN study_course text, ADD COLUMN study_completed boolean,
        ADD COLUMN study_completion_year integer, ADD COLUMN close_contact_1_relation text, ADD COLUMN close_contact_1_full_name text,
        ADD COLUMN close_contact_1_phone text, ADD COLUMN close_contact_2_relation text, ADD COLUMN close_contact_2_full_name text,
        ADD COLUMN close_contact_2_phone text, ADD COLUMN card_number text, ADD COLUMN city text, ADD COLUMN job_title text,
        ADD COLUMN internship_in_company boolean, ADD COLUMN front_office_training boolean, ADD COLUMN front_office_training_date date,
        ADD COLUMN taxipro_id text;
    ALTER TABLE departments ADD COLUMN slug text, ADD COLUMN description text, ADD COLUMN operator_field_schema jsonb,
                            ADD COLUMN wiki_enabled boolean;
    CREATE TABLE operator_profiles (
        user_id integer PRIMARY KEY, direction_id integer, supervisor_id integer, is_active boolean, rate numeric, sip_number text,
        has_proxy boolean, proxy_card_number text, proxy_status text, has_driver_license boolean, internship_in_company boolean,
        front_office_training boolean, front_office_training_date date, taxipro_id text);
    CREATE TABLE user_hr_profiles (
        user_id integer PRIMARY KEY, phone text, email text, personal_email text, instagram text, telegram_nick text, company_name text,
        employment_type text, study_place text, study_specialty text, study_course text, study_completed boolean,
        study_completion_year integer, close_contact_1_relation text, close_contact_1_full_name text, close_contact_1_phone text,
        close_contact_2_relation text, close_contact_2_full_name text, close_contact_2_phone text, card_number text, city text,
        job_title text);
    CREATE TABLE user_history (id serial PRIMARY KEY, user_id integer, changed_by integer, field_changed text, old_value text,
                               new_value text, changed_at timestamp DEFAULT now());
    CREATE TABLE user_sessions (session_id text, user_id integer, revoked_at timestamp);
    CREATE TABLE directions (id integer PRIMARY KEY, name text, department_id integer, is_active boolean DEFAULT TRUE,
                             canonical_id integer, calculation_model_code text, has_file_upload boolean, criteria text);
    CREATE TABLE groups (id integer PRIMARY KEY, name text, department_id integer, direction_id integer, calculation_model_code text,
                         table_url text, status text DEFAULT 'active', archived_at timestamp, reused_from_group_id integer,
                         created_at timestamp, updated_at timestamp);
    CREATE TABLE group_operator_memberships (id serial PRIMARY KEY, group_id integer, operator_id integer, start_date date,
                                             end_date date, assigned_by integer, created_at timestamp);
    CREATE TABLE group_supervisor_memberships (id serial PRIMARY KEY, group_id integer, supervisor_id integer, start_date date,
                                               end_date date, assigned_by integer, created_at timestamp);
    CREATE TABLE operator_schedule_status_periods (id serial PRIMARY KEY, operator_id integer, status_code text, start_date date,
                                                   end_date date, dismissal_reason text, is_blacklist boolean, comment text);
    ALTER TABLE daily_hours ADD COLUMN group_id integer, ADD COLUMN training_time double precision DEFAULT 0,
        ADD COLUMN talk_time double precision DEFAULT 0, ADD COLUMN break_time double precision DEFAULT 0,
        ADD COLUMN calls integer DEFAULT 0, ADD COLUMN fine_amount numeric DEFAULT 0;
    CREATE TABLE work_hours (id serial PRIMARY KEY, operator_id integer NOT NULL, month varchar(7) NOT NULL, rate numeric,
                             group_id integer, UNIQUE (operator_id, month));
    INSERT INTO users (id, name, role, department_id) VALUES
        (60, 'Супервайзер Продаж', 'sv', 367), (61, 'Супервайзер Поддержки', 'sv', 1), (62, 'Кадровик Кадров', 'hr_manager', 1499),
        (63, 'Глава Двух', 'admin', 367);
    UPDATE departments SET code = 'front_office' WHERE id = 1499;
    INSERT INTO departments (id, code, name, head_user_id) VALUES (901, 'oak', 'Отдел А', 63), (902, 'ozp', 'Отдел Б', 63);
    INSERT INTO directions (id, name, department_id, calculation_model_code) VALUES
        (10, 'Основа ОП', 367, 'operator'), (12, 'Поток ОП', 367, 'operator'), (11, 'Линия поддержки', 1, 'operator');
    INSERT INTO groups (id, name, department_id, direction_id) VALUES (100, 'Продажи 1', 367, 10), (101, 'Поддержка 1', 1, 11);
    INSERT INTO group_supervisor_memberships (group_id, supervisor_id, start_date) VALUES (100, 60, '2026-01-01'), (101, 61, '2026-01-01');
'''

# Выражения класса Database, которыми пользуются методы, — из настоящего файла, в порядке объявления.
_CLASS_CONSTANTS = ('_OPERATOR_PROFILE_FIELDS', '_HR_PROFILE_FIELDS', '_HEADED_DEPARTMENTS_ORDER_SQL', '_GROUP_EFFECTIVE_DIRECTION_SQL',
                    '_GROUP_SELECT', '_DAILY_HOURS_NON_EMPTY')


def _database_constants():
    tree = source_cache.tree(source_cache.database_flat_path())
    database = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'Database')
    found = {}
    for node in database.body:
        if isinstance(node, ast.Assign) and any(getattr(target, 'id', None) in _CLASS_CONSTANTS for target in node.targets):
            exec(compile(ast.Module(body=[node], type_ignores=[]), 'database.py', 'exec'), found)
    return {name: found[name] for name in _CLASS_CONSTANTS}


class Portal(DepartmentsMixin, GroupsMixin, SupervisorsMixin, UsersMixin, WorkHoursMixin):
    """Настоящие методы Database на соединениях схемы теста; «сейчас» — часы теста."""

    def __init__(self, base, clock):
        self._base, self._clock = base, clock

    def _get_cursor(self, cursor_factory=None):
        return self._base._get_cursor()

    def _almaty_now(self):
        return self._clock().replace(tzinfo=ZoneInfo('Asia/Almaty'))


@pytest.fixture
def office(world):
    """Воронка с учётками поверх настоящего Database: отделы продаж и поддержки, у каждого своя группа, СВ и направление."""
    for name, value in _database_constants().items():
        setattr(Portal, name, value)
    with world['db']._get_cursor() as cur:
        cur.execute(PORTAL_DDL)
        world['support_vacancy'] = queries.create_vacancy(cur, 'Оператор поддержки', SUPPORT, False, SUPER, datetime(2026, 10, 15, 12, 0))
    world['portal'] = Portal(world['db'], world['clock'])
    world['service']._accounts = world['accounts'] = accounts.TraineeAccounts(world['portal'])
    return world


# ─── Люди ─────────────────────────────────────────────────────────────────────

def invited(office, phone, name, *, vacancy_id=None, **extra):
    """Карточка, приглашённая в группу обучения отдела продаж, со стажёрской учёткой."""
    card = ready_for_training(office, REC1, phone, vacancy_id=vacancy_id or office['vacancy_id'], **extra)
    card = office['service'].move(ctx_of(office, REC1), card['id'], 'invited_training', trainee(office['group_id'], name))
    return card


def studying(office, phone, name, day='2026-10-20', **extra):
    card = invited(office, phone, name, **extra)
    return office['service'].move(ctx_of(office, TRAINER), card['id'], 'on_training', {'training_started_at': day})


def passed(office, phone, name, day=date(2026, 10, 23), **extra):
    """Тренер отметил «Сдал аттестацию» в карточке — обучение закончено, аккаунта ещё нет."""
    card = studying(office, phone, name, **extra)
    card = office['service'].card_attestation(ctx_of(office, TRAINER), card['id'], {'result': 'passed'})
    with office['db']._get_cursor() as cur:
        queries.update_card(cur, card['id'], attestation_at=datetime(day.year, day.month, day.day, 18, 0))
    return card


def on_line(office, phone, name, day='2026-10-23', **extra):
    """Остался от прежнего порядка: на линии, учётка операторская, но без группы и супервайзера."""
    return old_line(office, studying(office, phone, name, **extra), date.fromisoformat(day))


def rows(office, sql, *params):
    with office['db']._get_cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall() if cur.description else None


def account(office, user_id, *fields):
    fields = fields or ('role', 'status', 'name', 'department_id')
    return rows(office, 'SELECT %s FROM users WHERE id = %%s' % ', '.join(fields), user_id)[0]


def history(office, user_id, since=0):
    return rows(office, 'SELECT field_changed, old_value, new_value, changed_by FROM user_history WHERE user_id = %s AND id > %s ORDER BY id',
                user_id, since)


def last_history(office):
    return rows(office, 'SELECT COALESCE(max(id), 0) FROM user_history')[0][0]


def card_now(office, card_id):
    with office['db']._get_cursor() as cur:
        return queries.get_card(cur, card_id)


def stages(office, card_id):
    return [row[0] for row in rows(office, 'SELECT stage FROM hiring_card_stages WHERE card_id = %s ORDER BY id', card_id)]


def notes(office, card_id, result=rules.TOUCH_ACCOUNT):
    with office['db']._get_cursor() as cur:
        return [touch['body'] for touch in queries.card_touches(cur, card_id) if touch['result'] == result]


def waiting(office, departments=None):
    with office['db']._get_cursor() as cur:
        return trainees.pending(cur, departments)


def promote(office, user_id, **fields):
    """Оформление из отдела продаж: то, что add_user передаёт после проверок формы."""
    values = dict(name=account(office, user_id, 'name')[0], department_id=SALES, group_id=SALES_GROUP, changed_by=SV_SALES,
                  hire_date='2026-10-23', rate=1.0, direction_id=SALES_LINE, sync_direction=False)
    values.update(fields)
    return office['portal'].promote_trainee_to_operator(user_id, **values)


# ─── Кто в окне ───────────────────────────────────────────────────────────────

def test_who_waits_and_whose_trainee(office):
    """В окне — стажёры отдела и те, кого по прежнему порядку вывели на линию, а СВ не оформил («Без направления» на
    скриншоте владельца). Пришёл по поддержке, а учится в группе продаж — виден обоим отделам; выбрали вакансию осознанно —
    только её отделу. Оформленных, уволенных и тех, кто стажёром не был, здесь нет."""
    service, trainer = office['service'], ctx_of(office, TRAINER)
    first = invited(office, '8 705 555 92 01', 'Ахметова Асель')
    second = studying(office, '8 705 555 92 02', 'Беков Бауыржан', vacancy_id=office['support_vacancy'])
    third = on_line(office, '8 705 555 92 03', 'Ваисов Вадим')
    ready = on_line(office, '8 705 555 92 04', 'Готовый Глеб')
    promote(office, ready['employee_user_id'])
    gone = invited(office, '8 705 555 92 05', 'Дулатов Данияр')
    office['accounts'].close(gone['employee_user_id'], TRAINER)
    rows(office, "INSERT INTO users (id, name, role, department_id, login) VALUES (700, 'Есенова Елена', 'trainee', 367, 'trainee_byhand')")
    ids = {'passed': third['employee_user_id'], 'training': second['employee_user_id'], 'invited': first['employee_user_id'], 'other': 700}

    found = waiting(office)
    assert [(trainees.section(row), row['id']) for row in found] == list(ids.items())
    assert [row['id'] for row in waiting(office, [SALES])] == list(ids.values())
    assert [row['id'] for row in waiting(office, [SUPPORT])] == [ids['training']]
    assert [row['id'] for row in waiting(office, [SUPPORT, SALES])] == list(ids.values())
    assert waiting(office, [HR]) == [] and waiting(office, []) == []
    with office['db']._get_cursor() as cur:
        assert trainees.pending_one(cur, third['employee_user_id'])['card_id'] == third['id']
        for nobody in (ready['employee_user_id'], gone['employee_user_id'], STRANGER, SV_SALES, 987654):
            assert trainees.pending_one(cur, nobody) is None, nobody
    both = next(row for row in found if row['id'] == ids['training'])
    assert (trainees.home_departments(both), trainees.hire_department(both)) == ({SALES, SUPPORT}, SALES)

    # Тренер сменил вакансию на отдел, куда человек устроился, — и обратно: теперь решает она, а не группа обучения.
    service.change_vacancy(trainer, second['id'], {'vacancy_id': office['vacancy_id']})
    assert waiting(office, [SUPPORT]) == [] and ids['training'] in [row['id'] for row in waiting(office, [SALES])]
    service.change_vacancy(trainer, second['id'], {'vacancy_id': office['support_vacancy']})
    assert [row['id'] for row in waiting(office, [SUPPORT])] == [ids['training']]
    assert ids['training'] not in [row['id'] for row in waiting(office, [SALES])]
    row = next(row for row in waiting(office) if row['id'] == ids['training'])
    assert (trainees.home_departments(row), trainees.hire_department(row)) == ({SUPPORT}, SUPPORT)


def test_order_inside_sections(office):
    """Сдавшие аттестацию — кто ждёт аккаунта дольше, выше, и оставшиеся от прежнего порядка — среди них; потом те, кто
    учится, — по ФИО: «не сдал» вверх не поднимает."""
    late = passed(office, '8 705 555 92 11', 'Абаев Адиль', day=date(2026, 10, 25))
    early = passed(office, '8 705 555 92 12', 'Яковлева Яна', day=date(2026, 10, 22))
    old = on_line(office, '8 705 555 92 15', 'Мусин Марат', day='2026-10-23')
    plain = studying(office, '8 705 555 92 13', 'Баев Болат')
    failed = studying(office, '8 705 555 92 14', 'Акимов Аким')
    office['service'].card_attestation(ctx_of(office, TRAINER), failed['id'], {'result': 'failed'})
    assert [(row['name'], trainees.section(row)) for row in waiting(office)] == [
        ('Яковлева Яна', 'passed'), ('Мусин Марат', 'passed'), ('Абаев Адиль', 'passed'), ('Акимов Аким', 'training'), ('Баев Болат', 'training')]
    assert {late['id'], early['id'], old['id'], plain['id'], failed['id']} == {row['card_id'] for row in waiting(office)}


def test_operator_without_group_leaves_the_window_once_settled(office):
    """IT и аналитика: группа там необязательна. Оформленный без группы из окна уходит — по строке истории, а не по группе;
    супервайзер тогда — из формы."""
    card = on_line(office, '8 705 555 92 21', 'Ермеков Ермек')
    user_id = card['employee_user_id']
    assert [row['id'] for row in waiting(office)] == [user_id]
    promote(office, user_id, group_id=None, supervisor_id=None, direction_id=None)
    assert account(office, user_id, 'role', 'supervisor_id', 'direction_id') == ('operator', None, None)
    assert waiting(office) == []
    other = studying(office, '8 705 555 92 22', 'Ералиев Ерасыл')['employee_user_id']
    promote(office, other, group_id=None, supervisor_id=SV_SALES, direction_id=None)
    assert account(office, other, 'role', 'supervisor_id') == ('operator', SV_SALES) and waiting(office) == []


def test_settled_past_the_window_is_not_offered_again(office):
    """СВ оформил человека мимо окна — группой в «Группах» или супервайзером в карточке: предлагать его снова незачем, даже
    если из группы он уже вышел."""
    by_group = on_line(office, '8 705 555 92 23', 'Жолдасов Жан')['employee_user_id']
    by_supervisor = on_line(office, '8 705 555 92 24', 'Зейнулла Зере')['employee_user_id']
    left = on_line(office, '8 705 555 92 25', 'Ибраев Ильяс')['employee_user_id']
    rows(office, "INSERT INTO group_operator_memberships (group_id, operator_id, start_date, end_date) VALUES (100, %s, '2026-10-23', '2026-10-24')", by_group)
    rows(office, 'UPDATE users SET supervisor_id = 60 WHERE id = %s', by_supervisor)
    assert [row['id'] for row in waiting(office)] == [left]


def test_dropped_from_the_line_is_not_offered(office):
    """Отсев с линии закрывает карточку, а операторскую учётку оставляет «Учёту сотрудников»: предлагать СВ ушедшего нельзя.
    Вернули кандидата в работу и на линию — снова ждёт оформления."""
    service, lead = office['service'], ctx_of(office, LEAD_GRANT)
    card = on_line(office, '8 705 555 92 28', 'Латыпов Линар')
    with office['db']._get_cursor() as cur:
        reason = next(row['id'] for row in queries.list_reasons(cur) if row['kind'] == 'drop_self' and not row['requires_comment'])
    service.move(lead, card['id'], 'dropped', {'initiator': 'self', 'reason_id': reason, 'day': 2})
    assert account(office, card['employee_user_id'], 'role', 'status') == ('operator', 'working') and waiting(office) == []
    with office['db']._get_cursor() as cur:
        queries.update_card(cur, card['id'], stage='on_line', is_closed=False)
    assert [row['card_id'] for row in waiting(office)] == [card['id']]
    # Отказ закрыл стажёру вход. Кадровик открыл его снова — значит, человек вернулся: он в окне и с закрытой карточкой.
    back = invited(office, '8 705 555 92 29', 'Маулен Мади')
    with office['db']._get_cursor() as cur:
        reason = next(row['id'] for row in queries.list_reasons(cur) if row['kind'] == 'refusal_candidate' and not row['requires_comment'])
    service.move(ctx_of(office, REC1), back['id'], 'refused', {'initiator': 'candidate', 'reason_id': reason})
    assert [row['card_id'] for row in waiting(office)] == [card['id']]
    rows(office, "UPDATE users SET status = 'working' WHERE id = %s", back['employee_user_id'])
    assert [(row['card_id'], trainees.section(row)) for row in waiting(office)] == [(card['id'], 'passed'), (back['id'], 'other')]


def test_the_open_card_wins_over_a_closed_one(office):
    """К учётке прикреплены две карточки: позже закрытый дубль окно не путает — данные и этап берутся из открытой."""
    card = studying(office, '8 705 555 92 26', 'Кенесов Куат')
    twin = ready_for_training(office, REC1, '8 705 555 92 27')
    with office['db']._get_cursor() as cur:
        queries.update_card(cur, twin['id'], employee_user_id=card['employee_user_id'], is_closed=True, stage='refused')
        assert twin['id'] > card['id'] and queries.card_of_trainee(cur, card['employee_user_id']) == card['id']
    row, = waiting(office)
    assert (row['card_id'], trainees.section(row)) == (card['id'], 'training')
    with office['db']._get_cursor() as cur:                                    # и «Отработал 7 дней» без десятой смены — тоже закрытая
        queries.update_card(cur, twin['id'], stage='hired')
        assert queries.card_of_trainee(cur, card['employee_user_id']) == card['id']


def test_same_person_is_found_by_phone_or_recent_namesake(office):
    """Учётка, которую СВ уже завёл руками: тот же телефон — точно он; те же фамилия и имя — только новая учётка, не
    прикреплённая к другой карточке. Давний тёзка, уволенный и сам стажёр на линии — не он."""
    by_phone = studying(office, '8 705 555 92 31', 'Жанабаев Жандос')
    by_name = studying(office, '8 705 555 92 32', 'Алёшина Зоя')
    nobody = studying(office, '8 705 555 92 33', 'Исаев Ислам')
    busy = studying(office, '8 705 555 92 34', 'Каримов Канат')
    on_line(office, '8 705 555 92 35', 'Исаев Ислам Маратович', day='2026-10-22')
    rows(office, """INSERT INTO users (id, name, role, status, department_id, login, phone, hire_date) VALUES
        (801, 'Жанабаев Ж.', 'operator', 'working', 367, 'user_801', '+77055559231', '2026-10-22'),
        (802, 'Жанабаев Жандос Нурланович', 'operator', 'working', 367, 'user_802', NULL, '2026-10-24'),
        (803, 'Зоя Алешина', 'operator', 'working', 367, 'user_803', NULL, '2026-10-13'),
        (804, 'Исаев Ислам', 'operator', 'working', 367, 'user_804', NULL, '2026-10-12'),
        (805, 'Исаев Ислам Старый', 'operator', 'fired', 367, 'user_805', '+77055559233', '2026-10-22'),
        (806, 'Каримов Канат Второй', 'operator', 'working', 367, 'user_806', NULL, '2026-10-22')""")
    rows(office, 'INSERT INTO group_operator_memberships (group_id, operator_id, start_date) VALUES (100, 803, %s)', date(2026, 10, 13))
    foreign = invited(office, '8 705 555 92 36', 'Чужой Чингиз')
    with office['db']._get_cursor() as cur:
        queries.update_card(cur, foreign['id'], employee_user_id=806)
        found = trainees.find_same(cur, trainees.pending(cur))
    assert {key: (row['id'], row['by']) for key, row in found.items()} == {
        by_phone['employee_user_id']: (801, 'phone'), by_name['employee_user_id']: (803, 'name')}
    assert nobody['employee_user_id'] not in found and busy['employee_user_id'] not in found
    assert found[by_name['employee_user_id']] == {'id': 803, 'name': 'Зоя Алешина', 'login': 'user_803', 'group_name': 'Продажи 1',
                                                  'department_id': None, 'hire_date': date(2026, 10, 13), 'by': 'name'} | {'department_id': 367}
    with office['db']._get_cursor() as cur:
        assert trainees.find_same(cur, []) == {}


# ─── Учётка ───────────────────────────────────────────────────────────────────

def test_promotion_keeps_the_account_and_writes_only_changes(office):
    """Учётка та же: id, логин и пароль прежние. Роль, данные формы, группа с даты найма — а с ней супервайзер — одной
    транзакцией; в истории — только то, что изменилось. Дни, отработанные до оформления, попадают в группу."""
    office['clock'].now = datetime(2026, 11, 3, 12, 0)
    card = on_line(office, '8 705 555 92 41', 'Лебедев Лев', day='2026-10-23')
    user_id = card['employee_user_id']
    before = account(office, user_id, 'login', 'password_hash')
    rows(office, """INSERT INTO daily_hours (operator_id, day, work_time) VALUES (%s, '2026-10-23', 8), (%s, '2026-10-24', 9)""", user_id, user_id)
    rows(office, "INSERT INTO work_hours (operator_id, month) VALUES (%s, '2026-10')", user_id)
    since = last_history(office)
    result = promote(office, user_id, name='Лебедев Лев Петрович', rate=0.75, phone='+77055559241', sip_number='6001', city='Алматы',
                     birth_date='2001-03-12', has_driver_license=False, email=None, study_specialty='Право')
    assert result == {'login': before[0], 'was_trainee': False}              # на линию его уже вывел тренер
    assert account(office, user_id, 'login', 'password_hash') == before
    assert account(office, user_id, 'role', 'status', 'name', 'department_id', 'supervisor_id', 'direction_id', 'hire_date', 'sip_number') == (
        'operator', 'working', 'Лебедев Лев Петрович', SALES, SV_SALES, SALES_LINE, date(2026, 10, 23), '6001')
    # Телефон поставила воронка вместе с ролью, дата рождения и права не менялись, специальность без места учёбы не хранится.
    changed = {row[0]: row[1:] for row in history(office, user_id, since)}
    assert changed == {
        'name': ('Лебедев Лев', 'Лебедев Лев Петрович', SV_SALES), 'hire_date': ('2026-10-20', '2026-10-23', SV_SALES),
        'rate': ('1.0', '0.75', SV_SALES), 'direction_id': (None, str(SALES_LINE), SV_SALES), 'sip_number': (None, '6001', SV_SALES),
        'city': (None, 'Алматы', SV_SALES), 'trainee_account': ('стажёр', 'оператор', SV_SALES)}
    assert rows(office, 'SELECT group_id, start_date, end_date, assigned_by FROM group_operator_memberships WHERE operator_id = %s', user_id) == [
        (SALES_GROUP, date(2026, 10, 23), None, SV_SALES)]
    assert rows(office, 'SELECT rate, sip_number, supervisor_id, direction_id FROM operator_profiles WHERE user_id = %s', user_id)[0][1:] == (
        '6001', SV_SALES, SALES_LINE)
    assert rows(office, 'SELECT phone, city, study_specialty FROM user_hr_profiles WHERE user_id = %s', user_id) == [('+77055559241', 'Алматы', None)]
    assert rows(office, 'SELECT DISTINCT group_id FROM daily_hours WHERE operator_id = %s', user_id) == [(SALES_GROUP,)]
    # Ставка стажёрской учётки стояла по умолчанию: октябрь на ней не замерзает, он считается по выбранной.
    assert [(month, rate if rate is None else float(rate)) for month, rate in
            rows(office, 'SELECT month, rate FROM work_hours WHERE operator_id = %s ORDER BY month', user_id)] == [('2026-10', None), ('2026-11', 0.75)]
    with office['db']._get_cursor() as cur:
        rates = office['portal']._operator_month_rates_tx(cur, [user_id], ['2026-10', '2026-11'])
    assert rates == {(user_id, '2026-10'): 0.75, (user_id, '2026-11'): 0.75}


def test_promotion_of_a_trainee_takes_direction_and_department_from_the_group(office):
    """Стажёр, которого тренер ещё не вывел на линию; направление не выбрали — его даёт группа. Учётка была в другом
    отделе — переезжает."""
    card = studying(office, '8 705 555 92 42', 'Мусин Марат', vacancy_id=office['support_vacancy'])
    user_id = card['employee_user_id']
    assert account(office, user_id, 'role', 'department_id') == ('trainee', SUPPORT)
    since = last_history(office)
    assert promote(office, user_id, direction_id=None, sync_direction=True)['was_trainee'] is True
    assert account(office, user_id, 'role', 'department_id', 'supervisor_id', 'direction_id') == ('operator', SALES, SV_SALES, SALES_LINE)
    assert [row[0] for row in history(office, user_id, since)] == ['role', 'department_id', 'hire_date', 'direction_id', 'trainee_account']


def test_promotion_refuses_and_leaves_everything_as_it_was(office):
    """Закрытую, уже оформленную и чужую роль не трогаем; ФИО занято оператором — отказ, и учётка остаётся стажёрской."""
    portal = office['portal']
    card = studying(office, '8 705 555 92 43', 'Нуров Нурлан')
    user_id = card['employee_user_id']
    rows(office, "INSERT INTO users (id, name, role, department_id, login) VALUES (810, 'Нуров Нурлан', 'operator', 367, 'user_810')")
    since = last_history(office)
    with pytest.raises(ValueError, match=portal.TRAINEE_NAME_TAKEN):
        promote(office, user_id)
    assert account(office, user_id, 'role', 'supervisor_id') == ('trainee', None) and history(office, user_id, since) == []
    assert rows(office, 'SELECT count(*) FROM group_operator_memberships WHERE operator_id = %s', user_id) == [(0,)]
    promote(office, user_id, name='Нуров Нурлан Ерланович')                    # дополнили ФИО — оформился
    with pytest.raises(ValueError, match=portal.TRAINEE_ALREADY_SET_UP):
        promote(office, user_id)
    for other in (SV_SALES, TRAINER):
        with pytest.raises(ValueError, match=portal.TRAINEE_ALREADY_SET_UP):
            promote(office, other)
    closed = invited(office, '8 705 555 92 44', 'Оразов Олжас')['employee_user_id']
    office['accounts'].close(closed, TRAINER)
    with pytest.raises(ValueError, match=portal.TRAINEE_GONE):
        promote(office, closed)
    with pytest.raises(ValueError, match=portal.TRAINEE_GONE):
        portal.promote_trainee_to_operator(987654, name='Никто')
    with pytest.raises(TypeError, match='незнакомые поля status'):
        promote(office, closed, status='working')


# ─── Карточка кандидата ───────────────────────────────────────────────────────

def test_card_goes_to_the_line_with_the_account(office):
    """СВ оформил сдавшего аттестацию — карточка «Вышел на линию» с датой найма, мотивация ждёт смен; приглашённый,
    которого тренер не отметил, проходит и «Вышел на обучение». Вакансия была другого отдела — становится вакансией группы
    обучения."""
    service = office['service']
    card = passed(office, '8 705 555 92 51', 'Петров Павел', vacancy_id=office['support_vacancy'])
    settled = service.trainee_settled(card['employee_user_id'], line_date=date(2026, 10, 24), department_id=SALES, by=SV_SALES,
                                      by_name='Супервайзер Продаж', group_name='Продажи 1')
    assert settled == {'card_id': card['id'], 'moved': True}
    now = card_now(office, card['id'])
    assert (now['stage'], now['line_started_at'], now['vacancy_id'], now['is_closed']) == ('on_line', date(2026, 10, 24), office['vacancy_id'], False)
    assert notes(office, card['id'])[-1] == 'Оформлен оператором, группа «Продажи 1»'
    assert notes(office, card['id'], rules.TOUCH_VACANCY) == ['Вакансия: «Оператор поддержки» → «Оператор продаж», отдел — «Отдел продаж»']
    assert rows(office, 'SELECT status FROM hiring_motivation WHERE card_id = %s', card['id']) == [('pending',)]
    assert rows(office, "SELECT by_user_id FROM hiring_card_stages WHERE card_id = %s AND stage = 'on_line'", card['id']) == [(SV_SALES,)]

    fresh = invited(office, '8 705 555 92 52', 'Рахимов Рустам')
    service.trainee_settled(fresh['employee_user_id'], line_date=date(2026, 10, 19), department_id=SALES, by=SV_SALES, by_name='СВ')
    now = card_now(office, fresh['id'])
    assert stages(office, fresh['id'])[-3:] == ['invited_training', 'on_training', 'on_line']
    assert (now['training_started_at'], now['line_started_at']) == (date(2026, 10, 19), date(2026, 10, 19))   # обучение не позже линии
    assert notes(office, fresh['id'])[-1] == 'Оформлен оператором'

    # Вакансий у отдела две — решает та, по которой учится его группа.
    with office['db']._get_cursor() as cur:
        senior = queries.create_vacancy(cur, 'Старший продавец', SALES, False, SUPER, datetime(2026, 10, 15, 12, 0))
    third = studying(office, '8 705 555 92 54', 'Сулейменов Серик', vacancy_id=office['support_vacancy'])
    service.trainee_settled(third['employee_user_id'], line_date=date(2026, 10, 24), department_id=SALES, by=SV_SALES, by_name='СВ')
    assert card_now(office, third['id'])['vacancy_id'] == office['vacancy_id']
    # Своя вакансия этого же отдела остаётся, хотя группа учится по другой.
    own = studying(office, '8 705 555 92 55', 'Турсынов Талгат', vacancy_id=senior)
    service.trainee_settled(own['employee_user_id'], line_date=date(2026, 10, 24), department_id=SALES, by=SV_SALES, by_name='СВ')
    assert card_now(office, own['id'])['vacancy_id'] == senior and notes(office, own['id'], rules.TOUCH_VACANCY) == []


def test_card_already_on_the_line_keeps_its_day(office):
    """По прежнему порядку на линию уже вывели: этап и дата прежние, в ленте — кто оформил. Вакансию меняем только на
    единственную или вакансию группы: выбирать не из чего — остаётся своя. Карточки нет — нечего и двигать."""
    service = office['service']
    card = on_line(office, '8 705 555 92 53', 'Сабитов Санжар', day='2026-10-22')
    before = stages(office, card['id'])
    settled = service.trainee_settled(card['employee_user_id'], line_date=date(2026, 10, 25), department_id=SUPPORT, by=SV_SUPPORT, by_name='СВ')
    assert settled == {'card_id': card['id'], 'moved': False}
    now = card_now(office, card['id'])
    assert (now['line_started_at'], now['vacancy_id']) == (date(2026, 10, 22), office['support_vacancy'])      # одна вакансия отдела
    assert stages(office, card['id']) == before
    with office['db']._get_cursor() as cur:
        queries.create_vacancy(cur, 'Вторая вакансия продаж', SALES, False, SUPER, datetime(2026, 10, 15, 12, 0))
        queries.update_card(cur, card['id'], group_id=None)
    service.trainee_settled(card['employee_user_id'], line_date=date(2026, 10, 25), department_id=SALES, by=SV_SALES, by_name='СВ')
    assert card_now(office, card['id'])['vacancy_id'] == office['support_vacancy']                          # их две, группы нет
    service.trainee_settled(card['employee_user_id'], line_date=date(2026, 10, 25), department_id=None, by=SV_SALES, by_name='СВ')
    assert card_now(office, card['id'])['vacancy_id'] == office['support_vacancy']
    assert service.trainee_settled(STRANGER, line_date=date(2026, 10, 25), department_id=SALES, by=SV_SALES, by_name='СВ') is None


def test_it_is_him_moves_the_card_and_closes_the_spare_account(office):
    """«Это он»: карточка переходит на учётку, под которой человек уже работает, — смены считаются по ней; лишняя
    закрывается, входы гаснут. Лишняя уже была операторской — закрывается стажёрской и без телефона, не увольнением
    оператора. Сотрудника с группой эта дорога не закрывает никогда."""
    service = office['service']
    office['clock'].now = datetime(2026, 10, 27, 12, 0)
    card = studying(office, '8 705 555 92 61', 'Тулеев Тимур')
    spare = card['employee_user_id']
    rows(office, """INSERT INTO users (id, name, role, department_id, login, phone, hire_date) VALUES
        (820, 'Тулеев Тимур', 'operator', 367, 'user_820', '+77055559261', '2026-10-22'),
        (821, 'Умаров Улан', 'operator', 367, 'user_821', NULL, '2026-10-22')""")
    rows(office, "INSERT INTO daily_hours (operator_id, day, work_time) VALUES (820, '2026-10-22', 8), (820, '2026-10-23', 8), (821, '2026-10-25', 8)")
    rows(office, "INSERT INTO user_sessions (session_id, user_id) VALUES ('s1', %s)", spare)
    service.trainee_settled(spare, line_date=date(2026, 10, 22), department_id=SALES, by=SV_SALES, by_name='СВ',
                            employee={'id': 820, 'login': 'user_820'}, group_name='Продажи 1')
    now = card_now(office, card['id'])
    assert (now['employee_user_id'], now['stage'], now['shifts_done']) == (820, 'on_line', 2)
    assert notes(office, card['id'])[-1] == 'Уже работает под учёткой user_820, группа «Продажи 1» — смены считаются по ней, стажёрская закрыта'
    assert account(office, spare, 'role', 'status') == ('trainee', 'fired')
    assert rows(office, 'SELECT revoked_at IS NOT NULL FROM user_sessions WHERE user_id = %s', spare) == [(True,)]

    late = on_line(office, '8 705 555 92 62', 'Умаров Улан Ерикович', day='2026-10-24')
    spare = late['employee_user_id']
    assert account(office, spare, 'role', 'phone')[0] == 'operator' and account(office, spare, 'phone')[0]
    since = last_history(office)
    service.trainee_settled(spare, line_date=date(2026, 10, 22), department_id=SALES, by=SV_SALES, by_name='СВ', employee={'id': 821, 'login': 'user_821'})
    now = card_now(office, late['id'])
    assert (now['employee_user_id'], now['line_started_at'], now['shifts_done']) == (821, date(2026, 10, 24), 1)
    assert account(office, spare, 'role', 'status', 'phone') == ('trainee', 'fired', None)
    assert [row[:3] for row in history(office, spare, since)][0] == ('role', 'operator', 'trainee')

    promoted = on_line(office, '8 705 555 92 63', 'Фомин Фёдор')['employee_user_id']
    promote(office, promoted)
    before, since = account(office, promoted, 'role', 'status', 'phone'), last_history(office)
    assert before[:2] == ('operator', 'working') and before[2]
    assert office['accounts'].retire(promoted, SV_SALES) is False
    assert account(office, promoted, 'role', 'status', 'phone') == before and history(office, promoted, since) == []
    assert office['accounts'].retire(987654, SV_SALES) is False


def test_it_is_him_after_seven_shifts(office):
    """«Отработал 7 дней» карточку закрывает, а до десятой смены её ещё ведут: «Это он» переводит на новую учётку и её."""
    office['clock'].now = datetime(2026, 11, 5, 12, 0)
    card = on_line(office, '8 705 555 92 64', 'Хасанов Хасан', day='2026-10-22', vacancy_id=office['support_vacancy'])
    with office['db']._get_cursor() as cur:
        queries.update_card(cur, card['id'], stage='hired', is_closed=True)
    rows(office, "INSERT INTO users (id, name, role, department_id, login, hire_date) VALUES (830, 'Хасанов Хасан', 'trainer', 367, 'user_830', '2026-10-22')")
    rows(office, """INSERT INTO daily_hours (operator_id, day, work_time)
                    SELECT 830, day::date, 8 FROM generate_series('2026-10-22'::date, '2026-10-31'::date, '1 day') day""")
    settled = office['service'].trainee_settled(card['employee_user_id'], line_date=date(2026, 10, 22), department_id=SALES, by=SV_SALES,
                                                by_name='СВ', employee={'id': 830, 'login': 'user_830'})
    now = card_now(office, card['id'])
    assert settled == {'card_id': card['id'], 'moved': False}
    assert (now['employee_user_id'], now['stage'], now['shifts_done'], bool(now['hired10_at'])) == (830, 'hired', 10, True)
    assert now['vacancy_id'] == office['support_vacancy']                  # найм засчитан по своей вакансии — её уже не меняем
    # Десять смен засчитаны — карточка с этой учёткой больше не связана ничем, что можно двигать.
    with office['db']._get_cursor() as cur:
        assert queries.card_of_trainee(cur, 830) is None


# ─── Ручки окна ───────────────────────────────────────────────────────────────

class Window:
    """Настоящий blueprint «Учёта сотрудников» со входом под нужным человеком."""

    def __init__(self, office):
        from flask import Flask
        from tests.test_employees_page_postgres import BACK_OFFICE, PROXY_LABELS, _monolith_namespace
        self.office, self.user_id = office, None
        helpers = _monolith_namespace()
        helpers['_headed_department_id'] = lambda user_id: min(self._headed(user_id), default=None)
        app = Flask(__name__)
        app.register_blueprint(build_employees_blueprint(
            db=office['portal'], require_api_key=lambda f: f, get_authenticated_requester=self._requester,
            normalize_role=helpers['_normalize_user_role'], is_admin_role=helpers['_is_admin_role'],
            is_super_admin_role=helpers['_is_super_admin_role'], is_global_admin_requester=helpers['_is_global_admin_requester'],
            headed_department_ids=self._headed, department_scope_id_for_requester=office['portal'].get_user_department_id,
            has_full_employee_accounting=lambda user_id: user_id == HR_STAFF, build_avatar_signed_url=lambda *_: None,
            back_office_roles=BACK_OFFICE, proxy_status_labels=PROXY_LABELS, hiring_service=lambda: office['service']))
        self.client = app.test_client()

    def _headed(self, user_id):
        return frozenset(row[0] for row in rows(self.office, 'SELECT id FROM departments WHERE head_user_id = %s', user_id))

    def _requester(self):
        if self.user_id is None:
            return None, None, ('Unauthorized', 401)
        role, name = account(self.office, self.user_id, 'role', 'name')
        return self.user_id, (self.user_id, None, name, role, None), None

    def open(self, user_id, department_id=None):
        self.user_id = user_id
        response = self.client.get('/api/admin/employees/trainees' + ('?department_id=%s' % department_id if department_id else ''))
        return response.status_code, response.get_json()

    def same(self, user_id, trainee_id, employee_id):
        self.user_id = user_id
        response = self.client.post('/api/admin/employees/trainees/%s/same' % trainee_id, json={'employee_id': employee_id})
        return response.status_code, response.get_json()


def test_window_shows_each_his_own_trainees(office):
    """СВ и глава видят стажёров своего отдела, глава нескольких — всех своих, админ и кадровик — выбранного отдела или
    всей компании. Оператору и тренеру окно закрыто."""
    sales = studying(office, '8 705 555 92 71', 'Цой Цезарь')['employee_user_id']
    both = studying(office, '8 705 555 92 72', 'Чернов Чингис', vacancy_id=office['support_vacancy'])['employee_user_id']
    rows(office, """INSERT INTO users (id, name, role, department_id, login) VALUES (840, 'Шарипов Шамиль', 'trainee', 901, 'trainee_840'),
                    (841, 'Щукина Щедра', 'trainee', 902, 'trainee_841')""")
    window = Window(office)

    def ids(user_id, department_id=None):
        status, body = window.open(user_id, department_id)
        assert status == 200, body
        return {item['id'] for item in body['items']}

    everyone = {sales, both, 840, 841}
    assert ids(SV_SALES) == ids(OP_HEAD) == {sales, both}
    assert ids(SV_SUPPORT) == {both} and ids(SV_SUPPORT, SALES) == {both}          # чужой отдел СВ не откроет
    assert ids(HEAD_OF_TWO) == {840, 841} and ids(HEAD_OF_TWO, 902) == {841} and ids(HEAD_OF_TWO, SALES) == {840, 841}
    assert ids(SUPER) == ids(HR_STAFF) == everyone
    assert ids(SUPER, SUPPORT) == ids(HR_STAFF, SUPPORT) == {both}
    assert ids(SUPER, 'x') == everyone
    for closed in (STRANGER, TRAINER):
        assert window.open(closed)[0] == 403
    assert window.open(None)[0] == 401


def test_window_row_prefills_the_form(office):
    """Строка окна — что о стажёре знает тренер, и черновик формы: ФИО, дата рождения, телефон и город карточки, день
    выхода на линию датой найма. Отдел: у СВ — его, у админа без выбранного отдела — где учат, у главы двух — его же."""
    office['clock'].now = datetime(2026, 10, 21, 12, 0)
    card = studying(office, '8 705 555 92 73', 'Эм Эмиль', vacancy_id=office['support_vacancy'], city='Алматы')
    service, trainer = office['service'], ctx_of(office, TRAINER)
    service.mark_attendance(trainer, office['group_id'], {'card_id': card['id'], 'day': '2026-10-20', 'present': True})
    window = Window(office)
    item = window.open(SV_SALES)[1]['items'][0]
    draft = item.pop('draft')
    assert item == {
        'id': card['employee_user_id'], 'name': 'Эм Эмиль', 'login': account(office, card['employee_user_id'], 'login')[0],
        'section': 'training', 'stage': 'on_training', 'department_name': 'СЗоВ', 'vacancy_name': 'Оператор поддержки', 'other_vacancy': True,
        'training_group': 'Группа 1', 'trainer_name': 'Тренер Групп', 'training_day': '2026-10-20', 'line_started_at': None,
        'days_present': 1, 'attestation': None, 'passed_day': None, 'same': None}
    today = datetime.now(ZoneInfo('Asia/Almaty')).date().isoformat()
    assert {key: draft[key] for key in ('name', 'role', 'status', 'birth_date', 'phone', 'city', 'hire_date', 'department_id', 'rate')} == {
        'name': 'Эм Эмиль', 'role': 'operator', 'status': 'working', 'birth_date': '2001-03-12', 'phone': '+77055559273', 'city': 'Алматы',
        'hire_date': today, 'department_id': SALES, 'rate': 1.0}
    assert not {'id', 'group_id', 'group_name', 'supervisor_name'} & set(draft)      # иначе форма решила бы, что правят сотрудника
    assert window.open(SUPER)[1]['items'][0]['draft']['department_id'] == SALES
    assert window.open(SUPER, SUPPORT)[1]['items'][0]['draft']['department_id'] == SUPPORT
    assert window.open(SV_SUPPORT)[1]['items'][0]['other_vacancy'] is False

    # Сдал аттестацию — первый в окне и ждёт с этого дня; датой найма остаётся сегодня: на линию выйдет с аккаунтом.
    service.card_attestation(trainer, card['id'], {'result': 'passed'})
    item = window.open(SV_SALES)[1]['items'][0]
    assert (item['section'], item['attestation'], item['passed_day'], item['line_started_at'], item['draft']['hire_date']) == (
        'passed', 'passed', '2026-10-21', None, today)
    # Остался от прежнего порядка: ждёт с «Вышел на линию», эта дата и уйдёт в форму.
    rows(office, 'UPDATE hiring_cards SET attestation = NULL, attestation_at = NULL WHERE id = %s', card['id'])
    old_line(office, card, date(2026, 10, 24))
    item = window.open(SV_SALES)[1]['items'][0]
    assert (item['section'], item['passed_day'], item['line_started_at'], item['draft']['hire_date']) == (
        'passed', '2026-10-24', '2026-10-24', '2026-10-24')
    rows(office, "INSERT INTO users (id, name, role, department_id, login, birth_date) VALUES (842, 'Юнусов Юнус', 'trainee', 902, 'trainee_842', NULL)")
    item = window.open(HEAD_OF_TWO)[1]['items'][0]
    assert (item['section'], item['draft']['department_id'], item['draft']['birth_date'], item['draft']['phone']) == ('other', 902, '', '')


def test_it_is_him_button(office):
    """«Это он» берёт только ту учётку, которую нашёл сервер, и только у стажёра своего отдела; второй раз — «список
    изменился»."""
    office['clock'].now = datetime(2026, 10, 27, 12, 0)
    card = studying(office, '8 705 555 92 74', 'Ясинов Ян')
    spare = card['employee_user_id']
    rows(office, """INSERT INTO users (id, name, role, department_id, login, phone, hire_date) VALUES
        (850, 'Ясинов Ян Рашидович', 'operator', 367, 'user_850', '+77055559274', '2026-10-23')""")
    rows(office, 'INSERT INTO group_operator_memberships (group_id, operator_id, start_date) VALUES (100, 850, %s)', date(2026, 10, 23))
    window = Window(office)
    same = window.open(SV_SALES)[1]['items'][0]['same']
    assert same == {'id': 850, 'name': 'Ясинов Ян Рашидович', 'login': 'user_850', 'group_name': 'Продажи 1', 'department_id': SALES,
                    'hire_date': '2026-10-23', 'by': 'phone'}
    for viewer, employee_id in ((SV_SALES, STRANGER), (SV_SALES, None), (SV_SALES, 'x'), (SV_SUPPORT, 850)):
        status, body = window.same(viewer, spare, employee_id)
        assert (status, body['code']) == (409, 'TRAINEE_STALE'), (viewer, employee_id)
    assert window.same(TRAINER, spare, 850)[0] == 403
    assert account(office, spare, 'status') == ('working',)
    assert window.same(SV_SALES, spare, 850) == (200, {'status': 'success', 'card_id': card['id']})
    now = card_now(office, card['id'])
    assert (now['employee_user_id'], now['stage'], now['line_started_at']) == (850, 'on_line', date(2026, 10, 23))
    assert notes(office, card['id'])[-1].startswith('Уже работает под учёткой user_850, группа «Продажи 1»')
    assert account(office, spare, 'role', 'status') == ('trainee', 'fired')
    assert window.same(SV_SALES, spare, 850)[0] == 409 and window.open(SV_SALES)[1]['items'] == []


# ─── «Добавить оператора» со стажёром ─────────────────────────────────────────

_TRAINEE_HELPER = source_cache.function_copy(source_cache.monolith_flat_path(), '_trainee_to_operator')


def add_user(office, user_id, payload):
    """Настоящая add_user с настоящей базой: (код ответа, тело)."""
    portal = office['portal']
    role, name = account(office, user_id, 'role', 'name')
    errors = []

    def headed(uid):
        return frozenset(row[0] for row in rows(office, 'SELECT id FROM departments WHERE head_user_id = %s', uid))

    namespace = {
        're': re, 'datetime': datetime, 'uuid': uuid, 'db': portal, '_HIRING': {'service': office['service']},
        'logging': SimpleNamespace(error=errors.append, warning=errors.append, info=lambda *_: None,
                                   exception=lambda text, *args: errors.append(text % args)),
        'request': SimpleNamespace(get_json=lambda *a, **k: dict(payload)), 'jsonify': lambda body: body,
        '_get_authenticated_requester': lambda: (user_id, (user_id, None, name, role, None), None),
        '_has_full_employee_accounting': lambda uid: uid == HR_STAFF, '_is_employee_accounting_manager': lambda uid: uid == HR_STAFF,
        '_sees_employee_accounting_lists': lambda uid: uid == HR_STAFF, '_has_employee_accounting_user_grant': lambda *_a, **_k: False,
        '_headed_department_id': lambda uid: portal.headed_department_id_for_user(uid), '_headed_department_ids': headed,
    }
    exec(add_user_harness._PROXY_STATUS_SOURCE, namespace)
    exec(add_user_harness._REAL_DEFINITIONS, namespace)
    exec(compile(ast.Module(body=[_TRAINEE_HELPER], type_ignores=[]), 'bot_schedule2.py', 'exec'), namespace)
    exec(add_user_harness._ENDPOINT_CODE, namespace)
    result = namespace['add_user']()
    status, body = (result[1], result[0]) if isinstance(result, tuple) else (200, result)
    assert status != 500, errors
    office['errors'] = errors
    return status, body


def form(user_id=None, **fields):
    payload = {'name': 'Алимов Арман', 'role': 'operator', 'hire_date': '2026-10-23', 'rate': 1.0, 'direction_id': SALES_LINE,
               'group_id': SALES_GROUP, 'phone': '+77055559281'}
    if user_id:
        payload['trainee_user_id'] = user_id
    payload.update(fields)
    return payload


def test_the_line_comes_with_the_operator_account(office):
    """Весь путь по порядку владельца (17.12.2026: «Как они могут выйти на линию если операторского аккаунта ещё нет»): тренер
    отмечает «Сдал аттестацию», на линию сам не выводит — аккаунта нет; СВ видит стажёра первым, оформляет его, и карточка
    выходит на линию с датой найма. Отметка аттестации остаётся."""
    service, trainer = office['service'], ctx_of(office, TRAINER)
    other = studying(office, '8 705 555 92 86', 'Аубакиров Аян')
    card = studying(office, '8 705 555 92 87', 'Якупов Ярослав')
    # Руководитель отдела карточку видит, но аттестацию отмечают тренер группы, закреплённый рекрутер и руководитель рекрутинга.
    with pytest.raises(HiringError) as caught:
        service.card_attestation(ctx_of(office, OP_HEAD), card['id'], {'result': 'passed'})
    assert (caught.value.code, caught.value.status) == ('HIRING_FORBIDDEN', 403) and card_now(office, card['id'])['attestation'] is None
    marked = service.card_attestation(trainer, card['id'], {'result': 'passed'})
    assert (marked['stage'], marked['attestation'], marked['line_started_at']) == ('on_training', 'passed', None)
    assert account(office, card['employee_user_id'], 'role', 'phone') == ('trainee', None)
    with pytest.raises(HiringError) as caught:
        service.move(trainer, card['id'], 'on_line', {'line_started_at': '2026-10-23'})
    assert caught.value.code == 'HIRING_NO_OPERATOR' and stages(office, card['id'])[-1] == 'on_training'
    assert [(row['card_id'], trainees.section(row)) for row in waiting(office, [SALES])] == [(card['id'], 'passed'), (other['id'], 'training')]
    status, body = add_user(office, SV_SALES, form(card['employee_user_id'], name='Якупов Ярослав', phone='+77055559287'))
    assert (status, body['card_moved']) == (200, True), body
    now = card_now(office, card['id'])
    assert (now['stage'], now['line_started_at'], now['attestation']) == ('on_line', date(2026, 10, 23), 'passed')
    assert account(office, card['employee_user_id'], 'role', 'supervisor_id') == ('operator', SV_SALES)
    assert notes(office, card['id'], rules.TOUCH_ATTESTATION) == ['Аттестация: сдал']
    assert [row['card_id'] for row in waiting(office)] == [other['id']]
    # Оператора завели мимо окна, с телефоном кандидата, — тогда на линию его выводят кнопкой карточки.
    rows(office, """INSERT INTO users (id, name, role, department_id, login, phone, hire_date) VALUES
        (855, 'Аубакиров Аян Ерланович', 'operator', 367, 'user_855', '+77055559286', '2026-10-24')""")
    moved = service.move(trainer, other['id'], 'on_line', {'line_started_at': '2026-10-24'})
    assert moved['stage'] == 'on_line' and card_now(office, other['id'])['employee_user_id'] == 855
    assert account(office, other['employee_user_id'], 'role', 'status') == ('trainee', 'fired')


def test_supervisor_turns_a_trainee_into_an_operator(office):
    """Тот же add_user, что у кнопки «Добавить оператора», с trainee_user_id: новой учётки нет, логин прежний, пароля в
    ответе нет; карточка — «Вышел на линию». Второй раз тем же стажёром — отказ."""
    card = studying(office, '8 705 555 92 81', 'Алимов Арман', vacancy_id=office['support_vacancy'])
    user_id = card['employee_user_id']
    people = rows(office, 'SELECT count(*) FROM users')
    status, body = add_user(office, SV_SALES, form(user_id, sip_number='6002'))
    assert status == 200, body
    assert (body['id'], body['login'], body['password'], body['from_trainee'], body['card_moved']) == (
        user_id, account(office, user_id, 'login')[0], None, True, True)
    assert body['message'] == 'Оператор Алимов Арман оформлен из стажёров' and body['role'] == 'operator'
    assert rows(office, 'SELECT count(*) FROM users') == people
    assert account(office, user_id, 'role', 'department_id', 'supervisor_id', 'sip_number', 'hire_date') == (
        'operator', SALES, SV_SALES, '6002', date(2026, 10, 23))
    now = card_now(office, card['id'])
    assert (now['stage'], now['line_started_at'], now['vacancy_id']) == ('on_line', date(2026, 10, 23), office['vacancy_id'])
    assert notes(office, card['id'])[-1] == 'Оформлен оператором, группа «Продажи 1»' and waiting(office) == []
    status, body = add_user(office, SV_SALES, form(user_id))
    assert status == 409 and 'уже оформили' in body['error']


def test_who_may_take_whose_trainee(office):
    """СВ чужого отдела стажёра не возьмёт; кадровик и админ — любого, в выбранный отдел. Стажёром или не тем, кто ждёт
    оформления, не оформляют."""
    mine = studying(office, '8 705 555 92 82', 'Байжанов Бахыт')['employee_user_id']
    status, body = add_user(office, SV_SUPPORT, form(mine, direction_id=SUPPORT_LINE, group_id=SUPPORT_GROUP))
    assert status == 403 and body['error'] == 'Этот стажёр не из вашего отдела'
    for wrong, code in ((STRANGER, 409), (SV_SALES, 409), (987654, 409), ('x', 400)):
        status, body = add_user(office, SV_SALES, form(wrong))
        assert status == code, (wrong, body)
    status, body = add_user(office, SV_SALES, form(mine, role='trainee'))
    assert status == 400 and 'оператором' in body['error']
    assert account(office, mine, 'role', 'supervisor_id') == ('trainee', None)
    status, body = add_user(office, HR_STAFF, form(mine, name='Байжанов Бахыт', direction_id=SUPPORT_LINE, group_id=SUPPORT_GROUP, department_id=SUPPORT))
    assert status == 200, body
    assert account(office, mine, 'role', 'department_id', 'supervisor_id') == ('operator', SUPPORT, SV_SUPPORT)


def test_form_checks_stay_the_same(office):
    """Проверки формы — прежние и до учётки: нет направления, чужая группа, неверный телефон — отказ, стажёр остаётся
    стажёром. Занятое ФИО — с подсказкой."""
    mine = studying(office, '8 705 555 92 83', 'Валиев Вали')['employee_user_id']
    for fields in ({'direction_id': None}, {'group_id': SUPPORT_GROUP}, {'phone': '123'}, {'rate': None}, {'hire_date': ''}):
        assert add_user(office, SV_SALES, form(mine, name='Валиев Вали', **fields))[0] == 400, fields
    rows(office, "INSERT INTO users (id, name, role, department_id, login) VALUES (860, 'Валиев Вали', 'operator', 367, 'user_860')")
    status, body = add_user(office, SV_SALES, form(mine, name='Валиев Вали'))
    assert status == 409 and 'дополните ФИО' in body['error']
    assert account(office, mine, 'role', 'supervisor_id', 'phone') == ('trainee', None, None)


def test_hiring_failure_does_not_undo_the_operator(office):
    """Воронка не ответила — оператор всё равно оформлен, ответ говорит, что карточка не сдвинулась."""
    card = studying(office, '8 705 555 92 84', 'Габитов Габит')
    real = office['service'].trainee_settled

    def broken(*_args, **_kwargs):
        raise RuntimeError('воронка занята')

    office['service'].trainee_settled = broken
    try:
        status, body = add_user(office, SV_SALES, form(card['employee_user_id'], name='Габитов Габит'))
    finally:
        office['service'].trainee_settled = real
    assert (status, body['card_moved']) == (200, False) and 'не обновилась' in office['errors'][-1]
    assert account(office, card['employee_user_id'], 'role', 'supervisor_id') == ('operator', SV_SALES)
    assert card_now(office, card['id'])['stage'] == 'on_training'


def test_new_operator_is_created_as_before(office):
    """Без стажёра add_user работает как раньше: новая учётка, логин и пароль в ответе, группа с даты найма."""
    status, body = add_user(office, SV_SALES, form(name='Новый Оператор'))
    assert status == 200 and body['login'].startswith('user_') and len(body['password']) == 8
    assert (body['from_trainee'], body['card_moved'], body['message']) == (False, None, 'Оператор Новый Оператор добавлен')
    assert account(office, body['id'], 'role', 'department_id', 'supervisor_id', 'direction_id') == ('operator', SALES, SV_SALES, SALES_LINE)
    assert rows(office, 'SELECT group_id, start_date FROM group_operator_memberships WHERE operator_id = %s', body['id']) == [(SALES_GROUP, date(2026, 10, 23))]


logging.getLogger('hiring').setLevel(logging.CRITICAL)
