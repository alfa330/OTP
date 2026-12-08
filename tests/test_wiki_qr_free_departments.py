"""«Вики» отделу разработки без QR — решение владельца 01.12.2026.

Замок QR в вики снят только отделам из WIKI_QR_FREE_DEPARTMENT_CODES и только в
вики: кому выдавать QR (QR_GATED_ROLES) и замки остальных разделов прежние.
Портал держит зеркало (WIKI_QR_FREE_DEPARTMENTS в departmentViews.js) — разойдись
они, экран покажет вики, а сервер ответит SENSITIVE_ACCESS_REQUIRED.
"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from wiki import access as wiki_access  # noqa: E402
from wiki import queries as wiki_queries  # noqa: E402


def _read(rel):
    return (ROOT / rel).read_text(encoding='utf-8').replace('\r\n', '\n')


class _OneRowCursor:
    def __init__(self, row):
        self.row = row
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def fetchone(self):
        return self.row


class WikiQrFreeDepartmentsTest(unittest.TestCase):
    def test_development_reads_wiki_without_qr(self):
        for code in ('development', ' Development ', 'DEVELOPMENT'):
            self.assertFalse(wiki_access.requires_sensitive_qr('operator', department_code=code), code)
        # Стажёра — с QR и здесь (08.12.2026): его разделы открывает тренер, и это
        # сильнее снятия QR отделу. Глава отдела — без замка, как всегда.
        self.assertTrue(wiki_access.requires_sensitive_qr('trainee', department_code='development'))
        self.assertFalse(wiki_access.requires_sensitive_qr('trainee', is_department_head=True,
                                                           department_code='development'))

    def test_other_departments_keep_qr(self):
        for code in (None, '', 'szov', 'remote_cc', 'op', 'tez_project', 'constructor'):
            self.assertTrue(wiki_access.requires_sensitive_qr('operator', department_code=code), code)
        self.assertTrue(wiki_access.requires_sensitive_qr('accounting_manager', department_code='accounting'))
        # Прежние вызовы без кода отдела — прежний ответ.
        self.assertTrue(wiki_access.requires_sensitive_qr('operator'))
        self.assertFalse(wiki_access.requires_sensitive_qr('operator', is_department_head=True))

    def test_qr_issuing_roles_untouched(self):
        # Кому портал выдаёт QR — прежний набор: снятие касается только вики.
        self.assertEqual(frozenset({'operator', 'accounting_manager', 'marketing_manager'}),
                         wiki_access.QR_GATED_ROLES)
        self.assertEqual(frozenset({'development'}), wiki_access.WIKI_QR_FREE_DEPARTMENT_CODES)

    def test_frontend_mirror_matches(self):
        match = re.search(r"const WIKI_QR_FREE_DEPARTMENTS = new Set\(\[(.*?)\]\);",
                          _read('src/utils/departmentViews.js'))
        self.assertIsNotNone(match, 'WIKI_QR_FREE_DEPARTMENTS не найден в departmentViews.js')
        js = {item.strip().strip("'\"") for item in match.group(1).split(',') if item.strip()}
        self.assertEqual(set(wiki_access.WIKI_QR_FREE_DEPARTMENT_CODES), js)

    def test_access_context_carries_department_code(self):
        base = ('operator', 2587, None, None, True, [], [], [], 'auto', False)
        ctx = wiki_queries.load_access_context(_OneRowCursor(base + ('development',)), 667)
        self.assertEqual('development', ctx['department_code'])
        self.assertIn('department_code', wiki_queries._ACCESS_CONTEXT_SQL)
        # Строка без кода (заглушки, старая форма) — гейт прежний.
        ctx = wiki_queries.load_access_context(_OneRowCursor(base), 667)
        self.assertIsNone(ctx['department_code'])
        self.assertEqual('operator', ctx['otp_role'])

    def test_wiki_gate_and_guest_hint_pass_department_code(self):
        gate = (_read('wiki/routes.py').split('wiki_access.requires_sensitive_qr(', 1)[1]
                .split(') and not sensitive_access_granted', 1)[0])
        self.assertIn("department_code=context.get('department_code')", gate)
        hint = _read('wiki/routes_guests.py').split('"needs_qr": wiki_access.requires_sensitive_qr(', 1)[1]
        self.assertIn('department_code=target_department_code', hint.split(')})', 1)[0])

    def test_server_views_mirror_has_wiki_for_development(self):
        source = _read('bot_schedule2.py')
        block = source.split('DEPARTMENT_ONLY_VIEWS = {', 1)[1].split('\n}\n', 1)[0]
        development = block.split("'development': {", 1)[1].split('},', 1)[0]
        self.assertIn("'operator': ('profile', 'work_schedules', 'wiki')", development)
        self.assertIn("'trainee': ('profile', 'work_schedules', 'wiki')", development)


if __name__ == '__main__':
    unittest.main()
