# -*- coding: utf-8 -*-
"""«Воронка найма»: стажёрская учётка кандидата (hiring/accounts.py) на настоящем Postgres.

Владелец 04.12.2026: «в момент перевода карточки… стажеру должен создаться стажерский аккаунт согласно задаче IC-355 и
прикрепиться»; «стажерские аккаунты потом должна быть возможность их перевести на обычный операторский аккаунт что бы
привязка к расчет кол-во отработанных дней была правильная»; срок — «пока идёт обучение».

Database монолита здесь заменяет двойник с теми же методами и тем же поведением при занятой паре «ФИО + роль»
(настоящий create_user в этом случае молча обновляет чужую учётку и отдаёт её id). Модуль целиком на настоящем
Database проверяется стендом на копии боевой базы.

    HIRING_TEST_PORT=55432 python -m pytest tests/test_hiring_accounts_postgres.py
"""

from datetime import date, datetime

import psycopg2
import pytest

from hiring import accounts, queries, rules
from hiring.service import HiringError
from tests.test_hiring_postgres import (  # noqa: F401 — фикстуры раздела: своя схема, люди, вакансия, группа
    EMPLOYEE, LEAD_GRANT, PORT, REC1, REC2, TRAINER, ctx_of, db, ready_for_training, take_and_touch, trainee, world,
)

pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (HIRING_TEST_PORT)')

PORTAL_DDL = '''
    ALTER TABLE users ADD COLUMN login text UNIQUE, ADD COLUMN password text, ADD COLUMN birth_date date,
                      ADD COLUMN hire_date date, ADD COLUMN rate double precision, ADD COLUMN supervisor_id integer;
    CREATE TABLE group_operator_memberships (id serial PRIMARY KEY, group_id integer, operator_id integer, start_date date, end_date date);
    ALTER TABLE users ADD CONSTRAINT unique_name_role UNIQUE (name, role);
    CREATE SEQUENCE portal_user_id START 1000;
    CREATE TABLE user_history (id serial PRIMARY KEY, user_id integer, changed_by integer, field_changed text,
                               old_value text, new_value text);
'''


class PortalDb:
    """Двойник Database монолита: методы, которые зовёт accounts.TraineeAccounts, на таблице users схемы теста."""

    def __init__(self, base):
        self._base = base
        self.revoked = []

    def _get_cursor(self):
        return self._base._get_cursor()

    def create_user(self, telegram_id, name, role, rate=None, hire_date=None, login=None, password=None, birth_date=None,
                    department_id=None, **_unused):
        with self._get_cursor() as cur:
            cur.execute("SAVEPOINT before_insert")
            try:
                cur.execute("""
                    INSERT INTO users (id, name, role, status, department_id, login, password, birth_date, hire_date, rate)
                    VALUES (nextval('portal_user_id'), %s, %s, 'working', %s, %s, %s, %s, %s, %s) RETURNING id
                """, (name, role, department_id, login, password, birth_date, hire_date, rate))
                return cur.fetchone()[0]
            except psycopg2.IntegrityError as exc:
                cur.execute("ROLLBACK TO SAVEPOINT before_insert")
                if 'unique_name_role' not in str(exc):
                    raise
                # Как настоящий create_user: чужая учётка с тем же ФИО и ролью обновляется и отдаётся её id.
                cur.execute("UPDATE users SET birth_date = COALESCE(%s, birth_date) WHERE name = %s AND role = %s RETURNING id",
                            (birth_date, name, role))
                return cur.fetchone()[0]

    def update_user(self, user_id, field, value, changed_by=None):
        assert field in ('status', 'name', 'birth_date', 'phone', 'department_id'), field
        with self._get_cursor() as cur:
            cur.execute("SELECT %s FROM users WHERE id = %%s" % field, (user_id,))
            old = cur.fetchone()[0]
            cur.execute("UPDATE users SET %s = %%s WHERE id = %%s" % field, (value, user_id))
            cur.execute("INSERT INTO user_history (user_id, changed_by, field_changed, old_value, new_value) VALUES (%s, %s, %s, %s, %s)",
                        (user_id, changed_by, field, None if old is None else str(old), str(value)))
        return True

    def update_user_password(self, user_id, new_password):
        with self._get_cursor() as cur:
            cur.execute("UPDATE users SET password = %s WHERE id = %s", (new_password, user_id))
        return True

    def revoke_all_user_sessions(self, user_id, except_session_id=None):
        self.revoked.append(user_id)


@pytest.fixture
def portal(world):
    """Мир воронки с учётками: сервис заводит стажёрские учётки через двойника Database."""
    with world['db']._get_cursor() as cur:
        cur.execute(PORTAL_DDL)
    portal_db = PortalDb(world['db'])
    world['portal'] = portal_db
    world['accounts'] = accounts.TraineeAccounts(portal_db)
    world['service']._accounts = world['accounts']
    return world


def user(world, user_id):
    with world['db']._get_cursor() as cur:
        cur.execute("SELECT name, role, status, login, phone, birth_date, department_id, hire_date FROM users WHERE id = %s", (user_id,))
        row = cur.fetchone()
    return dict(zip(('name', 'role', 'status', 'login', 'phone', 'birth_date', 'department_id', 'hire_date'), row)) if row else None


def account_notes(world, card_id):
    with world['db']._get_cursor() as cur:
        return [touch['body'] for touch in queries.card_touches(cur, card_id) if touch['result'] == rules.TOUCH_ACCOUNT]


