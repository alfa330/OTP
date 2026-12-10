# -*- coding: utf-8 -*-
"""Зоны доступа по месту без базы: геометрия, подпись устройства, встройка в замок QR.

SQL правил, свежесть точки и ручки проверяются настоящим Postgres в tests/test_qr_geo_postgres.py.
"""
import ast
import math
import unittest

from qr_geo import device, geometry
from tests import source_cache

BOT_PATH = source_cache.monolith_flat_path()

ZONE = {'id': 1, 'name': 'Офис на Абая', 'lat': 43.238949, 'lng': 76.889709, 'radius_m': 150}


def _north_of(zone, meters):
    return zone['lat'] + meters / 111195.0, zone['lng']


class DistanceTest(unittest.TestCase):
    def test_one_degree_of_latitude(self):
        self.assertAlmostEqual(geometry.distance_m(43.0, 76.0, 44.0, 76.0), 111195, delta=2)

    def test_same_point_is_zero(self):
        self.assertEqual(geometry.distance_m(43.2, 76.9, 43.2, 76.9), 0)

    def test_longitude_shrinks_with_latitude(self):
        along_parallel = geometry.distance_m(43.0, 76.0, 43.0, 77.0)
        self.assertAlmostEqual(along_parallel, 111195 * math.cos(math.radians(43.0)), delta=150)


class VerdictTest(unittest.TestCase):
    def verdict(self, meters, accuracy, zone=ZONE):
        lat, lng = _north_of(zone, meters)
        return geometry.zone_verdict(zone, lat, lng, accuracy)[0]

    def test_inside_with_good_accuracy(self):
        self.assertEqual(self.verdict(0, 20), 'inside')
        self.assertEqual(self.verdict(140, 30), 'inside')

    def test_inside_needs_accuracy_not_worse_than_radius(self):
        self.assertEqual(self.verdict(10, 150), 'inside')
        self.assertEqual(self.verdict(10, 151), 'uncertain')

    def test_small_zone_still_opens_with_100_m_accuracy(self):
        small = dict(ZONE, radius_m=50)
        self.assertEqual(self.verdict(10, 90, small), 'inside')
        self.assertEqual(self.verdict(10, 110, small), 'uncertain')

    def test_outside_only_when_even_the_accuracy_circle_is_out(self):
        self.assertEqual(self.verdict(400, 30), 'outside')
        self.assertEqual(self.verdict(170, 30), 'uncertain')   # у границы — не выкидываем

    def test_ip_level_accuracy_never_says_outside(self):
        self.assertEqual(self.verdict(300000, 25000), 'uncertain')
        self.assertEqual(self.verdict(5000, 1001), 'uncertain')
        self.assertEqual(self.verdict(5000, 1000), 'outside')

    def test_any_zone_lets_in_all_must_say_outside(self):
        far = dict(ZONE, id=2, name='Офис Атырау', lat=47.094495, lng=51.923771, radius_m=200)
        lat, lng = _north_of(ZONE, 20)
        result = geometry.verdict_for([far, ZONE], lat, lng, 25)
        self.assertEqual((result['verdict'], result['zone']['id'], result['edge_m']), ('inside', 1, 0))

        lat, lng = _north_of(ZONE, 600)
        result = geometry.verdict_for([far, ZONE], lat, lng, 25)
        self.assertEqual(result['verdict'], 'outside')
        self.assertEqual(result['zone']['id'], 1)               # ближайшая по границе
        self.assertAlmostEqual(result['edge_m'], 450, delta=2)

        lat, lng = _north_of(ZONE, 170)
        self.assertEqual(geometry.verdict_for([far, ZONE], lat, lng, 30)['verdict'], 'uncertain')

    def test_no_zones_is_not_a_verdict(self):
        self.assertEqual(geometry.verdict_for([], 43.2, 76.9, 10)['verdict'], 'uncertain')


