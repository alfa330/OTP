# -*- coding: utf-8 -*-
"""QR-подтверждение сессии на входе в «Обращения», «Вики» и «Посылки».

Раздел «Мои оценки» давно открывает записи и переписки только после того, как
админ или супервайзер подтвердил QR-код оператора: доступ живёт до конца ЭТОЙ
сессии. Тем же ключом закрыты теперь три раздела целиком — «Обращения»
(переписка по живым водителям) и «Вики» (база знаний компании) с 19.08.2026 по
решению владельца, «Посылки» (ФИО и телефоны водителей в реестре) с 25.08.2026
по постановке задачи #240.

Проверяется именно HTTP-гейт, а не намерение: спрятанный пункт меню доступом не
является, оба раздела открываются прямым адресом. Отдельно фиксируются две
вещи, которые молча ломаются при рефакторинге:

  * порядок проверок — «раздел вам не выдан» обязан отвечать раньше, чем «нужен
    QR», иначе человеку предложат подтвердить доступ к тому, чего у него нет;
  * вики спрашивает подтверждение НА СВОЁМ курсоре: свой коннект стоил бы двух
    слотов пула на один запрос, а пул общий и небольшой.
"""

import ast
import sys
import textwrap
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock
from tests import source_cache

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BOT_PATH = source_cache.monolith_flat_path()

try:
    from flask import Flask
except ImportError:  # pragma: no cover
    Flask = None

from crm import access as crm_access  # noqa: E402
from crm import queries as crm_queries  # noqa: E402
from crm import schema as crm_schema  # noqa: E402
from crm.routes import build_crm_blueprint  # noqa: E402
from parcels import access as parcels_access  # noqa: E402
from parcels import queries as parcels_queries  # noqa: E402
from parcels import schema as parcels_schema  # noqa: E402
from parcels.routes import build_parcels_blueprint  # noqa: E402
from wiki import access as wiki_access  # noqa: E402
from wiki import queries as wiki_queries  # noqa: E402
from wiki.routes import build_wiki_blueprint  # noqa: E402
from driver_chats import access as dch_access  # noqa: E402
from driver_chats import queries as dch_queries  # noqa: E402
from driver_chats.routes import build_driver_chats_blueprint  # noqa: E402


QR_CODE = 'SENSITIVE_ACCESS_REQUIRED'


def crm_ctx(role='operator', user_id=10, department_code='szov', headed=()):
    return {
        'user_id': user_id,
        'name': 'Тест',
        'role': role,
        'department_id': 1,
        'department_code': department_code,
        'headed_department_ids': list(headed),
        'headed_department_codes': ['szov'] if headed else [],
        'group_ids': [],
    }


def parcels_ctx(role='operator', user_id=10, department_code='front_office', headed=()):
    """Портрет сотрудника раздела «Посылки». По умолчанию — менеджер фронт-офиса."""
    return {
        'user_id': user_id,
        'name': 'Тест',
        'role': role,
        'department_id': 909,
        'department_code': department_code,
        'city': 'Тараз',
        'headed_department_ids': list(headed),
        'headed_department_codes': [department_code] if headed else [],
    }


def driver_chats_ctx(role='operator', user_id=10, department_code='szov',
                     direction_model=None, headed=()):
    """Портрет сотрудника раздела «Чаты водителей». По умолчанию — оператор СЗоВ."""
    return {
        'user_id': user_id,
        'name': 'Тест',
        'role': role,
        'department_id': 1,
        'department_code': department_code,
        'direction_model': direction_model,
        'status': 'working',
        'headed_department_ids': list(headed),
        'headed_department_codes': [department_code] if headed else [],
    }


def wiki_ctx(role='operator', user_id=10, headed=(), wiki_enabled=True):
    return {
        'user_id': user_id,
        'otp_role': role,
        'department_id': 1,
        'direction_id': None,
        'headed_department_ids': list(headed),
        'group_ids': [],
        'wiki_roles': [],
        'access_mode': 'auto',
        'wiki_enabled': wiki_enabled,
    }


class _GateRecorder:
    """Подменяет ключ портала и запоминает, о ком и как его спросили."""

    def __init__(self, granted):
        self.granted = granted
        self.calls = []

    def __call__(self, user_id, cursor=None):
        self.calls.append({'user_id': user_id, 'cursor': cursor})
        return self.granted