def old_line(world, card, day):
    """Прежний порядок, до вечера 17.12.2026: тренер отмечал «Вышел на линию», и воронка сама делала учётку операторской —
    с телефоном, но без группы и супервайзера. Такие учётки остались, и раздел с ними работает."""
    with world['db']._get_cursor() as cur:
        cur.execute("UPDATE users SET role = 'operator' WHERE id = %s", (card['employee_user_id'],))
        cur.execute("INSERT INTO user_history (user_id, changed_by, field_changed, old_value, new_value) VALUES (%s, %s, 'role', 'trainee', 'operator')",
                    (card['employee_user_id'], TRAINER))
        queries.update_card(cur, card['id'], stage='on_line', substage=None, line_started_at=day)
        queries.add_stage(cur, card['id'], 'on_line', None, TRAINER, 'Тренер Групп', world['clock'].now)
    world['portal'].update_user(card['employee_user_id'], 'phone', card['phone'], changed_by=TRAINER)
    with world['db']._get_cursor() as cur:
        return queries.get_card(cur, card['id'])


def test_account_is_created_and_attached_on_the_move_to_training(portal):
    """Перевод на обучение заводит учётку «Стажёр» и прикрепляет её к карточке; логин и пароль отдаются один раз — в
    ответе на перевод. Телефона у стажёрской учётки нет: до выхода на линию человек не сотрудник."""
    service = portal['service']
    me, lead, trainer, other = ctx_of(portal, REC1), ctx_of(portal, LEAD_GRANT), ctx_of(portal, TRAINER), ctx_of(portal, REC2)
    assert service.has_accounts()
    card = ready_for_training(portal, REC1, '8 705 850 00 01', full_name='Асель')
    assert card['employee_user_id'] is None and service.account_brief(me, card) is None
    moved = service.move(me, card['id'], 'invited_training', trainee(portal['group_id'], 'Ахметова Асель Сериковна'))
    issued = moved.pop('account_issued')
    assert issued['login'].startswith('trainee_') and len(issued['password']) == accounts.PASSWORD_LENGTH
    assert set(issued['password']) <= set(accounts.PASSWORD_ALPHABET)
    account = user(portal, moved['employee_user_id'])
    assert account == {'name': 'Ахметова Асель Сериковна', 'role': 'trainee', 'status': 'working', 'login': issued['login'],
                       'phone': None, 'birth_date': date(2001, 3, 12), 'department_id': 367, 'hire_date': date(2026, 10, 20)}
    assert moved['employee_name'] == 'Ахметова Асель Сериковна'
    assert account_notes(portal, card['id']) == ['Создана учётка стажёра: %s' % issued['login']]
    # Учёткой распоряжаются закреплённый рекрутер, руководитель и тренер группы; чужой рекрутер её не видит. Удалить её
    # (10.12.2026) — тренер группы и руководитель, рекрутер — нет.
    brief = {'login': issued['login'], 'state': 'trainee', 'can_password': True}
    assert service.account_brief(lead, moved) == service.account_brief(trainer, moved) == dict(brief, can_delete=True)
    assert service.account_brief(me, moved) == dict(brief, can_delete=False)
    assert service.account_brief(other, moved) is None
    with pytest.raises(HiringError) as caught:
        service.account_password(other, card['id'])
    assert caught.value.code in ('HIRING_FORBIDDEN', 'HIRING_NOT_FOUND')
    # Новый пароль: прежний перестаёт действовать, открытые входы закрываются; в ленте — строка, без самого пароля.
    again = service.account_password(trainer, card['id'])
    assert again['login'] == issued['login'] and again['password'] != issued['password']
    with portal['db']._get_cursor() as cur:
        cur.execute("SELECT password FROM users WHERE id = %s", (moved['employee_user_id'],))
        assert cur.fetchone()[0] == again['password']
    assert portal['portal'].revoked == [moved['employee_user_id']]
    assert account_notes(portal, card['id'])[-1] == 'Выдан новый пароль учётки стажёра'
    assert all(again['password'] not in note for note in account_notes(portal, card['id']))