class ParseTest(unittest.TestCase):
    def test_fix(self):
        self.assertEqual(geometry.parse_fix({'lat': '43.2', 'lng': 76.9, 'accuracy': 12}), ((43.2, 76.9, 12.0), None))
        self.assertEqual(geometry.parse_fix({'lat': 43.2, 'lng': 76.9, 'accuracy': 10 ** 9})[0][2], 100000.0)
        for bad in ({}, {'lat': 43.2, 'lng': 76.9}, {'lat': float('nan'), 'lng': 1, 'accuracy': 1},
                    {'lat': True, 'lng': 76.9, 'accuracy': 5}, {'lat': 0, 'lng': 0, 'accuracy': 5},
                    {'lat': 91, 'lng': 76.9, 'accuracy': 5}, {'lat': 43.2, 'lng': 76.9, 'accuracy': 0}, None):
            self.assertIsNone(geometry.parse_fix(bad)[0], bad)

    def test_radius(self):
        self.assertEqual(geometry.parse_radius('150'), 150)
        self.assertEqual(geometry.parse_radius(49.4), None)
        self.assertEqual(geometry.parse_radius(3000), 3000)
        self.assertEqual(geometry.parse_radius(3001), None)
        self.assertEqual(geometry.parse_radius(None), None)


CHROME_ANDROID = 'Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36'


class DeviceTest(unittest.TestCase):
    def test_android_model_from_client_hints(self):
        info = device.sanitize({'model': 'SM-A546E', 'platform': 'Android', 'platformVersion': '14.0.0', 'mobile': True})
        self.assertEqual(device.describe(info, CHROME_ANDROID), 'Samsung SM-A546E · Android 14 · Chrome')

    def test_reduced_user_agent_alone_has_no_model(self):
        self.assertEqual(device.describe(None, CHROME_ANDROID), 'Android 10 · Chrome')

    def test_model_left_in_the_string(self):
        ua = ('Mozilla/5.0 (Linux; Android 13; SAMSUNG SM-A515F) AppleWebKit/537.36 (KHTML, like Gecko) '
              'SamsungBrowser/23.0 Chrome/115.0.0.0 Mobile Safari/537.36')
        self.assertEqual(device.describe(None, ua), 'Samsung SM-A515F · Android 13 · Samsung Internet')
        ua = 'Mozilla/5.0 (Linux; Android 12; RMX3363 Build/RKQ1.211119.001) Chrome/120.0 Mobile Safari/537.36'
        self.assertEqual(device.describe(None, ua), 'realme RMX3363 · Android 12 · Chrome')

    def test_firefox_android_without_model(self):
        ua = 'Mozilla/5.0 (Android 13; Mobile; rv:133.0) Gecko/133.0 Firefox/133.0'
        self.assertEqual(device.describe(None, ua), 'Android 13 · Firefox')

    def test_iphone_never_tells_its_model(self):
        ua = ('Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) '
              'Version/17.5 Mobile/15E148 Safari/604.1')
        self.assertEqual(device.describe(None, ua), 'iPhone · iOS 17.5 · Safari')
        ua = ua.replace('17_5', '18_0').replace('Version/17.5', 'CriOS/131.0')
        self.assertEqual(device.describe(None, ua), 'iPhone · iOS 18 · Chrome')

    def test_desktops(self):
        win = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36 Edg/131.0'
        self.assertEqual(device.describe({'platform': 'Windows', 'platform_version': '15.0.0'}, win), 'Windows 11 · Edge')
        self.assertEqual(device.describe({'platform': 'Windows', 'platform_version': '10.0.0'}, win), 'Windows 10 · Edge')
        self.assertEqual(device.describe(None, win), 'Windows · Edge')
        mac = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36'
        self.assertEqual(device.describe({'platform': 'macOS', 'platform_version': '15.1.0'}, mac), 'Mac · macOS 15 · Chrome')
        yandex = mac.replace('Safari/537.36', 'YaBrowser/24.10.0.0 Safari/537.36')
        self.assertEqual(device.describe(None, yandex), 'Mac · macOS · Яндекс Браузер')

    def test_sanitize(self):
        self.assertIsNone(device.sanitize({}))
        self.assertIsNone(device.sanitize('SM-A546E'))
        self.assertIsNone(device.sanitize({'model': 'K'}))
        info = device.sanitize({'model': '<b>Pixel 7</b>"; DROP', 'mobile': 'yes'})
        self.assertEqual(info['model'], 'bPixel 7/b DROP')   # <, >, кавычки и ; срезаны
        self.assertIsNone(info['mobile'])
        self.assertEqual(device.describe(device.sanitize({'model': 'Pixel 7', 'platform': 'Android'}), ''),
                         'Google Pixel 7 · Android')


