# -*- coding: utf-8 -*-
"""Роуты раздела «Учёт воды» — на подменённом слое запросов, без базы.

Что сторожится:
  * гейты: чужой отдел, QR, «колл-центр не выдаёт», «учёт ведёт руководитель»;
  * выдача перепроверяет право сама и при отказе НЕ пишет ничего — ни строки
    журнала, ни списания (db._get_cursor коммитит и то, что записано до 4xx);
  * вид выдачи, сменившийся за время открытого экрана, не выдаётся молча;
  * «Требуется закупка» уходит в Telegram один раз — на пересечении порога;
  * условия программы сохраняются целиком или не сохраняются вовсе;
  * выгрузка требует период и отдаёт журнал с телефоном и ID текстом.

SQL здесь не проверяется — его проверяет прогон на стенде с базой; зато
реальные `_office_row` и `rules` участвуют как есть.
"""

import sys
import unittest
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from flask import Flask
except ImportError:  # pragma: no cover
    Flask = None

try:
    from openpyxl import load_workbook
except ImportError:  # pragma: no cover
    load_workbook = None

from water import queries as water_queries  # noqa: E402
from water import routes as water_routes  # noqa: E402
from water import schema as water_schema  # noqa: E402

TODAY = date(2026, 9, 30)
NOW = datetime(2026, 9, 30, 12, 0)
ACCOUNT = 'c' * 32
ISSUER = 424  # офисник из списка владельца (water.access.ISSUER_USER_IDS)


def person(role='operator', department_code='front_office', headed_codes=(), user_id=ISSUER):
    return {
        'user_id': user_id, 'name': 'Сотрудник %d' % user_id, 'role': role,
        'department_id': 909, 'department_code': department_code, 'city': 'Алматы',
        'headed_department_ids': [909] if headed_codes else [],
        'headed_department_codes': list(headed_codes),
    }


def crm_driver(total=0, week=0, tariffs=('econom', 'business'), account=ACCOUNT, iin='900101300123'):
    return {
        'account_id': account, 'iin': iin, 'name': 'Тестов Тест', 'phone': '+77000000001',
        'park': 'Тестовый парк', 'park_id': 'p' * 32, 'car': 'Camry · 001AAA01',
        'tariffs': list(tariffs), 'work_status': 'working', 'is_blocked': False, 'fired': False,
        'registered_at': '2026-09-01', 'orders': {'total': total, 'week': week},
        'photo_control': {'status': None, 'checked_at': None},
        'info': {'driver': {'iin': iin}},
    }


class Store:
    """Память вместо базы: ровно те функции queries, что зовут роуты."""

    def __init__(self):
        self.settings = {
            'min_trips': 20, 'cooldown_days': 7, 'welcome_blocks': 1, 'activity_blocks': 1,
            'tariffs': ['business', 'ultimate'], 'low_threshold': 20, 'buy_threshold': 10,
            'notify_user_ids': [], 'updated_by_name': None, 'updated_at': None,
        }
        self.offices = {}
        self.issues = []
        self.movements = []
        self.flag_writes = 0
        self.locks = []
        self.recipients = [{'user_id': 5, 'name': 'Руководитель', 'chat_id': 555}]
        self.candidates = [{'id': 5, 'name': 'Руководитель', 'city': None, 'has_telegram': True}]
        self.directory = [
            {'id': 43, 'city': 'Алматы', 'name': 'Офис для подключения тарифа «Бизнес»', 'address': 'Байзакова 78А'},
            {'id': 47, 'city': 'Алматы', 'name': 'Офис Алматы №1', 'address': 'Жамбыла 172В'},
            {'id': 45, 'city': 'Алматы', 'name': 'Офис для подключения тарифа «Wolt»', 'address': 'Толе би 4'},
            {'id': 44, 'city': 'Астана', 'name': 'Офис для подключения тарифа «Бизнес»', 'address': 'Сарыарка 31'},
            {'id': 49, 'city': 'Астана', 'name': 'Офис Астана', 'address': 'Сарыарка 31'},
            {'id': 65, 'city': 'Шымкент', 'name': 'Офис Шымкент', 'address': 'Республики 17'},
        ]
        self.fail_welcome_unique = False
        # Доступ к выдаче по офисам: пары (user_id, water_office_id). None — у
        # офисника доступ к каждому заведённому офису: прежние тесты выдачи о
        # доступе не думают. Свои пары — в тестах доступа.
        self.grants = None
        self.access_tables = True
        self.access_log = []
        self.access_reads = []
        self.people = [{'id': ISSUER, 'name': 'Сотрудник 424', 'city': 'Алматы'},
                       {'id': 425, 'name': 'Сотрудник 425', 'city': 'Астана'}]
        # Выдача задним числом: остаток на момент (None — как сейчас в офисе),
        # пересчёт после момента, вызовы плана и сдвига.
        self.plan_stock = None
        self.plan_recount = None
        self.plan_calls = []
        self.shifts = []

    # офисы
    def add(self, stock=50, active=True, own_low=None, own_buy=None, wiki_id=47):
        office_id = len(self.offices) + 1
        wiki = next(item for item in self.directory if item['id'] == wiki_id)
        self.offices[office_id] = {
            'id': office_id, 'office_id': wiki_id, 'city': wiki['city'], 'name': wiki['name'],
            'address': wiki['address'], 'stock': stock, 'low_threshold': own_low,
            'buy_threshold': own_buy, 'is_active': active, 'created_at': NOW, 'updated_at': NOW,
        }
        return office_id

    def _row(self, raw, settings):
        return water_queries._office_row(
            tuple(raw[name] for name in water_queries._OFFICE_COLUMNS), settings)

    def get_settings(self, cursor):
        return dict(self.settings)

    def update_settings(self, cursor, fields, actor):
        self.settings.update(fields)
        return dict(self.settings)

    def list_offices(self, cursor, settings, include_inactive=False):
        return [self._row(raw, settings) for raw in self.offices.values()
                if include_inactive or raw['is_active']]

    def read_office(self, cursor, water_office_id, settings, for_update=False):
        raw = self.offices.get(int(water_office_id))
        return self._row(raw, settings) if raw else None

    def taken_office_ids(self, cursor):
        return {raw['office_id'] for raw in self.offices.values()}

    def directory_rows(self, cursor):
        return list(self.directory)

    def directory_office(self, cursor, office_id):
        return next((item for item in self.directory if item['id'] == office_id), None)

    def add_office(self, cursor, wiki_office, stock, low_threshold, buy_threshold, settings, actor):
        office_id = self.add(stock=stock, own_low=low_threshold, own_buy=buy_threshold,
                             wiki_id=wiki_office['id'])
        return self.read_office(cursor, office_id, settings)

    def update_office(self, cursor, water_office_id, fields, settings):
        self.offices[water_office_id].update(fields)
        return self.read_office(cursor, water_office_id, settings)

    def apply_movement(self, cursor, office, kind, delta, comment, actor, adjusts_intake=False):
        raw = self.offices[office['id']]
        raw['stock'] += delta
        movement = {'id': len(self.movements) + 1, 'kind': kind, 'delta': delta,
                    'stock_after': raw['stock'], 'comment': comment, 'adjusts_intake': adjusts_intake}
        self.movements.append(movement)
        return movement

    def list_movements(self, cursor, water_office_id, limit=30):
        return list(self.movements)

    def read_movement(self, cursor, movement_id):
        found = next((item for item in self.movements if item['id'] == int(movement_id)), None)
        return dict(found) if found else None

    def set_movement_adjusts_intake(self, cursor, movement_id, value, actor):
        found = next(item for item in self.movements if item['id'] == int(movement_id))
        found.update(adjusts_intake=value, adjusts_intake_by_name=actor.get('name'))
        self.flag_writes += 1
        return dict(found)

    # выдачи
    def lock_driver(self, cursor, account_id, iin=None):
        self.locks.append((account_id, iin))

    def person_history(self, cursor, account_id, iin=None, limit=20):
        rows = [item for item in self.issues
                if not item.get('canceled_at')
                and (item['driver_account_id'] == account_id or (iin and item.get('driver_iin') == iin))]
        return sorted(rows, key=lambda item: item['created_at'], reverse=True)

    def issue_for_cancel(self, cursor, issue_id, for_update=False):
        item = next((row for row in self.issues if row['id'] == int(issue_id)), None)
        if not item:
            return None
        return {'id': item['id'], 'water_office_id': item['water_office_id'],
                'driver_account_id': item['driver_account_id'], 'driver_iin': item.get('driver_iin'),
                'blocks': item['blocks'], 'canceled_at': item.get('canceled_at'),
                'created_at': item['created_at'], 'backfilled_at': item.get('backfilled_at')}

    def recount_after(self, cursor, water_office_id, moment):
        later = [item for item in self.movements if item['kind'] == 'recount'
                 and item.get('water_office_id', water_office_id) == water_office_id
                 and item.get('created_at', NOW) > moment]
        return (later[0]['id'], later[0].get('created_at', NOW)) if later else None

    def cancel_issue(self, cursor, issue, reason, actor):
        item = next(row for row in self.issues if row['id'] == issue['id'])
        item.update(canceled_at=NOW, canceled_by_name=actor.get('name'), cancel_reason=reason)
        self.offices[item['water_office_id']]['stock'] += item['blocks']
        return dict(item, created_at=item['created_at'].isoformat(), canceled_at=NOW.isoformat())

    def create_issue(self, cursor, office, driver, verdict, blocks, actor):
        if self.fail_welcome_unique and verdict['kind'] == 'welcome':
            from psycopg2 import errors
            raise errors.UniqueViolation('uq_water_welcome_account')
        raw = self.offices[office['id']]
        raw['stock'] -= blocks
        item = {
            'id': len(self.issues) + 1, 'water_office_id': office['id'], 'city': office['city'],
            'office_name': office['name'], 'kind': verdict['kind'], 'blocks': blocks,
            'stock_after': raw['stock'], 'driver_account_id': driver['account_id'],
            'driver_iin': driver.get('iin'), 'driver_name': driver.get('name'),
            'driver_phone': driver.get('phone'), 'driver_park': driver.get('park'),
            'driver_park_id': driver.get('park_id'), 'driver_tariffs': driver.get('tariffs'),
            'orders_total': driver['orders']['total'], 'orders_counted': verdict['trips'],
            'orders_basis': verdict['trips_basis'], 'issued_by': actor['user_id'],
            'fk_source': verdict.get('fk') if verdict['kind'] == 'welcome' else None,
            'issued_by_name': actor.get('name'), 'created_at': NOW,
        }
        self.issues.append(item)
        return dict(item, created_at=NOW.isoformat())

    # выдача задним числом: SQL плана проверяет test_water_backfill_postgres.py,
    # здесь план — заготовка теста (остаток до, пересчёт, нехватка).
    def backfill_plan(self, cursor, water_office_id, moment, blocks):
        self.plan_calls.append((water_office_id, moment, blocks))
        before = self.offices[water_office_id]['stock'] if self.plan_stock is None else self.plan_stock
        plan = {'stock_before': before, 'stock_after': before - blocks, 'issue_ids': [],
                'intake_ids': [], 'recount': self.plan_recount, 'shortage': None}
        if before - blocks < 0:
            plan['shortage'] = {'at': moment.isoformat(), 'stock': before}
        return plan

    def apply_backfill_shift(self, cursor, office, plan, blocks):
        self.shifts.append((office['id'], blocks, plan['recount']))
        if not plan['recount']:
            self.offices[office['id']]['stock'] -= blocks

    def create_backfill_issue(self, cursor, office, driver, verdict, blocks, moment, stock_after,
                              orders_total, info, issuer, actor, comment):
        if self.fail_welcome_unique:
            from psycopg2 import errors
            raise errors.UniqueViolation('uq_water_welcome_account')
        item = {
            'id': len(self.issues) + 1, 'water_office_id': office['id'], 'city': office['city'],
            'office_name': office['name'], 'kind': verdict['kind'], 'blocks': blocks,
            'stock_after': stock_after, 'driver_account_id': driver['account_id'],
            'driver_iin': driver.get('iin'), 'driver_name': driver.get('name'),
            'orders_total': orders_total,
            'orders_counted': verdict['trips'] if verdict.get('trips_exact') is not False else None,
            'orders_basis': verdict['trips_basis'] if verdict.get('trips_exact') is not False else None,
            'fk_source': verdict.get('fk') if verdict['kind'] == 'welcome' else None,
            'issued_by': issuer['id'], 'issued_by_name': issuer.get('name'), 'created_at': moment,
            'backfilled_at': NOW, 'backfilled_by': actor['user_id'],
            'backfilled_by_name': actor.get('name'), 'backfill_comment': comment, 'driver_info': info,
        }
        self.issues.append(item)
        return dict(item, created_at=moment.isoformat(), backfilled_at=NOW.isoformat())

    def issues_before(self, cursor, account_id, iin, moment):
        person = [item for item in self.issues if not item.get('canceled_at')
                  and (item['driver_account_id'] == account_id or (iin and item.get('driver_iin') == iin))]
        before = [item for item in person if item['created_at'] <= moment]
        same_minute = {}
        for item in sorted(person, key=lambda row: (row['created_at'], row['id'])):
            if moment <= item['created_at'] < moment + timedelta(minutes=1):
                same_minute.setdefault(item['kind'], item)
        return {'person': max(before, key=lambda item: item['created_at']) if before else None,
                'same_minute': same_minute}

    def office_issuers(self, cursor, water_office_id):
        known = {person['id']: person for person in self.people}
        if self.grants is None:
            return list(self.people)
        return [known[user] for user, office in sorted(self.grants)
                if office == water_office_id and user in known]

    def list_issues(self, cursor, filters, limit=50, offset=0):
        return list(self.issues), len(self.issues)

    def issues_for_export(self, cursor, filters, limit):
        return [dict(item, created_at=item['created_at'].isoformat()) for item in self.issues], len(self.issues)

    def filter_values(self, cursor):
        return {'staff': [], 'parks': []}

    def dashboard(self, cursor, settings, date_from, date_to, today):
        return []

    def notify_candidates(self, cursor):
        return list(self.candidates)

    def front_office_head_ids(self, cursor):
        return []

    def notify_recipients(self, cursor, settings):
        return list(self.recipients)

    # доступ по офисам
    def access_ready(self, cursor):
        return self.access_tables

    def issue_office_ids(self, cursor, user_id):
        self.access_reads.append(user_id)
        if not self.access_tables:
            return []
        if self.grants is None:
            return sorted(self.offices)
        return sorted(office for user, office in self.grants if user == user_id)

    def access_state(self, cursor):
        known = {person['id'] for person in self.people}
        offices = [{'id': raw['id'], 'city': raw['city'], 'name': raw['name'], 'address': raw['address'],
                    'user_ids': sorted(user for user, office in (self.grants or set())
                                       if office == raw['id'] and user in known),
                    'changed': None}
                   for raw in self.offices.values() if raw['is_active']]
        return {'offices': offices, 'people': [dict(person) for person in self.people]}

    def apply_access_changes(self, cursor, grants, revokes, actor):
        self.grants = set(self.grants or set())
        changed = []
        for pair in grants:
            if pair not in self.grants:
                self.grants.add(pair)
                changed.append(pair + (True,))
        for pair in revokes:
            if pair in self.grants:
                self.grants.discard(pair)
                changed.append(pair + (False,))
        self.access_log.extend(item + (actor['user_id'],) for item in changed)
        return changed