def test_account_follows_the_card_and_the_line_waits_for_the_operator_account(portal):
    """Срок учётки — «пока идёт обучение»: отказ и отсев закрывают вход сразу, повторное приглашение открывает ту же
    учётку. На линию без операторского аккаунта не выходят (владелец 17.12.2026): тренеру отказ, учётка остаётся
    стажёрской. СВ сделал её операторской — та же учётка, по ней и считаются смены."""
    service, clock = portal['service'], portal['clock']
    me, lead, trainer = ctx_of(portal, REC1), ctx_of(portal, LEAD_GRANT), ctx_of(portal, TRAINER)
    card = ready_for_training(portal, REC1, '8 705 850 00 02')
    moved = service.move(me, card['id'], 'invited_training', trainee(portal['group_id'], 'Беков Бауыржан'))
    login = moved.pop('account_issued')['login']
    account_id = moved['employee_user_id']
    with portal['db']._get_cursor() as cur:
        reasons = {}
        for row in queries.list_reasons(cur):
            if not row['requires_comment']:
                reasons.setdefault(row['kind'], row['id'])
    # Отказ до обучения — вход закрыт, открытые входы сняты.
    service.move(me, card['id'], 'refused', {'initiator': 'candidate', 'reason_id': reasons['refusal_candidate']})
    assert user(portal, account_id)['status'] == 'fired' and portal['portal'].revoked == [account_id]
    assert account_notes(portal, card['id'])[-1] == 'Вход стажёрской учётки закрыт'
    assert service.account_brief(lead, dict(moved, is_closed=True))['state'] == 'closed'
    # Вернули в работу и пригласили снова — та же учётка, вход открыт, нового пароля в ответе нет.
    service.move(lead, card['id'], 'in_work', {'reactivate': True, 'recruiter_id': REC1})
    assert user(portal, account_id)['status'] == 'fired'                      # пока не приглашён — вход закрыт
    service.touch(me, card['id'], {'kind': 'call', 'result': 'dial'})
    service.move(me, card['id'], 'online_interview', {})
    service.interview_result(me, card['id'], {'result': 'Передумал, идёт'})
    again = service.move(me, card['id'], 'invited_training', trainee(portal['group_id'], 'Беков Бауыржан'))
    assert 'account_issued' not in again and again['employee_user_id'] == account_id
    assert user(portal, account_id)['status'] == 'working'
    assert account_notes(portal, card['id'])[-1] == 'Вход стажёрской учётки открыт снова: %s' % login
    # ФИО и дата рождения учётки идут за карточкой.
    service.edit_card(me, card['id'], {'full_name': 'Беков Бауыржан Маратович', 'birth_date': '2000-02-02'})
    assert (user(portal, account_id)['name'], user(portal, account_id)['birth_date']) == ('Беков Бауыржан Маратович', date(2000, 2, 2))
    # Обучение закончилось, а операторского аккаунта нет: на линию не выйти никому, ни карточка, ни учётка не меняются.
    clock.now = datetime(2026, 10, 21, 10, 0)
    service.move(trainer, card['id'], 'on_training', {'training_started_at': '2026-10-20'})
    with portal['db']._get_cursor() as cur:
        assert service.has_operator(queries.get_card(cur, card['id'])) is False
    for who in (trainer, me, lead):
        with pytest.raises(HiringError) as caught:
            service.move(who, card['id'], 'on_line', {'line_started_at': '2026-10-28'})
        assert (caught.value.code, caught.value.status) == ('HIRING_NO_OPERATOR', 409)
        assert 'оформит супервайзер' in caught.value.message and '«Сдал аттестацию»' in caught.value.message
    assert (user(portal, account_id)['role'], user(portal, account_id)['phone']) == ('trainee', None)
    # СВ сделал ту же учётку операторской (db.promote_trainee_to_operator) — карточка на линии сама, смены по ней.
    with portal['db']._get_cursor() as cur:
        cur.execute("UPDATE users SET role = 'operator', phone = %s, supervisor_id = 30 WHERE id = %s", (again['phone'], account_id))
    assert service.trainee_settled(account_id, line_date=date(2026, 10, 28), department_id=367, by=30, by_name='СВ') == {
        'card_id': card['id'], 'moved': True}
    with portal['db']._get_cursor() as cur:
        on_line = queries.get_card(cur, card['id'])
        cur.execute("INSERT INTO daily_hours (operator_id, day, work_time) VALUES (%s, '2026-10-28', 8), (%s, '2026-10-29', 8)",
                    (account_id, account_id))
    assert (on_line['stage'], on_line['employee_user_id'], user(portal, account_id)['login']) == ('on_line', account_id, login)
    clock.now = datetime(2026, 10, 30, 10, 0)
    service.sync_shifts()
    with portal['db']._get_cursor() as cur:
        assert queries.get_card(cur, card['id'])['shifts_done'] == 2
    # Операторскую учётку воронка больше не закрывает и пароль ей не меняет: отсев с линии — дело «Учёта сотрудников».
    brief = service.account_brief(lead, on_line)
    assert brief == {'login': login, 'state': 'operator', 'can_password': False, 'can_delete': False}
    service.move(lead, card['id'], 'dropped', {'initiator': 'self', 'reason_id': reasons['drop_self'], 'day': 2})
    assert (user(portal, account_id)['role'], user(portal, account_id)['status']) == ('operator', 'working')


def test_namesake_and_the_pool(portal):
    """Двум стажёрам с одним ФИО портал учётки не даёт: перевод отказывает и карточку не двигает, чужая учётка цела.
    Возврат карточки в пул закрывает вход, как отказ. Оператор-однофамилец — не он: на линию стажёра это не пускает."""
    service = portal['service']
    me, lead, trainer = ctx_of(portal, REC1), ctx_of(portal, LEAD_GRANT), ctx_of(portal, TRAINER)
    first = ready_for_training(portal, REC1, '8 705 850 00 03')
    first = service.move(me, first['id'], 'invited_training', trainee(portal['group_id'], 'Иванова Анна', '2001-03-12'))
    first_account = first['employee_user_id']
    second = ready_for_training(portal, REC1, '8 705 850 00 04')
    with pytest.raises(HiringError) as caught:
        service.move(me, second['id'], 'invited_training', trainee(portal['group_id'], 'Иванова  анна', '1999-09-09'))
    assert caught.value.code == 'HIRING_TRAINEE_NAME_TAKEN' and caught.value.status == 409 and 'отчество' in caught.value.message
    with portal['db']._get_cursor() as cur:
        stuck = queries.get_card(cur, second['id'])
        cur.execute("SELECT count(*) FROM users WHERE role = 'trainee'")
        assert cur.fetchone()[0] == 1
    assert (stuck['stage'], stuck['employee_user_id'], stuck['group_id']) == ('online_interview', None, None)
    assert user(portal, first_account)['birth_date'] == date(2001, 3, 12)
    # С отчеством — своя учётка.
    second = service.move(me, second['id'], 'invited_training', trainee(portal['group_id'], 'Иванова Анна Петровна', '1999-09-09'))
    second_account = second['employee_user_id']
    assert second_account != first_account and user(portal, second_account)['name'] == 'Иванова Анна Петровна'
    # Переименовать карточку в занятое ФИО нельзя — ни карточка, ни учётка не меняются.
    with pytest.raises(HiringError) as caught:
        service.edit_card(me, second['id'], {'full_name': 'Иванова Анна'})
    assert caught.value.code == 'HIRING_TRAINEE_NAME_TAKEN'
    with portal['db']._get_cursor() as cur:
        assert queries.get_card(cur, second['id'])['full_name'] == 'Иванова Анна Петровна'
    # Возврат в пул — вход закрыт.
    service.reassign(lead, first['id'], None, 'не выходит на связь')
    assert user(portal, first_account)['status'] == 'fired'
    assert account_notes(portal, first['id'])[-1] == 'Вход стажёрской учётки закрыт'
    # Оператор с таким ФИО есть, но без её телефона: узнаёт человека СВ в окне стажёров, а не воронка по имени.
    with portal['db']._get_cursor() as cur:
        cur.execute("INSERT INTO users (id, name, role, status, department_id, login) VALUES (900, 'Иванова Анна Петровна', 'operator', 'working', 367, 'user_900')")
    service.move(trainer, second['id'], 'on_training', {})
    with pytest.raises(HiringError) as caught:
        service.move(trainer, second['id'], 'on_line', {'line_started_at': '2026-10-28'})
    assert caught.value.code == 'HIRING_NO_OPERATOR' and user(portal, second_account)['role'] == 'trainee'


