# -*- coding: utf-8 -*-
"""Учётка стажёра — только её разделы (ТЗ IC-355: «Стажёрам должны быть доступны только следующие разделы: Вики —
только с возможностью использования тренажёров; Тренажёр; Списки Байги»).

Владелец 08.12.2026: «Стажеры попали во все разделы куда только могут попасть операторы. Надо исправлять. Они сейчас
даже в тайном санте есть». Учётки стажёров с 04.12 заводит «Воронка найма» на время обучения; меню и ручки разделов
пускали стажёра наравне с оператором. Теперь:

* набор «только это» стажёра (не главы отдела) в любом отделе — «Вики», «Тренажёр», «Списки Байги», «Термокороба»
  (common/trainee_scope.VIEWS, зеркало TRAINEE_ONLY_VIEWS в src/utils/departmentViews.js). При совмещении с правкой
  по тому же ТЗ из этой сессии владелец выбрал «Ваши 4 раздела»: без «Профиля» и для всех отделов одинаково;
* ворота ручек (common/trainee_scope.refusal) — стажёру открыты вход, профиль, колокол, раскладка меню, QR и ручки
  четырёх разделов; остальное — 403 TRAINEE_SCOPE. Стоят там же, где правила сеанса «Посмотреть как»: в хуке
  запроса и в проверке личности декоратора ручки;
* меню стажёра — только пункты его набора (SidebarMenuArranger only), переходы — только в его разделы.
"""

import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from common import trainee_scope  # noqa: E402

APP = (ROOT / 'src' / 'App.jsx').read_text(encoding='utf-8')
VIEWS_JS = (ROOT / 'src' / 'utils' / 'departmentViews.js').read_text(encoding='utf-8')
MONOLITH = (ROOT / 'bot_schedule2.py').read_text(encoding='utf-8')


def _block(text, start, end_marker):
    at = text.index(start)
    return text[at:text.index(end_marker, at)]


class RefusalTests(unittest.TestCase):
    OPEN = ('/api/login', '/api/logout', '/api/auth/me', '/api/auth/refresh', '/api/user/profile',
            '/api/user/avatar', '/api/user/change_login', '/api/user/change_password', '/api/sidebar_layout',
            '/api/notifications', '/api/notifications/stream', '/api/sensitive-access/status',
            '/api/sensitive-access/request', '/api/wiki/structure', '/api/wiki/articles/12', '/api/trainer/sessions',
            '/api/baiga/lists', '/api/thermoboxes', '/api/thermoboxes/stream')
    CLOSED = ('/api/secret_santa', '/api/secret_santa/join', '/api/sv/daily_hours', '/api/trainings',
              '/api/news/pending', '/api/birthdays/today', '/api/payments/my-assets', '/api/call_evaluations',
              '/api/work_schedules/break_rules', '/api/admin/users', '/api/hiring/meta', '/api/tasks',
              '/api/user/1/details', '/api/wikipedia', '/api/baiga_other', '/api/trainers', '/api/thermoboxes_x',
              '/api/crm/tickets', '/api/parcels', '/api/water')

    def test_trainee_gets_only_own_sections(self):
        for path in self.OPEN:
            with self.subTest(path=path):
                self.assertIsNone(trainee_scope.refusal('trainee', path))
        for path in self.CLOSED:
            with self.subTest(path=path):
                self.assertEqual(trainee_scope.refusal('trainee', path),
                                 ('TRAINEE_SCOPE', 'Стажёру этот раздел закрыт'))
        self.assertIsNotNone(trainee_scope.refusal(' Trainee ', '/api/secret_santa'))   # роль — как её пишет база

    def test_other_roles_and_non_api_paths_untouched(self):
        for role in ('operator', 'sv', 'trainer', 'admin', 'super_admin', 'hr_manager', '', None):
            with self.subTest(role=role):
                self.assertIsNone(trainee_scope.refusal(role, '/api/secret_santa'))
        self.assertIsNone(trainee_scope.refusal('trainee', '/'))
        self.assertIsNone(trainee_scope.refusal('trainee', '/static/app.js'))

    def test_gate_only_for_the_trainee_set(self):
        """Ворота — у стажёра с его набором; глава отдела с должностью стажёра набора не получает (views=None), и
        ручки ему решают сами разделы."""
        self.assertIsNone(trainee_scope.refusal('trainee', '/api/secret_santa', views=None))
        self.assertIsNone(trainee_scope.refusal('trainee', '/api/work_schedules/my', views=('profile', 'work_schedules')))
        self.assertIsNotNone(trainee_scope.refusal('trainee', '/api/secret_santa', views=list(trainee_scope.VIEWS)))