class FakeDb:
    def __init__(self):
        self.commits = 0
        self.rollbacks = 0
        self.open = 0

    @contextmanager
    def _get_cursor(self):
        self.open += 1
        try:
            yield object()
        except Exception:
            self.rollbacks += 1
            raise
        finally:
            self.open -= 1
        self.commits += 1


@unittest.skipIf(Flask is None, 'Flask не установлен')
class _Base(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.db = FakeDb()
        self.viewer = person()
        self.qr_ok = True
        self.sent = []
        self.crm = crm_driver()
        store = self.store
        patches = {
            'load_access_context': lambda cursor, user_id: dict(self.viewer),
            'today_almaty': lambda: TODAY,
            'now_almaty': lambda: NOW,
            'directory': store.directory_rows,
        }
        for name in ('get_settings', 'update_settings', 'list_offices', 'read_office',
                     'taken_office_ids', 'directory_office', 'add_office', 'update_office',
                     'apply_movement', 'list_movements', 'read_movement',
                     'set_movement_adjusts_intake', 'lock_driver', 'person_history',
                     'create_issue', 'list_issues', 'issues_for_export', 'filter_values',
                     'issue_for_cancel', 'cancel_issue',
                     'dashboard', 'notify_candidates', 'front_office_head_ids',
                     'notify_recipients', 'access_ready', 'issue_office_ids', 'access_state',
                     'apply_access_changes', 'backfill_plan', 'apply_backfill_shift',
                     'create_backfill_issue', 'office_issuers', 'issues_before', 'recount_after'):
            patches[name] = getattr(store, name)
        patcher = mock.patch.multiple(water_queries, **patches)
        patcher.start()
        self.addCleanup(patcher.stop)
        ready = mock.patch.object(water_schema, 'schema_is_ready', lambda cursor: True)
        ready.start()
        self.addCleanup(ready.stop)

        self.lookup_override = None

        def lookup(raw):
            if self.lookup_override:
                return self.lookup_override(raw)
            if not raw:
                raise water_routes.water_driver.DriverLookupError('Вставьте ссылку', code='bad_account_id', status=400)
            return dict(self.crm, orders=dict(self.crm['orders']))

        # Заказы за даты из CRM: число или исключение; вызовы — с открытыми
        # в этот момент курсорами базы (запрос обязан идти вне транзакции).
        self.period_count = None
        self.period_calls = []
        # Что успело случиться, пока CRM отвечала: выдача соседнего офиса,
        # отмена — между пред-чтением истории и замком.
        self.period_hook = None

        def count_orders(account_id, date_from, date_to):
            self.period_calls.append((account_id, date_from, date_to, self.db.open))
            if self.period_hook:
                self.period_hook()
            if isinstance(self.period_count, Exception):
                raise self.period_count
            return self.period_count

        def send(chat_id, text, parse_mode=None, reply_markup=None):
            self.sent.append((chat_id, text, reply_markup))

            class _Ok:
                status_code = 200
            return _Ok()

        app = Flask(__name__)
        app.register_blueprint(water_routes.build_water_blueprint(
            db=self.db,
            require_api_key=lambda f: f,
            build_cors_preflight_response=lambda: ('', 204),
            resolve_requester=lambda: (self.viewer['user_id'], None, None),
            sensitive_access_granted=lambda _uid: self.qr_ok,
            send_telegram=send,
            web_app_base_url='https://example.invalid/OTP',
            driver_lookup=lookup,
            orders_counter=count_orders,
        ))
        app.config['TESTING'] = True
        self.client = app.test_client()

    def issue(self, **body):
        body.setdefault('link', ACCOUNT)
        # ФК нового водителя CRM у тестового водителя не знает — сотрудник
        # подтверждает его отметкой. Отказ без отметки — FkTests.
        body.setdefault('fk_confirmed', True)
        return self.client.post('/api/water/issues', json=body)


class GateTests(_Base):
    def test_other_department_is_closed(self):
        self.viewer = person(department_code='marketing')
        response = self.client.get('/api/water/ping')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()['code'], 'WATER_SECTION_CLOSED')

    def test_operator_without_qr_is_stopped(self):
        self.qr_ok = False
        response = self.client.get('/api/water/offices')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()['code'], 'SENSITIVE_ACCESS_REQUIRED')

    def test_call_centre_checks_but_does_not_issue(self):
        self.viewer = person(department_code='szov')
        office_id = self.store.add()
        check = self.client.post('/api/water/check', json={'link': ACCOUNT})
        self.assertEqual(check.status_code, 200)
        self.assertTrue(check.get_json()['verdict']['allowed'])
        response = self.issue(water_office_id=office_id)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()['code'], 'WATER_ISSUE_FORBIDDEN')
        self.assertEqual(self.store.issues, [])

    def test_sales_check_but_do_not_issue(self):
        """ОП — права колл-центра СЗоВ (02.10.2026): проверка есть, выдачи нет."""
        self.viewer = person(department_code='op')
        office_id = self.store.add()
        check = self.client.post('/api/water/check', json={'link': ACCOUNT})
        self.assertEqual(check.status_code, 200)
        response = self.issue(water_office_id=office_id)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()['code'], 'WATER_ISSUE_FORBIDDEN')
        self.assertEqual(self.store.issues, [])

    def test_front_office_operator_does_not_manage(self):
        office_id = self.store.add()
        for method, url, body in (
                ('put', '/api/water/settings', {'min_trips': 5}),
                ('post', '/api/water/offices', {'office_id': 65, 'stock': 1}),
                ('post', '/api/water/offices/%d/intake' % office_id, {'blocks': 5}),
                ('post', '/api/water/offices/%d/recount' % office_id, {'stock': 5, 'comment': 'x'}),
                ('patch', '/api/water/movements/1', {'adjusts_intake': True}),
                ('patch', '/api/water/offices/%d' % office_id, {'low_threshold': 5})):
            response = getattr(self.client, method)(url, json=body)
            self.assertEqual(response.status_code, 403, url)
            self.assertEqual(response.get_json()['code'], 'WATER_MANAGE_FORBIDDEN')
        self.assertEqual(self.store.settings['min_trips'], 20)
        self.assertEqual(self.store.offices[office_id]['stock'], 50)
        self.assertEqual(self.store.flag_writes, 0)

    def test_ping_carries_capabilities_and_public_settings(self):
        body = self.client.get('/api/water/ping').get_json()
        self.assertTrue(body['capabilities']['can_issue'])
        self.assertFalse(body['capabilities']['can_view_journal'])
        self.assertNotIn('notify_user_ids', body['settings'])


class CheckTests(_Base):
    def test_check_answers_without_iin_and_crm_snapshot(self):
        office_id = self.store.add()
        body = self.client.post('/api/water/check',
                                json={'link': ACCOUNT, 'water_office_id': office_id}).get_json()
        self.assertNotIn('iin', body['driver'])
        self.assertNotIn('info', body['driver'])
        self.assertEqual(body['verdict']['kind'], 'welcome')
        self.assertEqual(body['verdict']['stock'], 50)

    def test_crm_outage_does_not_suggest_manual_entry(self):
        """Текст клиента CRM писался для «Посылок» («…или заполните вручную»);
        у воды ручного пути нет — право решает CRM."""
        def down(raw):
            raise water_routes.water_driver.DriverLookupError(
                'CRM не ответила — попробуйте ещё раз или заполните вручную',
                code='crm_unavailable', status=502)
        self.lookup_override = down
        response = self.client.post('/api/water/check', json={'link': ACCOUNT})
        self.assertEqual(response.status_code, 502)
        self.assertNotIn('вручную', response.get_json()['error'])

    def test_crm_error_is_passed_through_with_its_status(self):
        response = self.client.post('/api/water/check', json={'link': ''})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()['code'], 'bad_account_id')


