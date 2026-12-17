# -*- coding: utf-8 -*-
"""Окно «Добавить оператора» со стажёрами отдела — правила без базы (владелец 17.12.2026: «в моменте когда СВ хотят открыть
ещё один аккаунт выходило окно с аккаунтами стажеров у данного отдела и что бы среди них можно было выбрать, дозаполнить
данные и перевести его на операторский аккаунт»).

Кто чей, кто в какой секции, у кого уже есть вторая учётка, что подставится в форму, кому открыто окно; и связка: add_user
отдаёт стажёра _trainee_to_operator, сайт начинает с окна. То же на настоящем Postgres — tests/test_trainee_settlement_postgres.py.
"""

import ast
import logging
import re
import time
import unittest
import uuid
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

time.tzset = getattr(time, 'tzset', lambda: None)   # db/core.py зовёт его при импорте; на Windows его нет

from db.users import UsersMixin  # noqa: E402
from employees import trainees  # noqa: E402
from employees.routes import trainees_scope  # noqa: E402
from tests import source_cache, test_analytics_department_direction as harness  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / 'src' / 'App.jsx').read_text(encoding='utf-8')
SALES, SUPPORT, FRONT = 367, 1, 909
TODAY = date(2026, 12, 17)


def row(**fields):
    """Строка trainees.pending: стажёр, пришёл по поддержке, учится в группе продаж."""
    base = {
        'id': 700, 'name': 'Касымов Тимур', 'role': 'trainee', 'login': 'trainee_700', 'phone': None, 'hire_date': date(2026, 12, 14),
        'department_id': SUPPORT, 'department_name': 'СЗоВ', 'card_id': 5, 'stage': 'on_training', 'card_phone': '77055550505',
        'card_city': 'Алматы', 'vacancy_id': 1, 'vacancy_name': 'Оператор тех. поддержки', 'vacancy_department_id': SUPPORT,
        'training_group': 'ОАК 11:00', 'training_day': date(2026, 12, 14), 'trainer_name': 'Тренер Групп', 'training_department_id': SALES,
        'line_started_at': None, 'attestation': None, 'attestation_at': None, 'vacancy_chosen': False, 'days_present': 3}
    return dict(base, **fields)


def operator(**fields):
    base = {'id': 900, 'name': 'Касымов Тимур Ерланович', 'phone': None, 'login': 'user_900', 'hire_date': date(2026, 12, 16),
            'department_id': SALES, 'group_name': 'Основа', 'card_id': None}
    return dict(base, **fields)