class _Harness:
    def _cursor_and_db(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = None
        cursor.fetchall.return_value = []
        cursor.rowcount = 0

        db = MagicMock()

        @contextmanager
        def _get_cursor():
            yield cursor

        db._get_cursor = _get_cursor
        return cursor, db

    def _patch(self, module, name, value):
        original = getattr(module, name)
        setattr(module, name, value)
        self.addCleanup(setattr, module, name, original)


class CrmGateHarness(_Harness):
    def build(self, context, granted=False):
        _cursor, db = self._cursor_and_db()
        self._patch(crm_queries, 'load_access_context', lambda _c, _uid: dict(context))
        # Схема «не развёрнута»: /ping тогда не считает счётчики по моку и
        # отвечает валидным JSON. Здесь важен код ответа, а не сводка.
        self._patch(crm_schema, 'schema_is_ready', lambda _c: False)

        gate = _GateRecorder(granted)
        app = Flask(__name__)
        app.register_blueprint(build_crm_blueprint(
            db=db,
            require_api_key=lambda f: f,
            build_cors_preflight_response=lambda: ('', 204),
            resolve_requester=lambda: (context['user_id'], None, None),
            sensitive_access_granted=gate,
        ))
        app.config['TESTING'] = True
        return app.test_client(), gate


class ParcelsGateHarness(_Harness):
    def build(self, context, granted=False):
        _cursor, db = self._cursor_and_db()
        self._patch(parcels_queries, 'load_access_context', lambda _c, _uid: dict(context))
        # Схема «не развёрнута»: /ping тогда не считает счётчики по моку и
        # отвечает валидным JSON. Здесь важен код ответа, а не сводка.
        self._patch(parcels_schema, 'schema_is_ready', lambda _c: False)

        gate = _GateRecorder(granted)
        app = Flask(__name__)
        app.register_blueprint(build_parcels_blueprint(
            db=db,
            require_api_key=lambda f: f,
            build_cors_preflight_response=lambda: ('', 204),
            resolve_requester=lambda: (context['user_id'], None, None),
            sensitive_access_granted=gate,
        ))
        app.config['TESTING'] = True
        return app.test_client(), gate


class DriverChatsGateHarness(_Harness):
    def build(self, context, granted=False, rollout_super_admin_only=False):
        _cursor, db = self._cursor_and_db()
        self._patch(dch_queries, 'load_access_context', lambda _c, _uid: dict(context))
        # По умолчанию проверяем ПЕРИМЕТР, а не стадию выката: этот файл про то,
        # кого раздел спрашивает про QR, и правила обязаны быть проверены
        # заранее — иначе в день, когда флаг снимут, они окажутся непроверенными.
        # Сам флаг проверяется отдельным тестом ниже.
        self._patch(dch_access, 'ROLLOUT_SUPER_ADMIN_ONLY', rollout_super_admin_only)

        gate = _GateRecorder(granted)
        app = Flask(__name__)
        app.register_blueprint(build_driver_chats_blueprint(
            db=db,
            require_api_key=lambda f: f,
            build_cors_preflight_response=lambda: ('', 204),
            resolve_requester=lambda: (context['user_id'], None, None),
            sensitive_access_granted=gate,
            client_ip=lambda: '127.0.0.1',
        ))
        app.config['TESTING'] = True
        return app.test_client(), gate


class WikiGateHarness(_Harness):
    def build(self, context, granted=False):
        _cursor, db = self._cursor_and_db()
        self._patch(wiki_queries, 'load_access_context', lambda _c, _uid: dict(context))

        gate = _GateRecorder(granted)
        app = Flask(__name__)
        app.register_blueprint(build_wiki_blueprint(
            db=db,
            require_api_key=lambda f: f,
            build_cors_preflight_response=lambda: ('', 204),
            resolve_requester=lambda: (context['user_id'], None, None),
            sensitive_access_granted=gate,
            client_ip=lambda: '127.0.0.1',
        ))
        app.config['TESTING'] = True
        return app.test_client(), gate


@unittest.skipIf(Flask is None, 'flask не установлен')
class CrmQrGateTest(CrmGateHarness, unittest.TestCase):
    def test_operator_without_confirmation_is_stopped_everywhere(self):
        """Закрыт весь раздел, а не только чтение списка."""
        client, _gate = self.build(crm_ctx())
        for method, url in (('get', '/api/crm/ping'),
                            ('get', '/api/crm/tickets'),
                            ('get', '/api/crm/meta'),
                            ('post', '/api/crm/tickets'),
                            ('post', '/api/crm/tickets/1/messages'),
                            ('get', '/api/crm/tickets/1')):
            response = getattr(client, method)(url, json={})
            self.assertEqual(response.status_code, 403, '%s %s' % (method, url))
            self.assertEqual(response.get_json().get('code'), QR_CODE, url)

    def test_operator_with_confirmation_passes(self):
        client, gate = self.build(crm_ctx(), granted=True)
        response = client.get('/api/crm/ping')
        self.assertEqual(response.status_code, 200)
        self.assertEqual([call['user_id'] for call in gate.calls], [10])

    def test_supervisor_and_admin_are_not_asked_for_qr(self):
        """У СВ, админа и главы отдела подтверждать доступ не у кого."""
        for context in (crm_ctx(role='sv'),
                        crm_ctx(role='admin', department_code='op'),
                        crm_ctx(role='super_admin', department_code='op'),
                        crm_ctx(role='operator', headed=[1])):
            with self.subTest(role=context['role'], headed=context['headed_department_ids']):
                client, gate = self.build(context, granted=False)
                self.assertEqual(client.get('/api/crm/ping').status_code, 200)
                self.assertEqual(gate.calls, [], 'ключ спрашивали зря')

    def test_trainer_of_the_department_passes_without_qr(self):
        """С задачи #360 тренер СЗоВ в разделе, и ключ у него не спрашивают:
        гейт стоит на рядовых, как в «Вики»."""
        client, gate = self.build(crm_ctx(role='trainer'), granted=False)
        self.assertEqual(client.get('/api/crm/ping').status_code, 200)
        self.assertEqual(gate.calls, [], 'ключ спрашивали зря')

    def test_closed_section_answers_before_the_qr_gate(self):
        """Чужому отделу — «раздел не открыт», а не «покажите QR». Тренер чужого
        отдела здесь же: граница отдела касается и его."""
        for context in (crm_ctx(role='trainer', department_code='tez'),
                        crm_ctx(role='operator', department_code='tez')):
            with self.subTest(role=context['role'], dept=context['department_code']):
                client, gate = self.build(context, granted=False)
                response = client.get('/api/crm/ping')
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.get_json().get('code'), 'CRM_SECTION_CLOSED')
                self.assertEqual(gate.calls, [])

    def test_preflight_is_never_gated(self):
        """OPTIONS обязан отвечать без ключа: иначе браузер не пустит и сам отказ."""
        client, gate = self.build(crm_ctx(), granted=False)
        self.assertEqual(client.options('/api/crm/tickets').status_code, 204)
        self.assertEqual(gate.calls, [])