class IssueTests(_Base):
    def test_welcome_issue_writes_the_journal_and_takes_the_stock(self):
        office_id = self.store.add(stock=50)
        response = self.issue(water_office_id=office_id, kind='welcome')
        self.assertEqual(response.status_code, 201, response.get_json())
        body = response.get_json()
        self.assertEqual(body['issue']['kind'], 'welcome')
        self.assertEqual(body['office']['stock'], 49)
        self.assertEqual(self.store.offices[office_id]['stock'], 49)
        self.assertEqual(len(self.store.issues), 1)
        self.assertEqual(self.store.locks, [(ACCOUNT, '900101300123')])
        # Вердикт после выдачи — уже без права: второй приветственный не положен.
        self.assertFalse(body['verdict']['allowed'])

    def test_refusal_writes_nothing(self):
        office_id = self.store.add(stock=50)
        self.crm = crm_driver(total=500, week=3)
        response = self.issue(water_office_id=office_id)
        self.assertEqual(response.status_code, 409)
        body = response.get_json()
        self.assertEqual(body['code'], 'WATER_NOT_ELIGIBLE')
        self.assertIn('менее 20 поездок', body['error'])
        self.assertEqual(self.store.issues, [])
        self.assertEqual(self.store.offices[office_id]['stock'], 50)

    def test_second_welcome_is_refused(self):
        office_id = self.store.add(stock=50)
        self.assertEqual(self.issue(water_office_id=office_id).status_code, 201)
        response = self.issue(water_office_id=office_id)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(len(self.store.issues), 1)

    def test_same_person_in_another_park_gets_no_second_welcome(self):
        office_id = self.store.add(stock=50)
        self.assertEqual(self.issue(water_office_id=office_id).status_code, 201)
        self.crm = crm_driver(account='d' * 32)  # тот же ИИН, другой аккаунт
        response = self.issue(water_office_id=office_id, link='d' * 32)
        self.assertEqual(response.status_code, 409)

    def test_kind_changed_while_the_screen_was_open(self):
        """Человек нажал «Выдать приветственный», а водитель уже выполнил заказ."""
        office_id = self.store.add(stock=50)
        self.crm = crm_driver(total=30, week=30)
        response = self.issue(water_office_id=office_id, kind='welcome')
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()['code'], 'WATER_VERDICT_CHANGED')
        self.assertEqual(self.store.issues, [])

    def test_more_blocks_than_allowed_is_refused_before_writing(self):
        office_id = self.store.add(stock=50)
        response = self.issue(water_office_id=office_id, blocks=2)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()['code'], 'WATER_BLOCKS_TOO_MANY')
        self.assertEqual(self.store.issues, [])

    def test_stock_that_ran_out_meanwhile_says_so_and_sends_a_fresh_verdict(self):
        """Настройки дают 2 блока, на экране было 3, сосед успел выдать —
        осталась одна. Ответ называет полку, а не правило, и несёт вердикт."""
        self.store.settings['activity_blocks'] = 2
        office_id = self.store.add(stock=1)
        self.crm = crm_driver(total=500, week=30)
        response = self.issue(water_office_id=office_id, blocks=2)
        self.assertEqual(response.status_code, 400)
        body = response.get_json()
        self.assertEqual(body['error'], 'В офисе осталось 1 блок')
        self.assertEqual(body['verdict']['blocks_max'], 1)
        self.assertEqual(self.store.issues, [])

    def test_setting_ceiling_reads_in_genitive(self):
        office_id = self.store.add(stock=50)
        response = self.issue(water_office_id=office_id, blocks=2)
        self.assertEqual(response.get_json()['error'], 'За одну выдачу — не больше 1 блока')

    def test_crm_acronym_keeps_its_case_in_the_refusal(self):
        office_id = self.store.add(stock=50)
        self.crm = dict(crm_driver(), orders={'total': None, 'week': None})
        body = self.issue(water_office_id=office_id).get_json()
        self.assertIn('Выдать воду нельзя: CRM не отдала', body['error'])

    def test_bad_blocks_value(self):
        office_id = self.store.add()
        for value in (0, -1, 'два', 1.5):
            response = self.issue(water_office_id=office_id, blocks=value)
            self.assertEqual(response.status_code, 400, value)
        self.assertEqual(self.store.issues, [])

    def test_empty_office_is_refused(self):
        office_id = self.store.add(stock=0)
        response = self.issue(water_office_id=office_id)
        self.assertEqual(response.status_code, 409)
        self.assertIn('в офисе нет воды', response.get_json()['error'])

    def test_inactive_office_is_not_found(self):
        office_id = self.store.add(active=False)
        self.assertEqual(self.issue(water_office_id=office_id).status_code, 404)

    def test_office_is_required(self):
        self.assertEqual(self.issue().status_code, 400)

    def test_race_on_welcome_is_a_clean_409(self):
        self.store.fail_welcome_unique = True
        office_id = self.store.add()
        response = self.issue(water_office_id=office_id)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()['code'], 'WATER_WELCOME_TAKEN')
        self.assertEqual(self.db.rollbacks, 1)


class TripsSinceLastIssueTests(_Base):
    """Поездки с прошлой выдачи (21.10.2026): по заказам с временем, а не по
    разнице счётчика `total` CRM — тот оказался окном около полугода."""

    LAST = datetime(2026, 9, 20, 12, 0)  # 10 дней назад: раньше окна «7 дней»

    def setUp(self):
        super().setUp()
        self.office_id = self.store.add(stock=50)
        self.store.issues.append({
            'id': 1, 'water_office_id': self.office_id, 'kind': 'activity', 'blocks': 1,
            'driver_account_id': ACCOUNT, 'driver_iin': '900101300123', 'orders_today': 3,
            'office_name': 'Офис Алматы №1', 'city': 'Алматы', 'created_at': self.LAST,
        })
        window_from = NOW - timedelta(days=7)
        times = [(window_from + timedelta(hours=10 * n)).strftime('%Y-%m-%d %H:%M:%S')
                 for n in range(1, 13)]
        self.crm = dict(crm_driver(total=3951, week=12),
                        order_times=times)
        self.crm['orders'] = dict(self.crm['orders'],
                                  window_from=window_from.strftime('%Y-%m-%d %H:%M:%S'))

    def test_check_asks_crm_for_the_days_since_the_issue(self):
        self.period_count = 24
        body = self.client.post('/api/water/check', json={'link': ACCOUNT}).get_json()
        self.assertEqual(self.period_calls, [(ACCOUNT, '2026-09-20', '2026-09-30', 0)])
        self.assertTrue(body['verdict']['allowed'], body['verdict'])
        self.assertEqual(body['verdict']['trips'], 21)
        self.assertEqual(body['verdict']['trips_basis'], 'since_last')
        self.assertNotIn('order_times', body['driver'])

    def test_issue_asks_crm_outside_the_transaction_and_writes_the_count(self):
        self.period_count = 24
        response = self.issue(water_office_id=self.office_id)
        self.assertEqual(response.status_code, 201, response.get_json())
        self.assertEqual(len(self.period_calls), 1)
        self.assertEqual(self.period_calls[0][3], 0)
        written = self.store.issues[-1]
        self.assertEqual((written['orders_counted'], written['orders_basis']), (21, 'since_last'))
        self.assertEqual(self.store.offices[self.office_id]['stock'], 49)

    def test_crm_silence_refuses_with_a_retry_and_writes_nothing(self):
        self.period_count = water_routes.water_driver.DriverLookupError(
            'CRM не ответила', code='crm_unavailable', status=502)
        response = self.issue(water_office_id=self.office_id)
        self.assertEqual(response.status_code, 409)
        body = response.get_json()
        self.assertEqual(body['code'], 'WATER_NOT_ELIGIBLE')
        self.assertIn('CRM не отдала число поездок с прошлой выдачи', body['error'])
        self.assertEqual(len(self.store.issues), 1)
        self.assertEqual(self.store.offices[self.office_id]['stock'], 50)

    def test_too_few_trips_since_the_issue_is_refused_with_the_number(self):
        self.period_count = 22
        response = self.issue(water_office_id=self.office_id)
        self.assertEqual(response.status_code, 409)
        self.assertIn('менее 20 поездок с прошлой выдачи — сейчас 19', response.get_json()['error'])

    def seed(self, issue_id, created_at, orders_today=3):
        item = dict(self.store.issues[0], id=issue_id, created_at=created_at, orders_today=orders_today)
        self.store.issues.append(item)
        return item

    def test_neighbour_issue_while_crm_answers_is_seen_under_the_lock(self):
        """Соседний офис выдал воду, пока CRM считала поездки: под замком
        история читается заново — второй выдачи нет, остаток цел."""
        self.period_count = 24
        self.period_hook = lambda: self.seed(2, NOW)
        response = self.issue(water_office_id=self.office_id)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()['code'], 'WATER_NOT_ELIGIBLE')
        self.assertIn('прошло 0 дней из 7', response.get_json()['error'])
        self.assertEqual(len(self.store.issues), 2)
        self.assertEqual(self.store.offices[self.office_id]['stock'], 50)

    def test_cancel_while_crm_answers_asks_to_check_again(self):
        """Руководитель отменил прошлую выдачу, пока CRM считала поездки с
        неё: ответ был на другой вопрос. Не «CRM не отдала», а «проверьте ещё
        раз» — и без вердикта, чтобы экран проверил водителя заново."""
        self.seed(2, datetime(2026, 9, 10, 12, 0))
        self.period_count = 24

        def cancel():
            self.store.issues[0]['canceled_at'] = NOW
        self.period_hook = cancel
        response = self.issue(water_office_id=self.office_id)
        self.assertEqual(response.status_code, 409)
        body = response.get_json()
        self.assertEqual(body['code'], 'WATER_VERDICT_CHANGED')
        self.assertNotIn('verdict', body)
        self.assertEqual(len(self.store.issues), 2)
        self.assertEqual(self.store.offices[self.office_id]['stock'], 50)

    def test_cancel_before_the_lock_without_a_crm_request(self):
        """Пред-чтение посчитало по списку (выдача внутри окна), а под замком
        её уже отменили и нужна CRM за даты, которой не спрашивали."""
        listed = self.seed(2, datetime(2026, 9, 23, 12, 30))
        original = self.store.person_history
        calls = []

        def history(cursor, account_id, iin=None, limit=20):
            rows = original(cursor, account_id, iin, limit)
            if not calls:
                calls.append(1)
                listed['canceled_at'] = NOW
            return rows
        with mock.patch.object(water_queries, 'person_history', history):
            response = self.issue(water_office_id=self.office_id)
        self.assertEqual(self.period_calls, [])
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()['code'], 'WATER_VERDICT_CHANGED')
        self.assertEqual(self.store.offices[self.office_id]['stock'], 50)

    def test_full_week_needs_no_request(self):
        self.crm['orders'] = dict(self.crm['orders'], week=25)
        self.crm['order_times'] = self.crm['order_times'] * 3
        response = self.issue(water_office_id=self.office_id)
        self.assertEqual(response.status_code, 201, response.get_json())
        self.assertEqual(self.period_calls, [])

    def test_issue_inside_the_week_is_counted_from_the_list(self):
        """Случай 21.10.2026: выдача на седьмой день, все её поездки — в списке
        заказов CRM за 7 дней; запрос за даты не нужен."""
        self.store.issues[0]['created_at'] = datetime(2026, 9, 23, 12, 0)
        window_from = datetime(2026, 9, 23, 11, 0)
        self.crm['orders'] = dict(self.crm['orders'], week=173,
                                  window_from=window_from.strftime('%Y-%m-%d %H:%M:%S'))
        self.crm['order_times'] = [
            (datetime(2026, 9, 23, 12, 10) + timedelta(minutes=55 * n)).strftime('%Y-%m-%d %H:%M:%S')
            for n in range(173)]
        response = self.issue(water_office_id=self.office_id)
        self.assertEqual(response.status_code, 201, response.get_json())
        self.assertEqual(self.period_calls, [])
        self.assertEqual(self.store.issues[-1]['orders_counted'], 173)