class WhoseTraineeTests(unittest.TestCase):
    def test_home_is_account_vacancy_and_training_group(self):
        self.assertEqual(trainees.home_departments(row()), {SUPPORT, SALES})
        self.assertEqual(trainees.hire_department(row()), SALES)
        # Вакансию выбрали осознанно — группа обучения больше не в счёт.
        chosen = row(vacancy_chosen=True)
        self.assertEqual(trainees.home_departments(chosen), {SUPPORT})
        self.assertEqual(trainees.hire_department(chosen), SUPPORT)
        # Без карточки — только отдел учётки; без всего — ничей, а не падение.
        bare = row(card_id=None, vacancy_department_id=None, training_department_id=None)
        self.assertEqual((trainees.home_departments(bare), trainees.hire_department(bare)), ({SUPPORT}, SUPPORT))
        nobody = row(department_id=None, vacancy_department_id=None, training_department_id=None)
        self.assertEqual((trainees.home_departments(nobody), trainees.hire_department(nobody)), (set(), None))

    def test_sections(self):
        """Владелец 17.12.2026: «Вышел на линию нужно поменять на сдал аттестацию» — сверху те, кто её сдал. Туда же те, кого
        тренер по прежнему порядку отметил на линии без аккаунта."""
        for fields, section in (({'attestation': 'passed'}, 'passed'), ({'attestation': 'failed'}, 'training'), ({}, 'training'),
                                ({'role': 'operator', 'stage': 'on_line'}, 'passed'), ({'stage': 'on_line'}, 'passed'),
                                ({'stage': 'hired'}, 'passed'), ({'role': 'operator', 'stage': None}, 'passed'),
                                ({'stage': 'invited_training'}, 'invited'), ({'stage': 'invited_training', 'attestation': 'passed'}, 'invited'),
                                ({'stage': None}, 'other'), ({'stage': 'in_work'}, 'other')):
            self.assertEqual(trainees.section(row(**fields)), section, fields)

    def test_since_when_he_waits_for_the_account(self):
        passed = {'attestation': 'passed', 'attestation_at': datetime(2026, 12, 16, 18, 40)}
        self.assertEqual(trainees.passed_day(row(**passed)), date(2026, 12, 16))
        self.assertEqual(trainees.passed_day(row(stage='on_line', line_started_at=date(2026, 12, 15))), date(2026, 12, 15))
        self.assertEqual(trainees.passed_day(row(line_started_at=date(2026, 12, 15), **passed)), date(2026, 12, 16))
        # «Не сдал» — не срок ожидания; отметки без времени и пустая строка дня не дают.
        self.assertIsNone(trainees.passed_day(row(attestation='failed', attestation_at=datetime(2026, 12, 16, 18, 40))))
        self.assertIsNone(trainees.passed_day(row(attestation='passed')))
        self.assertIsNone(trainees.passed_day(row()))
        view = lambda **fields: trainees.view(row(**fields), RowTests.EMPLOYEE, None, departments=[SALES], today=TODAY)  # noqa: E731
        self.assertEqual((view(**passed)['section'], view(**passed)['passed_day']), ('passed', '2026-12-16'))
        self.assertEqual(view(**passed)['draft']['hire_date'], '2026-12-17')            # на линию выйдет с аккаунтом, а не в день аттестации
        self.assertIsNone(view(line_started_at=date(2026, 12, 15))['passed_day'])       # учится — ждать ещё нечего

    def test_who_opens_the_window(self):
        def scope(role, *, headed=(), hr=False, requested=None, own=SALES):
            return trainees_scope(role=role, requester_id=1, headed=frozenset(headed), hr=hr, requested=requested,
                                  is_admin_role=lambda value: value in ('admin', 'super_admin'),
                                  is_global_admin_requester=lambda value, _id: value == 'super_admin' or (value == 'admin' and not headed),
                                  department_scope_id_for_requester=lambda _id: own)

        for role in ('operator', 'trainee', 'trainer', 'marketing_manager'):
            self.assertIsNone(scope(role), role)
        self.assertEqual(scope('sv'), [SALES])
        self.assertEqual(scope('sv', requested=SUPPORT), [SALES])                        # чужой отдел СВ не назовёт
        self.assertEqual(scope('sv', own=None), [])                                      # СВ без отдела — никого, а не всех
        self.assertEqual(scope('admin', headed={FRONT, SALES}), [SALES, FRONT])
        self.assertEqual(scope('operator', headed={SALES}), [SALES])
        self.assertEqual(scope('admin', headed={FRONT, SALES}, requested=FRONT), [FRONT])
        self.assertEqual(scope('admin', headed={SALES}, requested=SUPPORT), [SALES])
        self.assertIs(scope('admin'), False)
        self.assertEqual(scope('super_admin', requested=SUPPORT), [SUPPORT])
        self.assertIs(scope('hr_manager', hr=True), False)
        self.assertEqual(scope('hr_manager', hr=True, headed={1499}, requested=SUPPORT), [SUPPORT])