def test_who_already_has_an_operator_account(portal):
    """На линию карточку пускает действующий аккаунт сотрудника: прикреплённый к ней или с её телефоном. Стажёрский,
    уволенный и чужой номер — не в счёт; у карточки без учётки решает телефон."""
    service = portal['service']
    me = ctx_of(portal, REC1)
    card = ready_for_training(portal, REC1, '8 705 555 85 08')
    card = service.move(me, card['id'], 'invited_training', trainee(portal['group_id'], 'Оразова Оля'))
    bare = dict(card, employee_user_id=None)
    assert service.has_operator(card) is False and service.has_operator(bare) is False

    def employee(**fields):
        with portal['db']._get_cursor() as cur:
            cur.execute("DELETE FROM users WHERE id = 905")
            values = dict({'role': 'operator', 'status': 'working', 'phone': card['phone']}, **fields)
            cur.execute("INSERT INTO users (id, name, role, status, department_id, login, phone) VALUES (905, 'Другая Учётка', %s, %s, 367, 'user_905', %s)",
                        (values['role'], values['status'], values['phone']))
    for fields, ready in (({}, True), ({'role': 'sv'}, True), ({'status': 'fired'}, False), ({'status': 'dismissal'}, False),
                          ({'role': 'trainee'}, False), ({'phone': '+77055550000'}, False), ({'phone': None}, False)):
        employee(**fields)
        assert (service.has_operator(card), service.has_operator(bare)) == (ready, ready), fields
    # Своя учётка карточки уже операторская — телефон не нужен; уволена — аккаунта нет.
    employee(phone=None)
    assert service.has_operator(dict(card, employee_user_id=905)) is True
    employee(phone=None, status='fired')
    assert service.has_operator(dict(card, employee_user_id=905)) is False
    assert service.has_operator(dict(bare, phone=None)) is False


def test_accounts_made_by_hand_are_picked_up(portal):
    """Переход на учётки из воронки: учётки, которые люди уже завели руками, не плодят вторых. Стажёр с тем же ФИО без
    даты рождения (его завёл тренер) прикрепляется к карточке; занятый другой открытой карточкой — нет. Учётка сотрудника
    с телефоном кандидата к выходу на линию — карточка считает смены по ней, стажёрская закрывается."""
    service, clock = portal['service'], portal['clock']
    me, trainer = ctx_of(portal, REC1), ctx_of(portal, TRAINER)
    with portal['db']._get_cursor() as cur:
        cur.execute("""INSERT INTO users (id, name, role, status, department_id, login) VALUES
                         (700, 'Ким Алина Олеговна', 'trainee', 'working', 367, 'trainee_byhand1')""")
    card = ready_for_training(portal, REC1, '8 705 860 00 01')
    moved = service.move(me, card['id'], 'invited_training', trainee(portal['group_id'], 'Ким  Алина Олеговна', '2002-02-02'))
    assert 'account_issued' not in moved and moved['employee_user_id'] == 700        # пароль у неё уже есть — тот, что выдал тренер
    assert user(portal, 700)['birth_date'] == date(2002, 2, 2)
    assert account_notes(portal, card['id']) == ['Прикреплена учётка стажёра, заведённая раньше: trainee_byhand1']
    # Та же учётка уже у другой открытой карточки — однофамилец, отказ.
    other = ready_for_training(portal, REC1, '8 705 860 00 02')
    with portal['db']._get_cursor() as cur:
        cur.execute("UPDATE users SET birth_date = NULL WHERE id = 700")
    with pytest.raises(HiringError) as caught:
        service.move(me, other['id'], 'invited_training', trainee(portal['group_id'], 'Ким Алина Олеговна', '2002-02-02'))
    assert caught.value.code == 'HIRING_TRAINEE_NAME_TAKEN'
    # К выходу на линию отдел кадров уже завёл ей учётку оператора с тем же телефоном: смены — по ней.
    with portal['db']._get_cursor() as cur:
        phone = queries.get_card(cur, card['id'])['phone']
        cur.execute("""INSERT INTO users (id, name, role, status, department_id, login, phone) VALUES
                         (701, 'Ким Алина', 'operator', 'working', 367, 'user_byhand2', %s),
                         (702, 'Ким Алина Старая', 'operator', 'fired', 367, 'user_old', %s)""", (phone, phone))
    service.move(trainer, card['id'], 'on_training', {})
    clock.now = datetime(2026, 10, 28, 12, 0)
    on_line = service.move(trainer, card['id'], 'on_line', {'line_started_at': '2026-10-28'})
    with portal['db']._get_cursor() as cur:
        assert queries.get_card(cur, card['id'])['employee_user_id'] == 701
        cur.execute("INSERT INTO daily_hours (operator_id, day, work_time) VALUES (701, '2026-10-28', 8)")
    assert on_line['stage'] == 'on_line'
    assert (user(portal, 700)['role'], user(portal, 700)['status']) == ('trainee', 'fired')
    assert account_notes(portal, card['id'])[-1] == ('У кандидата уже есть учётка сотрудника user_byhand2 — смены считаются по ней, '
                                                     'стажёрская учётка закрыта')
    clock.now = datetime(2026, 10, 29, 12, 0)
    service.sync_shifts()
    with portal['db']._get_cursor() as cur:
        assert queries.get_card(cur, card['id'])['shifts_done'] == 1
    brief = service.account_brief(me, dict(on_line, employee_user_id=701))
    assert brief == {'login': 'user_byhand2', 'state': 'operator', 'can_password': False, 'can_delete': False}