class FkTests(_Base):
    """«У новых водителей обязательно должен быть пройден ФК» (30.09.2026)."""

    def test_welcome_without_confirmation_is_refused_and_writes_nothing(self):
        office_id = self.store.add(stock=50)
        response = self.issue(water_office_id=office_id, fk_confirmed=False)
        self.assertEqual(response.status_code, 409)
        self.assertIn('подтвердите, что водитель прошёл ФК', response.get_json()['error'])
        self.assertEqual(self.store.issues, [])
        self.assertEqual(self.store.offices[office_id]['stock'], 50)

    def test_confirmation_is_recorded(self):
        office_id = self.store.add(stock=50)
        self.assertEqual(self.issue(water_office_id=office_id).status_code, 201)
        self.assertEqual(self.store.issues[0]['fk_source'], 'confirmed')

    def test_passed_in_crm_needs_no_confirmation(self):
        office_id = self.store.add(stock=50)
        self.crm = dict(crm_driver(), photo_control={'status': 'passed', 'checked_at': None})
        self.assertEqual(self.issue(water_office_id=office_id, fk_confirmed=False).status_code, 201)
        self.assertEqual(self.store.issues[0]['fk_source'], 'passed')

    def test_failed_in_crm_cannot_be_overridden_by_the_toggle(self):
        office_id = self.store.add(stock=50)
        self.crm = dict(crm_driver(), photo_control={'status': 'failed', 'checked_at': None})
        response = self.issue(water_office_id=office_id, fk_confirmed=True)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.store.issues, [])

    def test_only_a_real_true_counts_as_confirmation(self):
        office_id = self.store.add(stock=50)
        self.assertEqual(self.issue(water_office_id=office_id, fk_confirmed='yes').status_code, 409)


class CancelTests(_Base):
    """Отмена ошибочной выдачи (01.10.2026): руководитель, с причиной, блоки
    возвращаются, водителю выдача больше не засчитывается."""

    def setUp(self):
        super().setUp()
        self.office_id = self.store.add(stock=10)
        self.assertEqual(self.issue(water_office_id=self.office_id).status_code, 201)
        self.issue_id = self.store.issues[0]['id']
        self.viewer = person(role='admin', headed_codes=('front_office',))

    def cancel(self, **body):
        return self.client.post('/api/water/issues/%d/cancel' % self.issue_id, json=body)

    def test_front_office_cannot_cancel(self):
        self.viewer = person()
        response = self.cancel(reason='ошиблись')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()['code'], 'WATER_MANAGE_FORBIDDEN')
        self.assertIsNone(self.store.issues[0].get('canceled_at'))

    def test_reason_is_required_and_nothing_changes_without_it(self):
        for body in ({}, {'reason': '   '}):
            response = self.cancel(**body)
            self.assertEqual(response.get_json()['code'], 'WATER_CANCEL_REASON_REQUIRED')
        self.assertIsNone(self.store.issues[0].get('canceled_at'))
        self.assertEqual(self.store.offices[self.office_id]['stock'], 9)

    def test_cancel_returns_the_blocks_and_marks_the_row(self):
        response = self.cancel(reason='ошиблись водителем')
        self.assertEqual(response.status_code, 200, response.get_json())
        body = response.get_json()
        self.assertEqual(body['office']['stock'], 10)
        self.assertEqual(body['issue']['cancel_reason'], 'ошиблись водителем')
        self.assertTrue(body['issue']['canceled_at'])
        self.assertEqual(self.store.locks[-1], (ACCOUNT, '900101300123'))

    def test_second_cancel_is_refused(self):
        self.assertEqual(self.cancel(reason='ошиблись').status_code, 200)
        response = self.cancel(reason='ещё раз')
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.store.offices[self.office_id]['stock'], 10)

    def test_unknown_issue_is_404(self):
        self.issue_id = 999
        self.assertEqual(self.cancel(reason='x').status_code, 404)

    def test_canceled_welcome_can_be_issued_again(self):
        """Ради этого отмена и нужна: ошибочная выдача не должна закрывать
        водителю приветственный блок."""
        self.cancel(reason='не тот водитель')
        self.viewer = person()
        response = self.issue(water_office_id=self.office_id)
        self.assertEqual(response.status_code, 201, response.get_json())
        self.assertEqual(response.get_json()['issue']['kind'], 'welcome')


def manager():
    """Руководитель регионов / фронт-офисов — глава отдела «Фронт офисы»."""
    return person(role='admin', headed_codes=('front_office',))


class PerimeterTests(_Base):
    """Кому открыт раздел и журнал (решение владельца 01.10.2026)."""

    JOURNAL = ('/api/water/issues', '/api/water/filters',
               '/api/water/issues/export?date_from=2026-09-01&date_to=2026-09-30')

    def test_office_staff_outside_the_list_are_closed(self):
        self.viewer = person(user_id=10)
        response = self.client.get('/api/water/ping')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()['code'], 'WATER_SECTION_CLOSED')

    def test_listed_office_staff_issue_under_their_own_name(self):
        office_id = self.store.add(stock=5)
        self.assertEqual(self.issue(water_office_id=office_id).status_code, 201)
        self.assertEqual(self.store.issues[0]['issued_by'], ISSUER)

    def test_tez_is_closed_even_for_its_head(self):
        for viewer in (person(department_code='tez'),
                       person(role='admin', department_code='tez', headed_codes=('tez',))):
            self.viewer = viewer
            response = self.client.get('/api/water/ping')
            self.assertEqual(response.status_code, 403, viewer)
            self.assertEqual(response.get_json()['code'], 'WATER_SECTION_CLOSED')

    def test_trainer_of_call_centre_gets_in_like_operators(self):
        self.viewer = person(role='trainer', department_code='szov')
        body = self.client.get('/api/water/ping').get_json()
        self.assertTrue(body['capabilities']['can_open'])
        self.assertFalse(body['capabilities']['can_issue'])
        self.assertEqual(self.client.post('/api/water/check', json={'link': ACCOUNT}).status_code, 200)

    def test_journal_is_closed_to_issuers_and_the_call_centre(self):
        for viewer in (person(), person(role='sv', department_code='szov'),
                       person(role='admin', department_code='szov', headed_codes=('szov',)),
                       person(role='admin', department_code='op', headed_codes=('op',))):
            self.viewer = viewer
            for url in self.JOURNAL:
                response = self.client.get(url)
                self.assertEqual(response.status_code, 403, (viewer['role'], url))
                self.assertEqual(response.get_json()['code'], 'WATER_JOURNAL_FORBIDDEN')

    def test_journal_is_open_to_the_manager_and_super_admin(self):
        for viewer in (manager(), person(role='super_admin', department_code='szov')):
            self.viewer = viewer
            for url in self.JOURNAL[:2]:
                self.assertEqual(self.client.get(url).status_code, 200, (viewer['role'], url))


class BuyAlertTests(_Base):
    def test_crossing_the_threshold_sends_one_telegram(self):
        office_id = self.store.add(stock=11)
        self.assertEqual(self.issue(water_office_id=office_id).status_code, 201)
        self.assertEqual(len(self.sent), 1)
        chat_id, text, markup = self.sent[0]
        self.assertEqual(chat_id, 555)
        self.assertIn('Требуется закупка воды', text)
        self.assertIn('Осталось 10 блоков', text)
        self.assertEqual(markup['inline_keyboard'][0][0]['url'],
                         'https://example.invalid/OTP/?view=water')

    def test_below_the_threshold_it_stays_quiet(self):
        office_id = self.store.add(stock=9)
        self.assertEqual(self.issue(water_office_id=office_id).status_code, 201)
        self.assertEqual(self.sent, [])

    def test_recount_down_through_the_threshold_alerts_too(self):
        self.viewer = person(role='admin', headed_codes=('front_office',))
        office_id = self.store.add(stock=30)
        response = self.client.post('/api/water/offices/%d/recount' % office_id,
                                    json={'stock': 4, 'comment': 'Пересчитали полку'})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(len(self.sent), 1)

    def test_intake_never_alerts(self):
        self.viewer = person(role='admin', headed_codes=('front_office',))
        office_id = self.store.add(stock=3)
        self.client.post('/api/water/offices/%d/intake' % office_id, json={'blocks': 2})
        self.assertEqual(self.sent, [])