def _function(name):
    return source_cache.function_node(BOT_PATH, name)


class PilotTest(unittest.TestCase):
    """Пилот владельца 10.12.2026: место на сайте проверяется только у тестовой учётки 56 (Абдуганиев Бекзат)."""

    def test_pilot_is_the_test_account_only(self):
        from qr_geo import gate
        self.assertEqual(gate.PILOT_USER_IDS, frozenset({56}))
        self.assertTrue(gate.geo_applies(56))
        self.assertTrue(gate.geo_applies('56'))
        self.assertFalse(gate.geo_applies(57))
        self.assertFalse(gate.geo_applies(None))

    def test_pilot_also_covers_trainees(self):
        """«так же данное гео включить для стажерских аккаунтов» (10.12.2026) — роль читается курсором вызывающего."""
        from qr_geo import gate
        self.assertEqual(gate.PILOT_ROLES, frozenset({'trainee'}))

        class Cursor:
            def __init__(self, role):
                self.role = role

            def execute(self, sql, params):
                self.params = params

            def fetchone(self):
                return (self.role,)

        gate._ROLE_CACHE.clear()
        self.assertTrue(gate.geo_applies(900001, Cursor('trainee')))
        self.assertFalse(gate.geo_applies(900002, Cursor('operator')))
        self.assertTrue(gate._known_outside_pilot(900002))
        self.assertFalse(gate._known_outside_pilot(56))


class QrLockWiringTest(unittest.TestCase):
    """Место встроено в ОДИН замок, которым пользуются все разделы за QR."""

    def test_lock_asks_the_place_after_qr(self):
        body = ast.unparse(_function('_is_sensitive_access_unlocked'))
        self.assertIn('_is_sensitive_access_qr_confirmed(user_id, session_id, cursor=cursor)', body)
        self.assertIn('qr_geo_gate.session_geo_ok(db, user_id, session_id, cursor=cursor)', body)

    def test_status_reports_qr_and_place_separately(self):
        body = ast.unparse(_function('get_sensitive_access_status'))
        self.assertIn("'qr_granted': qr_granted", body)
        self.assertIn("'geo': geo", body)
        self.assertIn("granted = qr_granted and (not geo.get('required') or bool(geo.get('ok')))", body)

    def test_new_qr_resets_the_place(self):
        body = ast.unparse(_function('approve_sensitive_access'))
        self.assertIn("qr_geo_gate.reset_session(db, claims['session_id'])", body)
        # Выдача из карточки «Сессий» — тот же новый доступ.
        body = ast.unparse(_function('grant_admin_session_sensitive_access'))
        self.assertIn('qr_geo_gate.reset_session(db, session_id)', body)

    def test_sessions_card_place_only_for_super_admin(self):
        body = ast.unparse(_function('get_admin_session_user'))
        self.assertIn("qr_geo_gate.session_geo_states(db, user_id, detail.get('sessions') or []) if viewer and "
                      "_is_super_admin_role(viewer[3]) else {}", body)
        self.assertIn("'geo': geo_states.get(item['session_id'])", body)

    def test_sessions_card_shows_the_model(self):
        body = ast.unparse(_function('get_admin_session_user'))
        self.assertIn("device_labels = qr_geo_gate.device_labels(db, detail.get('sessions') or [])", body)
        self.assertIn("'device_label': device_labels.get(item['session_id'])", body)

    def test_approver_sees_device_and_zones(self):
        body = ast.unparse(_function('preview_sensitive_access_qr'))
        self.assertIn("'device_label': qr_geo_gate.device_label(db, claims['session_id'])", body)
        self.assertIn("'geo_zones': qr_geo_gate.zone_names(db, operator[0])", body)
        # «Уже открыт» — по самому QR: закрытую выходом сессию флаг и так покажет закрытой.
        self.assertIn("_is_sensitive_access_qr_confirmed(operator[0], claims['session_id'])", body)

    def test_blueprint_is_registered_with_qr_roles(self):
        text = source_cache.read(BOT_PATH)
        self.assertIn('qr_roles=SENSITIVE_QR_GATED_ROLES', text)
        # Зоны — только суперадмину (владелец 10.12.2026).
        self.assertIn('can_manage=lambda role, _user_id: _is_super_admin_role(role)', text)


if __name__ == '__main__':
    unittest.main()