@unittest.skipIf(Flask is None, 'flask не установлен')
class WikiQrGateTest(WikiGateHarness, unittest.TestCase):
    def test_operator_without_confirmation_is_stopped_everywhere(self):
        client, _gate = self.build(wiki_ctx())
        for url in ('/api/wiki/ping', '/api/wiki/me', '/api/wiki/structure'):
            response = client.get(url)
            self.assertEqual(response.status_code, 403, url)
            self.assertEqual(response.get_json().get('code'), QR_CODE, url)

    def test_operator_with_confirmation_passes(self):
        client, gate = self.build(wiki_ctx(), granted=True)
        self.assertEqual(client.get('/api/wiki/ping').status_code, 200)
        self.assertEqual([call['user_id'] for call in gate.calls], [10])

    def test_gate_reuses_the_request_cursor(self):
        """Пул общий: свой коннект под проверку — два слота на один запрос."""
        client, gate = self.build(wiki_ctx(), granted=True)
        client.get('/api/wiki/ping')
        self.assertTrue(gate.calls)
        self.assertIsNotNone(gate.calls[0]['cursor'],
                             'вики обязана спрашивать ключ на своём курсоре')

    def test_supervisor_and_admin_are_not_asked_for_qr(self):
        for context in (wiki_ctx(role='sv'), wiki_ctx(role='admin'),
                        wiki_ctx(role='super_admin'), wiki_ctx(role='operator', headed=[1])):
            with self.subTest(role=context['otp_role'], headed=context['headed_department_ids']):
                client, gate = self.build(context, granted=False)
                self.assertEqual(client.get('/api/wiki/ping').status_code, 200)
                self.assertEqual(gate.calls, [], 'ключ спрашивали зря')

    def test_department_toggle_answers_before_the_qr_gate(self):
        """Отделу раздел не выдан — подтверждать нечего."""
        client, gate = self.build(wiki_ctx(wiki_enabled=False), granted=False)
        response = client.get('/api/wiki/ping')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json().get('code'), 'WIKI_DEPARTMENT_DISABLED')
        self.assertEqual(gate.calls, [])

    def test_preflight_is_never_gated(self):
        client, gate = self.build(wiki_ctx(), granted=False)
        self.assertEqual(client.options('/api/wiki/structure').status_code, 204)
        self.assertEqual(gate.calls, [])