class ManageTests(_Base):
    def setUp(self):
        super().setUp()
        self.viewer = person(role='admin', headed_codes=('front_office',))

    def test_add_office_with_start_stock(self):
        response = self.client.post('/api/water/offices', json={'office_id': 49, 'stock': 40})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()['office']['stock'], 40)

    def test_offices_outside_the_program_are_refused(self):
        """Воду выдают только в Алматы и Астане и не в офисах Wolt (01.10.2026),
        а с 05.10.2026 и не в офисе «Бизнес» Астаны: сервер держит это сам, а
        не только список на экране."""
        for wiki_id in (65, 45, 44):
            response = self.client.post('/api/water/offices', json={'office_id': wiki_id, 'stock': 5})
            self.assertEqual(response.status_code, 400, wiki_id)
            self.assertEqual(response.get_json()['code'], 'WATER_OFFICE_OUTSIDE_PROGRAM')
            # Текст один на все причины отказа, поэтому называет каждую.
            self.assertEqual(response.get_json()['error'],
                             'Учёт воды ведётся только в офисах Алматы и Астаны, кроме офисов Wolt '
                             'и офиса «Бизнес» в Астане')
        self.assertEqual(self.store.offices, {})

    def test_almaty_business_office_is_still_added(self):
        """Убран только офис «Бизнес» Астаны — алматинский с тем же названием
        заводится, как раньше."""
        response = self.client.post('/api/water/offices', json={'office_id': 43, 'stock': 5})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()['office']['city'], 'Алматы')

    def test_add_office_twice_is_refused(self):
        self.store.add(wiki_id=47)
        response = self.client.post('/api/water/offices', json={'office_id': 47, 'stock': 1})
        self.assertEqual(response.status_code, 409)

    def test_unknown_office_is_refused(self):
        response = self.client.post('/api/water/offices', json={'office_id': 999, 'stock': 1})
        self.assertEqual(response.status_code, 404)

    def test_directory_offers_only_almaty_and_astana_without_wolt(self):
        """И без офиса «Бизнес» Астаны (44) — алматинский «Бизнес» (43) в списке."""
        body = self.client.get('/api/water/offices').get_json()
        self.assertEqual([item['id'] for item in body['directory']], [43, 47, 49])

    def test_directory_hides_offices_already_in_the_program(self):
        self.store.add(wiki_id=47)
        body = self.client.get('/api/water/offices').get_json()
        self.assertEqual([item['id'] for item in body['directory']], [43, 49])

    def test_intake_adds(self):
        office_id = self.store.add(stock=5)
        response = self.client.post('/api/water/offices/%d/intake' % office_id,
                                    json={'blocks': 20, 'comment': 'накладная 12'})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()['office']['stock'], 25)

    def test_intake_needs_a_positive_number(self):
        office_id = self.store.add(stock=5)
        for value in (0, -3, '', None, 'много'):
            response = self.client.post('/api/water/offices/%d/intake' % office_id,
                                        json={'blocks': value})
            self.assertEqual(response.status_code, 400, value)
        self.assertEqual(self.store.offices[office_id]['stock'], 5)

    def test_recount_needs_a_reason_and_a_change(self):
        office_id = self.store.add(stock=5)
        no_reason = self.client.post('/api/water/offices/%d/recount' % office_id, json={'stock': 3})
        self.assertEqual(no_reason.get_json()['code'], 'WATER_COMMENT_REQUIRED')
        same = self.client.post('/api/water/offices/%d/recount' % office_id,
                                json={'stock': 5, 'comment': 'проверили'})
        self.assertEqual(same.get_json()['code'], 'WATER_RECOUNT_SAME')
        self.assertEqual(self.store.movements, [])

    # ── Пересчёт и колонка «Поступило» (05.10.2026) ──────────────────────
    def test_recount_goes_into_intake_only_when_marked(self):
        """«В случае пересчёта регулировать „Поступило“»: 500 внесли раньше, чем
        привезли, и сняли пересчётом — с отметкой разница идёт в «Поступило»,
        без отметки (недостача на полке) — нет."""
        office_id = self.store.add(stock=500)
        url = '/api/water/offices/%d/recount' % office_id
        marked = self.client.post(url, json={'stock': 0, 'comment': 'не отгрузили', 'adjusts_intake': True})
        self.assertEqual(marked.status_code, 201)
        self.assertIs(marked.get_json()['movement']['adjusts_intake'], True)
        plain = self.client.post(url, json={'stock': 3, 'comment': 'нашли на полке'})
        self.assertIs(plain.get_json()['movement']['adjusts_intake'], False)
        explicit = self.client.post(url, json={'stock': 2, 'comment': 'разбили', 'adjusts_intake': False})
        self.assertIs(explicit.get_json()['movement']['adjusts_intake'], False)
        self.assertEqual([item['adjusts_intake'] for item in self.store.movements], [True, False, False])

    def test_recount_mark_is_yes_or_no_only(self):
        """Строка «false» сошла бы за «да» и молча поменяла бы колонку."""
        office_id = self.store.add(stock=5)
        for value in ('false', 'true', 1, 0, 'да', None, [], {}):
            response = self.client.post('/api/water/offices/%d/recount' % office_id,
                                        json={'stock': 3, 'comment': 'пересчитали', 'adjusts_intake': value})
            self.assertEqual(response.status_code, 400, value)
            self.assertEqual(response.get_json()['code'], 'WATER_INTAKE_FLAG_INVALID')
        self.assertEqual(self.store.movements, [])
        self.assertEqual(self.store.offices[office_id]['stock'], 5)

    def test_intake_carries_no_mark(self):
        office_id = self.store.add(stock=5)
        response = self.client.post('/api/water/offices/%d/intake' % office_id,
                                    json={'blocks': 20, 'adjusts_intake': True})
        self.assertEqual(response.status_code, 201)
        self.assertIs(self.store.movements[0]['adjusts_intake'], False)

    def _recount(self, office_id, stock, **body):
        response = self.client.post('/api/water/offices/%d/recount' % office_id,
                                    json=dict(stock=stock, comment='пересчитали', **body))
        return response.get_json()['movement']['id']

    def test_mark_of_a_done_recount_is_switched_without_touching_the_stock(self):
        """Пересчёты, сделанные до отметки (или с забытой отметкой), руководитель
        правит задним числом: меняется «Поступило», остаток — нет."""
        office_id = self.store.add(stock=500)
        movement_id = self._recount(office_id, 0)
        on = self.client.patch('/api/water/movements/%d' % movement_id, json={'adjusts_intake': True})
        self.assertEqual(on.status_code, 200)
        self.assertIs(on.get_json()['movement']['adjusts_intake'], True)
        self.assertEqual(self.store.movements[0]['adjusts_intake_by_name'], self.viewer['name'])
        off = self.client.patch('/api/water/movements/%d' % movement_id, json={'adjusts_intake': False})
        self.assertIs(off.get_json()['movement']['adjusts_intake'], False)
        self.assertEqual(self.store.offices[office_id]['stock'], 0)
        self.assertEqual(len(self.store.movements), 1)

    def test_same_mark_writes_nothing(self):
        office_id = self.store.add(stock=5)
        movement_id = self._recount(office_id, 3, adjusts_intake=True)
        response = self.client.patch('/api/water/movements/%d' % movement_id, json={'adjusts_intake': True})
        self.assertEqual(response.status_code, 200)
        self.assertIs(response.get_json()['movement']['adjusts_intake'], True)
        self.assertEqual(self.store.flag_writes, 0)

    def test_intake_cannot_be_marked(self):
        """Поступление в «Поступило» и так — отметка у него ничего бы не значила."""
        office_id = self.store.add(stock=5)
        self.client.post('/api/water/offices/%d/intake' % office_id, json={'blocks': 20})
        response = self.client.patch('/api/water/movements/1', json={'adjusts_intake': True})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()['code'], 'WATER_MOVEMENT_NOT_RECOUNT')
        self.assertEqual(self.store.flag_writes, 0)

    def test_mark_needs_an_existing_recount_and_a_yes_or_no(self):
        office_id = self.store.add(stock=5)
        movement_id = self._recount(office_id, 3)
        missing = self.client.patch('/api/water/movements/999', json={'adjusts_intake': True})
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.get_json()['code'], 'WATER_MOVEMENT_NOT_FOUND')
        for body in ({}, {'adjusts_intake': 'true'}, {'adjusts_intake': 1}, {'adjusts_intake': None}):
            response = self.client.patch('/api/water/movements/%d' % movement_id, json=body)
            self.assertEqual(response.status_code, 400, body)
            self.assertEqual(response.get_json()['code'], 'WATER_INTAKE_FLAG_INVALID')
        self.assertEqual(self.store.flag_writes, 0)

    def test_call_centre_reads_movements_but_does_not_mark(self):
        office_id = self.store.add(stock=5)
        movement_id = self._recount(office_id, 3)
        self.viewer = person(department_code='szov')
        listed = self.client.get('/api/water/offices/%d/movements' % office_id)
        self.assertEqual(listed.status_code, 200)
        self.assertIs(listed.get_json()['items'][0]['adjusts_intake'], False)
        response = self.client.patch('/api/water/movements/%d' % movement_id, json={'adjusts_intake': True})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.store.flag_writes, 0)

    def test_office_threshold_override_and_reset(self):
        office_id = self.store.add(stock=15)
        response = self.client.patch('/api/water/offices/%d' % office_id,
                                     json={'low_threshold': 16, 'buy_threshold': 15})
        self.assertEqual(response.get_json()['office']['status'], 'buy')
        reset = self.client.patch('/api/water/offices/%d' % office_id,
                                  json={'low_threshold': None, 'buy_threshold': None})
        office = reset.get_json()['office']
        self.assertEqual((office['low_threshold'], office['buy_threshold']), (20, 10))
        self.assertEqual(office['status'], 'low')

    def test_office_buy_above_low_is_refused(self):
        office_id = self.store.add()
        response = self.client.patch('/api/water/offices/%d' % office_id, json={'buy_threshold': 25})
        self.assertEqual(response.get_json()['code'], 'WATER_THRESHOLDS_ORDER')
        self.assertIsNone(self.store.offices[office_id]['buy_threshold'])

    def test_settings_are_saved_whole_or_not_at_all(self):
        response = self.client.put('/api/water/settings',
                                   json={'min_trips': 15, 'tariffs': []})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.store.settings['min_trips'], 20)

    def test_settings_thresholds_order(self):
        response = self.client.put('/api/water/settings',
                                   json={'low_threshold': 5, 'buy_threshold': 6})
        self.assertEqual(response.get_json()['code'], 'WATER_THRESHOLDS_ORDER')

    def test_settings_save(self):
        response = self.client.put('/api/water/settings', json={
            'min_trips': 25, 'cooldown_days': 6, 'tariffs': ['business', 'ultimate', 'maybach'],
            'low_threshold': 30, 'buy_threshold': 12, 'notify_user_ids': [5]})
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(self.store.settings['tariffs'], ['business', 'ultimate', 'maybach'])
        self.assertEqual(self.store.settings['notify_user_ids'], [5])

    def test_recipient_who_left_does_not_lock_the_settings(self):
        """Выбранного уволили — он пропал из кандидатов, но сохранение прочих
        условий программы проходит, а на экран он не приезжает вовсе."""
        self.store.settings['notify_user_ids'] = [5, 57]
        body = self.client.get('/api/water/settings').get_json()
        self.assertEqual(body['settings']['notify_user_ids'], [5])
        response = self.client.put('/api/water/settings', json={'min_trips': 25, 'notify_user_ids': [5, 57]})
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(self.store.settings['min_trips'], 25)

    def test_deactivating_an_office_ignores_untouched_thresholds(self):
        office_id = self.store.add()
        self.store.offices[office_id]['buy_threshold'] = 25  # пара уже перевёрнута
        response = self.client.patch('/api/water/offices/%d' % office_id, json={'is_active': False})
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertFalse(self.store.offices[office_id]['is_active'])

    def test_global_thresholds_cannot_flip_an_office_pair(self):
        office_id = self.store.add()
        self.store.offices[office_id]['buy_threshold'] = 15  # свой, low — общий 20
        response = self.client.put('/api/water/settings', json={'low_threshold': 12, 'buy_threshold': 10})
        self.assertEqual(response.get_json()['code'], 'WATER_THRESHOLDS_ORDER')
        self.assertIn('Офис Алматы №1', response.get_json()['error'])
        self.assertEqual(self.store.settings['low_threshold'], 20)

    def test_notify_only_known_people(self):
        response = self.client.put('/api/water/settings', json={'notify_user_ids': [5, 77]})
        self.assertEqual(response.get_json()['code'], 'WATER_NOTIFY_UNKNOWN')

    def test_bad_tariff_code(self):
        response = self.client.put('/api/water/settings', json={'tariffs': ['<b>']})
        self.assertEqual(response.status_code, 400)

    def test_settings_show_recipients_only_to_the_manager(self):
        body = self.client.get('/api/water/settings').get_json()
        self.assertIn('candidates', body)
        self.viewer = person()
        body = self.client.get('/api/water/settings').get_json()
        self.assertNotIn('candidates', body)
        self.assertNotIn('notify_user_ids', body['settings'])