class SamePersonTests(unittest.TestCase):
    def test_phone_is_enough(self):
        self.assertEqual(trainees.same_person(row(), operator(name='Кто-то Другой', phone='+7 705 555 05 05', hire_date=date(2020, 1, 1))), 'phone')
        self.assertEqual(trainees.same_person(row(card_phone=None, phone='8 705 555 05 05'), operator(name='Иной', phone='+77055550505')), 'phone')
        self.assertIsNone(trainees.same_person(row(card_phone=None), operator(name='Иной', phone=None)))         # пусто с пустым не совпадает

    def test_namesake_only_if_the_account_is_new_and_free(self):
        self.assertEqual(trainees.same_person(row(), operator()), 'name')
        self.assertEqual(trainees.same_person(row(name='Семёнова Алёна'), operator(name='Алена Семенова')), 'name')
        self.assertEqual(trainees.same_person(row(), operator(hire_date=date(2026, 12, 7))), 'name')             # ровно неделя до обучения
        self.assertIsNone(trainees.same_person(row(), operator(hire_date=date(2026, 12, 6))))
        self.assertIsNone(trainees.same_person(row(), operator(hire_date=None)))
        self.assertIsNone(trainees.same_person(row(training_day=None), operator()))
        self.assertIsNone(trainees.same_person(row(), operator(card_id=17)))                                     # это учётка другого кандидата
        self.assertIsNone(trainees.same_person(row(), operator(name='Касымов Тамерлан')))
        self.assertIsNone(trainees.same_person(row(name='Тимур'), operator(name='Тимур')))                       # одного имени мало


    def test_line_day_of_the_known_operator(self):
        day = lambda **fields: trainees.same_line_day(row(**fields.pop('row', {})), dict(operator(), **fields), TODAY)  # noqa: E731
        self.assertEqual(day(), date(2026, 12, 16))                                       # дата найма его учётки
        self.assertEqual(day(hire_date=date(2026, 12, 12)), date(2026, 12, 12))           # завели чуть раньше обучения — верим
        self.assertEqual(day(hire_date=date(2024, 5, 1)), date(2026, 12, 7))              # давняя учётка: смены за годы к карточке не относятся
        self.assertEqual(day(hire_date=None), TODAY)
        # Обучение ещё впереди или неизвестно, а человек уже работает.
        self.assertEqual(day(row={'training_day': date(2026, 12, 28)}), date(2026, 12, 16))
        self.assertEqual(day(row={'training_day': None}, hire_date=date(2024, 5, 1)), date(2026, 12, 10))


class RowTests(unittest.TestCase):
    EMPLOYEE = {'id': 700, 'name': 'Касымов Тимур', 'role': 'trainee', 'status': 'working', 'phone': '', 'city': '', 'birth_date': '02-09-2001',
                'hire_date': '14-12-2026', 'rate': 1.0, 'department_id': SUPPORT, 'direction_id': None, 'supervisor_id': None,
                'group_id': None, 'group_name': '', 'supervisor_name': None, 'sip_number': ''}

    def view(self, departments, **fields):
        return trainees.view(row(**fields), self.EMPLOYEE, None, departments=departments, today=TODAY)

    def test_draft_fills_what_is_known(self):
        draft = self.view([SALES])['draft']
        self.assertEqual((draft['role'], draft['status'], draft['name'], draft['rate']), ('operator', 'working', 'Касымов Тимур', 1.0))
        self.assertEqual((draft['birth_date'], draft['phone'], draft['city']), ('2001-09-02', '+77055550505', 'Алматы'))
        self.assertEqual(draft['hire_date'], '2026-12-17')                               # ещё учится — сегодня, а не старт обучения
        self.assertFalse({'id', 'group_id', 'group_name', 'supervisor_name'} & set(draft))
        self.assertEqual(self.view([SALES], line_started_at=date(2026, 12, 16))['draft']['hire_date'], '2026-12-16')
        own = trainees.view(row(), dict(self.EMPLOYEE, phone='+77055550099', city='Астана', birth_date=None), None, departments=[SALES], today=TODAY)['draft']
        self.assertEqual((own['phone'], own['city'], own['birth_date']), ('+77055550099', 'Астана', ''))

    def test_draft_department(self):
        self.assertEqual(self.view([SALES])['draft']['department_id'], SALES)
        self.assertEqual(self.view(None)['draft']['department_id'], SALES)
        self.assertEqual(self.view(None, vacancy_chosen=True)['draft']['department_id'], SUPPORT)
        self.assertEqual(self.view([FRONT, SUPPORT])['draft']['department_id'], SUPPORT)        # глава двух отделов: учат в третьем
        self.assertEqual(self.view([FRONT, SALES])['draft']['department_id'], SALES)
        self.assertIsNone(self.view([FRONT, 2000])['draft']['department_id'])
        self.assertIsNone(self.view([])['draft']['department_id'])

    def test_other_vacancy_is_only_for_the_department_window(self):
        self.assertTrue(self.view([SALES])['other_vacancy'])
        self.assertFalse(self.view([SUPPORT])['other_vacancy'])
        self.assertFalse(self.view([SALES, SUPPORT])['other_vacancy'])
        self.assertFalse(self.view(None)['other_vacancy'])
        self.assertFalse(self.view([SALES], vacancy_department_id=None)['other_vacancy'])

    def test_phone_of_the_card(self):
        for raw, shown in (('77055550505', '+77055550505'), ('8 705 555 05 05', '+77055550505'), (None, ''), ('', ''), ('нет', 'нет')):
            self.assertEqual(trainees.kz_phone(raw), shown, raw)