# Любой существующий UUID: до базы эти запросы не доходят, но конвертер
# маршрута <uuid:…> обязан их пропустить, иначе гейт проверялся бы на 404.
PHOTO_ID = '11111111-2222-4333-8444-555555555555'


@unittest.skipIf(Flask is None, 'flask не установлен')
class ParcelsQrGateTest(ParcelsGateHarness, unittest.TestCase):
    def test_operator_without_confirmation_is_stopped_everywhere(self):
        """Закрыт весь раздел, а не только запись: СЗоВ приходит сюда читать."""
        client, _gate = self.build(parcels_ctx())
        for method, url in (('get', '/api/parcels/ping'),
                            ('get', '/api/parcels'),
                            # Выгрузка (задача #257) — та же дверь, что у экрана:
                            # файл с ФИО и телефонами водителей уносят с собой,
                            # и мягче гейта раздела он быть не может.
                            ('get', '/api/parcels/export'),
                            ('get', '/api/parcels/offices'),
                            ('get', '/api/parcels/filters'),
                            ('get', '/api/parcels/1'),
                            ('post', '/api/parcels'),
                            ('post', '/api/parcels/driver-lookup'),
                            ('post', '/api/parcels/1/status'),
                            # Фотографии вещи: гарнитура собирает блюпринт БЕЗ
                            # хранилища, и это часть проверки — отказ обязан
                            # прийти раньше любого обращения к бакету.
                            ('post', '/api/parcels/1/photos'),
                            ('delete', '/api/parcels/1/photos/' + PHOTO_ID),
                            ('patch', '/api/parcels/1')):
            response = getattr(client, method)(url, json={})
            self.assertEqual(response.status_code, 403, '%s %s' % (method, url))
            self.assertEqual(response.get_json().get('code'), QR_CODE, url)

    def test_szov_operator_is_asked_for_qr_too(self):
        """Требование постановки: QR у ОБОИХ отделов, а не только у пишущего."""
        client, _gate = self.build(parcels_ctx(department_code='szov'))
        response = client.get('/api/parcels')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json().get('code'), QR_CODE)

    def test_operator_with_confirmation_passes(self):
        client, gate = self.build(parcels_ctx(), granted=True)
        self.assertEqual(client.get('/api/parcels/ping').status_code, 200)
        self.assertEqual([call['user_id'] for call in gate.calls], [10])

    def test_supervisor_and_admin_are_not_asked_for_qr(self):
        for context in (parcels_ctx(role='sv', department_code='szov'),
                        parcels_ctx(role='admin', department_code='op'),
                        parcels_ctx(role='super_admin', department_code='op'),
                        parcels_ctx(role='operator', headed=[909])):
            with self.subTest(role=context['role'], headed=context['headed_department_ids']):
                client, gate = self.build(context, granted=False)
                self.assertEqual(client.get('/api/parcels/ping').status_code, 200)
                self.assertEqual(gate.calls, [], 'ключ спрашивали зря')

    def test_trainer_of_the_department_passes_without_qr(self):
        """С задачи #360 тренер СЗоВ читает реестр, и ключ у него не спрашивают."""
        client, gate = self.build(parcels_ctx(role='trainer', department_code='szov'),
                                  granted=False)
        self.assertEqual(client.get('/api/parcels/ping').status_code, 200)
        self.assertEqual(gate.calls, [], 'ключ спрашивали зря')

    def test_closed_section_answers_before_the_qr_gate(self):
        """Чужому отделу — «раздел не открыт», а не «покажите QR». Тренер
        чужого отдела здесь же: граница отдела касается и его.

        Иначе человеку предлагают подтвердить доступ к тому, чего ему не
        выдавали, — тупик, из которого он не выйдет.
        """
        for context in (parcels_ctx(role='trainer', department_code='op'),
                        parcels_ctx(role='operator', department_code='op')):
            with self.subTest(role=context['role'], dept=context['department_code']):
                client, gate = self.build(context, granted=False)
                response = client.get('/api/parcels/ping')
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.get_json().get('code'), 'PARCELS_SECTION_CLOSED')
                self.assertEqual(gate.calls, [])

    def test_reader_passes_the_qr_gate_but_not_the_write_gate(self):
        """Порядок гейтов: сначала QR, потом «только чтение».

        Оператор СЗоВ с подтверждённой сессией обязан получить именно
        PARCELS_READ_ONLY: «покажите QR» на подтверждённой сессии читалось бы как
        сбой подтверждения.
        """
        client, _gate = self.build(parcels_ctx(department_code='szov'), granted=True)
        for method, url in (('post', '/api/parcels'),
                            ('post', '/api/parcels/driver-lookup'),
                            ('post', '/api/parcels/1/status'),
                            ('patch', '/api/parcels/1'),
                            ('post', '/api/parcels/1/photos'),
                            ('delete', '/api/parcels/1/photos/' + PHOTO_ID),
                            ('delete', '/api/parcels/1')):
            response = getattr(client, method)(url, json={})
            self.assertEqual(response.status_code, 403, '%s %s' % (method, url))
            self.assertEqual(response.get_json().get('code'), 'PARCELS_READ_ONLY', url)

    def test_reader_still_reads(self):
        client, _gate = self.build(parcels_ctx(department_code='szov'), granted=True)
        self.assertEqual(client.get('/api/parcels/ping').status_code, 200)

    def test_preflight_is_never_gated(self):
        """OPTIONS обязан отвечать без ключа: иначе браузер не пустит и сам отказ."""
        client, gate = self.build(parcels_ctx(), granted=False)
        self.assertEqual(client.options('/api/parcels').status_code, 204)
        self.assertEqual(client.options('/api/parcels/1').status_code, 204)
        self.assertEqual(gate.calls, [])


