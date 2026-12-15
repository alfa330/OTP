# -*- coding: utf-8 -*-
"""Автообзвон Тез КЦ (15.10.2026): ручки (Flask поверх подделки сервиса), правила без базы и
сторож «номер водителя не уходит в телефон» для новых путей. Полный путь с базой —
test_dial_list_tez_postgres.py."""
import inspect
import io
import os
import sys
import unittest
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dial_list import routes as dial_routes  # noqa: E402
from dial_list import service as dial_service  # noqa: E402

TEZ, RCC = 560, 1954


def _client(svc, role='operator', heads=(), supervisor_code=None, mirror=None, user_id=7, global_admin=None,
            qr_locked=None, qr_granted=None, db=None, call_journal_client=None):
    import flask
    requester = (user_id, 'Сотрудник', 'x', role, None, None, None, f'user{user_id}')
    bp = dial_routes.build_dial_list_blueprint(
        db=db, require_api_key=lambda fn: fn, build_cors_preflight_response=lambda: ('', 204),
        resolve_requester=lambda: (user_id, requester, None), is_admin_role=lambda r: r == 'admin',
        headed_department_ids=lambda rid: list(heads),
        is_supervisor_role=lambda r: r == 'sv', department_code_of=lambda uid: supervisor_code,
        service=svc, tez_leads_mirror=mirror,
        is_global_admin=(lambda rid, r: global_admin) if global_admin is not None else None,
        qr_locked=qr_locked, qr_granted=qr_granted, call_journal_client=call_journal_client)
    app = flask.Flask(f'dial_list_tez_{id(svc)}')
    app.register_blueprint(bp)
    return app.test_client()


class _Svc:
    """Подделка сервиса: записывает вызовы; профиль отдела — из profiles."""

    def __init__(self, profiles=None, scope=None):
        self.calls = []
        self.profiles = profiles or {TEZ: 'tez', RCC: 'remote_cc'}
        self.scope = scope

    def manager_scope(self, is_admin, headed, login=None, supervisor_department_code=None, **extra):
        self.calls.append(('scope', is_admin, supervisor_department_code, extra))
        return None if is_admin else self.scope

    def department_profile(self, department_id):
        return self.profiles.get(int(department_id), 'remote_cc')

    # Оператор 7 — из Тез КЦ, 8 — из удалённого КЦ (замок телефона до QR — только у Тез).
    def operator_profile(self, user_id):
        self.calls.append(('profile', user_id))
        return {7: 'tez', 8: 'remote_cc'}.get(int(user_id))

    # телефон
    def get_state(self, user_id, phone_version=None):
        self.calls.append(('state', user_id))
        return {"enabled": True, "portion": None}

    def start_call(self, user_id, assignment_id, **extra):
        self.calls.append(('call', assignment_id, extra))
        return {"attempt_id": "att-1"}

    def set_attempt_outcome(self, user_id, attempt_id, outcome_id, comment="", subtype_id=None, **extra):
        self.calls.append(('outcome', attempt_id, outcome_id, extra))
        return {"attempt_id": attempt_id}

    def auto_next(self, user_id, status=None, phone_version=None):
        self.calls.append(('auto_next', status, phone_version))
        return {"next": None, "reason": "wait", "retry_after_sec": 30, "portion": None}

    def send_whatsapp(self, user_id, lead_id, template_id, attempt_id=None):
        self.calls.append(('wa', lead_id, template_id, attempt_id))
        return {"sent": True, "template_title": "Бонус"}

    def add_lead_comment(self, user_id, lead_id, text):
        self.calls.append(('comment', user_id, lead_id, text))
        return {"lead_id": lead_id, "last_comment": text, "last_comment_label": "сегодня, 10:00",
                "last_comment_outcome": "без звонка"}

    def driver_phones(self, lead_id, masked=True, operator_id=None):
        self.calls.append(('phones', lead_id, operator_id))
        return {"lead_id": lead_id, "phones": []}

    def add_driver_phone(self, actor_id, lead_id, raw_phone, operator=False):
        self.calls.append(('phone_add', actor_id, lead_id, raw_phone, operator))
        return {"lead_id": lead_id, "phones": [{"id": 1, "phone": "+7 705 000 00 02", "mine": True}]}

    def remove_driver_phone(self, actor_id, lead_id, phone_id, operator=False):
        self.calls.append(('phone_remove', actor_id, lead_id, phone_id, operator))
        return {"lead_id": lead_id, "phones": []}

    def route_call(self, user_id, prefix, number):
        self.calls.append(('route_call', user_id, prefix, number))
        return {"general_call_id": "gc-1", "prefix": prefix, "from_title": "8 707 080 00 80 (пассажиры)",
                "number": "+7 747 352 42 48", "api_ms": 120}

    # руководитель
    def list_departments(self, department_ids=None, profile=None):
        self.calls.append(('list', department_ids, profile))
        return [{"department_id": d} for d, p in sorted(self.profiles.items()) if profile is None or p == profile]

    def candidate_departments(self, profile=None):
        self.calls.append(('candidates', profile))
        return []

    def enroll_department(self, department_id, changed_by=None, **extra):
        self.calls.append(('enroll', department_id, extra))
        return {"department_id": department_id, "profile": extra.get('profile', 'remote_cc')}

    def department_settings(self, department_id):
        return {"department_id": department_id, "profile": self.department_profile(department_id),
                "outcome_groups": self.groups}

    # Вкладки итогов отдела (27.11.2026): ответ ручки итогов берёт их из настроек.
    groups = []

    def save_department_settings(self, department_id, payload, changed_by=None):
        self.calls.append(('settings', department_id, payload))
        return {"department_id": department_id}

    # Итоги звонка (20.11.2026): версия справочника туда и обратно.
    def outcomes(self, department_id, with_version=False):
        self.calls.append(('outcomes', department_id, with_version))
        rows = [{"id": "o-1", "name": "Отказ"}]
        return (rows, "v-1") if with_version else rows

    def save_outcomes(self, department_id, items, changed_by=None, version=None, with_version=False, **extra):
        self.calls.append(('save_outcomes', department_id, items, version, with_version, *extra.items()))
        if version == 'old':
            raise dial_service.DialListError(dial_service.OUTCOMES_STALE, 409, kind='stale')
        rows = [{"id": "o-1", "name": "Отказ"}]
        return (rows, "v-2") if with_version else rows

    def offers(self, department_id):
        return {"department_id": department_id, "items": []}

    def save_offers(self, department_id, items, changed_by=None):
        self.calls.append(('offers', department_id, items))
        return {"department_id": department_id, "items": items}

    def whatsapp_settings(self, department_id, refresh=False):
        self.calls.append(('wa_settings', department_id, refresh))
        return {"license_id": None}

    def save_whatsapp(self, department_id, payload, changed_by=None):
        self.calls.append(('wa_save', department_id, payload))
        return {"license_id": payload.get('license_id')}

    def save_wa_media(self, department_id, template_id, data, file_name="", uploaded_by=None):
        self.calls.append(('wa_media_save', department_id, template_id, len(data), file_name, uploaded_by))
        return {"template_id": template_id, "media": {"file_name": file_name}}

    def wa_media(self, department_id, template_id):
        self.calls.append(('wa_media', department_id, template_id))
        return b'\x89PNG\r\n\x1a\nxx', 'image/png', 'promo.png'

    def import_leads(self, department_id, uploaded_by, file_name, rows, period=None, require_iin=True):
        self.calls.append(('import', department_id, file_name, len(rows), require_iin, period))
        return {"rows_total": len(rows), "rows_new": len(rows), "rows_duplicate": 0, "rows_invalid": 0,
                "period": (period or date(2026, 10, 1)).isoformat()}

    def request_sign_check(self, reason=""):
        self.calls.append(('sign_check', reason))

    def request_trip_check(self, reason=""):
        self.calls.append(('trip_check', reason))
        return True

    @property
    def trip_checker(self):
        class _State:
            def state(self):
                return {"configured": True, "running": True, "last_run": None}
        return _State()

    def overview(self, department_ids, day, **extra):
        self.calls.append(('overview', department_ids, extra))
        return []

    def funnel(self, department_id, **filters):
        self.calls.append(('funnel', department_id, filters))
        return {"totals": {}}