@unittest.skipIf(load_workbook is None, 'openpyxl не установлен')
class ExportTests(_Base):
    def setUp(self):
        super().setUp()
        self.viewer = manager()  # журнал и выгрузка — руководителю

    def test_period_is_required(self):
        response = self.client.get('/api/water/issues/export')
        self.assertEqual(response.get_json()['code'], 'WATER_PERIOD_REQUIRED')

    def test_period_longer_than_a_year_is_refused(self):
        response = self.client.get('/api/water/issues/export?date_from=2025-01-01&date_to=2026-09-30')
        self.assertEqual(response.get_json()['code'], 'WATER_PERIOD_TOO_LONG')

    def test_workbook_carries_the_journal(self):
        office_id = self.store.add()
        self.issue(water_office_id=office_id)
        response = self.client.get('/api/water/issues/export?date_from=2026-09-01&date_to=2026-09-30')
        self.assertEqual(response.status_code, 200)
        from urllib.parse import unquote
        self.assertIn('Выдачи воды 01.09.2026 — 30.09.2026.xlsx',
                      unquote(response.headers['Content-Disposition']))
        book = load_workbook(BytesIO(response.data))
        sheet = book['Выдачи']
        header = [cell.value for cell in sheet[1]]
        self.assertEqual(header[:5], ['Дата и время', 'Город', 'Офис', 'Сотрудник', 'Водитель'])
        row = [cell.value for cell in sheet[2]]
        self.assertEqual(row[header.index('Вид выдачи')], 'Приветственная')
        self.assertEqual(row[header.index('Телефон')], '+77000000001')
        self.assertEqual(row[header.index('ID водителя')], ACCOUNT)
        self.assertEqual(row[header.index('Тариф')], 'Эконом, Business')
        self.assertEqual(sheet.cell(row=2, column=header.index('Телефон') + 1).number_format, '@')
        context = [[cell.value for cell in line] for line in book['Контекст'].iter_rows()]
        self.assertIn(['Период', '01.09.2026 — 30.09.2026'], context)

    def test_formula_like_text_stays_text(self):
        """ФИО и парк приходят из CRM, их вводят чужие люди: «=HYPERLINK(…)»
        обязан лечь в файл строкой, а не живой формулой."""
        office_id = self.store.add()
        self.crm = dict(crm_driver(), name='=1+1', park='=HYPERLINK("http://x","p")')
        self.issue(water_office_id=office_id)
        response = self.client.get('/api/water/issues/export?date_from=2026-09-01&date_to=2026-09-30&q=%3Dcmd')
        book = load_workbook(BytesIO(response.data))
        sheet = book['Выдачи']
        header = [cell.value for cell in sheet[1]]
        for title, expected in (('Водитель', '=1+1'), ('Парк', '=HYPERLINK("http://x","p")')):
            cell = sheet.cell(row=2, column=header.index(title) + 1)
            self.assertEqual(cell.data_type, 's', title)
            self.assertEqual(cell.value, expected)
        context = {row[0].value: row[1] for row in book['Контекст'].iter_rows(min_row=2) if row[0].value}
        self.assertEqual(context['Отбор'].data_type, 's')

    def test_canceled_issue_stays_in_the_file_but_not_in_the_total(self):
        office_id = self.store.add(stock=10)
        self.issue(water_office_id=office_id)
        self.store.issues[0].update(canceled_at=NOW, canceled_by_name='Руководитель', cancel_reason='ошиблись')
        response = self.client.get('/api/water/issues/export?date_from=2026-09-01&date_to=2026-09-30')
        book = load_workbook(BytesIO(response.data))
        sheet = book['Выдачи']
        header = [cell.value for cell in sheet[1]]
        self.assertEqual(sheet.cell(row=2, column=header.index('Отменена') + 1).value,
                         '30.09.2026 12:00 · Руководитель · ошиблись')
        context = {row[0].value: row[1].value for row in book['Контекст'].iter_rows(min_row=2) if row[0].value}
        self.assertEqual(context['Блоков выдано'], 0)
        self.assertEqual(context['Отменено выдач (в «Блоков выдано» не входят)'], 1)

    def test_kind_filter_is_validated(self):
        response = self.client.get('/api/water/issues?kind=free')
        self.assertEqual(response.status_code, 400)



class OfficeAccessIssueTests(_Base):
    """Офисник выдаёт воду только в офисах, к которым ему выдан доступ
    (владелец 23.10.2026: «…чтобы они могли выдавать воду только по доступным
    им офисам»). Руководитель и супер-админ выдают в любом офисе."""

    def setUp(self):
        super().setUp()
        self.almaty = self.store.add(stock=50, wiki_id=47)
        self.astana = self.store.add(stock=50, wiki_id=49)
        self.store.grants = {(ISSUER, self.almaty)}

    def test_ping_names_the_offices_of_the_issuer(self):
        capabilities = self.client.get('/api/water/ping').get_json()['capabilities']
        self.assertTrue(capabilities['can_issue'])
        self.assertEqual(capabilities['issue_office_ids'], [self.almaty])

    def test_issue_in_a_granted_office(self):
        response = self.issue(water_office_id=self.almaty)
        self.assertEqual(response.status_code, 201, response.get_json())
        self.assertEqual(self.store.offices[self.almaty]['stock'], 49)

    def test_issue_elsewhere_is_refused_before_crm_and_writes_nothing(self):
        asked = []

        def lookup(raw):
            asked.append(raw)
            return dict(self.crm, orders=dict(self.crm['orders']))
        self.lookup_override = lookup
        response = self.issue(water_office_id=self.astana)
        self.assertEqual(response.status_code, 403)
        body = response.get_json()
        self.assertEqual(body['code'], 'WATER_OFFICE_FORBIDDEN')
        # Свежие права — в ответе: экран уберёт офис из списка.
        self.assertEqual(body['capabilities']['issue_office_ids'], [self.almaty])
        self.assertEqual(asked, [])
        self.assertEqual(self.store.locks, [])
        self.assertEqual(self.store.issues, [])
        self.assertEqual(self.store.offices[self.astana]['stock'], 50)

    def test_access_revoked_while_crm_answers_is_refused_under_the_lock(self):
        """Доступ сняли, пока сервер ждал CRM (секунды, разбор 23.10.2026):
        под замком офиса строки доступа читаются заново, и выдача не проходит."""
        def lookup(raw):
            self.store.grants = set()  # руководитель снял доступ, пока CRM отвечала
            return dict(self.crm, orders=dict(self.crm['orders']))
        self.lookup_override = lookup
        response = self.issue(water_office_id=self.almaty)
        self.assertEqual(response.status_code, 403, response.get_json())
        body = response.get_json()
        self.assertEqual(body['code'], 'WATER_OFFICE_FORBIDDEN')
        self.assertEqual(body['capabilities']['issue_office_ids'], [])
        self.assertEqual(self.store.issues, [])
        self.assertEqual(self.store.offices[self.almaty]['stock'], 50)
        # Отказ пришёл раньше замка водителя: под замком офиса ничего не делалось.
        self.assertEqual(self.store.locks, [])

    def test_issuer_without_offices_checks_but_does_not_issue(self):
        self.store.grants = set()
        capabilities = self.client.get('/api/water/ping').get_json()['capabilities']
        self.assertEqual(capabilities['issue_office_ids'], [])
        self.assertEqual(self.client.post('/api/water/check', json={'link': ACCOUNT}).status_code, 200)
        for office_id in (self.almaty, self.astana):
            response = self.issue(water_office_id=office_id)
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.get_json()['code'], 'WATER_OFFICE_FORBIDDEN')
        self.assertEqual(self.store.issues, [])

    def test_manager_and_super_admin_issue_anywhere(self):
        for index, viewer in enumerate((manager(), person(role='super_admin', department_code='szov'))):
            self.viewer = viewer
            capabilities = self.client.get('/api/water/ping').get_json()['capabilities']
            self.assertIsNone(capabilities['issue_office_ids'])
            self.crm = crm_driver(account=str(index) * 32, iin='90010130012%d' % index)
            response = self.issue(water_office_id=self.astana, link=self.crm['account_id'])
            self.assertEqual(response.status_code, 201, response.get_json())
        self.assertEqual(self.store.offices[self.astana]['stock'], 48)

    def test_access_rows_are_read_only_for_issuers(self):
        """Строки доступа нужны только офиснику: руководитель выдаёт везде,
        колл-центр — нигде, и лишнего запроса на каждый их вызов нет."""
        for viewer in (manager(), person(role='super_admin', department_code='szov'),
                       person(department_code='szov'), person(department_code='op')):
            self.viewer = viewer
            self.assertEqual(self.client.get('/api/water/ping').status_code, 200)
        self.assertEqual(self.store.access_reads, [])
        self.viewer = person()
        self.client.get('/api/water/ping')
        self.assertEqual(self.store.access_reads, [ISSUER])

    def test_access_tables_missing_close_issuing_to_issuers_only(self):
        """Таблицы доступа не легли — «только по доступным офисам» без строк
        доступа не открывает ни одного; руководитель выдаёт как выдавал."""
        self.store.access_tables = False
        response = self.issue(water_office_id=self.almaty)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()['code'], 'WATER_OFFICE_FORBIDDEN')
        self.viewer = manager()
        self.assertEqual(self.issue(water_office_id=self.almaty).status_code, 201)