@unittest.skipIf(Flask is None, 'flask не установлен')
class DriverChatsQrGateTest(DriverChatsGateHarness, unittest.TestCase):
    """«Чаты водителей» (#271): переписка живого водителя за тем же ключом."""

    def _forbid_vendor(self):
        """Ни один роут не должен дойти до Chat2Desk, пока стоит гейт.

        Это не придирка: обращение к вендору тратит общий месячный лимит, из
        которого живёт ночной синк метрик отдела. Отказ обязан прийти раньше.
        """
        def _boom(*_args, **_kwargs):
            raise AssertionError('раздел пошёл в Chat2Desk мимо гейта')

        from driver_chats import chat2desk as dch_c2d
        for name in ('find_client', 'fetch_window_messages', 'send_internal_comment',
                     'operator_names', 'api_info'):
            self._patch(dch_c2d, name, _boom)

    def test_operator_without_confirmation_is_stopped_everywhere(self):
        """Закрыт весь раздел, а не только поиск."""
        self._forbid_vendor()
        client, _gate = self.build(driver_chats_ctx())
        for method, url in (('get', '/api/driver_chats/context'),
                            ('get', '/api/driver_chats/search?phone=77071234567'),
                            ('post', '/api/driver_chats/open'),
                            ('post', '/api/driver_chats/handoff'),
                            ('get', '/api/driver_chats/journal'),
                            # Выгрузка журнала — та же дверь, что у экрана: файл
                            # с телефонами водителей уносят с собой, и мягче
                            # гейта раздела он быть не может.
                            ('get', '/api/driver_chats/journal/export'),
                            # «Настройки» (поиски сверх лимита) — за той же дверью.
                            ('get', '/api/driver_chats/settings'),
                            ('put', '/api/driver_chats/settings/extra/31')):
            response = getattr(client, method)(url, json={})
            self.assertEqual(response.status_code, 403, '%s %s' % (method, url))
            self.assertEqual(response.get_json().get('code'), QR_CODE, url)

    def test_trainee_is_asked_for_qr_too(self):
        """Стажёр СЗоВ — НЕ исключение, в отличие от «Посылок» и вики.

        Там роль `trainee` проходит гейт молча (известный незакрытый дефект,
        parcels/access.py). Здесь на кону не карточка с телефоном, а переписка
        целиком, и решение принято обратное — осознанно.
        """
        self._forbid_vendor()
        client, _gate = self.build(driver_chats_ctx(role='trainee'))
        response = client.get('/api/driver_chats/context')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json().get('code'), QR_CODE)

    def test_supervisor_and_admin_are_not_asked_for_qr(self):
        """Админ ПОРТАЛА в этом списке больше нет: 08.09.2026 владелец сузил
        периметр, и он сюда вовсе не проходит — его отсекает гейт раздела, а не
        гейт QR (проверяется в test_closed_section_answers_before_the_qr_gate)."""
        for context in (driver_chats_ctx(role='sv'),
                        driver_chats_ctx(role='sv', direction_model='chat_manager'),
                        driver_chats_ctx(role='super_admin', department_code='op'),
                        driver_chats_ctx(role='operator', headed=[1])):
            with self.subTest(role=context['role'], headed=context['headed_department_ids']):
                client, gate = self.build(context, granted=False)
                self.assertEqual(client.get('/api/driver_chats/ping').status_code, 200)
                self.assertEqual(gate.calls, [], 'ключ спрашивали зря')

    def test_trainer_of_the_department_passes_without_qr(self):
        """С задачи #360 тренер СЗоВ в разделе, и ключ у него не спрашивают:
        QR стоит на операторе и стажёре, тренер ни тот, ни другой."""
        client, gate = self.build(driver_chats_ctx(role='trainer'), granted=False)
        self.assertEqual(client.get('/api/driver_chats/ping').status_code, 200)
        self.assertEqual(gate.calls, [], 'ключ спрашивали зря')

    def test_closed_section_answers_before_the_qr_gate(self):
        """Чужому отделу (тренеру в том числе), ЧАТ-МЕНЕДЖЕРУ и админу портала —
        «раздел не открыт».

        Иначе человеку предлагают подтвердить доступ к тому, чего ему не
        выдавали, — тупик, из которого он не выйдет. Чат-менеджер здесь главный
        случай: он сотрудник СЗоВ, то есть по отделу проходит, и отсечь его
        обязана именно проверка направления. Его СУПЕРВАЙЗЕР, наоборот, теперь
        проходит, а админ портала — больше нет (оба края решены владельцем
        08.09.2026, см. driver_chats/access.py).
        """
        self._forbid_vendor()
        for context in (driver_chats_ctx(role='trainer', department_code='op'),
                        driver_chats_ctx(department_code='op'),
                        driver_chats_ctx(direction_model='chat_manager'),
                        driver_chats_ctx(role='admin', department_code='op'),
                        driver_chats_ctx(role='admin', department_code='szov')):
            with self.subTest(role=context['role'], dept=context['department_code'],
                              model=context['direction_model']):
                client, gate = self.build(context, granted=False)
                response = client.get('/api/driver_chats/context')
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.get_json().get('code'),
                                 'DRIVER_CHATS_SECTION_CLOSED')
                self.assertEqual(gate.calls, [])

    def test_operator_passes_the_qr_gate_but_not_the_journal(self):
        """Порядок гейтов: сначала QR, потом «журнал не для вас».

        Оператор с подтверждённой сессией обязан получить именно
        DRIVER_CHATS_JOURNAL_CLOSED: «покажите QR» на подтверждённой сессии
        читалось бы как сбой подтверждения.
        """
        self._forbid_vendor()
        client, _gate = self.build(driver_chats_ctx(), granted=True)
        for url in ('/api/driver_chats/journal', '/api/driver_chats/journal/export'):
            response = client.get(url)
            self.assertEqual(response.status_code, 403, url)
            self.assertEqual(response.get_json().get('code'),
                             'DRIVER_CHATS_JOURNAL_CLOSED', url)

    def test_supervisor_reads_the_journal(self):
        client, _gate = self.build(driver_chats_ctx(role='sv'), granted=False)
        self.assertEqual(client.get('/api/driver_chats/journal').status_code, 200)

    def test_preflight_is_never_gated(self):
        """OPTIONS обязан отвечать без ключа: иначе браузер не пустит и сам отказ."""
        client, gate = self.build(driver_chats_ctx(), granted=False)
        for url in ('/api/driver_chats/search', '/api/driver_chats/handoff',
                    '/api/driver_chats/journal'):
            self.assertEqual(client.options(url).status_code, 204, url)
        self.assertEqual(gate.calls, [])

    def test_rollout_closes_the_section_to_everyone_but_super_admin(self):
        """Стадия выката (решение владельца 03.09.2026): раздел пока виден
        ТОЛЬКО супер-админу, даже тем, кого пускает периметр.

        Отказ при этом «раздел вам не открыт», а не «покажите QR»: подтверждать
        доступ к тому, что ещё не выкатили, — тупик."""
        for context in (driver_chats_ctx(),
                        driver_chats_ctx(role='trainee'),
                        driver_chats_ctx(role='sv'),
                        driver_chats_ctx(role='admin', department_code='szov', headed=[1])):
            with self.subTest(role=context['role']):
                client, _gate = self.build(context, granted=True,
                                           rollout_super_admin_only=True)
                response = client.get('/api/driver_chats/context')
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.get_json().get('code'),
                                 'DRIVER_CHATS_SECTION_CLOSED')

    def test_rollout_still_lets_the_super_admin_in(self):
        client, gate = self.build(driver_chats_ctx(role='super_admin', department_code=''),
                                  granted=False, rollout_super_admin_only=True)
        self.assertEqual(client.get('/api/driver_chats/ping').status_code, 200)
        self.assertEqual(gate.calls, [], 'супер-админа QR не спрашивают')


