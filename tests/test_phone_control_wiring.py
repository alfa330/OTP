# -*- coding: utf-8 -*-
"""Связь iCORE Phone в монолите: ручка событий статуса не пишет события вытесненного компьютера, права
руководителя — по отделу оператора, живой канал телефонов — на пути колокола со своими местами. Код монолита
исполняется вырезанными функциями (source_cache), без импорта bot_schedule2."""
import ast
import unittest
from pathlib import Path

from tests import source_cache

ROOT = Path(__file__).resolve().parents[1]
BOT_PATH = ROOT / 'bot_schedule2.py'


def _function_source(name):
    node = source_cache.function_node(BOT_PATH, name)
    return ast.get_source_segment(source_cache.read(BOT_PATH), node)


def _function(name, namespace):
    node = source_cache.function_copy(BOT_PATH, name)
    node.decorator_list = []
    module = ast.Module(body=[node], type_ignores=[])
    ast.fix_missing_locations(module)
    exec(compile(module, str(BOT_PATH), 'exec'), namespace)
    return namespace[name]


class StatusEventGateTests(unittest.TestCase):
    def test_gate_runs_before_the_event_is_written(self):
        body = _function_source('operator_status_event_endpoint')
        gate_at = body.index('_phone_control_device_gate.device_gate(')
        self.assertLess(gate_at, body.index('db.append_operator_status_event('))
        # Момент события — тот же, что уйдёт в часы: вытесненному пускаем только историю до вытеснения.
        self.assertIn('db, requester_id, device_header, event_at_value)', body)
        self.assertIn("request.headers.get('X-ICore-Device')", body)
        self.assertIn('_phone_control_device_gate.replaced_payload(replaced)), 409', body)
        # Старый телефон (без заголовка) идёт прежним путём: до шлюза дело не доходит.
        self.assertIn('if device_header and _phone_control_device_gate is not None:', body)

    def test_blueprints_are_registered_with_department_rights(self):
        text = source_cache.read(BOT_PATH)
        self.assertIn('_phone_control_routes.build_phone_control_blueprints(', text)
        self.assertIn('can_control=_phone_control_can_control', text)
        self.assertIn('allowed_ids=_phone_control_allowed_ids', text)
        self.assertIn('_phone_control_schema.ensure_schema(db)', text)

    def test_phone_stream_rides_the_bell_path_with_its_own_places(self):
        """На проде на поды realtime ведут только пять путей SSE точным совпадением — канал телефонов живёт на
        пути колокола; места свои и не больше трети нитей waitress; LISTEN — своё соединение вне пула."""
        text = source_cache.read(BOT_PATH)
        build_at = text.index('_phone_control_stream = _phone_control_routes.build_phone_stream(')
        bell_at = text.index('app.register_blueprint(build_notifications_blueprint(')
        self.assertLess(build_at, bell_at, 'обработчик канала собирается раньше колокола, которому он отдаётся')
        self.assertIn('phone_stream=_phone_control_stream,', text[bell_at:bell_at + 2000])
        self.assertIn("_env_int('ICORE_PHONE_STREAM_LIMIT', 300, minimum=10, "
                      "maximum=max(10, WAITRESS_THREADS // 3))", text)
        self.assertIn('stream_available=True', text)
        segment = text[build_at:build_at + 600]
        self.assertIn('listen_connect=lambda: psycopg2.connect(**_build_postgres_connection_params())', segment)
        routes_text = (ROOT / 'notifications' / 'routes.py').read_text(encoding='utf-8')
        branch = routes_text.index("request.args.get('client') == 'icore-phone'")
        self.assertLess(routes_text.index("if request.method == 'OPTIONS':", routes_text.index('def notifications_stream')),
                        branch)
        self.assertLess(branch, routes_text.index('realtime.ensure_listener(listen_connect)'),
                        'развилка — до всего, что делает колокол')

    def test_menu_is_on_the_op_wallboard_too(self):
        """Владелец 03.12.2026: «Надо сделать это не только в тез но и в ОП». Табло ОП (направление «Линия») —
        тот же меню телефона от статуса сотрудника; щелчок по статусу не открывает журнал строки; номер без
        сотрудника и направление «Чат» — без меню."""
        view = (ROOT / 'src' / 'components' / 'monitoring' / 'OpWallboardView.jsx').read_text(encoding='utf-8')
        self.assertIn("import PhoneControlMenu from '../phone_control/PhoneControlMenu';", view)
        self.assertIn("import usePhoneControlMenu from '../phone_control/usePhoneControlMenu';", view)
        table = view[view.index('const OperatorsTable = ('):view.index('function OpWallboardBody(')]
        self.assertIn('{control && row.id != null ? (', table)
        self.assertLess(table.index('event.stopPropagation();'),
                        table.index('openMenu(row.id, row.name, event.currentTarget);'))
        self.assertIn('<PhoneControlMenu', table)
        line = view[view.index('export function StationLineBoard('):view.index('function OpChatBoard(')]
        self.assertIn('const control = useMemo(() => ({ apiBaseUrl, withAccessTokenHeader, showToast, onDone: refresh }),',
                      line)
        self.assertEqual(2, line.count('control={control}'), 'встроенное табло и на весь экран')
        chat = view[view.index('function OpChatBoard('):]
        self.assertNotIn('control={control}', chat)

    def test_both_boards_share_the_menu_hook(self):
        hook = (ROOT / 'src' / 'components' / 'phone_control' / 'usePhoneControlMenu.js').read_text(encoding='utf-8')
        self.assertIn('const gone = !menu.anchor.isConnected;', hook)
        self.assertIn('Math.abs(menu.anchor.getBoundingClientRect().top - menu.top) > 4', hook)
        tez = (ROOT / 'src' / 'components' / 'monitoring' / 'TezOperatorsTable.jsx').read_text(encoding='utf-8')
        self.assertIn('usePhoneControlMenu()', tez)
        self.assertNotIn('useLayoutEffect', tez, 'логика меню — в общем хуке, без второй копии')

    def test_prod_route_list_still_carries_the_bell_path(self):
        """Канал телефонов держится на том, что путь колокола ведёт на realtime (Caddy compose и HTTPRoute
        прода, проверено 03.12.2026). Убрать путь колокола из Caddyfile — значит увести и телефоны."""
        caddy = (ROOT / 'deploy' / 'yandex' / 'Caddyfile').read_text(encoding='utf-8')
        self.assertIn('/api/notifications/stream', caddy[caddy.index('@realtime path'):])
        from phone_control import routes
        self.assertEqual('/api/notifications/stream?client=icore-phone', routes.STREAM_PATH)