def test_trainee_without_birth_date(portal):
    """Дата рождения при переводе на обучение необязательна (владелец 07.12.2026): учётка стажёра заводится и без неё.
    Стажёр с тем же ФИО и с датой рождения уже есть — без даты не понять, он ли это: отказ просит вписать дату (или
    уточнить ФИО), карточка не двигается; вписали ту же дату — его учётка прикрепляется и открывается снова. Учётка
    однофамильца, занятая другой открытой карточкой, — отказ без просьбы о дате: дата тут не поможет."""
    service = portal['service']
    me = ctx_of(portal, REC1)
    card = ready_for_training(portal, REC1, '8 705 870 00 01')
    moved = service.move(me, card['id'], 'invited_training', trainee(portal['group_id'], 'Нурланова Айжан', None))
    issued = moved.pop('account_issued')
    account = user(portal, moved['employee_user_id'])
    assert (account['name'], account['role'], account['login'], account['birth_date']) == (
        'Нурланова Айжан', 'trainee', issued['login'], None)
    assert moved['birth_date'] is None
    with portal['db']._get_cursor() as cur:
        cur.execute("""INSERT INTO users (id, name, role, status, department_id, login, birth_date) VALUES
                         (710, 'Ли Мария Игоревна', 'trainee', 'fired', 367, 'trainee_lee', '2001-04-04')""")
    second = ready_for_training(portal, REC1, '8 705 870 00 02')
    with pytest.raises(HiringError) as caught:
        service.move(me, second['id'], 'invited_training', trainee(portal['group_id'], 'Ли Мария Игоревна', ''))
    assert caught.value.code == 'HIRING_TRAINEE_NAME_TAKEN' and 'укажите дату рождения' in caught.value.message
    with portal['db']._get_cursor() as cur:
        assert queries.get_card(cur, second['id'])['stage'] == 'online_interview'
    moved = service.move(me, second['id'], 'invited_training', trainee(portal['group_id'], 'Ли Мария Игоревна', '2001-04-04'))
    assert moved['employee_user_id'] == 710 and 'account_issued' not in moved
    assert (user(portal, 710)['status'], user(portal, 710)['birth_date']) == ('working', date(2001, 4, 4))
    assert account_notes(portal, second['id']) == ['Прикреплена учётка стажёра, заведённая раньше: trainee_lee']
    # Учётка «Ли Марии» уже у открытой карточки: третьему однофамильцу без даты отказ без просьбы о дате.
    third = ready_for_training(portal, REC1, '8 705 870 00 03')
    with pytest.raises(HiringError) as caught:
        service.move(me, third['id'], 'invited_training', trainee(portal['group_id'], 'Ли Мария Игоревна', None))
    assert caught.value.code == 'HIRING_TRAINEE_NAME_TAKEN' and 'укажите дату рождения' not in caught.value.message
    assert 'отчество' in caught.value.message


def test_trainer_rename_follows_to_the_trainee_account(portal):
    """ФИО, которое тренер поменял стажёру (владелец 07.12.2026: «до обновления все стажеры записались как кандидат
    просто»), идёт и в его стажёрскую учётку; занятое другим стажёром ФИО — отказ, ни карточка, ни учётка не меняются."""
    service = portal['service']
    me, trainer = ctx_of(portal, REC1), ctx_of(portal, TRAINER)
    card = ready_for_training(portal, REC1, '8 705 880 00 01')
    card = service.move(me, card['id'], 'invited_training', trainee(portal['group_id'], 'Кандидат Номерсемь', None))
    account_id = card['employee_user_id']
    renamed = service.rename_trainee(trainer, card['id'], {'full_name': 'Оспанова Улжан'})
    assert renamed['full_name'] == 'Оспанова Улжан' and user(portal, account_id)['name'] == 'Оспанова Улжан'
    other = ready_for_training(portal, REC1, '8 705 880 00 02')
    service.move(me, other['id'], 'invited_training', trainee(portal['group_id'], 'Рахимова Фарида', None))
    with pytest.raises(HiringError) as caught:
        service.rename_trainee(trainer, card['id'], {'full_name': 'Рахимова  Фарида'})
    assert caught.value.code == 'HIRING_TRAINEE_NAME_TAKEN'
    with portal['db']._get_cursor() as cur:
        assert queries.get_card(cur, card['id'])['full_name'] == 'Оспанова Улжан'
    assert user(portal, account_id)['name'] == 'Оспанова Улжан'