class OfficeAccessManageTests(_Base):
    """Окно «Доступ по офисам» в «Настройках»: раздаёт тот, кто ведёт учёт."""

    def setUp(self):
        super().setUp()
        self.viewer = manager()
        self.almaty = self.store.add(stock=50, wiki_id=47)
        self.astana = self.store.add(stock=50, wiki_id=49)
        self.store.grants = {(ISSUER, self.almaty)}

    def patch(self, *changes, **body):
        body.setdefault('changes', [
            {'water_office_id': office_id, 'user_id': user_id, 'granted': granted}
            for office_id, user_id, granted in changes])
        return self.client.patch('/api/water/access', json=body)

    def test_state_lists_offices_and_who_issues_there(self):
        body = self.client.get('/api/water/access').get_json()['access']
        self.assertEqual([(office['id'], office['user_ids']) for office in body['offices']],
                         [(self.almaty, [ISSUER]), (self.astana, [])])
        self.assertEqual([person['id'] for person in body['people']], [ISSUER, 425])

    def test_only_the_manager_hands_out_access(self):
        for viewer in (person(), person(role='sv', department_code='szov'),
                       person(role='admin', department_code='szov', headed_codes=('szov',))):
            self.viewer = viewer
            for response in (self.client.get('/api/water/access'),
                             self.patch((self.astana, 425, True))):
                self.assertEqual(response.status_code, 403, viewer)
                self.assertEqual(response.get_json()['code'], 'WATER_MANAGE_FORBIDDEN')
        self.assertEqual(self.store.grants, {(ISSUER, self.almaty)})
        self.viewer = person(role='super_admin', department_code=None)
        self.assertEqual(self.client.get('/api/water/access').status_code, 200)

    def test_changes_are_applied_as_a_difference(self):
        response = self.patch((self.astana, 425, True), (self.almaty, ISSUER, False))
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(self.store.grants, {(425, self.astana)})
        state = response.get_json()['access']
        self.assertEqual([(office['id'], office['user_ids']) for office in state['offices']],
                         [(self.almaty, []), (self.astana, [425])])
        # В журнал — кто менял: руководитель под своим id.
        self.assertEqual(sorted(self.store.access_log),
                         sorted([(425, self.astana, True, ISSUER), (ISSUER, self.almaty, False, ISSUER)]))

    def test_change_that_is_already_so_writes_nothing(self):
        response = self.patch((self.almaty, ISSUER, True), (self.astana, 425, False))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.store.access_log, [])
        self.assertEqual(self.store.grants, {(ISSUER, self.almaty)})

    def test_empty_change_list_answers_with_the_state(self):
        response = self.patch()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()['access']['offices'][0]['user_ids'], [ISSUER])

    def test_access_is_granted_only_to_issuers_with_the_section_open(self):
        response = self.patch((self.astana, 425, True), (self.astana, 999, True))
        self.assertEqual(response.status_code, 400)
        body = response.get_json()
        self.assertEqual(body['code'], 'WATER_ACCESS_PERSON_UNKNOWN')
        self.assertIn('access', body)  # окно перерисуется по свежему доступу
        # Проверено всё до записи: годная пара из того же запроса не легла.
        self.assertEqual(self.store.grants, {(ISSUER, self.almaty)})
        self.assertEqual(self.store.access_log, [])

    def test_access_of_someone_who_left_can_still_be_revoked(self):
        self.store.grants.add((999, self.astana))
        response = self.patch((self.astana, 999, False))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn((999, self.astana), self.store.grants)

    def test_office_outside_the_program_is_refused(self):
        self.store.offices[self.astana]['is_active'] = False
        response = self.patch((self.astana, 425, True))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.get_json()['code'], 'WATER_OFFICE_NOT_FOUND')
        self.assertEqual(self.store.grants, {(ISSUER, self.almaty)})

    def test_body_is_checked_whole(self):
        for body in ({'changes': 'all'}, {},
                     {'changes': [{'water_office_id': self.astana, 'user_id': 425, 'granted': 'false'}]},
                     {'changes': [{'water_office_id': self.astana, 'user_id': 425, 'granted': 1}]},
                     {'changes': [{'water_office_id': True, 'user_id': 425, 'granted': True}]},
                     {'changes': [{'water_office_id': 0, 'user_id': 425, 'granted': True}]},
                     {'changes': ['x']},
                     {'changes': [{'water_office_id': self.astana, 'user_id': 425, 'granted': True}] * 2},
                     {'changes': [{'water_office_id': self.astana, 'user_id': 425 + n, 'granted': False}
                                  for n in range(501)]}):
            response = self.client.patch('/api/water/access', json=body)
            self.assertEqual(response.status_code, 400, body if len(str(body)) < 200 else 'длинный')
            self.assertEqual(response.get_json()['code'], 'WATER_ACCESS_CHANGES_INVALID')
        self.assertEqual(self.store.grants, {(ISSUER, self.almaty)})
        self.assertEqual(self.store.access_log, [])

    def test_body_that_is_not_an_object_is_a_400(self):
        """Список, строка или число вместо объекта — отказ «не тот формат», а не
        «внутренняя ошибка» (разбор 23.10.2026)."""
        for body in ([{'water_office_id': self.astana, 'user_id': 425, 'granted': True}], 'x', 5):
            response = self.client.patch('/api/water/access', json=body)
            self.assertEqual(response.status_code, 400, body)
            self.assertEqual(response.get_json()['code'], 'WATER_ACCESS_CHANGES_INVALID')
        self.assertEqual(self.store.grants, {(ISSUER, self.almaty)})

    def test_answer_shows_what_is_in_the_base_even_when_ours_changed_nothing(self):
        """Ту же пару в эти миллисекунды переключил второй руководитель: наша
        правка ничего не изменила, но ответ обязан показать то, что в базе."""
        apply = self.store.apply_access_changes

        def neighbour_first(cursor, grants, revokes, actor):
            self.store.grants.add((425, self.astana))  # сосед успел выдать
            return apply(cursor, grants=grants, revokes=revokes, actor=actor)
        with mock.patch.object(water_queries, 'apply_access_changes', neighbour_first):
            response = self.patch((self.astana, 425, True))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.store.access_log, [])  # наша правка ничего не меняла
        offices = {office['id']: office['user_ids'] for office in response.get_json()['access']['offices']}
        self.assertEqual(offices[self.astana], [425])

    def test_access_tables_missing_is_not_ready(self):
        self.store.access_tables = False
        for response in (self.client.get('/api/water/access'), self.patch((self.astana, 425, True))):
            self.assertEqual(response.status_code, 409)
            self.assertEqual(response.get_json()['code'], 'WATER_SCHEMA_NOT_READY')
        self.assertEqual(self.store.grants, {(ISSUER, self.almaty)})

    def test_granted_office_opens_issuing_right_away(self):
        """Выдали доступ — следующий же запрос офисника его видит: строки
        доступа читаются на каждом запросе, а не запоминаются."""
        self.assertEqual(self.patch((self.astana, ISSUER, True)).status_code, 200)
        self.viewer = person()
        self.assertEqual(self.issue(water_office_id=self.astana).status_code, 201)
        self.viewer = manager()
        self.assertEqual(self.patch((self.astana, ISSUER, False)).status_code, 200)
        self.viewer = person()
        self.crm = crm_driver(account='d' * 32, iin='900101300124')
        response = self.issue(water_office_id=self.astana, link=self.crm['account_id'])
        self.assertEqual(response.status_code, 403)


def super_admin():
    return person(role='super_admin', department_code='szov', user_id=1)