class PromotionHistoryTests(unittest.TestCase):
    """В «Истории изменений» — только то, что изменилось: форма присылает все поля разом."""

    def test_same_values_in_different_shapes(self):
        same = UsersMixin._same_user_value
        for old, new in ((None, ''), ('', None), (False, None), (None, False), (date(2026, 12, 14), '2026-12-14'), (1, 1.0), (0.75, 0.75),
                         (True, True), ('6101', '6101')):
            self.assertTrue(same(old, new), (old, new))
        for old, new in ((None, 0.75), (1.0, 0.75), (date(2026, 12, 14), '2026-12-15'), (False, True), ('6101', '6102'), ('а', None), (None, 10)):
            self.assertFalse(same(old, new), (old, new))


# ─── add_user и _trainee_to_operator ──────────────────────────────────────────

BOT = source_cache.monolith_flat_path()


class AddUserTests(unittest.TestCase):
    """Настоящая add_user на подменённой базе (обвязка — test_analytics_department_direction)."""

    def add(self, payload, outcome):
        calls = []
        real = dict(harness._operator(department_id=harness.SZOV, direction_id=70, group_id=10), **payload)
        db = harness._Db(harness.SUPER_ADMIN)
        requester = (1, None, 'Заводящий', 'super_admin', None)                          # порядок db.get_user: id, telegram_id, name, role
        namespace = {
            're': re, 'datetime': datetime, 'uuid': uuid, 'db': db, 'jsonify': lambda body: body,
            'logging': SimpleNamespace(error=lambda *args: calls.append(('error', args)), warning=lambda *_: None, info=lambda *_: None),
            'request': SimpleNamespace(get_json=lambda *_a, **_k: real), '_get_authenticated_requester': lambda: (1, requester, None),
            '_has_full_employee_accounting': lambda _id: False, '_is_employee_accounting_manager': lambda _id: False,
            '_sees_employee_accounting_lists': lambda _id: False, '_has_employee_accounting_user_grant': lambda *_a, **_k: False,
            '_headed_department_id': lambda _id: None, '_headed_department_ids': lambda _id: frozenset(),
            '_trainee_to_operator': lambda *args, **kwargs: (calls.append((args, kwargs)), outcome)[1],
        }
        for source in (harness._PROXY_STATUS_SOURCE, harness._REAL_DEFINITIONS, harness._ENDPOINT_CODE):
            exec(source, namespace)
        result = namespace['add_user']()
        status, body = (result[1], result[0]) if isinstance(result, tuple) else (200, result)
        return status, body, db, calls

    def test_trainee_is_promoted_instead_of_a_new_account(self):
        status, body, db, calls = self.add({'trainee_user_id': 700, 'sip_number': '6101'}, ({'login': 'trainee_700', 'card_moved': True}, None))
        self.assertEqual((status, body['id'], body['login'], body['password']), (200, 700, 'trainee_700', None))
        self.assertTrue(body['from_trainee'] and body['card_moved'])
        self.assertIn('оформлен из стажёров', body['message'])
        self.assertEqual((db.created, db.memberships), ([], []))                          # ни новой учётки, ни второй записи в группу
        (args, kwargs), = calls
        self.assertEqual(args[0], 700)
        self.assertEqual((args[1]['role'], args[1]['sip_number'], args[1]['department_id'], args[1]['direction_id']), ('operator', '6101', harness.SZOV, 70))
        self.assertNotIn('login', args[1])
        self.assertNotIn('password', args[1])
        self.assertEqual((kwargs['group']['id'], kwargs['requester_id'], kwargs['requester_name'], kwargs['any_department']), (10, 1, 'Заводящий', True))
        # Что передаёт add_user, то и принимает перевод: новое поле формы не потеряется молча.
        unknown = set(args[1]) - set(UsersMixin._PROMOTION_FIELDS) - {'name', 'role', 'department_id', 'supervisor_id'}
        self.assertEqual(unknown, set())

    def test_refusal_is_returned_as_is(self):
        status, body, db, _calls = self.add({'trainee_user_id': 700}, (None, ('Этот стажёр не из вашего отдела', 403)))
        self.assertEqual((status, body), (403, {'error': 'Этот стажёр не из вашего отдела'}))
        self.assertEqual(db.created, [])

    def test_without_trainee_everything_is_as_before(self):
        for empty in ({}, {'trainee_user_id': None}, {'trainee_user_id': ''}):
            status, body, db, calls = self.add(empty, None)
            self.assertEqual((status, calls, len(db.created), len(db.memberships)), (200, [], 1, 1), empty)
            self.assertTrue(body['login'].startswith('user_') and body['password'])
            self.assertEqual((body['from_trainee'], body['card_moved']), (False, None))
            self.assertEqual(db.created[0]['login'], body['login'])