class GatePolicyTest(unittest.TestCase):
    """Правило «кому нужен QR» — одинаковое во всех трёх разделах."""

    def test_crm_policy(self):
        self.assertTrue(crm_access.requires_sensitive_qr(crm_ctx()))
        self.assertFalse(crm_access.requires_sensitive_qr(crm_ctx(role='sv')))
        self.assertFalse(crm_access.requires_sensitive_qr(crm_ctx(role='trainer')))
        self.assertFalse(crm_access.requires_sensitive_qr(
            crm_ctx(role='admin', department_code='op')))
        # Глава отдела — даже с базовой ролью оператора.
        self.assertFalse(crm_access.requires_sensitive_qr(crm_ctx(headed=[1])))

    def test_wiki_policy(self):
        self.assertTrue(wiki_access.requires_sensitive_qr('operator'))
        self.assertFalse(wiki_access.requires_sensitive_qr('sv'))
        self.assertFalse(wiki_access.requires_sensitive_qr('trainer'))
        self.assertFalse(wiki_access.requires_sensitive_qr('admin'))
        self.assertFalse(wiki_access.requires_sensitive_qr('superadmin'))
        self.assertFalse(wiki_access.requires_sensitive_qr('operator', is_department_head=True))

    def test_parcels_policy(self):
        self.assertTrue(parcels_access.requires_sensitive_qr(parcels_ctx()))
        self.assertTrue(parcels_access.requires_sensitive_qr(
            parcels_ctx(department_code='szov')))
        self.assertFalse(parcels_access.requires_sensitive_qr(parcels_ctx(role='sv')))
        self.assertFalse(parcels_access.requires_sensitive_qr(
            parcels_ctx(role='admin', department_code='op')))
        # Глава отдела — даже с базовой ролью оператора.
        self.assertFalse(parcels_access.requires_sensitive_qr(parcels_ctx(headed=[909])))

    def test_capabilities_tell_the_front_about_the_gate(self):
        """Фронт рисует замок по одному источнику правды, а не по роли."""
        self.assertTrue(crm_access.capabilities(crm_ctx())['requires_qr'])
        self.assertFalse(crm_access.capabilities(crm_ctx(role='sv'))['requires_qr'])
        self.assertTrue(parcels_access.capabilities(parcels_ctx())['requires_qr'])
        self.assertFalse(parcels_access.capabilities(parcels_ctx(role='sv'))['requires_qr'])


