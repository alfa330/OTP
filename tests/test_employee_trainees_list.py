# -*- coding: utf-8 -*-
"""«Стажёры» — свой список «Учета сотрудников» (владелец 07.12.2026: «Стажеры в учете сотрудников должны отображаться
в отдельном разделе через выпадашку как стажеры, отображаются HR, суперадминам, тренеру»).

До этого стажёров суперадмин и тренер в разделе не видели вовсе («Сотрудники» суперадмина и «Операторы» тренера
просят роли без стажёров), а у кадровика они шли вперемешку с сотрудниками. Теперь:

* в выпадашке «Учет сотрудников» пункт «Стажёры» — у кадровика (меню данными), у суперадмина (сразу за «Сотрудниками»)
  и у тренера (его одна кнопка стала выпадашкой «Операторы / Стажёры»);
* список — страница с сервера roles=trainee; кадровику и суперадмину — с правкой и «Добавить стажёра», тренеру — только
  чтение, как его «Операторы» (правку людей сервер тренеру и не даёт);
* у кого есть свой список, у того стажёров в «Сотрудниках» нет (проверяет tests/employees_paging.test.mjs).

Сервер границ не меняет: /api/admin/employees/page отдаёт стажёров кадровику, суперадмину и тренеру и раньше.
"""

import re
import unittest
from pathlib import Path

from employees.routes import users_scope

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / 'src' / 'App.jsx').read_text(encoding='utf-8')
BACK_OFFICE = frozenset({'hr_manager', 'accounting_manager', 'marketing_manager'})


def _block(start, end_marker):
    at = APP.index(start)
    return APP[at:APP.index(end_marker, at)]


class TraineesMenuTests(unittest.TestCase):
    def test_hr_menu_has_trainees_right_after_employees(self):
        menu = _block('const EMPLOYEE_ACCOUNTING_MANAGER_MENU = [', '];')
        views = re.findall(r"view: '(\w+)'", menu)
        self.assertEqual(views, ['sv_list', 'manage_users', 'manage_trainees', 'manage_trainers', 'manage_admins'])
        self.assertIn("{ view: 'manage_trainees', icon: 'fa-user-graduate', label: 'Стажёры' },", menu)
        # Подсветка пункта меню кадровика — по его же списку: новый вид в меню не забудется в подсветке.
        self.assertIn("EMPLOYEE_ACCOUNTING_MANAGER_MENU.some((item) => item.view === view) ? 'bg-blue-700' : ''", APP)

    def test_super_admin_menu_has_trainees_only_for_super_admin(self):
        admin = _block('{isAdminLikeRole && (\n', "{isDepartmentManager && !isAdminLikeRole && (")
        employees = admin.index('Сотрудники\n')
        trainees = admin.index("handleSidebarViewNavigation(e, 'manage_trainees'")
        trainers = admin.index("handleSidebarViewNavigation(e, 'manage_trainers'")
        self.assertLess(employees, trainees)
        self.assertLess(trainees, trainers)
        # Пункт — внутри «isSuperAdmin && (»: рядовому админу его нет («суперадминам»).
        guard = admin.rindex('{isSuperAdmin && (', 0, trainees)
        self.assertGreater(guard, employees)
        self.assertIn("'manage_trainees', 'manage_trainers', 'manage_admins'].includes(view) ? 'bg-blue-700' : ''", admin)

    def test_trainer_gets_a_dropdown_with_operators_and_trainees(self):
        trainer = _block('{isPlainTrainer && (\n', '{renderDividerIfInner(')
        self.assertIn('ref={sidebarEmployeesRef}', trainer)
        self.assertIn('onClick={stableSidebarHandleToggleEmployeesDropdown}', trainer)
        self.assertLess(trainer.index("handleSidebarViewNavigation(e, 'manage_operators'"),
                        trainer.index("handleSidebarViewNavigation(e, 'manage_trainees'"))
        self.assertIn("['manage_operators', 'manage_trainees'].includes(view) ? 'bg-blue-700' : ''", trainer)
        self.assertIn('Стажёры', trainer)
        # Гард «чистого» тренера иначе уводил бы его со страницы в «Опросы».
        allowed = re.findall(r"'(\w+)'", _block('const TRAINER_ALLOWED_VIEWS = Object.freeze([', ']);'))
        self.assertIn('manage_trainees', allowed)
        self.assertEqual(allowed[:3], ['surveys', 'manage_operators', 'manage_trainees'])