class TraineeToOperatorTests(unittest.TestCase):
    """_trainee_to_operator: кого берём и что делаем с карточкой."""

    FIELDS = {'name': 'Касымов Тимур', 'role': 'operator', 'department_id': SALES, 'supervisor_id': 60, 'direction_id': 10, 'hire_date': '2026-12-16',
              'rate': 1.0}

    def call(self, *, found=True, promote=None, settle=None, service=True, any_department=False, group={'id': 100, 'name': 'Основа'}, trainee_id='700',
             **fields):
        log = {'promote': [], 'settle': []}

        class Db:
            TRAINEE_NAME_TAKEN, TRAINEE_GONE, TRAINEE_ALREADY_SET_UP = 'TRAINEE_NAME_TAKEN', 'TRAINEE_GONE', 'TRAINEE_ALREADY_SET_UP'

            def _get_cursor(self):
                return _Nothing()

            def promote_trainee_to_operator(self, user_id, **kwargs):
                log['promote'].append((user_id, kwargs))
                if promote:
                    raise promote
                return {'login': 'trainee_700', 'was_trainee': True}

        class Service:
            def trainee_settled(self, user_id, **kwargs):
                log['settle'].append((user_id, kwargs))
                if isinstance(settle, Exception):
                    raise settle
                return settle

        namespace = {'db': Db(), 'datetime': datetime, 'logging': logging.getLogger('test.silent'), '_HIRING': {'service': Service()} if service else {}}
        node = source_cache.function_copy(BOT, '_trainee_to_operator')
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(BOT), 'exec'), namespace)
        real = trainees.pending_one
        trainees.pending_one = lambda _cursor, user_id: row() if found and user_id == 700 else None
        try:
            result = namespace['_trainee_to_operator'](trainee_id, dict(self.FIELDS, **fields), group=group, requester_id=60, requester_name='СВ Продаж',
                                                       any_department=any_department)
        finally:
            trainees.pending_one = real
        return result, log

    def test_account_then_card(self):
        (result, error), log = self.call(settle={'card_id': 5, 'moved': True})
        self.assertIsNone(error)
        self.assertEqual((result['login'], result['card_moved']), ('trainee_700', True))
        (user_id, kwargs), = log['promote']
        self.assertEqual(user_id, 700)
        self.assertEqual({key: kwargs[key] for key in ('name', 'department_id', 'group_id', 'supervisor_id', 'sync_direction', 'changed_by')},
                         {'name': 'Касымов Тимур', 'department_id': SALES, 'group_id': 100, 'supervisor_id': 60, 'sync_direction': False, 'changed_by': 60})
        self.assertNotIn('role', kwargs)
        self.assertEqual(log['settle'], [(700, {'line_date': date(2026, 12, 16), 'department_id': SALES, 'by': 60, 'by_name': 'СВ Продаж',
                                                'group_name': 'Основа'})])

    def test_direction_comes_from_the_group_only_when_not_chosen(self):
        _result, log = self.call(direction_id=None)
        self.assertTrue(log['promote'][0][1]['sync_direction'])
        _result, log = self.call(group=None, direction_id=None)
        self.assertEqual((log['promote'][0][1]['group_id'], log['settle'][0][1]['group_name']), (None, None))

    def test_refusals(self):
        for kwargs, status, words in (
                ({'trainee_id': 'x'}, 400, 'неверно'), ({'role': 'trainee'}, 400, 'оператором'), ({'found': False}, 409, 'уже оформили'),
                ({'department_id': FRONT}, 403, 'не из вашего отдела'), ({'promote': ValueError('TRAINEE_NAME_TAKEN')}, 409, 'дополните ФИО'),
                ({'promote': ValueError('TRAINEE_GONE')}, 409, 'уже оформили'), ({'promote': ValueError('TRAINEE_ALREADY_SET_UP')}, 409, 'уже оформили')):
            (result, error), log = self.call(**kwargs)
            self.assertIsNone(result, kwargs)
            self.assertEqual(error[1], status, kwargs)
            self.assertIn(words, error[0], kwargs)
            self.assertEqual(log['settle'], [], kwargs)                                  # карточку без учётки не двигаем
        with self.assertRaises(ValueError):                                              # незнакомая ошибка — в общий 500, а не «уже оформили»
            self.call(promote=ValueError('Invalid employment_type'))
        # Админ и кадровик берут стажёра любого отдела.
        self.assertIsNone(self.call(department_id=FRONT, any_department=True)[0][1])

    def test_hiring_never_undoes_the_operator(self):
        (result, error), _log = self.call(settle=RuntimeError('воронка занята'))
        self.assertEqual((error, result['card_moved']), (None, False))
        (result, error), _log = self.call(settle=None)                                   # карточки нет — двигать нечего
        self.assertEqual((error, result['card_moved']), (None, None))
        (result, error), _log = self.call(service=False)
        self.assertEqual((error, result['card_moved']), (None, None))