class MirrorTests(unittest.TestCase):
    def test_front_set_mirrors_the_server(self):
        match = re.search(r"export const TRAINEE_ONLY_VIEWS = Object\.freeze\(\[([^\]]*)\]\);", VIEWS_JS)
        self.assertIsNotNone(match)
        self.assertEqual(tuple(re.findall(r"'(\w+)'", match.group(1))), trainee_scope.VIEWS)
        self.assertEqual(trainee_scope.VIEWS, ('wiki', 'voice_trainer', 'baiga', 'thermoboxes'))

    def test_front_trainee_set_first_and_in_any_department(self):
        """Набор стажёра — раньше личного и отдельского, в любом отделе («Ваши 4 раздела», 08.12.2026)."""
        body = _block(VIEWS_JS, 'export const personalViewsOf = (user) => {', '\n};')
        self.assertLess(body.index('traineeViewsOf(user)'), body.index('PERSONAL_VIEW_ALLOWLIST[Number(user?.id)]'))
        self.assertNotIn('traineeHasOwnDepartmentSet', VIEWS_JS)
        self.assertFalse(hasattr(trainee_scope, 'OWN_SET_DEPARTMENTS'))
        node = shutil.which('node')
        if not node:
            self.skipTest('node недоступен')
        script = ("import { DEPARTMENT_VIEW_ALLOWLIST, personalViewsOf } from '%s';"
                  "process.stdout.write(JSON.stringify(Object.keys(DEPARTMENT_VIEW_ALLOWLIST).concat(['szov', 'it'])"
                  ".map((code) => personalViewsOf({ role: 'trainee', department_code: code }))));"
                  % (ROOT / 'src' / 'utils' / 'departmentViews.js').as_uri())
        out = subprocess.run([node, '--input-type=module', '-e', script], capture_output=True, check=True)
        for views in json.loads(out.stdout.decode('utf-8')):
            self.assertEqual(tuple(views), trainee_scope.VIEWS)


class MonolithWiringTests(unittest.TestCase):
    def test_gate_in_request_hook_and_in_handler_identity_check(self):
        self.assertIn('from common import trainee_scope  # noqa: E402', MONOLITH)
        identity = _block(MONOLITH, 'def _validate_authenticated_identity_header():', 'original_header = ')
        self.assertIn('trainee_refusal = _trainee_scope_response()', identity)
        hook = _block(MONOLITH, 'def enforce_embed_session_scope():', 'def require_auth(f):')
        self.assertIn('trainee_refusal = _trainee_scope_response()', hook)
        self.assertIn("if request.method != 'OPTIONS':", hook)

    def test_gate_asks_the_view_set_only_for_trainees(self):
        gate = _block(MONOLITH, 'def _trainee_scope_response():', 'def _should_touch_user_session(')
        self.assertLess(gate.index('if not trainee_scope.is_trainee(role):'), gate.index('_personal_views_for('))
        self.assertIn("views=_personal_views_for(getattr(g, 'user_id', None), role)", gate)
        role = _block(MONOLITH, 'def _auth_user_role():', 'def _trainee_scope_response():')
        self.assertIn('return user[3]', role)       # строка сессии: id, telegram_id, name, role… (db/users.py)

    def test_bell_set_is_the_trainee_set_in_any_department(self):
        views = _block(MONOLITH, 'def _personal_views_for(requester_id, role):', 'def _honor_board_hidden_for(')
        # Стажёр — первым, без id и отдела: набор должности; глава отдела — без набора.
        self.assertIn('if trainee_scope.is_trainee(role):\n'
                      '        return tuple(trainee_scope.VIEWS) if _headed_department_id(requester_id) is None else None',
                      views)
        self.assertLess(views.index('trainee_scope.is_trainee(role)'), views.index('PERSONAL_VIEW_ALLOWLIST.get('))


