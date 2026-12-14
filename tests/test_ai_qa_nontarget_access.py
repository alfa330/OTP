# -*- coding: utf-8 -*-
"""Права вкладки «Маркетинг» (IC-365): кто видит, кто настраивает, кто размечает, кто реагирует —
настоящими функциями bot_schedule2 (_ai_qa_nontarget_access, _ai_qa_nontarget_actor) на подменённых
справочниках людей. Таблица ролей — та, что дана в задаче и в docstring функции.
"""

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests import source_cache  # noqa: E402

# id: (роль, отделы-главы, отдел, наблюдатель маркетинга, статус)
PEOPLE = {
    1: ('super_admin', [], '', False, 'working'),
    2: ('admin', ['marketing'], 'marketing', False, 'working'),     # глава маркетинга
    3: ('marketing_manager', [], 'marketing', True, 'working'),     # аналитик маркетинга
    4: ('admin', ['op'], 'op', False, 'working'),                   # РОП
    5: ('sv', [], 'op', False, 'working'),                          # СВ отдела продаж
    6: ('operator', [], 'op', False, 'working'),                    # менеджер ОП
    7: ('sv', [], 'szov', False, 'working'),                        # СВ СЗоВ
    8: ('admin', ['szov'], 'szov', False, 'working'),               # глава СЗоВ
    9: ('operator', [], 'op', False, 'fired'),                      # уволенный менеджер
}


class _Db:
    def get_user(self, id=None, telegram_id=None):
        user_id = id if id is not None else (telegram_id - 9000000 if telegram_id else None)
        person = PEOPLE.get(user_id)
        if not person:
            return None
        row = [user_id, telegram_id, 'Человек %d' % user_id, person[0], None, None, None, None, None, None,
               True, person[4]]
        return tuple(row)


def _namespace():
    return {
        'db': _Db(),
        'logging': __import__('logging'),
        'AI_QA_EXTRA_ACCESS_USER_IDS': set(),
        '_normalize_user_role': lambda role: role,
        # Глобальный админ — админ без отдела во главе (bot_schedule2._is_global_admin_requester).
        '_is_global_admin_requester': lambda role, uid=None: role == 'super_admin'
        or (role == 'admin' and not PEOPLE[uid][1]),
        '_headed_department_codes': lambda uid: list(PEOPLE[uid][1]),
        '_department_code_of_user': lambda uid: PEOPLE[uid][2],
        '_ai_qa_can_use_marketing': lambda uid: PEOPLE[uid][0] == 'super_admin' or PEOPLE[uid][3]
        or 'marketing' in PEOPLE[uid][1],
    }


def _load(name, namespace):
    tree = source_cache.parse(source_cache.monolith_flat_path().read_text(encoding='utf-8-sig'))
    node = next(item for item in tree.body if isinstance(item, ast.FunctionDef) and item.name == name)
    module = ast.Module(body=[node], type_ignores=[])
    ast.fix_missing_locations(module)
    exec(compile(module, '<nontarget-access>', 'exec'), namespace)
    return namespace[name]


class NontargetAccessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ns = _namespace()
        cls.access = staticmethod(_load('_ai_qa_nontarget_access', cls.ns))
        cls.actor = staticmethod(_load('_ai_qa_nontarget_actor', cls.ns))

    def rights(self, uid):
        got = self.access(uid)
        return tuple(key for key in ('view', 'manage', 'review', 'react') if got[key])

    def test_role_table(self):
        self.assertEqual(self.rights(1), ('view', 'manage', 'review', 'react'))
        self.assertEqual(self.rights(2), ('view', 'manage', 'review'))     # глава маркетинга — заказчик
        self.assertEqual(self.rights(3), ('view',))                        # аналитик — смотрит
        self.assertEqual(self.rights(4), ('view', 'review', 'react'))      # РОП — разметка и реакция
        self.assertEqual(self.rights(5), ('view', 'react'))                # СВ ОП — реакция
        self.assertEqual(self.rights(6), ())                               # менеджер — в портале нет
        self.assertEqual(self.rights(7), ())
        self.assertEqual(self.rights(8), ())
        self.assertEqual(self.rights(None), ())

    def test_extra_access_list_opens_everything(self):
        self.ns['AI_QA_EXTRA_ACCESS_USER_IDS'].add(7)
        try:
            self.assertEqual(self.rights(7), ('view', 'manage', 'review', 'react'))
        finally:
            self.ns['AI_QA_EXTRA_ACCESS_USER_IDS'].discard(7)

    def test_telegram_buttons_for_sales_staff_and_admins(self):
        self.assertEqual(self.actor(9000006), (6, 'Человек 6'))           # сам ответственный менеджер
        self.assertEqual(self.actor(9000005), (5, 'Человек 5'))
        self.assertEqual(self.actor(9000004), (4, 'Человек 4'))
        self.assertEqual(self.actor(9000001), (1, 'Человек 1'))
        self.assertIsNone(self.actor(9000003))                            # маркетинг на 🔴 не реагирует
        self.assertIsNone(self.actor(9000007))
        self.assertIsNone(self.actor(9000009))                            # уволенный
        self.assertIsNone(self.actor(9999999))


if __name__ == '__main__':
    unittest.main()