class _Nothing:
    def __enter__(self):
        return None

    def __exit__(self, *_args):
        return False


class SiteWiringTests(unittest.TestCase):
    """Сайт: обе кнопки «Добавить…» начинают с окна, выбранный стажёр уходит на сервер, вторая дорога к форме закрыта."""

    def block(self, start, end):
        at = APP.index(start)
        return APP[at:APP.index(end, at)]

    def test_both_buttons_start_with_the_window(self):
        for name in ('openCreateManageUsersEmployee', 'openCreateManagedOperator'):
            body = self.block('const %s = () => {' % name, '\n            };')
            self.assertIn('startEmployeeCreate({', body)
            self.assertNotIn('setShowUserEditModal(true)', body, name)
        start = self.block('const startEmployeeCreate = ', '\n            };')
        self.assertIn("if (draft.role === 'operator') {", start)
        self.assertIn('setTraineePicker({ open: true, draft, departmentId, title });', start)
        self.assertIn('setTraineePicker(null);', start)                                  # отделу без линии — сразу форма

    def test_window_is_mounted_once_with_its_calls(self):
        self.assertEqual(APP.count('<TraineePicker'), 1)
        window = self.block('<TraineePicker', '/>')
        for line in ('request={traineePicker}', 'onForm={openEmployeeFormFromPicker}', 'load={loadPendingTrainees}',
                     "probe={() => fetch(pendingTraineesUrl, { credentials: 'omit' })}", 'confirmSame={closeSpareTraineeAccount}'):
            self.assertIn(line, window)
        self.assertIn('const pendingTraineesUrl = `${API_BASE_URL}/api/admin/employees/trainees`;', APP)

    def test_chosen_trainee_reaches_the_server(self):
        save = self.block('const saveUserChanges = async (editedUser) => {', "if (editedUser.id && editedUser.name && editedUser.name.trim() !== userToEdit?.name) {")
        self.assertIn('const traineeUserId = Number(editedUser.trainee_user_id) || null;', save)
        self.assertIn('trainee_user_id: traineeUserId || undefined,', save)
        self.assertIn('Number(u.id) !== traineeUserId', save)                            # сам себе стажёр не тёзка
        self.assertIn('if (data.card_moved === false) {', save)

    def test_form_opens_where_the_trainee_lacks_data(self):
        form = (ROOT / 'src' / 'components' / 'modals' / 'UserEditModal.jsx').read_text(encoding='utf-8')
        self.assertIn('setActiveTab(!base.id && base.trainee_user_id ? "general" : "data");', form)

    def test_one_more_starts_with_the_window_again(self):
        props = self.block('const userEditModalProps = {', '            };')
        self.assertIn('onCreateAnother: traineePicker?.form && traineePicker.form === userToEdit', props)
        self.assertIn('setTraineePicker((prev) => ({ ...prev, open: true, form: null }));', props)


if __name__ == '__main__':
    unittest.main()