def test_trainer_deletes_trainee_account(portal):
    """Владелец 10.12.2026: «у тренера должна быть возможность в любой момент удалить аккаунт стажера деактивировав его
    (обязательно с подтверждением с ожиданием 5 сек)». Удаление — деактивация: вход закрыт, открытые входы гаснут, строка
    в ленте; карточка, группа и отметки журнала остаются. Удаляют тренер группы и руководитель — рекрутер, тренер чужой
    группы и чужой рекрутер нет; удалённую второй раз — отказ; учётку сотрудника — отказ. Журнал показывает состояние
    учётки строки; выход на линию открывает удалённую учётку снова — уже операторской."""
    service, clock = portal['service'], portal['clock']
    me, lead, trainer, other = ctx_of(portal, REC1), ctx_of(portal, LEAD_GRANT), ctx_of(portal, TRAINER), ctx_of(portal, REC2)
    with portal['db']._get_cursor() as cur:
        cur.execute("INSERT INTO users (id, name, role, status, department_id) VALUES (21, 'Новый Тренер', 'trainer', 'working', 1)")
        alien = queries.create_group(cur, 'Чужая', date(2026, 10, 22), 21, 367, portal['vacancy_id'], LEAD_GRANT,
                                     datetime(2026, 10, 15, 12, 0), capacity=5)
    stranger = ctx_of(portal, 21)
    assert alien
    card = ready_for_training(portal, REC1, '8 705 890 00 01')
    card = service.move(me, card['id'], 'invited_training', trainee(portal['group_id'], 'Сапарова Дана'))
    account_id = card['employee_user_id']
    rows = {row['card_id']: row for row in service.group_journal(trainer, portal['group_id'])['rows']}
    assert rows[card['id']]['account'] == 'trainee'
    for ctx, code in ((me, 'HIRING_FORBIDDEN'), (stranger, 'HIRING_FORBIDDEN'), (other, 'HIRING_NOT_FOUND')):
        with pytest.raises(HiringError) as caught:
            service.delete_trainee_account(ctx, card['id'])
        assert caught.value.code == code
    assert user(portal, account_id)['status'] == 'working'

    clock.now = datetime(2026, 10, 20, 12, 0)
    service.mark_attendance(trainer, portal['group_id'], {'card_id': card['id'], 'day': '2026-10-20', 'present': True})
    deleted = service.delete_trainee_account(trainer, card['id'])
    assert (deleted['stage'], deleted['group_id'], deleted['employee_user_id']) == ('on_training', portal['group_id'], account_id)
    assert user(portal, account_id)['status'] == 'fired' and portal['portal'].revoked == [account_id]
    login = user(portal, account_id)['login']
    assert account_notes(portal, card['id'])[-1] == 'Учётка стажёра удалена: %s — вход закрыт' % login
    with portal['db']._get_cursor() as cur:
        touch = [t for t in queries.card_touches(cur, card['id']) if t['result'] == rules.TOUCH_ACCOUNT][-1]
    assert touch['author_id'] == TRAINER
    row = {row['card_id']: row for row in service.group_journal(trainer, portal['group_id'])['rows']}[card['id']]
    assert (row['account'], row['marks']) == ('closed', {'2026-10-20': True})
    assert service.account_brief(lead, deleted) == {'login': login, 'state': 'closed', 'can_password': False, 'can_delete': False}
    with pytest.raises(HiringError) as caught:
        service.delete_trainee_account(lead, card['id'])
    assert (caught.value.code, caught.value.status) == ('HIRING_ACCOUNT_CLOSED', 409)

    # Удалённая учётка на линию не выводит и сама не открывается; операторскую отсюда не удаляют.
    with pytest.raises(HiringError) as caught:
        service.move(trainer, card['id'], 'on_line', {'line_started_at': '2026-10-25'})
    assert caught.value.code == 'HIRING_NO_OPERATOR' and user(portal, account_id)['status'] == 'fired'
    with portal['db']._get_cursor() as cur:
        cur.execute("UPDATE users SET role = 'operator', status = 'working' WHERE id = %s", (account_id,))
    with pytest.raises(HiringError) as caught:
        service.delete_trainee_account(lead, card['id'])
    assert caught.value.code == 'HIRING_ACCOUNT_NOT_TRAINEE'
    # У карточки без учётки удалять нечего.
    bare = ready_for_training(portal, REC1, '8 705 890 00 02')
    with pytest.raises(HiringError) as caught:
        service.delete_trainee_account(lead, bare['id'])
    assert caught.value.code == 'HIRING_NO_ACCOUNT'
    clock.now = datetime(2026, 10, 15, 12, 0)


def vacancy_notes(world, card_id):
    with world['db']._get_cursor() as cur:
        return [touch['body'] for touch in queries.card_touches(cur, card_id) if touch['result'] == rules.TOUCH_VACANCY]