class TraineesListTests(unittest.TestCase):
    def test_who_sees_and_who_edits(self):
        self.assertIn('const canSeeTraineesList = isSuperAdmin || isEmployeeAccountingManager || isPlainTrainer;', APP)
        self.assertIn('const canManageTrainees = isSuperAdmin || isEmployeeAccountingManager;', APP)
        section = _block('const renderTraineesSection = () => renderEmployeeDirectorySection({', '});')
        for line in ("title: 'Стажёры',", "role: 'trainee',", "variant: 'operator',", 'items: traineeUsers,',
                     'canAdd: canManageTrainees,', 'readOnly: !canManageTrainees,', 'departmentOptions: departments,',
                     'activeStatusTab: activeTraineeTab,', 'searchQuery: traineeSearchQuery,',
                     'departmentFilter: traineeDeptFilter,', 'deptFields: traineeDeptFields,'):
            self.assertIn(line, section)

    def test_trainer_block_renders_the_list_too(self):
        """08.12.2026: экран «Стажёры» стоял только в блоке админа, главы и кадровика — тренеру по пункту меню
        открывалась пустая страница. Теперь он и в блоке СВ и тренера, и рисуется ровно в одном из двух."""
        # Флаг блока тренера — то же выражение, что у блока админа в разметке: разойдутся — «Стажёры» нарисуются
        # дважды или нигде.
        condition = 'isAdminLikeRole || isDepartmentHeadAdminEmployeeView || isEmployeeAccountingManagerView'
        self.assertIn('const employeeAdminListsShown = %s;' % condition, APP)
        admin = _block('{(%s) && (\n' % condition, '{/* Глава отдела: «Группы» своего отдела')
        self.assertIn("{view === 'manage_trainees' && canSeeTraineesList && renderTraineesSection()}", admin)
        trainer = _block('{(isDepartmentManager || isPlainTrainer) && (\n',
                         "{view === 'manage_operators' && isMobileShell && renderEmployeesPhone({")
        self.assertIn("{view === 'manage_trainees' && canSeeTraineesList && !employeeAdminListsShown"
                      ' && renderTraineesSection()}', trainer)
        self.assertEqual(APP.count('renderTraineesSection()'), 2)

    def test_read_only_list_has_no_actions(self):
        """Тренеру ни «Изменить», ни «История изменений»: сервер правку людей ему не даёт, и кнопки заканчивались бы
        отказом."""
        renderer = _block('const renderEmployeeDirectorySection = ({', 'const changeSvTable = async')
        self.assertIn('                    if (readOnly) return [];', renderer)
        self.assertIn("const columnsVariant = variant || (role === 'operator' ? 'operator' : 'staff');", renderer)
        self.assertIn('const columns = buildEmployeeSectionColumns(columnsVariant, deptFields);', renderer)
        self.assertIn("trainee: ['стажёр', 'стажёра', 'стажёров'],", renderer)

    def test_full_list_for_the_card_and_page_reset(self):
        self.assertIn("(Array.isArray(adminUsers) ? adminUsers : []).filter((u) => normalizeRole(u?.role) === 'trainee')", APP)
        self.assertIn('activeTraineeTab, traineeSearchQuery, traineeDeptFilter,', APP)
        self.assertIn("'manage_admins', 'manage_trainees'].includes(view)) return;", APP)
        self.assertIn("'manage_operators', 'manage_trainees', 'departments', 'surveys'];", APP)
        self.assertIn("manage_trainees: 'Manage trainees',", APP)


class ServerBoundaryTests(unittest.TestCase):
    """Список просит roles=trainee — сервер отдаёт стажёров всем троим и раньше; правило «кого видно» не менялось."""

    def _scope(self, role, headed=(), hr=False, roles=('trainee',)):
        return users_scope(
            role=role, requester_id=10, headed=frozenset(headed), hr=hr, back_office_roles=BACK_OFFICE, roles=roles,
            is_admin_role=lambda value: value in ('admin', 'super_admin'),
            is_super_admin_role=lambda value: value == 'super_admin',
            department_scope_id_for_requester=lambda _id: 5,
        )

    def test_trainees_for_trainer_hr_and_super_admin_company_wide(self):
        for role, hr in (('trainer', False), ('hr_manager', True), ('super_admin', False)):
            with self.subTest(role=role):
                scope = self._scope(role, hr=hr)
                self.assertEqual(scope.roles, ('trainee',))
                self.assertIsNone(scope.headed)
                self.assertIsNone(scope.sv_department)

    def test_operator_still_gets_nothing(self):
        self.assertIsNone(self._scope('operator'))


if __name__ == '__main__':
    unittest.main()