class FunnelRouteTests(unittest.TestCase):
    """«Воронка ОП» Тез (задача #407): фильтры ручки — до сервиса проверены и приведены к типам."""

    def test_filters_reach_the_service_typed(self):
        svc = _Svc()
        client = _client(svc, role='admin')
        batch = '0b0e2f3a-1111-4c4c-8d8d-0123456789ab'
        resp = client.get(f'/api/dial_list/departments/560/funnel?period=2026-10&batch_id={batch}'
                          '&date_from=2026-10-01&date_to=2026-10-15&city=%D0%B0%D0%BB%D0%BC%D0%B0%D1%82%D1%8B')
        self.assertEqual(resp.status_code, 200)
        call = [c for c in svc.calls if c[0] == 'funnel'][-1]
        self.assertEqual(call[1], 560)
        self.assertEqual(call[2], {"period": date(2026, 10, 1), "batch_id": batch,
                                   "date_from": date(2026, 10, 1), "date_to": date(2026, 10, 15),
                                   "city": 'алматы'})
        # Без фильтров — всё пустое, база — обзваниваемый месяц (сервис решит сам).
        client.get('/api/dial_list/departments/560/funnel')
        self.assertEqual([c for c in svc.calls if c[0] == 'funnel'][-1][2],
                         {"period": None, "batch_id": None, "date_from": None, "date_to": None, "city": None})

    def test_bad_filters_are_refused_before_the_service(self):
        svc = _Svc()
        client = _client(svc, role='admin')
        self.assertEqual(client.get('/api/dial_list/departments/560/funnel?date_from=01.10.2026').status_code, 400)
        self.assertEqual(client.get('/api/dial_list/departments/560/funnel?batch_id=abc').status_code, 404)
        self.assertEqual(client.get('/api/dial_list/departments/560/funnel?period=2026-13').status_code, 400)
        self.assertFalse([c for c in svc.calls if c[0] == 'funnel'])

    def test_funnel_is_closed_to_an_operator(self):
        svc = _Svc(scope=[])
        self.assertEqual(_client(svc).get('/api/dial_list/departments/560/funnel').status_code, 403)
        self.assertFalse([c for c in svc.calls if c[0] == 'funnel'])