def test_trainer_changes_vacancy_and_the_account_follows_to_the_department(portal):
    """Владелец 17.12.2026: «стажер пришел по вакансии тех поддержки но ушел в отдел продаж, тренеру нужно добавить
    возможность поменять вакансию на отдел в который стажер устроился». Меняет тренер группы (и рекрутер, и руководитель);
    отдел стажёрской учётки идёт за вакансией, группа обучения остаётся, в ленте — строка. Чужой тренер и чужой рекрутер —
    нет; вакансия — только действующая из справочника."""
    service = portal['service']
    me, lead, trainer, other = ctx_of(portal, REC1), ctx_of(portal, LEAD_GRANT), ctx_of(portal, TRAINER), ctx_of(portal, REC2)
    now = datetime(2026, 10, 15, 12, 0)
    with portal['db']._get_cursor() as cur:
        support = queries.create_vacancy(cur, 'Оператор тех. поддержки', 1, False, LEAD_GRANT, now)
        closed = queries.create_vacancy(cur, 'Закрытая', 1, False, LEAD_GRANT, now)
        queries.update_vacancy(cur, closed, now, is_active=False)
        cur.execute("INSERT INTO users (id, name, role, status, department_id) VALUES (21, 'Новый Тренер', 'trainer', 'working', 1)")
        queries.create_group(cur, 'Чужая', date(2026, 10, 22), 21, 367, portal['vacancy_id'], LEAD_GRANT, now, capacity=5)
    stranger = ctx_of(portal, 21)
    # Пришёл по тех. поддержке, учится в группе отдела продаж: учётка — в СЗоВ, и СВ продаж его не видит.
    card = ready_for_training(portal, REC1, '8 705 555 91 01', vacancy_id=support)
    card = service.move(me, card['id'], 'invited_training', trainee(portal['group_id'], 'Касымов Тимур'))
    account_id = card['employee_user_id']
    assert (card['vacancy_id'], user(portal, account_id)['department_id']) == (support, 1)
    row = {item['card_id']: item for item in service.group_journal(trainer, portal['group_id'])['rows']}[card['id']]
    journal = service.group_journal(trainer, portal['group_id'])
    assert journal['vacancy'] is True and journal['group']['vacancy_id'] == portal['vacancy_id']
    assert (row['vacancy_id'], row['vacancy_name'], row['vacancy_chosen']) == (support, 'Оператор тех. поддержки', False)
    for ctx, code in ((stranger, 'HIRING_FORBIDDEN'), (other, 'HIRING_NOT_FOUND')):
        with pytest.raises(HiringError) as caught:
            service.change_vacancy(ctx, card['id'], {'vacancy_id': portal['vacancy_id']})
        assert caught.value.code == code
    for wrong in (None, '', 'x', 9999, closed):
        with pytest.raises(HiringError) as caught:
            service.change_vacancy(trainer, card['id'], {'vacancy_id': wrong})
        assert (caught.value.code, caught.value.status) == ('HIRING_BAD_VACANCY', 400), wrong
    assert vacancy_notes(portal, card['id']) == [] and user(portal, account_id)['department_id'] == 1

    changed = service.change_vacancy(trainer, card['id'], {'vacancy_id': portal['vacancy_id']})
    assert (changed['vacancy_id'], changed['department_id'], changed['group_id']) == (portal['vacancy_id'], 367, portal['group_id'])
    assert user(portal, account_id)['department_id'] == 367
    assert vacancy_notes(portal, card['id']) == ['Вакансия: «Оператор тех. поддержки» → «Оператор продаж», отдел — «Отдел продаж»']
    row = {item['card_id']: item for item in service.group_journal(trainer, portal['group_id'])['rows']}[card['id']]
    assert (row['vacancy_name'], row['vacancy_chosen']) == ('Оператор продаж', True)
    with portal['db']._get_cursor() as cur:
        cur.execute("SELECT changed_by, old_value, new_value FROM user_history WHERE user_id = %s AND field_changed = 'department_id'", (account_id,))
        assert cur.fetchall() == [(TRAINER, '1', '367')]
    # Та же вакансия — ничего не пишет; рекрутер в «Изменить» и руководитель — тем же путём, учётка идёт следом.
    service.change_vacancy(trainer, card['id'], {'vacancy_id': portal['vacancy_id']})
    assert len(vacancy_notes(portal, card['id'])) == 1
    service.edit_card(me, card['id'], {'vacancy_id': support, 'city': 'Алматы'})
    assert user(portal, account_id)['department_id'] == 1 and len(vacancy_notes(portal, card['id'])) == 2
    service.edit_card(me, card['id'], {'vacancy_id': support, 'city': 'Астана'})          # форма прислала ту же вакансию
    assert len(vacancy_notes(portal, card['id'])) == 2
    service.change_vacancy(lead, card['id'], {'vacancy_id': portal['vacancy_id']})
    assert user(portal, account_id)['department_id'] == 367


def test_vacancy_moves_the_account_only_until_the_supervisor_sets_it_up(portal):
    """Учётка осталась от прежнего порядка — операторская, но СВ её не оформил (ни группы, ни супервайзера): отдел
    по-прежнему идёт за вакансией. Оформил — сотрудника между отделами переводят в «Учёте сотрудников», вакансия его не трогает.
    После «Отработал 7 дней» и до приглашения на обучение вакансию здесь не меняют."""
    service, clock = portal['service'], portal['clock']
    me, trainer = ctx_of(portal, REC1), ctx_of(portal, TRAINER)
    with portal['db']._get_cursor() as cur:
        support = queries.create_vacancy(cur, 'Оператор тех. поддержки', 1, False, LEAD_GRANT, datetime(2026, 10, 15, 12, 0))
    card = ready_for_training(portal, REC1, '8 705 555 91 02')
    with pytest.raises(HiringError) as caught:
        service.change_vacancy(me, card['id'], {'vacancy_id': support})
    assert (caught.value.code, caught.value.status) == ('HIRING_NOT_TRAINEE', 409)
    card = service.move(me, card['id'], 'invited_training', trainee(portal['group_id'], 'Тлеубаева Дина'))
    account_id = card['employee_user_id']
    clock.now = datetime(2026, 10, 28, 12, 0)
    service.move(trainer, card['id'], 'on_training', {})
    old_line(portal, card, date(2026, 10, 28))
    assert (user(portal, account_id)['role'], user(portal, account_id)['department_id']) == ('operator', 367)
    service.change_vacancy(trainer, card['id'], {'vacancy_id': support})
    assert user(portal, account_id)['department_id'] == 1
    service.change_vacancy(trainer, card['id'], {'vacancy_id': portal['vacancy_id']})
    assert user(portal, account_id)['department_id'] == 367
    with portal['db']._get_cursor() as cur:                        # СВ оформил: группа и супервайзер
        cur.execute("INSERT INTO group_operator_memberships (group_id, operator_id, start_date) VALUES (1, %s, '2026-10-28')", (account_id,))
    service.change_vacancy(trainer, card['id'], {'vacancy_id': support})
    assert user(portal, account_id)['department_id'] == 367
    with portal['db']._get_cursor() as cur:                        # из группы вывели, супервайзер остался — тоже сотрудник
        cur.execute("DELETE FROM group_operator_memberships")
        cur.execute("UPDATE users SET supervisor_id = 30 WHERE id = %s", (account_id,))
    assert portal['accounts'].move_department(account_id, 1, TRAINER) is False
    assert portal['accounts'].move_department(EMPLOYEE, 1, TRAINER) is True      # без группы и супервайзера — можно
    for nobody in (None, 0, 987654):
        assert portal['accounts'].move_department(nobody, 1, TRAINER) is False
    assert portal['accounts'].move_department(account_id, None, TRAINER) is False
    with portal['db']._get_cursor() as cur:
        queries.update_card(cur, card['id'], stage='hired', is_closed=True)
    with pytest.raises(HiringError) as caught:
        service.change_vacancy(trainer, card['id'], {'vacancy_id': portal['vacancy_id']})
    assert caught.value.code == 'HIRING_NOT_TRAINEE'