class BackfillTests(_Base):
    """Выдача задним числом (владелец 23.11.2026): «супер-админам добавлять
    такие блоки задним числом, в случае если офисник забыл нажать кнопку, а
    водитель уже выполняет заказы». 07.12.2026 — «при любых случаях, но … если
    до этого был уже приветственный блок, второй раз выдать нельзя»."""

    MOMENT = '2026-09-29T12:00'

    def setUp(self):
        super().setUp()
        self.viewer = super_admin()
        self.office = self.store.add(stock=50, wiki_id=49)
        self.store.offices[self.office]['created_at'] = NOW - timedelta(days=30)
        self.store.grants = {(425, self.office)}
        # Водитель уже выполняет заказы: у стойки ему приветственный не выдать.
        self.crm = crm_driver(total=8, week=8)

    def backfill(self, **body):
        body.setdefault('kind', 'welcome')
        body.setdefault('link', ACCOUNT)
        body.setdefault('water_office_id', self.office)
        body.setdefault('issued_at', self.MOMENT)
        body.setdefault('issued_by', 425)
        return self.client.post('/api/water/backfill', json=body)

    def assertNothingWritten(self):
        self.assertEqual(self.store.issues, [])
        self.assertEqual(self.store.shifts, [])
        self.assertEqual(self.store.offices[self.office]['stock'], 50)

    def test_only_super_admins(self):
        for viewer in (manager(), person(user_id=425), person(department_code='szov')):
            self.viewer = viewer
            for response in (self.client.post('/api/water/backfill/check', json={'link': ACCOUNT}),
                             self.backfill()):
                self.assertEqual(response.status_code, 403, viewer)
                self.assertIn(response.get_json()['code'], ('WATER_BACKFILL_FORBIDDEN', 'WATER_SECTION_CLOSED'))
        self.assertNothingWritten()

    def test_ping_tells_the_screen_who_may_backfill(self):
        self.assertTrue(self.client.get('/api/water/ping').get_json()['capabilities']['can_backfill'])
        self.viewer = manager()
        self.assertFalse(self.client.get('/api/water/ping').get_json()['capabilities']['can_backfill'])

    def test_check_allows_both_kinds_to_a_driver_with_orders(self):
        counter = self.client.post('/api/water/check', json={'link': ACCOUNT}).get_json()
        self.assertEqual(counter['verdict']['kind'], 'activity')
        response = self.client.post('/api/water/backfill/check', json={'link': ACCOUNT})
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        welcome = data['verdicts']['welcome']
        self.assertTrue(welcome['allowed'], welcome)
        self.assertEqual((welcome['kind'], welcome['fk']), ('welcome', None))
        self.assertNotIn('iin', data['driver'])
        # Блок за активность можно внести и до выбора времени: поездки
        # посчитаются, когда оно будет выбрано.
        activity = data['verdicts']['activity']
        self.assertTrue(activity['allowed'], activity)
        self.assertTrue(activity['needs_moment'])

    def test_block_is_written_at_the_moment_on_the_issuer_by_the_super_admin(self):
        response = self.backfill(comment='Забыли нажать «Выдать»')
        self.assertEqual(response.status_code, 201, response.get_json())
        item = self.store.issues[0]
        self.assertEqual(item['created_at'], datetime(2026, 9, 29, 12, 0))
        self.assertEqual((item['kind'], item['blocks'], item['orders_counted'], item['orders_basis']),
                         ('welcome', 1, 0, 'new'))
        self.assertEqual((item['issued_by'], item['issued_by_name']), (425, 'Сотрудник 425'))
        self.assertEqual((item['backfilled_by'], item['backfill_comment']), (1, 'Забыли нажать «Выдать»'))
        # ФК задним числом не проверяется — в журнал только то, что знает CRM.
        self.assertIsNone(item['fk_source'])
        self.assertEqual(item['stock_after'], 49)
        self.assertEqual(self.store.offices[self.office]['stock'], 49)
        self.assertEqual(response.get_json()['office']['stock'], 49)
        self.assertIn((ACCOUNT, '900101300123'), self.store.locks)
        self.assertEqual(self.store.plan_calls, [(self.office, datetime(2026, 9, 29, 12, 0), 1)])
        self.assertEqual(item['driver_info']['_backfill']['moment'], '2026-09-29 12:00:00')

    def test_welcome_needs_neither_fk_nor_a_program_tariff(self):
        """«При любых случаях» (07.12.2026): ФК не пройден по CRM, машина не на
        тарифах программы — приветственный всё равно вносится."""
        self.crm = crm_driver(total=8, week=8, tariffs=('econom',))
        self.crm['photo_control'] = {'status': 'rejected', 'checked_at': None}
        response = self.backfill()
        self.assertEqual(response.status_code, 201, response.get_json())
        self.assertIsNone(self.store.issues[0]['fk_source'])
        # Пройденный по CRM ФК в журнал записывается, как у стойки.
        self.store.issues.clear()
        self.crm['photo_control'] = {'status': 'passed', 'checked_at': None}
        self.assertEqual(self.backfill().status_code, 201)
        self.assertEqual(self.store.issues[0]['fk_source'], 'passed')

    def test_fields_are_required(self):
        for body, code in (({'kind': ''}, 'WATER_KIND_REQUIRED'),
                           ({'kind': 'gift'}, 'WATER_KIND_INVALID'),
                           ({'water_office_id': None}, 'WATER_OFFICE_REQUIRED'),
                           ({'issued_at': ''}, 'WATER_MOMENT_REQUIRED'),
                           ({'issued_at': '29.09.2026 12:00'}, 'WATER_MOMENT_REQUIRED'),
                           ({'issued_at': '2026-02-30T12:00'}, 'WATER_MOMENT_REQUIRED'),
                           ({'issued_by': None}, 'WATER_ISSUER_REQUIRED'),
                           ({'blocks': 0}, 'WATER_BLOCKS_INVALID')):
            response = self.backfill(**body)
            self.assertEqual(response.status_code, 400, body)
            self.assertEqual(response.get_json()['code'], code, body)
        self.assertNothingWritten()

    def test_future_is_not_backfill(self):
        response = self.backfill(issued_at='2026-09-30T12:01')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()['code'], 'WATER_MOMENT_FUTURE')
        self.assertEqual(self.backfill(issued_at='2026-09-30T12:00').status_code, 201)

    def test_not_before_the_office_was_in_the_program(self):
        response = self.backfill(issued_at='2026-08-30T11:59')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()['code'], 'WATER_MOMENT_BEFORE_OFFICE')
        self.assertIn('31.08.2026 в 12:00', response.get_json()['error'])
        self.assertNothingWritten()

    def test_issuer_is_someone_who_issues_in_that_office(self):
        response = self.backfill(issued_by=ISSUER)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()['code'], 'WATER_ISSUER_UNKNOWN')
        self.assertNothingWritten()

    def test_welcome_already_given_is_refused_and_writes_nothing(self):
        self.store.issues.append({'id': 7, 'water_office_id': self.office, 'kind': 'welcome', 'blocks': 1,
                                  'driver_account_id': ACCOUNT, 'driver_iin': '900101300123',
                                  'office_name': 'Офис Астана', 'created_at': NOW - timedelta(days=3)})
        response = self.backfill()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()['code'], 'WATER_NOT_ELIGIBLE')
        self.assertEqual(response.get_json()['error'],
                         'Внести нельзя: приветственный блок уже выдан 27.09.2026 в офисе «Офис Астана»')
        self.assertEqual(len(self.store.issues), 1)
        self.assertEqual(self.store.shifts, [])
        # Приветственный на другом аккаунте того же человека (ИИН тот же) — тоже.
        self.store.issues[0]['driver_account_id'] = 'e' * 32
        self.assertEqual(self.backfill().status_code, 409)
        # Отменённый — не в счёт: тогда приветственный вносится.
        self.store.issues[0]['canceled_at'] = NOW
        self.assertEqual(self.backfill().status_code, 201)

    def test_no_water_at_that_moment_is_refused(self):
        self.store.plan_stock = 0
        response = self.backfill()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()['code'], 'WATER_STOCK_SHORT')
        self.assertEqual(response.get_json()['error'],
                         'На 29.09.2026 12:00 в офисе было 0 блоков — столько воды тогда не выдать')
        self.assertNothingWritten()

    def test_later_recount_keeps_the_office_stock(self):
        """Пересчёт после момента уже насчитал полку без этого блока — остаток
        офиса не трогаем, разницу принимает пересчёт (SQL — postgres-тест)."""
        self.store.plan_recount = {'id': 3, 'created_at': '2026-09-30T09:00:00', 'delta': -1, 'stock_after': 50}
        response = self.backfill()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.store.offices[self.office]['stock'], 50)
        self.assertEqual(response.get_json()['recount']['id'], 3)

    def test_race_for_the_welcome_block_is_a_clear_refusal(self):
        self.store.fail_welcome_unique = True
        response = self.backfill()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()['code'], 'WATER_WELCOME_TAKEN')
        self.assertGreater(self.db.rollbacks, 0)

    def test_crossing_the_buy_threshold_tells_telegram(self):
        self.store.offices[self.office]['stock'] = 11
        self.assertEqual(self.backfill().status_code, 201)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][0], 555)

    def _issue(self, kind, at, account=ACCOUNT):
        self.store.issues.append({
            'id': len(self.store.issues) + 1, 'water_office_id': self.office, 'kind': kind, 'blocks': 1,
            'driver_account_id': account, 'driver_iin': '900101300123', 'office_name': 'Офис Астана',
            'created_at': at, 'orders_today': None})

    def test_activity_block_is_written_without_fk(self):
        response = self.backfill(kind='activity')
        self.assertEqual(response.status_code, 201, response.get_json())
        item = self.store.issues[0]
        self.assertEqual((item['kind'], item['fk_source'], item['created_at']),
                         ('activity', None, datetime(2026, 9, 29, 12, 0)))
        # Список заказов у тестовой карточки CRM не отдан — поездки не точные: «—».
        self.assertEqual((item['orders_counted'], item['orders_basis']), (None, None))
        self.assertEqual(self.store.offices[self.office]['stock'], 49)

    def test_activity_does_not_wait_seven_days_nor_need_a_program_tariff(self):
        """Прошлая выдача за три дня до момента, машина не на тарифах программы —
        у стойки отказ, задним числом вносится (07.12.2026)."""
        self._issue('activity', datetime(2026, 9, 26, 10, 0))
        self.crm = crm_driver(total=8, week=8, tariffs=('econom',))
        response = self.backfill(kind='activity')
        self.assertEqual(response.status_code, 201, response.get_json())
        self.assertEqual(len(self.store.issues), 2)

    def test_check_with_the_moment_shows_the_trips_and_the_welcome_taken(self):
        self._issue('welcome', datetime(2026, 9, 25, 10, 0))
        response = self.client.post('/api/water/backfill/check',
                                    json={'link': ACCOUNT, 'issued_at': '2026-09-29T12:00'})
        verdicts = response.get_json()['verdicts']
        self.assertTrue(verdicts['activity']['allowed'], verdicts['activity']['reasons'])
        self.assertFalse(verdicts['activity']['needs_moment'])
        self.assertEqual(verdicts['activity']['last_issue']['kind'], 'welcome')
        self.assertFalse(verdicts['welcome']['allowed'])
        bad = self.client.post('/api/water/backfill/check', json={'link': ACCOUNT, 'issued_at': 'вчера'})
        self.assertEqual(bad.status_code, 400)

    def activity_card(self, times, first='2024-01-01 09:00:00'):
        """Карточка CRM со списком «7 дней» (окно с 23.09 12:00)."""
        self.crm = crm_driver(total=500, week=len(times))
        self.crm['order_times'] = [moment.strftime('%Y-%m-%d %H:%M:%S') for moment in times]
        self.crm['orders'].update(window_from='2026-09-23 12:00:00', week_truncated=False, first_order_at=first)

    def test_activity_trips_older_than_the_list_are_asked_from_crm_outside_the_transaction(self):
        """Прошлая выдача 19.09 — раньше списка CRM: поездки с неё до 29.09 12:00
        досчитывает CRM за даты, минус заказы дня прошлой до неё (2 по снимку)
        и дня этой после неё (1 по списку). Сколько бы ни вышло — вносится."""
        self._issue('activity', datetime(2026, 9, 19, 12, 0))
        self.store.issues[0]['orders_today'] = 2
        self.activity_card([datetime(2026, 9, 24 + n, 10, 0) for n in range(5)] + [datetime(2026, 9, 29, 15, 0)])
        self.period_count = 3 + 10
        response = self.backfill(kind='activity')
        self.assertEqual(response.status_code, 201, response.get_json())
        self.assertEqual(self.period_calls, [(ACCOUNT, '2026-09-19', '2026-09-29', 0)])
        item = self.store.issues[-1]
        self.assertEqual((item['kind'], item['orders_counted'], item['orders_basis']), ('activity', 10, 'since_last'))

    def test_check_asks_crm_too_and_shows_the_exact_trips(self):
        self._issue('activity', datetime(2026, 9, 19, 12, 0))
        self.store.issues[0]['orders_today'] = 2
        self.activity_card([datetime(2026, 9, 24, 10, 0), datetime(2026, 9, 29, 15, 0)])
        self.period_count = 3 + 22
        data = self.client.post('/api/water/backfill/check',
                                json={'link': ACCOUNT, 'issued_at': '2026-09-29T12:00'}).get_json()
        activity = data['verdicts']['activity']
        self.assertTrue(activity['allowed'], activity['reasons'])
        self.assertEqual((activity['trips'], activity['trips_exact']), (22, True))
        self.assertEqual(self.period_calls[-1][3], 0)

    def test_history_changed_while_crm_answered_writes_no_stale_number(self):
        """Пока CRM считала поездки, прошлую выдачу отменили: ответ был на другой
        вопрос. Поездки — справка, запись не встаёт; в журнале «—», а не число
        по устаревшей прошлой выдаче."""
        self._issue('activity', datetime(2026, 9, 19, 12, 0))
        self.store.issues[0]['orders_today'] = 2
        self.activity_card([datetime(2026, 9, 24, 10, 0), datetime(2026, 9, 29, 15, 0)])
        self.period_count = 3 + 25
        self.period_hook = lambda: self.store.issues[0].update(canceled_at=NOW)
        response = self.backfill(kind='activity')
        self.assertEqual(response.status_code, 201, response.get_json())
        self.assertEqual(len(self.period_calls), 1)
        self.assertEqual((self.store.issues[-1]['orders_counted'], self.store.issues[-1]['orders_basis']),
                         (None, None))

    def test_crm_failure_leaves_no_number_not_a_refusal(self):
        self._issue('activity', datetime(2026, 9, 19, 12, 0))
        self.store.issues[0]['orders_today'] = 2
        self.activity_card([datetime(2026, 9, 24, 10, 0), datetime(2026, 9, 29, 15, 0)])
        self.period_count = water_routes.water_driver.DriverLookupError('CRM', code='crm_unavailable', status=502)
        response = self.backfill(kind='activity')
        self.assertEqual(response.status_code, 201, response.get_json())
        self.assertEqual(self.store.issues[-1]['orders_counted'], None)

    def test_previous_issue_on_another_account_asks_crm_nothing(self):
        """Прошлая выдача — на другом аккаунте человека: заказов её дня до неё не
        знаем, и точного числа CRM за целые дни не даст — не спрашиваем."""
        self._issue('activity', datetime(2026, 9, 19, 12, 0), account='e' * 32)
        self.activity_card([datetime(2026, 9, 24, 10, 0), datetime(2026, 9, 29, 15, 0)])
        response = self.backfill(kind='activity')
        self.assertEqual(response.status_code, 201, response.get_json())
        self.assertEqual(self.period_calls, [])
        self.assertEqual(self.store.issues[-1]['orders_counted'], None)

    def test_the_same_request_twice_does_not_give_two_blocks_in_one_minute(self):
        """Повтор того же запроса (обрыв связи, вторая вкладка): у выдачи задним
        числом секунды всегда :00, и строка той же минуты — это она же (разбор
        23.11.2026). Срока «7 дней» задним числом больше нет — держит именно это."""
        self.assertEqual(self.backfill(kind='activity').status_code, 201)
        again = self.backfill(kind='activity')
        self.assertEqual(again.status_code, 409)
        self.assertEqual(again.get_json()['code'], 'WATER_NOT_ELIGIBLE')
        self.assertEqual(again.get_json()['error'],
                         'Внести нельзя: блок за активность на 29.09.2026 12:00 уже записан в офисе '
                         '«Офис Астана» — второй на ту же минуту не вносится')
        self.assertEqual(len(self.store.issues), 1)
        # Минутой позже — уже другая выдача: «при любых случаях».
        self.assertEqual(self.backfill(kind='activity', issued_at='2026-09-29T12:01').status_code, 201)
        # Приветственный на ту же минуту — другой вид, один раз; второй — нет.
        self.assertEqual(self.backfill(kind='welcome').status_code, 201)
        welcome = self.backfill(kind='welcome')
        self.assertEqual(welcome.status_code, 409)
        self.assertIn('приветственный блок уже выдан 29.09.2026', welcome.get_json()['error'])
        self.assertEqual(len(self.store.issues), 3)

    def test_backfilled_issue_older_than_a_recount_is_not_canceled(self):
        """Разбор 23.11.2026: выдачу задним числом раньше пересчёта учла его
        разница — отмена вернула бы блок на остаток второй раз. Обычная отмена
        (и выдачи задним числом без пересчёта после неё) — как раньше."""
        self.assertEqual(self.backfill().status_code, 201)
        issue_id = self.store.issues[0]['id']
        self.store.movements.append({'id': 1, 'kind': 'recount', 'delta': 0, 'stock_after': 49,
                                     'water_office_id': self.office, 'created_at': datetime(2026, 9, 29, 18, 0)})
        response = self.client.post('/api/water/issues/%d/cancel' % issue_id, json={'reason': 'не тот водитель'})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()['code'], 'WATER_CANCEL_AFTER_RECOUNT')
        self.assertIn('пересчёта 29.09.2026 18:00', response.get_json()['error'])
        self.assertIsNone(self.store.issues[0].get('canceled_at'))
        self.assertEqual(self.store.offices[self.office]['stock'], 49)
        # Пересчёт раньше выдачи — не помеха.
        self.store.movements[0]['created_at'] = datetime(2026, 9, 29, 9, 0)
        response = self.client.post('/api/water/issues/%d/cancel' % issue_id, json={'reason': 'не тот водитель'})
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(self.store.offices[self.office]['stock'], 50)

    def test_welcome_after_an_issue_on_the_same_account_is_fine(self):
        """До 07.12.2026 приветственный после выдачи на этом же аккаунте не
        вносился; «при любых случаях» — вносится."""
        self._issue('activity', datetime(2026, 9, 20, 10, 0))
        response = self.backfill()
        self.assertEqual(response.status_code, 201, response.get_json())
        self.assertEqual(self.store.issues[-1]['kind'], 'welcome')

if __name__ == '__main__':
    unittest.main()