class _Cursor:
    def __init__(self, departments, roles):
        self.departments = departments
        self.roles = roles
        self.rows = []

    def execute(self, sql, params):
        ids = params[0]
        self.rows = [(user_id, self.departments.get(user_id), self.roles.get(user_id, 'operator')) for user_id in ids]

    def fetchall(self):
        return self.rows


class _Db:
    def __init__(self, departments, roles, headed=None):
        self.departments = departments
        self.roles = roles
        self.headed = headed or {}

    def get_headed_departments_for_user(self, user_id):
        return [{'id': d} for d in self.headed.get(user_id, [])]

    def get_user_department_id(self, user_id):
        return self.departments.get(user_id)

    def _get_cursor(self):
        db = self

        class _Ctx:
            def __enter__(self_inner):
                return _Cursor(db.departments, db.roles)

            def __exit__(self_inner, *exc):
                return False
        return _Ctx()


class AllowedIdsTests(unittest.TestCase):
    """Кто вправе управлять чьим телефоном — правило _requester_can_access_target_user: глава — людьми своих
    отделов, кроме админов; глобальный админ — всеми; СВ — операторами и стажёрами своего отдела."""

    DEPARTMENTS = {1: 560, 2: 560, 3: 367, 4: 560, 5: 560, 6: 560, 50: 560, 60: 367, 70: None, 80: 560}
    ROLES = {1: 'operator', 2: 'operator', 3: 'operator', 4: 'trainee', 5: 'sv', 6: 'trainer', 50: 'sv',
             60: 'sv', 70: 'admin', 80: 'admin'}

    def _allowed(self, requester_id, role, ids, global_admin=False, headed=None):
        import logging
        namespace = {
            'db': _Db(self.DEPARTMENTS, self.ROLES, headed),
            'logging': logging,
            '_normalize_user_role': lambda role: role,
            '_is_global_admin_requester': lambda role, rid: global_admin,
            '_is_supervisor_role': lambda role: role == 'sv',
            '_is_super_admin_role': lambda role: role == 'super_admin',
            '_is_admin_role': lambda role: role in ('admin', 'super_admin'),
        }
        fn = _function('_phone_control_allowed_ids', namespace)
        return fn(requester_id, (requester_id, 'Имя', 'login', role), ids)

    def test_global_admin_controls_everyone_but_himself(self):
        self.assertEqual(self._allowed(99, 'admin', [1, 2, 3, 5, 80, 99], global_admin=True), {1, 2, 3, 5, 80})

    def test_supervisor_controls_only_operators_and_trainees_of_own_department(self):
        # Другой СВ (5), тренер (6), админ отдела (80) и чужой отдел (3) — нет.
        self.assertEqual(self._allowed(50, 'sv', [1, 2, 3, 4, 5, 6, 50, 80]), {1, 2, 4})

    def test_head_controls_headed_departments_but_not_admins(self):
        self.assertEqual(self._allowed(70, 'admin', [1, 3, 5, 80], headed={70: [560, 367]}), {1, 3, 5})
        self.assertEqual(self._allowed(70, 'admin', [1, 3], headed={70: [367]}), {3})

    def test_super_admin_heading_a_department_is_not_scoped_by_it(self):
        self.assertEqual(self._allowed(70, 'super_admin', [1, 3, 80], global_admin=True, headed={70: [367]}),
                         {1, 3, 80})

    def test_operator_controls_nobody(self):
        self.assertEqual(self._allowed(2, 'operator', [1, 3]), set())

    def test_garbage_ids_give_nothing(self):
        self.assertEqual(self._allowed(50, 'sv', ['x']), set())
        self.assertEqual(self._allowed(50, 'sv', []), set())


if __name__ == '__main__':
    unittest.main()