class OperatorRoutesTests(unittest.TestCase):
    def test_tez_phone_is_closed_until_qr(self):
        """Владелец 06.11.2026: телефон Тез закрыт до сканирования QR — ручки с данными обзвона и звонок
        отвечают 403 qr_locked, пока сессия телефона не подтверждена; итог разговора не держится."""
        locked = {"value": True}
        svc = _Svc()
        client = _client(svc, user_id=7, qr_locked=lambda uid: locked["value"])
        resp = client.get('/api/operator/dial_list', headers={'X-ICore-Phone-Version': '3.22.47'})
        body = resp.get_json()
        self.assertEqual((resp.status_code, body["error_kind"]), (403, 'qr_locked'))
        self.assertEqual(body["error"], dial_routes.TEZ_QR_LOCKED)
        # Телефон до 3.22.47 QR не нарисует: тот же отказ, но с просьбой обновиться.
        for headers in ({'X-ICore-Phone-Version': '3.22.46'}, {}):
            resp = client.get('/api/operator/dial_list', headers=headers)
            self.assertEqual((resp.status_code, resp.get_json()["error_kind"]), (403, 'qr_locked'), headers)
            self.assertIn('обновите', resp.get_json()["error"], headers)
        for method, url in (('post', '/api/operator/dial_list/items/asg-1/call'),
                            ('post', '/api/operator/dial_list/auto/next'),
                            ('post', '/api/operator/dial_list/leads/lead-1/whatsapp'),
                            ('post', '/api/operator/dial_list/leads/lead-1/comment'),
                            ('get', '/api/operator/dial_list/leads/lead-1/phones'),
                            ('post', '/api/operator/dial_list/leads/lead-1/phones'),
                            ('delete', '/api/operator/dial_list/leads/lead-1/phones/5')):
            kwargs = {} if method in ('get', 'delete') else {'json': {}}
            self.assertEqual(getattr(client, method)(url, **kwargs).status_code, 403, url)
        self.assertFalse([c for c in svc.calls if c[0].startswith('phone')])
        self.assertNotIn('state', [c[0] for c in svc.calls])
        self.assertNotIn('call', [c[0] for c in svc.calls])
        # Итог разговора — без замка: идущий звонок замок не обрывает.
        self.assertEqual(client.post('/api/operator/dial_list/attempts/att-1/outcome',
                                     json={"outcome_id": "o1"}).status_code, 200)
        # Подтвердили — всё открыто; профиль отдела не спрашиваем (замка нет).
        locked["value"] = False
        calls_before = len([c for c in svc.calls if c[0] == 'profile'])
        self.assertEqual(client.get('/api/operator/dial_list').status_code, 200)
        self.assertEqual(len([c for c in svc.calls if c[0] == 'profile']), calls_before)
        # Удалённый КЦ без подтверждения — как раньше: замок только у Тез.
        svc = _Svc()
        client = _client(svc, user_id=8, qr_locked=lambda uid: True)
        self.assertEqual(client.get('/api/operator/dial_list').status_code, 200)
        # Профиль отдела — из кэша: второй запрос его не спрашивает.
        client.get('/api/operator/dial_list')
        self.assertEqual(len([c for c in svc.calls if c[0] == 'profile']), 1)

    def test_qr_lock_helper_is_defined_before_the_blueprint_is_built(self):
        """bot_schedule2 строит блюпринт раздела на уровне модуля: функция замка, определённая ниже, —
        NameError, и раздел обзвона не подключился бы вовсе."""
        src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'bot_schedule2.py'),
                   encoding='utf-8').read()
        self.assertLess(src.index('def _dial_list_qr_locked(user_id):'),
                        src.index('_dial_list_bp = build_dial_list_blueprint('))
        self.assertIn('qr_locked=_dial_list_qr_locked,', src)
        lock = src[src.index('def _dial_list_qr_locked(user_id):'):src.index('def _dial_list_qr_locked(user_id):') + 900]
        self.assertIn('not in SENSITIVE_QR_GATED_ROLES', lock)
        self.assertIn('return not _sensitive_access_granted_for_user(', lock)
        self.assertIn('return True', lock)   # сбой проверки — закрыт

    def test_remote_cc_qr_session_flag_reaches_the_service(self):
        """Владелец 24.11.2026: удалённому КЦ звонки прямые, если сессию телефона подтвердил скан QR. Флаг сессии
        уходит сервису как есть (True — прямые, False — кнопка QR); роль без QR (None) и сбой проверки — вызов
        прежний, без флага (через АТС, кнопки нет); Тез его не спрашивает вовсе: прямой звонок у Тез от QR не
        зависит."""
        class _QrSvc(_Svc):
            def get_state(self, user_id, phone_version=None, **extra):
                self.calls.append(('state', user_id, extra))
                return {"enabled": True, "portion": None}

            def issue_next_portion(self, user_id, phone_version=None, **extra):
                self.calls.append(('next', user_id, extra))
                return {"enabled": True, "portion": None}

            def recall_lead(self, user_id, lead_id, phone_version=None, **extra):
                self.calls.append(('recall', lead_id, extra))
                return {"assignment_id": "asg-2", "enabled": True}

        asked = []

        def granted(value):
            def check(uid):
                asked.append(uid)
                if isinstance(value, Exception):
                    raise value
                return value
            return check

        def flags(svc):
            return [c[-1] for c in svc.calls if c[0] in ('state', 'next', 'recall', 'call')]

        # Удалённый КЦ (оператор 8), сессия подтверждена — флаг во всех четырёх ручках.
        svc = _QrSvc()
        client = _client(svc, user_id=8, qr_granted=granted(True))
        self.assertEqual(client.get('/api/operator/dial_list').status_code, 200)
        self.assertEqual(client.post('/api/operator/dial_list/next', json={}).status_code, 200)
        self.assertEqual(client.post('/api/operator/dial_list/leads/lead-1/recall', json={}).status_code, 200)
        self.assertEqual(client.post('/api/operator/dial_list/items/asg-1/call', json={},
                                     headers={'X-ICore-Phone-Version': '3.22.66'}).status_code, 200)
        self.assertEqual(flags(svc), [{"qr_granted": True}] * 3 + [{"phone_version": '3.22.66', "qr_granted": True}])
        self.assertEqual(asked, [8, 8, 8, 8])
        # Не подтверждена — флаг False (телефону кнопка QR); роль без QR или проверка упала — вызов прежний.
        for value, expected in ((False, {"qr_granted": False}), (None, {}), (RuntimeError('база'), {})):
            svc = _QrSvc()
            client = _client(svc, user_id=8, qr_granted=granted(value))
            self.assertEqual(client.get('/api/operator/dial_list').status_code, 200, value)
            self.assertEqual(client.post('/api/operator/dial_list/items/asg-1/call', json={}).status_code, 200, value)
            self.assertEqual(flags(svc), [expected, expected], value)
        # Тез: флаг сессии не спрашиваем — ни в состоянии, ни у звонка.
        asked.clear()
        svc = _QrSvc()
        client = _client(svc, user_id=7, qr_granted=granted(True))
        client.get('/api/operator/dial_list')
        client.post('/api/operator/dial_list/items/asg-1/call', json={})
        self.assertEqual((asked, flags(svc)), ([], [{}, {}]))

    def test_auto_next_passes_the_qr_flag_to_szov_but_not_to_tez(self):
        """06.12.2026: обзвоны СЗоВ звонят напрямую по QR — состояние в ответе «кому звонить следующим» тоже с флагом
        сессии, как у GET: без него телефон перед каждым автозвонком видел «прямого звонка нет». Тез флаг не спрашивает."""
        class _AutoSvc(_Svc):
            def operator_profile(self, user_id):
                return {7: 'tez', 9: 'activation'}.get(int(user_id))

            def auto_next(self, user_id, status=None, phone_version=None, **extra):
                self.calls.append(('auto_next', user_id, extra))
                return {"next": None, "reason": "wait", "retry_after_sec": 30, "portion": None}

        for user_id, value, expected in ((9, True, {"qr_granted": True}), (9, False, {"qr_granted": False}),
                                         (9, None, {}), (7, True, {})):
            svc = _AutoSvc()
            client = _client(svc, user_id=user_id, qr_granted=lambda uid, value=value: value)
            resp = client.post('/api/operator/dial_list/auto/next', json={"status": "active"})
            self.assertEqual(resp.status_code, 200, (user_id, value))
            self.assertEqual([c[2] for c in svc.calls if c[0] == 'auto_next'], [expected], (user_id, value))

    def test_qr_granted_helper_is_defined_before_the_blueprint_is_built(self):
        """Флаг сессии для удалённого КЦ — функция монолита выше блюпринта (иначе NameError и раздел обзвона не
        подключился бы вовсе); роль без QR (тот же список, что у замка Тез) и сбой — None: через АТС, кнопки нет."""
        src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'bot_schedule2.py'),
                   encoding='utf-8').read()
        head = 'def _dial_list_qr_granted(user_id):'
        self.assertLess(src.index(head), src.index('_dial_list_bp = build_dial_list_blueprint('))
        self.assertIn('qr_granted=_dial_list_qr_granted,', src)
        body = src[src.index(head):src.index('\ntry:\n    from dial_list.routes', src.index(head))]
        self.assertIn('return bool(_sensitive_access_granted_for_user(int(user_id)))', body)
        self.assertIn('not in SENSITIVE_QR_GATED_ROLES:\n            return None', body)
        self.assertNotIn('return False', body)
        self.assertEqual(body.count('return None'), 2)   # роль без QR и сбой проверки — через АТС

    def test_route_call_reaches_the_service_without_the_qr_lock(self):
        """#451: звонок с префиксом — ручной набор, а не данные обзвона: замок до QR его не держит, prefix и
        number уходят сервису как пришли; ответ сервиса — телефону целиком."""
        svc = _Svc()
        client = _client(svc, qr_locked=lambda uid: True)
        resp = client.post('/api/operator/dial_list/route_call', json={"prefix": "2222", "number": "87473524248"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(svc.calls[-1], ('route_call', 7, '2222', '87473524248'))
        self.assertEqual((resp.get_json()["general_call_id"], resp.get_json()["api_ms"]), ('gc-1', 120))

    def test_outgoing_routes_go_to_the_phone_settings(self):
        """#451: префиксы — в настройках SIP телефона (ключ outgoing_routes), их сборка не роняет регистрацию."""
        src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'bot_schedule2.py'),
                   encoding='utf-8').read()
        settings = src[src.index("def operator_sip_settings_endpoint():"):src.index("ICORE_PHONE_PUBLISH_TOKEN_ENV = ")]
        self.assertIn('"outgoing_routes": _dial_list_outgoing_routes(requester_id),', settings)
        helper = src[src.index('def _dial_list_outgoing_routes(user_id):'):
                     src.index('def _dial_list_outgoing_routes(user_id):') + 700]
        self.assertIn('return _dial_list_service.outgoing_routes_for(int(user_id))', helper)
        self.assertIn('except Exception:', helper)
        self.assertIn('return None', helper)

    def test_outcomes_route_carries_the_version_both_ways(self):
        """Редактор итогов сохраняет сам (20.11.2026): GET отдаёт версию справочника, PUT передаёт присланную
        сервису строкой; устаревшая — 409 error_kind 'stale'; без версии (старая сборка сайта) — None."""
        svc = _Svc()
        client = _client(svc, role='admin')
        got = client.get(f'/api/dial_list/departments/{TEZ}/outcomes')
        self.assertEqual((got.status_code, got.get_json()["version"]), (200, 'v-1'))
        self.assertIn(('outcomes', TEZ, True), svc.calls)
        put = client.put(f'/api/dial_list/departments/{TEZ}/outcomes', json={"items": [{"name": "Отказ"}], "version": 'v-1'})
        self.assertEqual((put.status_code, put.get_json()["version"]), (200, 'v-2'))
        # Вкладки (27.11.2026) не присланы — сервису ключа нет: старая сборка сайта их не трогает.
        self.assertEqual(svc.calls[-1], ('save_outcomes', TEZ, [{"name": "Отказ"}], 'v-1', True))
        stale = client.put(f'/api/dial_list/departments/{TEZ}/outcomes', json={"items": [], "version": 'old'})
        self.assertEqual((stale.status_code, stale.get_json().get("error_kind")), (409, 'stale'))
        client.put(f'/api/dial_list/departments/{TEZ}/outcomes', json={"items": []})
        self.assertIsNone(svc.calls[-1][3])
        client.put(f'/api/dial_list/departments/{TEZ}/outcomes', json={"items": [], "version": 7})
        self.assertEqual(svc.calls[-1][3], '7')

    def test_wa_employee_refresh_is_wired_and_defined_before_the_service_is_built(self):
        """Ответственный в чате ChatApp (20.11.2026): освежение справочника сотрудников ChatApp приходит в
        сервис из bot_schedule2 и объявлено до сборки раздела (иначе NameError — раздел не подключился бы)."""
        src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'bot_schedule2.py'),
                   encoding='utf-8').read()
        self.assertLess(src.index('def _dial_list_wa_employee_refresh():'),
                        src.index('_dial_list_bp = build_dial_list_blueprint('))
        self.assertIn('wa_employee_refresh=_dial_list_wa_employee_refresh,', src)
        body = src[src.index('def _dial_list_wa_employee_refresh():'):src.index('def _dial_list_tez_leads_mirror(')]
        self.assertIn('db.sync_chatapp_employees(client.list_employees(company_id))', body)
        self.assertIn('return _chatapp_automatch_authors()', body)

    def test_tez_app_accounts_lookup_is_wired_and_defined_before_the_service_is_built(self):
        """#469, п. 4: поиск аккаунтов TEZ APP для «Профиля» — клиент карточки клиента ТП, объявлен до сборки
        раздела и передан сервису (без него ссылки в админку так и не появились бы)."""
        src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'bot_schedule2.py'),
                   encoding='utf-8').read()
        built = src.index('_dial_list_bp = build_dial_list_blueprint(')
        self.assertLess(src.index('def _dial_list_tez_accounts_lookup(phone):'), built)
        self.assertLess(src.index('def _dial_list_tez_accounts_configured():'), built)
        self.assertIn('tez_accounts_lookup=_dial_list_tez_accounts_lookup,', src[built:])
        self.assertIn('tez_accounts_configured=_dial_list_tez_accounts_configured)', src[built:])
        body = src[src.index('def _dial_list_tez_accounts():'):src.index('def _dial_list_wa_client_factory():')]
        self.assertIn('from client_cards.tez import TezAccounts', body)
        self.assertIn('.by_phone(', body)
        self.assertIn('== SOURCE_ACCOUNTS', body)

    def test_wa_responsible_runs_off_the_request_thread_by_default(self):
        """Назначение ответственного не задерживает ответ телефону: без подмены — свой поток-демон."""
        import threading
        svc = dial_service.DialListService(db=None, wa_client_factory=lambda: None)
        self.assertIs(svc._wa_spawn, dial_service._spawn_daemon)
        done = threading.Event()
        seen = {}

        def work():
            seen['thread'] = threading.current_thread()
            done.set()

        dial_service._spawn_daemon(work)
        self.assertTrue(done.wait(5))
        self.assertIsNot(seen['thread'], threading.current_thread())
        self.assertTrue(seen['thread'].daemon)

    def test_call_passes_auto_and_status_only_when_the_phone_sent_them(self):
        svc = _Svc()
        client = _client(svc)
        self.assertEqual(client.post('/api/operator/dial_list/items/asg-1/call').status_code, 200)
        client.post('/api/operator/dial_list/items/asg-2/call', json={"auto": True, "status": "active"})
        client.post('/api/operator/dial_list/items/asg-3/call', json={"auto": "yes", "status": "outbound"})
        self.assertEqual([c for c in svc.calls if c[0] == 'call'], [
            ('call', 'asg-1', {}),
            ('call', 'asg-2', {"auto": True, "operator_status": "active"}),
            # auto — только настоящий true: строка «yes» — ручной звонок.
            ('call', 'asg-3', {"auto": False, "operator_status": "outbound"})])

    def test_outcome_tabs_go_both_ways_only_when_sent(self):
        """Вкладки итогов (27.11.2026): ручка итогов отдаёт вкладки отдела и передаёт присланные; телефон — итоги
        остальных вкладок (group_outcomes), ключа нет — сервису его нет (телефон без вкладок)."""
        svc = _Svc()
        svc.groups = [{"key": 'trips', "name": 'Поездки', "required": True}]
        client = _client(svc, role='admin')
        got = client.get(f'/api/dial_list/departments/{TEZ}/outcomes').get_json()
        self.assertEqual(got["groups"], svc.groups)
        tabs = [{"key": 'trips', "name": 'Поездки'}, {"key": 'promo', "name": 'Акции', "required": False}]
        put = client.put(f'/api/dial_list/departments/{TEZ}/outcomes',
                         json={"items": [{"name": "Отказ", "group": 'trips'}], "groups": tabs})
        self.assertEqual((put.status_code, put.get_json()["groups"]), (200, svc.groups))
        self.assertEqual(svc.calls[-1], ('save_outcomes', TEZ, [{"name": "Отказ", "group": 'trips'}], None, True,
                                         ('groups', tabs)))
        client.post('/api/operator/dial_list/attempts/att-1/outcome', json={"outcome_id": "o1"})
        client.post('/api/operator/dial_list/attempts/att-2/outcome',
                    json={"outcome_id": "o1", "group_outcomes": [{"outcome_id": "o7", "subtype_id": None}]})
        self.assertEqual([c for c in svc.calls if c[0] == 'outcome'], [
            ('outcome', 'att-1', 'o1', {}),
            ('outcome', 'att-2', 'o1', {"group_outcomes": [{"outcome_id": "o7", "subtype_id": None}]})])

    def test_outcome_passes_due_and_offers_only_when_sent(self):
        svc = _Svc()
        client = _client(svc)
        client.post('/api/operator/dial_list/attempts/att-1/outcome', json={"outcome_id": "o1"})
        client.post('/api/operator/dial_list/attempts/att-2/outcome',
                    json={"outcome_id": "o2", "due_at": "2026-10-16T13:00:00Z", "offer_ids": []})
        client.post('/api/operator/dial_list/attempts/att-3/outcome',
                    json={"outcome_id": "o3", "due_at": None})
        self.assertEqual([c for c in svc.calls if c[0] == 'outcome'], [
            ('outcome', 'att-1', 'o1', {}),
            ('outcome', 'att-2', 'o2', {"due_at": "2026-10-16T13:00:00Z", "offer_ids": []}),
            ('outcome', 'att-3', 'o3', {"due_at": None})])

    def test_auto_next_and_whatsapp_routes(self):
        svc = _Svc()
        client = _client(svc)
        resp = client.post('/api/operator/dial_list/auto/next', json={"status": "active"},
                           headers={'X-ICore-Phone-Version': '3.22.37'})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual((resp.get_json()["reason"], resp.get_json()["retry_after_sec"]), ('wait', 30))
        resp = client.post('/api/operator/dial_list/leads/lead-1/whatsapp',
                           json={"template_id": "tpl", "attempt_id": "att-9"})
        self.assertEqual(resp.get_json()["sent"], True)
        self.assertIn(('auto_next', 'active', '3.22.37'), svc.calls)
        self.assertIn(('wa', 'lead-1', 'tpl', 'att-9'), svc.calls)

    def test_comment_without_a_call_route(self):
        """#469, п. 6: комментарий к своему водителю без звонка — {text} уходит сервису как есть, ответ — последний
        комментарий для строки телефона."""
        svc = _Svc()
        client = _client(svc, user_id=7)
        resp = client.post('/api/operator/dial_list/leads/lead-1/comment', json={"text": "договорились в переписке"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual((resp.get_json()["last_comment"], resp.get_json()["last_comment_outcome"]),
                         ('договорились в переписке', 'без звонка'))
        self.assertIn(('comment', 7, 'lead-1', 'договорились в переписке'), svc.calls)
        client.post('/api/operator/dial_list/leads/lead-2/comment', data='не json')
        self.assertIn(('comment', 7, 'lead-2', None), svc.calls)

    def test_extra_driver_phone_routes(self):
        """#469, п. 5: номера своего водителя из телефона — список, добавить, убрать свой; всё от имени оператора
        (operator=True: сервис проверит, что водитель свой, и вернёт номера как в строке)."""
        svc = _Svc()
        client = _client(svc, user_id=7)
        self.assertEqual(client.get('/api/operator/dial_list/leads/lead-1/phones').status_code, 200)
        resp = client.post('/api/operator/dial_list/leads/lead-1/phones', json={"phone": "8 705 000 00 02"})
        self.assertEqual((resp.status_code, resp.get_json()["phones"][0]["mine"]), (200, True))
        self.assertEqual(client.delete('/api/operator/dial_list/leads/lead-1/phones/5').status_code, 200)
        self.assertEqual(client.delete('/api/operator/dial_list/leads/lead-1/phones/x').status_code, 404)
        self.assertEqual([c for c in svc.calls if c[0].startswith('phone')], [
            ('phones', 'lead-1', 7),
            ('phone_add', 7, 'lead-1', '8 705 000 00 02', True),
            ('phone_remove', 7, 'lead-1', 5, True)])

    def test_call_journal_routes(self):
        """#469, п. 2: журнал звонков Тез — оператору Тез номера целиком (телефон, за замком QR), руководителю отдела
        Тез — хвостом; отдел не Тез и оператор не Тез — нет; запись — тем клиентом Binotel, что передан. Ручки ходят
        в базу только через сервис."""
        seen = []

        class _JournalSvc(_Svc):
            def call_journal(self, masked, **filters):
                seen.append((masked, filters))
                return {"items": [], "total": 0, "limit": 50, "offset": 0}

            def call_journal_call(self, gid):
                if gid == 'missed':
                    raise dial_service.DialListError("Разговора не было — записи нет", 404)
                return gid, 42

        class _Binotel:
            def get_call_record_url(self, gid):
                return f'https://records.example/{gid}.mp3'

        locked = {"value": False}
        op = _client(_JournalSvc(), user_id=7, qr_locked=lambda uid: locked["value"],
                     call_journal_client=lambda: _Binotel())
        resp = op.get('/api/operator/dial_list/calls?q=8701&direction=in&operators=1&limit=20')
        self.assertEqual(resp.status_code, 200)
        masked, filters = seen[-1]
        self.assertIs(masked, False)
        self.assertEqual((filters['q'], filters['direction'], filters['limit'], filters['with_operators']),
                         ('8701', 'in', '20', True))
        resp = op.get('/api/operator/dial_list/calls/g1/recording')
        self.assertEqual((resp.status_code, resp.get_json()['url']), (200, 'https://records.example/g1.mp3'))
        self.assertEqual(op.get('/api/operator/dial_list/calls/missed/recording').status_code, 404)
        # Замок QR Тез — и на журнал.
        locked["value"] = True
        self.assertEqual(op.get('/api/operator/dial_list/calls').status_code, 403)
        # Оператор удалённого КЦ — журнала нет.
        other = _client(_JournalSvc(), user_id=8, call_journal_client=lambda: _Binotel())
        self.assertEqual(other.get('/api/operator/dial_list/calls').status_code, 403)
        # Руководитель: свой отдел Тез — хвостом; отдел удалённого КЦ — 404.
        head = _client(_JournalSvc(), role='admin', call_journal_client=lambda: _Binotel())
        self.assertEqual(head.get(f'/api/dial_list/departments/{TEZ}/calls?date_from=2026-11-01').status_code, 200)
        self.assertIs(seen[-1][0], True)
        self.assertEqual(seen[-1][1]['date_from'], '2026-11-01')
        self.assertEqual(head.get(f'/api/dial_list/departments/{RCC}/calls').status_code, 404)
        self.assertEqual(head.get(f'/api/dial_list/departments/{TEZ}/calls/g7/recording').get_json()['id'], 'g7')
        # Клиента записей нет — 503, а не 500.
        bare = _client(_JournalSvc(), role='admin')
        self.assertEqual(bare.get(f'/api/dial_list/departments/{TEZ}/calls/g7/recording').status_code, 503)

    def test_service_refusal_reaches_the_phone_with_its_kind(self):
        svc = _Svc()

        def refuse(*args, **kwargs):
            raise dial_service.DialListError(dial_service.AUTO_STATUS_ONLY_ACTIVE, 409,
                                             kind=dial_service.CALL_ERROR_STATUS)
        svc.auto_next = refuse
        resp = _client(svc).post('/api/operator/dial_list/auto/next', json={"status": "break"})
        self.assertEqual((resp.status_code, resp.get_json()), (409, {
            "error": dial_service.AUTO_STATUS_ONLY_ACTIVE, "error_kind": "status"}))


class ManagerRoutesTests(unittest.TestCase):
    def test_departments_are_listed_per_section(self):
        svc = _Svc()
        client = _client(svc, role='admin')
        body = client.get('/api/dial_list/departments').get_json()
        self.assertEqual((body["profile"], [d["department_id"] for d in body["departments"]]), ('remote_cc', [RCC]))
        body = client.get('/api/dial_list/departments?profile=tez').get_json()
        self.assertEqual((body["profile"], [d["department_id"] for d in body["departments"]]), ('tez', [TEZ]))
        self.assertIn(('candidates', 'tez'), svc.calls)
        self.assertEqual(client.get('/api/dial_list/departments?profile=x').status_code, 400)

    def test_enroll_profile_and_profile_change_only_by_admin(self):
        svc = _Svc()
        admin = _client(svc, role='admin')
        admin.post('/api/dial_list/departments/2008/enroll')
        admin.post('/api/dial_list/departments/560/enroll', json={"profile": "tez"})
        self.assertEqual([c for c in svc.calls if c[0] == 'enroll'],
                         [('enroll', 2008, {}), ('enroll', 560, {"profile": "tez"})])
        # Глава отдела: настройки — да, профиль — нет (тот же профиль в форме — можно).
        head = _client(_Svc(scope=[TEZ]), role='head', heads=[TEZ])
        resp = head.put('/api/dial_list/departments/560/settings', json={"profile": "remote_cc"})
        self.assertEqual((resp.status_code, resp.get_json()["error"]), (403, "Профиль отдела меняет администратор"))
        self.assertEqual(head.put('/api/dial_list/departments/560/settings',
                                  json={"profile": "tez", "wrapup_sec": 90}).status_code, 200)
        self.assertEqual(admin.put('/api/dial_list/departments/560/settings',
                                   json={"profile": "remote_cc"}).status_code, 200)

    def test_head_with_admin_role_cannot_move_departments_between_sections(self):
        # Ревью 15.10.2026: у глав отделов роль админская (scope None), но администратор компании —
        # не они. Глава Тез КЦ не должен перевести отдел удалённого КЦ в автообзвон.
        svc = _Svc()
        head = _client(svc, role='admin', heads=[TEZ], global_admin=False)
        body = head.get('/api/dial_list/departments?profile=tez').get_json()
        self.assertEqual(body["candidates"], [])
        self.assertNotIn(('candidates', 'tez'), svc.calls)
        resp = head.post('/api/dial_list/departments/1954/enroll', json={"profile": "tez"})
        self.assertEqual(resp.status_code, 403)
        resp = head.put('/api/dial_list/departments/1954/settings', json={"profile": "tez"})
        self.assertEqual((resp.status_code, resp.get_json()["error"]), (403, "Профиль отдела меняет администратор"))
        self.assertNotIn('settings', [c[0] for c in svc.calls])
        # Свой отдел и прежние права удалённого КЦ — как были.
        self.assertEqual(head.put('/api/dial_list/departments/560/settings', json={"profile": "tez"}).status_code, 200)
        self.assertEqual(head.post('/api/dial_list/departments/2008/enroll').status_code, 200)
        self.assertEqual(head.get('/api/dial_list/departments').get_json()["candidates"], [])
        self.assertIn(('candidates', None), svc.calls)
        # Администратор компании — может.
        admin = _client(_Svc(), role='admin', global_admin=True)
        self.assertEqual(admin.put('/api/dial_list/departments/1954/settings', json={"profile": "tez"}).status_code, 200)
        self.assertEqual(admin.post('/api/dial_list/departments/1954/enroll', json={"profile": "tez"}).status_code, 200)

    def test_tez_settings_routes_are_only_for_tez_departments(self):
        svc = _Svc()
        client = _client(svc, role='admin')
        self.assertEqual(client.get('/api/dial_list/departments/1954/offers').status_code, 409)
        # WhatsApp — у обоих: у Тез через ChatApp, у удалённого КЦ через Syntony (15.12.2026); чужой отдел — 403.
        self.assertEqual(client.get('/api/dial_list/departments/1954/whatsapp').status_code, 200)
        stranger = _client(_Svc(scope=[TEZ]), role='head', heads=[TEZ])
        self.assertEqual(stranger.get('/api/dial_list/departments/1954/whatsapp').status_code, 403)
        self.assertEqual(stranger.put('/api/dial_list/departments/1954/whatsapp', json={}).status_code, 403)
        self.assertEqual(client.post('/api/dial_list/departments/1954/trips/check').status_code, 409)
        items = [{"title": "Бонус"}]
        self.assertEqual(client.put('/api/dial_list/departments/560/offers', json={"items": items}).get_json()["items"],
                         items)
        client.get('/api/dial_list/departments/560/whatsapp?refresh=1')
        client.put('/api/dial_list/departments/560/whatsapp', json={"license_id": 70651, "allowed": []})
        body = client.post('/api/dial_list/departments/560/trips/check').get_json()
        self.assertEqual((body["started"], body["state"]["running"]), (True, True))
        self.assertIn(('wa_settings', 560, True), svc.calls)
        self.assertIn(('wa_save', 560, {"license_id": 70651, "allowed": []}), svc.calls)
        self.assertIn(('trip_check', 'руководитель'), svc.calls)

    def test_whatsapp_template_file_upload_and_preview(self):
        svc = _Svc()
        client = _client(svc, role='admin', user_id=9)
        resp = client.put('/api/dial_list/departments/560/whatsapp/media/tpl-promo',
                          data={"file": (io.BytesIO(b'\x89PNG\r\n\x1a\n' + b'0' * 10), 'promo.png')},
                          content_type='multipart/form-data')
        self.assertEqual((resp.status_code, resp.get_json()["media"]), (200, {"file_name": 'promo.png'}))
        self.assertIn(('wa_media_save', 560, 'tpl-promo', 18, 'promo.png', 9), svc.calls)
        resp = client.get('/api/dial_list/departments/560/whatsapp/media/tpl-promo')
        self.assertEqual((resp.status_code, resp.mimetype, resp.headers.get('Cache-Control')),
                         (200, 'image/png', 'no-store'))
        self.assertEqual(resp.data, b'\x89PNG\r\n\x1a\nxx')
        # Без файла — 400; у отдела удалённого КЦ таких настроек нет.
        self.assertEqual(client.put('/api/dial_list/departments/560/whatsapp/media/tpl-promo').status_code, 400)
        self.assertEqual(client.get('/api/dial_list/departments/1954/whatsapp/media/tpl-promo').status_code, 409)

    def test_tez_supervisor_scope_gets_its_id(self):
        svc = _Svc(scope=[TEZ])
        _client(svc, role='sv', supervisor_code='tez', user_id=3).get('/api/dial_list/departments?profile=tez')
        self.assertIn(('scope', False, 'tez', {"supervisor_id": 3}), svc.calls)
        # Не СВ — без supervisor_id: подделки старых тестов его не знают, и правило его не требует.
        svc = _Svc(scope=[TEZ])
        _client(svc, role='head', heads=[TEZ]).get('/api/dial_list/departments?profile=tez')
        self.assertIn(('scope', False, None, {}), svc.calls)

    def test_overview_of_a_tez_department_has_tez_columns(self):
        svc = _Svc()
        client = _client(svc, role='admin')
        client.get('/api/dial_list/overview?department_id=560')
        client.get('/api/dial_list/overview?department_id=1954')
        client.get('/api/dial_list/overview')
        self.assertEqual([c for c in svc.calls if c[0] == 'overview'], [
            ('overview', [TEZ], {"tez": True}), ('overview', [RCC], {}), ('overview', None, {})])


class UploadTests(unittest.TestCase):
    CSV = 'fio;phone\nИванов Иван;87010000001\nПетров Пётр;87010000002\n'.encode('utf-8')

    def _upload(self, client, department_id, payload=None):
        return client.post(f'/api/dial_list/departments/{department_id}/leads/upload',
                           data={"file": (io.BytesIO(payload or self.CSV), 'tez.csv'), "period": "2026-10"},
                           content_type='multipart/form-data')

    def test_tez_base_needs_no_iin_checks_trips_and_mirrors_to_tez_leads(self):
        svc = _Svc()
        mirrored = []

        def mirror(department_id, requester_id, file_name, raw_bytes, file_ext, period):
            mirrored.append((department_id, requester_id, file_name, raw_bytes, file_ext, period))
            return {"batch_id": "b-1", "rows_new": 2}
        # Месяц загрузки — «сегодня» сервера: база Тез к месяцу не привязана (12.12.2026), а база успешек помесячная —
        # файл ложится в месяц загрузки, какой бы месяц ни пришёл с формы (и какой ни ответил бы сервис базы).
        original = dial_routes.current_period
        dial_routes.current_period = lambda: date(2099, 3, 1)
        try:
            resp = self._upload(_client(svc, role='admin', mirror=mirror), TEZ)
        finally:
            dial_routes.current_period = original
        self.assertEqual(resp.status_code, 200, resp.get_json())
        body = resp.get_json()
        self.assertEqual((body["mirror"], body["trip_check"]), ({"batch_id": "b-1", "rows_new": 2}, 'queued'))
        self.assertIn(('import', TEZ, 'tez.csv', 2, False, date(2026, 10, 1)), svc.calls)
        self.assertIn(('trip_check', 'загрузка базы'), svc.calls)
        self.assertNotIn('sign_check', [c[0] for c in svc.calls])
        self.assertEqual(mirrored, [(TEZ, 7, 'tez.csv', self.CSV, '.csv', date(2099, 3, 1))])

    def test_mirror_failure_does_not_undo_the_upload(self):
        svc = _Svc()

        def broken(*args):
            raise RuntimeError('база лидов недоступна')
        body = self._upload(_client(svc, role='admin', mirror=broken), TEZ).get_json()
        self.assertEqual(body["status"], 'success')
        # Своей загрузки у вкладки «Успешки» нет (03.11.2026): совет — загрузить файл здесь ещё раз.
        self.assertIn('загрузите этот файл ещё раз', body["mirror"]["error"])
        self.assertNotIn('там вручную', body["mirror"]["error"])

    def test_remote_cc_upload_is_unchanged(self):
        svc = _Svc()
        mirrored = []
        resp = self._upload(_client(svc, role='admin', mirror=lambda *a: mirrored.append(a)), RCC)
        # Без колонки ИИН удалённому КЦ файл не годится — как и раньше.
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(mirrored, [])
        csv = 'fio;phone;iin\nИванов Иван;87010000001;900101300013\n'.encode('utf-8')
        body = self._upload(_client(svc, role='admin', mirror=lambda *a: mirrored.append(a)), RCC, csv).get_json()
        self.assertNotIn('mirror', body)
        self.assertIn(('sign_check', 'загрузка базы'), svc.calls)
        self.assertEqual(mirrored, [])


class RulesTests(unittest.TestCase):
    def test_due_at_window_and_zone(self):
        now = datetime(2026, 10, 15, 10, 0, tzinfo=timezone.utc)
        parse = dial_service.parse_due_at
        self.assertEqual(parse('2026-10-15T18:00:00', 'callback', now),
                         datetime(2026, 10, 15, 18, 0, tzinfo=dial_service.PERIOD_TZ))
        self.assertEqual(parse('2026-10-15T13:00:00Z', 'online', now), datetime(2026, 10, 15, 13, 0,
                                                                                tzinfo=timezone.utc))
        for bad in (None, '', 'завтра', '2026-10-15T09:00:00Z', '2026-12-01T10:00:00Z'):
            with self.assertRaises(dial_service.DialListError, msg=repr(bad)) as ctx:
                parse(bad, 'callback', now)
            self.assertEqual(ctx.exception.status, 400)
        # Пять минут назад — ещё можно: оператор мог выбрать «сейчас» и задуматься.
        self.assertEqual(parse((now - timedelta(minutes=4)).isoformat(), 'callback', now),
                         now - timedelta(minutes=4))

    def test_retry_schedule(self):
        delay = dial_service.retry_delay_minutes
        self.assertEqual([delay([60, 180, 1440], n) for n in (1, 2, 3, 4, 9)], [60, 180, 1440, 1440, 1440])
        self.assertIsNone(delay([], 1))
        clean = dial_service.clean_retry_schedule
        self.assertEqual(clean([60, 180]), [60, 180])
        for bad in ('60', [0], [1.5], [True], list(range(1, 13))):
            with self.assertRaises(dial_service.DialListError, msg=repr(bad)):
                clean(bad)

    def test_driver_label(self):
        now = datetime(2026, 10, 15, 10, 0, tzinfo=timezone.utc)
        label = dial_service.driver_label
        self.assertEqual(label(datetime(2026, 10, 3, 12, tzinfo=timezone.utc), None, now, now), 'Вышел на линию 03.10')
        self.assertEqual(label(None, datetime(2026, 10, 1, 12, tzinfo=timezone.utc), now, now), 'Работал 01.10')
        self.assertEqual(label(None, datetime(2026, 8, 1, 12, tzinfo=timezone.utc), now, now),
                         'Отток · последний заказ 01.08.2026')
        self.assertEqual(label(None, None, now, now), 'Заказов не было')
        self.assertEqual(label(None, None, None, now), '')

    def test_whatsapp_params(self):
        self.assertEqual(dial_service.wa_params(['{first_name}', '{operator}', 'бонус'], 'Иванов Иван Иванович',
                                                'Айгерим'), ['Иван', 'Айгерим', 'бонус'])

    def test_direct_call_rules(self):
        """Прямой звонок Тез (06.11.2026): с какой версии телефон набирает сам, номер для показа, исход
        по коду SIP."""
        dials = dial_service.phone_dials_direct
        self.assertEqual([dials(v) for v in (None, '', '3.22.45', '3.22.46', '3.22.46.0', '3.23', 'мусор')],
                         [False, False, False, True, True, True, False])
        show = dial_service.phone_display
        self.assertEqual(show('77010000002'), '+7 701 000 00 02')
        self.assertEqual(show('8701'), '8701')
        disp = dial_service.direct_disposition
        self.assertEqual([disp(True, 0), disp(False, 486), disp(False, 603), disp(False, 480), disp(False, 487),
                          disp(False, 404), disp(False, None)],
                         ['ANSWER', 'BUSY', 'BUSY', 'NOANSWER', 'NOANSWER', 'FAILED', 'FAILED'])
        # 503 — сеть не пропустила звонок (23.11.2026): так его пишет и Binotel, водителю не в счёт.
        self.assertEqual([disp(False, 503), disp(False, '503'), disp(True, 503), disp(False, 502), disp(False, 500)],
                         ['CONGESTION', 'CONGESTION', 'ANSWER', 'FAILED', 'FAILED'])
        self.assertIn('CONGESTION', dial_service.NETWORK_REFUSAL_DISPOSITIONS)

    def test_remote_cc_direct_call_only_with_qr(self):
        """Удалённый КЦ (владелец 24.11.2026): прямой звонок — только сессии телефона, подтверждённой QR, на
        телефоне 3.22.66+ и при включённом рубильнике; Тез — как раньше, от QR и рубильника не зависит."""
        from unittest import mock
        dials = dial_service.dials_direct
        offered = dial_service.remote_direct_offered
        with mock.patch.dict(os.environ, {dial_service.REMOTE_DIRECT_QR_ENV: ''}):
            self.assertEqual([dials(True, v, qr) for v, qr in (('3.22.45', True), ('3.22.46', False), ('3.22.46', True))],
                             [False, True, True])
            self.assertEqual([dials(False, v, qr) for v, qr in ((None, True), ('3.22.65', True), ('3.22.66', False),
                                                                 ('3.22.66', None), ('3.22.66', True), ('3.22.66.1', True),
                                                                 ('3.23', True), ('мусор', True))],
                             [False, False, False, False, True, True, True, False])
            self.assertEqual([dial_service.qr_state_kw(v) for v in (None, False, True)],
                             [{}, {"qr_granted": False}, {"qr_granted": True}])
            self.assertEqual([offered(False, '3.22.65'), offered(False, '3.22.66'), offered(True, '3.22.66')],
                             [False, True, False])
        for off in ('0', 'false', 'no', 'off', ' OFF '):
            with mock.patch.dict(os.environ, {dial_service.REMOTE_DIRECT_QR_ENV: off}):
                self.assertFalse(dials(False, '3.22.66', True), off)
                self.assertFalse(offered(False, '3.22.66'), off)
                self.assertTrue(dials(True, '3.22.66', False), off)   # Тез рубильник не трогает
        with mock.patch.dict(os.environ, {dial_service.REMOTE_DIRECT_QR_ENV: '1'}):
            self.assertTrue(dials(False, '3.22.66', True))

    def test_whatsapp_file_type_is_read_from_the_bytes(self):
        kind = dial_service.wa_media_type
        self.assertEqual(kind(b'\xff\xd8\xff\xdb' + b'0' * 8), 'image/jpeg')
        self.assertEqual(kind(b'\x89PNG\r\n\x1a\n' + b'0' * 8), 'image/png')
        self.assertEqual(kind(b'%PDF-1.7\n'), 'application/pdf')
        self.assertEqual(kind(b'\x00\x00\x00\x20ftypisom\x00\x00\x02\x00'), 'video/mp4')
        # Тот же контейнер у фото iPhone (HEIC) и QuickTime — это не MP4; GIF и пустое — не файл шаблона.
        for other in (b'\x00\x00\x00\x18ftypheic\x00\x00\x00\x00', b'\x00\x00\x00\x14ftypqt  \x00\x00\x00\x00',
                      b'GIF89a\x01\x00', b'', None):
            self.assertEqual(kind(other), '', other)
        name = dial_service.wa_media_file_name
        self.assertEqual(name(r'C:\Users\Анель\акция.jpeg', 'image/jpeg'), 'акция.jpg')
        self.assertEqual(name('/tmp/promo', 'image/png'), 'promo.png')
        self.assertEqual(name('', 'application/pdf'), 'file.pdf')
        self.assertEqual(len(name('я' * 500 + '.mp4', 'video/mp4')), dial_service.WA_MEDIA_NAME_MAX)


class NumberNeverReachesOperatorTezTests(unittest.TestCase):
    def test_tez_operator_paths_do_not_select_phone(self):
        for name in ('auto_next', '_tez_lead_block', '_tez_lead_fields', '_wa_phone_block', '_apply_tez_outcome',
                     '_precheck_call_trips', '_precheck_trips', '_clean_offer_ids'):
            src = inspect.getsource(getattr(dial_service.DialListService, name))
            self.assertNotIn('phone_norm', src, f'{name} выбирает номер — он уедет в телефон')
        for name in ('_AUTO_OWN_DUE_SQL', '_AUTO_ROWS_SQL', '_PORTION_TEZ_COLUMNS'):
            self.assertNotIn('phone_norm', getattr(dial_service.DialListService, name), name)

    def test_sign_message_never_returns_the_number(self):
        """Сообщение о подписании (Syntony, 15.12.2026): номер знает только сервер — ни в ответе, ни в строке журнала."""
        service = dial_service.DialListService
        for name in ('_syntony_phone_block', '_attach_message_sent', '_message_sent_fields'):
            self.assertNotIn('phone_norm', inspect.getsource(getattr(service, name)), name)
        src = inspect.getsource(service._send_sign_message)
        self.assertNotIn('phone"', src[src.rindex('return {'):])
        self.assertIn('scrub_digits(', src)

    def test_whatsapp_reads_the_number_only_for_chatapp(self):
        src = inspect.getsource(dial_service.DialListService.send_whatsapp)
        returned = src[src.rindex('return {'):]
        self.assertNotIn('phone', returned)
        # Текст ошибки ChatApp может нести номер — в outbox и наружу уходит без длинных чисел.
        self.assertIn('scrub_digits(', src)


class PhoneSearchTests(unittest.TestCase):
    """#469, п. 3: поиск водителя по номеру во вкладках итогов телефона."""

    def test_query_digits(self):
        cases = {'87012345678': '77012345678', '+7 (701) 234-56-78': '77012345678', '701 234': '701234',
                 '  0002 ': '0002', '123': '123', '12': '', 'Иванов': '', 'Иван 701': '', '': '', None: '',
                 '8701': '8701', '8 7012345678': '77012345678', '+': ''}
        for query, digits in cases.items():
            with self.subTest(query=query):
                self.assertEqual(dial_service.phone_query_digits(query), digits)

    def test_matches(self):
        self.assertTrue(dial_service.phone_matches('77012345678', '87012345678'))
        self.assertTrue(dial_service.phone_matches('77012345678', '234 56'))
        self.assertTrue(dial_service.phone_matches('+7 701 234 56 78', '701-234'))
        # Кусок с ведущей 8 — как набранный через 8.
        self.assertTrue(dial_service.phone_matches('77012345678', '8701234'))
        self.assertFalse(dial_service.phone_matches('77012345678', '8709'))
        self.assertFalse(dial_service.phone_matches('77012345678', '99'))
        self.assertFalse(dial_service.phone_matches('', '701'))
        self.assertFalse(dial_service.phone_matches(None, '701'))
        self.assertFalse(dial_service.phone_matches('77012345678', 'Иванов'))


if __name__ == '__main__':
    unittest.main()