def _approval_perimeter():
    """Функция периметра из монолита. Импортировать bot_schedule2 нельзя — он на
    старте поднимает пул к боевой базе, поэтому берём функции через ast."""
    from tests import source_cache
    source = BOT_PATH.read_text(encoding='utf-8-sig')
    module = source_cache.parse(source)
    namespace = {}
    for name in ('_normalize_user_role', '_sensitive_access_approval_error'):
        node = next(n for n in module.body
                    if isinstance(n, ast.FunctionDef) and n.name == name)
        exec(textwrap.dedent(ast.get_source_segment(source, node)), namespace)
    return namespace['_sensitive_access_approval_error']


SZOV, OP = 1, 367


class ApprovalPerimeterTest(unittest.TestCase):
    """Кто кому вправе подтвердить QR. Периметр — свой отдел."""

    @classmethod
    def setUpClass(cls):
        cls.check = staticmethod(_approval_perimeter())

    def verdict(self, *, role, approver_id=100, approver_dept=SZOV, headed=(),
                operator_dept=SZOV, operator_supervisor=None, operator_role='operator'):
        return self.check(
            approver_role=role,
            approver_id=approver_id,
            approver_department_id=approver_dept,
            approver_headed_department_ids=list(headed),
            operator_department_id=operator_dept,
            operator_supervisor_id=operator_supervisor,
            operator_role=operator_role,
        )

    def test_super_admin_approves_anyone(self):
        self.assertIsNone(self.verdict(role='super_admin', operator_dept=OP))

    def test_global_admin_approves_anyone(self):
        """Админ без своего отдела — вне отделов вовсе."""
        self.assertIsNone(self.verdict(role='admin', operator_dept=OP))

    def test_supervisor_approves_the_whole_department(self):
        """Главное изменение: не «свои операторы», а весь свой отдел."""
        self.assertIsNone(self.verdict(role='sv', operator_supervisor=999))

    def test_supervisor_stops_at_the_department_border(self):
        error = self.verdict(role='sv', operator_dept=OP)
        self.assertIsNotNone(error)
        self.assertEqual(error[1], 403)
        self.assertIn('своего отдела', error[0])

    def test_supervisor_without_department_keeps_own_operators(self):
        """Прежнее право остаётся: иначе СВ без отдела в профиле потерял бы всех."""
        self.assertIsNone(self.verdict(role='sv', approver_dept=None,
                                       operator_supervisor=100))
        error = self.verdict(role='sv', approver_dept=None, operator_supervisor=999)
        self.assertIsNotNone(error)
        self.assertIn('не указан отдел', error[0])

    def test_supervisor_cannot_approve_operator_without_department(self):
        error = self.verdict(role='sv', operator_dept=None)
        self.assertIsNotNone(error)

    def test_department_head_approves_own_department(self):
        self.assertIsNone(self.verdict(role='admin', headed=[SZOV], operator_dept=SZOV))
        # Глава с базовой ролью оператора — тоже глава.
        self.assertIsNone(self.verdict(role='operator', headed=[SZOV], operator_dept=SZOV))

    def test_department_head_stops_at_the_department_border(self):
        """Назначение главой заменяет базовую роль: чужой отдел ему закрыт."""
        error = self.verdict(role='admin', headed=[SZOV], operator_dept=OP)
        self.assertIsNotNone(error)
        self.assertEqual(error[1], 403)
        self.assertIn('своего отдела', error[0])

    def test_head_of_two_departments_covers_both(self):
        self.assertIsNone(self.verdict(role='admin', headed=[SZOV, OP], operator_dept=OP))

    def test_operator_and_trainee_approve_nobody(self):
        for role in ('operator', 'trainee', ''):
            for operator_role in ('operator', 'trainee'):
                with self.subTest(role=role, operator_role=operator_role):
                    error = self.verdict(role=role, operator_role=operator_role)
                    self.assertIsNotNone(error)
                    self.assertEqual(error[1], 403)
                    self.assertIn('администратор', error[0])

    def test_trainer_approves_trainees_of_any_department_and_nobody_else(self):
        """Решение владельца 08.12.2026: «должен быть ограничитель кюар который
        будет открыть тренер». Стажёров тренер ведёт по всей компании (его список
        «Стажёры» — тоже), а операторов не открывает никому."""
        for operator_dept in (SZOV, OP, None):
            self.assertIsNone(self.verdict(role='trainer', operator_role='trainee', operator_dept=operator_dept),
                              operator_dept)
            self.assertIsNone(self.verdict(role='trainer', approver_dept=None, operator_role='trainee',
                                           operator_dept=operator_dept), operator_dept)
        for operator_role in ('operator', 'accounting_manager', 'marketing_manager', None):
            error = self.verdict(role='trainer', operator_role=operator_role)
            self.assertEqual(error, ('Тренер подтверждает доступ только стажёрам', 403), operator_role)
        # Тренер-глава отдела — по правилу главы: свой отдел, а не стажёры всей компании.
        self.assertIsNotNone(self.verdict(role='trainer', headed=(OP,), operator_role='trainee', operator_dept=SZOV))
        self.assertIsNone(self.verdict(role='trainer', headed=(OP,), operator_role='trainee', operator_dept=OP))

    def test_supervisor_and_head_still_approve_trainees(self):
        """«Тренер + как сейчас» (ответ владельца 08.12.2026): прежние подтверждающие
        стажёра своего отдела не теряют."""
        self.assertIsNone(self.verdict(role='sv', operator_role='trainee'))
        self.assertIsNone(self.verdict(role='admin', headed=(SZOV,), operator_role='trainee'))
        self.assertIsNone(self.verdict(role='super_admin', operator_role='trainee', operator_dept=OP))


if __name__ == '__main__':
    unittest.main()
