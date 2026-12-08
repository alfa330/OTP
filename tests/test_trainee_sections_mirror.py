"""Набор стажёра — одно правило в портале и на сервере (решение владельца 08.12.2026).

Стажёр «на данный момент» — четыре раздела: «Вики» (тренажёры), «Тренажёр», «Списки
Байги», «Термокороба», все за QR, который открывает тренер. Портал решает меню
(src/utils/departmentViews.js: TRAINEE_ONLY_VIEWS), сервер — колокол и ворота ручек
(common/trainee_scope.py: VIEWS) и подтверждение QR тренером. Разойдись наборы —
колокол звал бы стажёра туда, куда меню не пускает, или молчал бы о его разделе.
"""

import ast
import re
import unittest
from pathlib import Path

from common import trainee_scope
from notifications import sources

from tests import source_cache

ROOT = Path(__file__).resolve().parents[1]
VIEWS_JS = ROOT / 'src' / 'utils' / 'departmentViews.js'
BOT_PY = ROOT / 'bot_schedule2.py'


def _module_literal(name):
    source = source_cache.read(BOT_PY)
    module = source_cache.parse(source)
    for node in module.body:
        if isinstance(node, ast.Assign) and any(getattr(t, 'id', None) == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError('%s не найден в bot_schedule2.py' % name)


def _js_list(name):
    match = re.search(r"const %s = \[([^\]]*)\];" % name, VIEWS_JS.read_text(encoding='utf-8'))
    assert match, '%s не найден в departmentViews.js' % name
    return re.findall(r"'([a-z_]+)'", match.group(1))


class MirrorTest(unittest.TestCase):

    def test_the_four_sections_are_the_same_on_both_sides(self):
        views = VIEWS_JS.read_text(encoding='utf-8')
        match = re.search(r"export const TRAINEE_ONLY_VIEWS = Object\.freeze\(\[([^\]]*)\]\);", views)
        self.assertIsNotNone(match)
        self.assertEqual(tuple(re.findall(r"'([a-z_]+)'", match.group(1))), trainee_scope.VIEWS)
        # «Ваши 4 раздела» (владелец 08.12.2026): без «Профиля».
        self.assertEqual(trainee_scope.VIEWS, ('wiki', 'voice_trainer', 'baiga', 'thermoboxes'))
        # Ворота ручек пускают в «Термокороба» — иначе раздел набора отвечал бы 403.
        self.assertIn('/api/thermoboxes', trainee_scope.PREFIXES)
        self.assertIsNone(trainee_scope.refusal('trainee', '/api/thermoboxes/source', trainee_scope.VIEWS))
        self.assertEqual(trainee_scope.refusal('trainee', '/api/crm/tickets', trainee_scope.VIEWS)[0],
                         'TRAINEE_SCOPE')

    def test_no_section_is_kept_outside_the_four(self):
        """Исключений нет (владелец 08.12.2026: «не нужно оставлять им тайного
        санту, оставь разделы которые говорил я и все»)."""
        views = VIEWS_JS.read_text(encoding='utf-8')
        self.assertNotIn('TRAINEE_KEPT_VIEWS', views)
        self.assertIn('return !allow || allow.includes(viewKey);', views)
        self.assertFalse(hasattr(sources, 'TRAINEE_KEPT_OWN_CIRCLE_VIEWS'))

    def test_bell_of_the_trainee_is_stricter_than_of_others(self):
        """Набор стажёра прячет и источники разделов со своим кругом — все; у
        прочих наборов они остаются."""
        trainee_hidden = set(sources.sources_outside_views(trainee_scope.VIEWS, ()))
        for name in ('crm', 'complaints', 'discipline', 'twofa', 'mail', 'client_cards', 'hiring', 'payments',
                     'secret_santa'):
            self.assertIn(name, trainee_hidden, name)
        for name in ('wiki_ack', 'birthdays'):
            self.assertNotIn(name, trainee_hidden, name)
        others_hidden = set(sources.sources_outside_views(('profile', 'work_schedules')))
        for name in ('crm', 'discipline', 'secret_santa'):
            self.assertNotIn(name, others_hidden, name)

    def test_the_bell_reads_the_trainee_set_by_role(self):
        source = source_cache.read(BOT_PY)
        body = source.split('def _personal_views_for(requester_id, role):', 1)[1].split('\ndef ', 1)[0]
        self.assertIn("if trainee_scope.is_trainee(role):\n"
                      "        return tuple(trainee_scope.VIEWS) if _headed_department_id(requester_id) is None else None",
                      body)
        viewer = source.split('def _notifications_viewer_context(requester_id, requester):', 1)[1].split('\ndef ', 1)[0]
        self.assertIn("own_circle = () if _normalize_user_role(role) == 'trainee' else OWN_CIRCLE_VIEWS", viewer)


class TrainerOpensTheLockTest(unittest.TestCase):
    """Сканер тренера доходит до правила: шлюз «кто вообще подтверждает» пускает
    тренера, а кому именно — решает _sensitive_access_approval_error по должности
    того, чей код сканируют."""

    @classmethod
    def setUpClass(cls):
        cls.source = source_cache.read(BOT_PY)

    def test_resolver_lets_the_trainer_scan(self):
        body = self.source.split('def _resolve_sensitive_qr_target(approver_id, raw_value):', 1)[1].split('\ndef ', 1)[0]
        self.assertIn("or _normalize_user_role(approver[3]) == 'trainer'):", body)
        self.assertIn('operator_role=operator[3],', body)

    def test_sessions_section_passes_the_role_too(self):
        body = self.source.split('def _sensitive_access_grant_capability(', 1)[1].split('\ndef ', 1)[0]
        self.assertIn('operator_role=target_role,', body)

    def test_preview_tells_the_screen_the_role(self):
        body = self.source.split('def preview_sensitive_access_qr():', 1)[1].split('\ndef ', 1)[0]
        self.assertIn('"operator_role": _normalize_user_role(operator[3]),', body)

    def test_thermoboxes_and_voice_trainer_get_the_lock(self):
        thermo = self.source.split('app.register_blueprint(build_thermoboxes_blueprint(', 1)[1].split('))', 1)[0]
        self.assertIn('sensitive_access_granted=_sensitive_access_granted_for_user,', thermo)
        trainer = self.source.split('app.register_blueprint(build_trainer_blueprint(', 1)[1].split('))', 1)[0]
        self.assertIn('trainee_qr_locked=_trainee_sections_qr_locked,', trainer)


if __name__ == '__main__':
    unittest.main()