def test_group_vacancy_and_second_invitation_move_the_account_too(portal):
    """Карточку без вакансии группа относит к своей — и при переводе в другую группу учётка идёт в отдел той. Пригласили
    снова уже по другой вакансии — прежняя учётка открывается в новом отделе."""
    service = portal['service']
    me, lead, trainer = ctx_of(portal, REC1), ctx_of(portal, LEAD_GRANT), ctx_of(portal, TRAINER)
    now = datetime(2026, 10, 15, 12, 0)
    with portal['db']._get_cursor() as cur:
        support = queries.create_vacancy(cur, 'Оператор тех. поддержки', 1, False, LEAD_GRANT, now)
        plain = queries.create_group(cur, 'Без вакансии', date(2026, 10, 21), TRAINER, None, None, LEAD_GRANT, now, capacity=5)
        szok = queries.create_group(cur, 'СЗоК 15:00', date(2026, 10, 22), TRAINER, None, support, LEAD_GRANT, now, capacity=5)
        reasons = {row['kind']: row['id'] for row in queries.list_reasons(cur) if not row['requires_comment']}
    card = ready_for_training(portal, REC1, '8 705 555 91 03', vacancy_id=None)
    card = service.move(me, card['id'], 'invited_training', trainee(plain, 'Рахимов Аслан'))
    account_id = card['employee_user_id']
    assert (card['vacancy_id'], user(portal, account_id)['department_id']) == (None, None)
    service.transfer_trainee(ctx_of(portal, TRAINER), plain, {'card_id': card['id'], 'to_group_id': szok})
    assert user(portal, account_id)['department_id'] == 1
    # Отказ, снова в работу, новая вакансия и второе приглашение — та же учётка в отделе продаж.
    service.move(me, card['id'], 'refused', {'initiator': 'candidate', 'reason_id': reasons['refusal_candidate']})
    service.move(lead, card['id'], 'in_work', {'reactivate': True, 'recruiter_id': REC1})
    service.edit_card(me, card['id'], {'vacancy_id': portal['vacancy_id']})
    assert user(portal, account_id)['department_id'] == 1 and vacancy_notes(portal, card['id']) == []   # ещё не стажёр — учётка закрыта
    service.touch(me, card['id'], {'kind': 'call', 'result': 'dial'})
    service.move(me, card['id'], 'online_interview', {})
    service.interview_result(me, card['id'], {'result': 'Идёт в продажи'})
    again = service.move(me, card['id'], 'invited_training', trainee(portal['group_id'], 'Рахимов Аслан'))
    assert again['employee_user_id'] == account_id
    assert (user(portal, account_id)['department_id'], user(portal, account_id)['status']) == (367, 'working')
    # Перенос обучения в другую группу — тем же правилом: у карточки вакансия есть, её не меняем.
    service.reschedule(me, card['id'], {'group_id': szok, 'reason': 'plans'})
    assert user(portal, account_id)['department_id'] == 367


def test_broken_account_does_not_undo_the_vacancy(portal):
    """Учётка не ответила — вакансия карточки всё равно сменилась, причина — строкой ленты."""
    service = portal['service']
    me, trainer = ctx_of(portal, REC1), ctx_of(portal, TRAINER)
    with portal['db']._get_cursor() as cur:
        support = queries.create_vacancy(cur, 'Оператор тех. поддержки', 1, False, LEAD_GRANT, datetime(2026, 10, 15, 12, 0))
    card = ready_for_training(portal, REC1, '8 705 555 91 04')
    card = service.move(me, card['id'], 'invited_training', trainee(portal['group_id'], 'Омарова Алина'))

    def broken(*_args):
        raise RuntimeError('база занята')

    portal['accounts'].move_department = broken
    changed = service.change_vacancy(trainer, card['id'], {'vacancy_id': support})
    assert changed['vacancy_id'] == support
    assert account_notes(portal, card['id'])[-1] == 'Отдел учётки не сменился — поправьте его в «Учёте сотрудников»'


def test_without_accounts_the_funnel_works_as_before(world):
    """Сервис без учёток (тесты, стенды): перевод на обучение учётку не заводит и ничего о ней не говорит."""
    service = world['service']
    me = ctx_of(world, REC1)
    assert not service.has_accounts()
    card = ready_for_training(world, REC1, '8 705 850 00 05')
    moved = service.move(me, card['id'], 'invited_training', trainee(world['group_id']))
    assert 'account_issued' not in moved and moved['employee_user_id'] is None
    assert service.account_brief(me, moved) is None
    with pytest.raises(HiringError) as caught:
        service.account_password(me, card['id'])
    assert caught.value.code == 'HIRING_NO_ACCOUNT'


def test_account_states_and_passwords():
    assert accounts.state(None) is None
    assert accounts.state({'role': 'trainee', 'status': 'working'}) == 'trainee'
    assert accounts.state({'role': 'trainee', 'status': 'fired'}) == 'closed'
    assert accounts.state({'role': 'operator', 'status': 'dismissal'}) == 'closed'
    assert accounts.state({'role': 'operator', 'status': 'working'}) == 'operator'
    assert accounts.state({'role': 'sv', 'status': 'working'}) == 'other'
    passwords = {accounts.new_password() for _ in range(50)}
    assert len(passwords) == 50 and all(len(value) == accounts.PASSWORD_LENGTH for value in passwords)
    assert not set('0o1li') & set(accounts.PASSWORD_ALPHABET)
    logins = {accounts.new_login() for _ in range(50)}
    assert len(logins) == 50 and all(value.startswith('trainee_') and len(value) == 16 for value in logins)