class OtherPeopleListsTests(unittest.TestCase):
    """Стажёр — не в чужих списках людей разделов (владелец 08.12.2026): кому зафиксировать нарушение, операторы
    фронт-офиса для оценки и ChatApp, участники конкурса регистраций, «на кого жалоба», именинники отдела (сам
    стажёр себя видит), строки планировщика «Графиков работы». У стажёров с 04.12 учётки «Воронки найма»: до линии
    человек не сотрудник. Его свои списки — «Стажёры» «Учета сотрудников» и журнал группы «Воронки найма»."""

    def _read(self, rel):
        return (ROOT / rel).read_text(encoding='utf-8')

    def test_lists_take_operators_not_trainees(self):
        discipline = _block(self._read('discipline/queries.py'), 'def search_operators(', 'params = ')
        self.assertIn('clauses = ["u.role = \'operator\'",', discipline)
        self.assertIn("AND LOWER(COALESCE(u.role, '')) = 'operator'", self._read('db/calls.py'))
        self.assertIn("WHERE u.role = 'operator'  -- стажёров нет", self._read('db/chatapp.py'))
        self.assertIn("WHERE u.role IN ('operator', 'sv')  -- стажёров нет", self._read('db/reg_contest.py'))
        self.assertIn("_EMPLOYEE_ROLES = ('operator', 'sv', 'trainer')", self._read('complaints/queries.py'))
        self.assertIn("operator_filters = ([\"LOWER(COALESCE(u.role, '')) <> 'trainee'\"] if include_all_staff",
                      self._read('db/shifts.py'))

    def test_birthdays_hide_trainees_but_not_the_viewer_himself(self):
        birthdays = _block(self._read('db/events.py'), 'def get_birthdays_for_date(', 'def list_session_access_events(')
        self.assertIn("AND (LOWER(COALESCE(u.role, '')) <> 'trainee' OR u.id = %(self_id)s)", birthdays)
        self.assertIn("'self_id': include_user_id", birthdays)


class FrontTests(unittest.TestCase):
    def test_menu_route_and_profile_follow_the_set(self):
        self.assertIn("const isTraineeViewer = isRestrictedTrainee(user);", APP)
        self.assertIn('const traineeViews = isTraineeViewer ? (personalViewsOf(user) || TRAINEE_ONLY_VIEWS) : null;', APP)
        self.assertIn('only={traineeMenuLabels}', APP)
        labels = _block(APP, 'const TRAINEE_MENU_LABEL_OF_VIEW = Object.freeze({', '});')
        for view, label in (('wiki', 'Вики'), ('voice_trainer', 'Тренажёр'), ('baiga', 'Списки Байги'),
                            ('thermoboxes', 'Термокороба')):
            self.assertIn("%s: '%s'," % (view, label), labels)
        self.assertNotIn("profile: 'Профиль',", labels)
        self.assertIn('const profileHidesOperatorBlocks = departmentHidesOperatorFields(user) || isTraineeViewer;', APP)
        self.assertIn("if (isTraineeViewer && !traineeCanOpen(view)) {\n                    redirectToView(traineeHomeView);",
                      APP)
        self.assertIn("if (requestedViewFromUrl && traineeCanOpen(requestedViewFromUrl)) {", APP)
        # Дом — первый открытый раздел набора: «Вики», без неё — «Тренажёр» (как firstAllowedView у гарда отдела).
        self.assertIn("const traineeHomeView = (traineeViews && traineeViews.find(traineeCanOpen)) || 'voice_trainer';", APP)
        self.assertLess(APP.index('const traineeCanOpen = (viewKey) => Boolean('), APP.index('const traineeHomeView = '))
        can_open = _block(APP, 'const traineeCanOpen = (viewKey) => Boolean(', '));')
        for gate in ("viewKey === 'wiki' ? wikiSectionEnabled", "viewKey === 'voice_trainer' ? canAccessVoiceTrainerSection",
                     "viewKey === 'baiga' ? canAccessBaigaSection",
                     "viewKey === 'thermoboxes' ? canAccessThermoboxesSection"):
            self.assertIn(gate, can_open)
        self.assertIn('if (isTraineeViewer && !traineeViews.includes(view)) return;', APP)
        self.assertIn('{!isTraineeViewer && <NewsOfDayModal', APP)
        self.assertIn('myAssets={isTraineeViewer ? null : (', APP)


if __name__ == '__main__':
    unittest.main()
