# -*- coding: utf-8 -*-
"""«Неактуальные» в разделе «Задачи» (владелец 17.12.2026: «колонку неактуальные, чтобы
суперадмины могли их туда переносить с комментарием»).

Здесь — ручка POST/DELETE /api/tasks/<id>/irrelevant (настоящее тело из tasks/routes.py,
достаётся AST'ом и выполняется в запросе Flask с подставленной базой и гардом, как в
tests/test_task_fired_move.py), список задач, который обязан назвать срез неактуальных
(по нему доска узнаёт новый сервер), и проводка фронта. Что метод пишет в базу и кого
неактуальная задача больше не тревожит — tests/test_task_irrelevant_postgres.py; правила
доски — tests/board_columns.test.mjs и tests/board_query.test.mjs.
"""
import ast
import copy
import logging
import re
import unittest
from pathlib import Path

from flask import Flask, g, jsonify, request

ROOT = Path(__file__).resolve().parents[1]
ROUTES_PATH = ROOT / 'tasks' / 'routes.py'
ROUTES_SOURCE = ROUTES_PATH.read_text(encoding='utf-8')
TASKS_VIEW = (ROOT / 'src' / 'components' / 'tasks' / 'TasksView.jsx').read_text(encoding='utf-8')
WORKSPACE = (ROOT / 'src' / 'components' / 'tasks' / 'TaskBoardWorkspace.jsx').read_text(encoding='utf-8')
SCHEMA = (ROOT / 'db' / 'schema.py').read_text(encoding='utf-8')


def _route_namespace():
    module = ast.parse(ROUTES_SOURCE)
    namespace = {'jsonify': jsonify, 'request': request, 'g': g, 'logging': logging}
    errors = next(node for node in module.body if isinstance(node, ast.Assign)
                  and any(isinstance(t, ast.Name) and t.id == 'TASK_IRRELEVANT_ERRORS' for t in node.targets))
    exec(ast.get_source_segment(ROUTES_SOURCE, errors), namespace)
    builder = next(node for node in module.body
                   if isinstance(node, ast.FunctionDef) and node.name == 'build_tasks_blueprint')
    route = copy.deepcopy(next(node for node in builder.body
                               if isinstance(node, ast.FunctionDef) and node.name == 'set_task_irrelevant'))
    decorators = [ast.unparse(item) for item in route.decorator_list]
    route.decorator_list = []
    exec(compile(ast.Module(body=[route], type_ignores=[]), str(ROUTES_PATH), 'exec'), namespace)
    return namespace, decorators


class FakeDb:
    def __init__(self):
        self.calls = []
        self.error = None
        self.result = {'task_id': 5, 'status': 'in_progress', 'is_backlog': False, 'updated': True,
                       'irrelevant': {'at': '2026-12-17T10:00:00', 'by': {'id': 77, 'name': 'Суперадмин'},
                                      'comment': 'Дубль'}}

    def set_task_irrelevant(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.result


class IrrelevantRouteTest(unittest.TestCase):
    def setUp(self):
        self.namespace, self.decorators = _route_namespace()
        self.db = FakeDb()
        self.guard_response = None
        self.namespace['db'] = self.db
        self.namespace['_task_route_guard'] = self._guard
        self.app = Flask(__name__)

    def _guard(self):
        if self.guard_response is not None:
            return None, None, jsonify({'error': 'нет доступа'}), 403
        # Роль раздела кладёт гард (глава отдела идёт под sv и т. п.) — ручка берёт её.
        g.effective_task_role = 'super_admin'
        return 77, (77, None, 'Суперадмин', 'admin'), None, None

    def _call(self, method='POST', body=None, data=None):
        kwargs = {'method': method}
        if data is not None:
            kwargs.update(data=data, content_type='application/json')
        elif body is not None:
            kwargs['json'] = body
        with self.app.test_request_context('/api/tasks/5/irrelevant', **kwargs):
            response = self.namespace['set_task_irrelevant'](5)
            response, status = response if isinstance(response, tuple) else (response, 200)
            return status, response.get_json()

    def test_route_is_registered_behind_api_key(self):
        self.assertEqual(self.decorators[0],
                         "bp.route('/tasks/<int:task_id>/irrelevant', methods=['POST', 'DELETE', 'OPTIONS'])")
        self.assertIn('require_api_key', self.decorators)

    def test_post_marks_with_comment_and_guard_role(self):
        status, payload = self._call('POST', {'comment': 'Дубль'})
        self.assertEqual(status, 200)
        self.assertEqual(payload['task'], self.db.result)
        self.assertEqual(payload['message'], 'Задача перенесена в «Неактуальные»')
        self.assertEqual(self.db.calls, [{'task_id': 5, 'requester_id': 77, 'requester_role': 'super_admin',
                                          'irrelevant': True, 'comment': 'Дубль'}])

    def test_delete_restores(self):
        self.db.result = dict(self.db.result, irrelevant=None)
        status, payload = self._call('DELETE', {})
        self.assertEqual((status, payload['message']), (200, 'Задача снова актуальна'))
        self.assertEqual(self.db.calls[0]['irrelevant'], False)
        self.assertIsNone(self.db.calls[0]['comment'])

    def test_repeat_is_not_an_error(self):
        self.db.result = dict(self.db.result, updated=False)
        self.assertEqual(self._call('POST', {'comment': 'x'})[1]['message'], 'Задача уже в «Неактуальных»')
        self.assertEqual(self._call('DELETE', {})[1]['message'], 'Задача и так актуальна')

    def test_guard_refusal_stops_before_database(self):
        self.guard_response = True
        self.assertEqual(self._call('POST', {'comment': 'x'}), (403, {'error': 'нет доступа'}))
        self.assertEqual(self.db.calls, [])

    def test_database_refusals_map_to_codes(self):
        cases = [
            (PermissionError('ONLY_SUPER_ADMIN_IRRELEVANT'), 403, 'В «Неактуальные» переносит только суперадмин'),
            (ValueError('IRRELEVANT_COMMENT_REQUIRED'), 400, 'Напишите, почему задача неактуальна'),
            (ValueError('IRRELEVANT_COMMENT_TOO_LONG'), 400, 'Комментарий длиннее 2000 символов'),
            (ValueError('TASK_NOT_FOUND'), 404, 'Task not found'),
            # Незнакомый отказ не становится 500: код по виду ошибки.
            (PermissionError('SOMETHING_NEW'), 403, 'SOMETHING_NEW'),
            (ValueError('SOMETHING_ELSE'), 400, 'SOMETHING_ELSE'),
        ]
        for error, code, message in cases:
            with self.subTest(error=str(error)):
                self.db.error = error
                self.assertEqual(self._call('POST', {'comment': 'x'}), (code, {'error': message}))

    def test_body_that_is_not_an_object_reaches_database_without_comment(self):
        # Тело-список или не JSON — комментария нет; метод базы откажет сам (обязателен).
        self.db.error = ValueError('IRRELEVANT_COMMENT_REQUIRED')
        for kwargs in ({'data': '[1, 2]'}, {'data': 'не json'}, {}):
            with self.subTest(kwargs=kwargs):
                self.db.calls.clear()
                status, _payload = self._call('POST', **kwargs)
                self.assertEqual(status, 400)
                self.assertIsNone(self.db.calls[0]['comment'])

    def test_unexpected_failure_is_internal_error(self):
        self.db.error = RuntimeError('boom')
        self.assertEqual(self._call('POST', {'comment': 'x'}), (500, {'error': 'Internal server error'}))


class ListAndMovesTest(unittest.TestCase):
    """Список и запреты движения — на уровне маршрутов."""

    def test_list_reads_the_filter_and_names_the_slice(self):
        # Сайт выезжает раньше сервера: без среза в ответе доска сочтёт сервер старым и
        # покажет «Неактуальные» пустыми. Поле теряли однажды — ответ собирается руками.
        self.assertIn("irrelevant_filter = (request.args.get('irrelevant') or '').strip().lower() or None",
                      ROUTES_SOURCE)
        self.assertIn('irrelevant=irrelevant_filter', ROUTES_SOURCE)
        self.assertIn('"irrelevant_filter": payload.get("irrelevant_filter"),', ROUTES_SOURCE)
        self.assertIn("'INVALID_TASK_IRRELEVANT_FILTER'", ROUTES_SOURCE)

    def test_moves_of_an_irrelevant_task_answer_conflict(self):
        # Смена статуса, правка доски и перенос карточки уволенного — 409 с понятным текстом.
        self.assertIn("if code == 'TASK_IRRELEVANT':", ROUTES_SOURCE)
        self.assertIn("'TASK_IRRELEVANT': (TASK_IRRELEVANT_MESSAGE, 409),", ROUTES_SOURCE)
        self.assertIn("'TASK_IRRELEVANT': (\"Задача в «Неактуальных» — сначала верните её\", 409),", ROUTES_SOURCE)

    def test_export_has_its_own_sheet(self):
        self.assertIn("if task.get('irrelevant_at'):\n        return 'irrelevant'", ROUTES_SOURCE)
        self.assertRegex(ROUTES_SOURCE, r"\('irrelevant', 'Неактуальные',")


class SchemaTest(unittest.TestCase):
    def test_flag_columns_and_log_are_idempotent(self):
        for column in ('irrelevant_at TIMESTAMP', 'irrelevant_by INTEGER REFERENCES users(id) ON DELETE SET NULL',
                       'irrelevant_comment TEXT'):
            self.assertIn(f'ALTER TABLE tasks ADD COLUMN IF NOT EXISTS {column}', SCHEMA)
        self.assertIn('CREATE TABLE IF NOT EXISTS task_irrelevance_changes (', SCHEMA)
        self.assertIn('CREATE INDEX IF NOT EXISTS idx_task_irrelevance_changes_task', SCHEMA)
        # CHECK статусов не расширяли: «Неактуальна» — отметка, а не статус.
        self.assertIn("CHECK (status IN ('assigned', 'in_progress', 'completed', 'accepted', 'returned'))", SCHEMA)
        self.assertNotIn("'irrelevant')", SCHEMA)


class FrontWiringTest(unittest.TestCase):
    def test_board_and_card_get_both_handlers(self):
        self.assertEqual(TASKS_VIEW.count('onMarkIrrelevant={openIrrelevantModal}'), 2)
        self.assertEqual(TASKS_VIEW.count('onRestoreTask={restoreTaskRelevance}'), 2)
        # Доска узнаёт новый сервер по срезу из ответа.
        self.assertIn("irrelevant_filter: data?.irrelevant_filter || null,", TASKS_VIEW)
        self.assertIn("const served = columnId !== 'irrelevant' || irrelevantColumnServed(result);", WORKSPACE)

    def test_drop_runs_through_handlers(self):
        self.assertIn("if (decision.type === 'irrelevant') {\n      onMarkIrrelevant(task);", WORKSPACE)
        self.assertIn("applyOptimistic(task, { irrelevant: null }, async () => {", WORKSPACE)
        # Без обоих обработчиков правило не включается: иначе бросок вёл бы в никуда.
        self.assertIn("const canDropIrrelevant = isSuperAdmin && typeof onMarkIrrelevant === 'function'"
                      " && typeof onRestoreTask === 'function'\n    && !peopleBoardsView && !employeesBoard;", WORKSPACE)

    def test_comment_is_required_in_the_window(self):
        block = TASKS_VIEW[TASKS_VIEW.index('const submitIrrelevantModal = useCallback('):]
        block = block[:block.index('}, [irrelevantModal')]
        self.assertIn('if (!irrelevantComment.trim()) {\n      setIrrelevantMissing(true);\n      return;', block)
        # Чего не хватает — красным у поля, кнопка не серая.
        self.assertIn('<p className="tv-brief-issue">Напишите, почему задача неактуальна</p>', TASKS_VIEW)
        self.assertNotRegex(TASKS_VIEW, r'disabled=\{[^}]*!irrelevantComment')

    def test_card_buttons_follow_the_mark(self):
        start = TASKS_VIEW.index('const buildTaskActionButtons = (task, currentUserId, currentUserRole) => {')
        block = TASKS_VIEW[start:TASKS_VIEW.index('\n};\n', start)]
        irrelevant = block[block.index('if (task?.irrelevant) {'):block.index('return btns;\n  }')]
        # Неактуальная: суперадмину — «Снова актуальна»; кнопок цикла нет ни у кого.
        self.assertIn("action: 'relevant', label: 'Снова актуальна'", irrelevant)
        for action in ('in_progress', 'completed', 'accepted', 'returned', 'reopened', 'to_backlog'):
            self.assertNotIn(f"action: '{action}'", irrelevant)
        self.assertRegex(block, r"if \(isSuperAdmin\)\n    btns\.push\(\{ action: 'irrelevant', label: 'В неактуальные'")

    def test_no_score_on_an_irrelevant_task(self):
        # Балл переводит между «Новой» и бэклогом — неактуальную сервер не двигает (409).
        self.assertIn("&& !isTaskIrrelevant(task) && (", WORKSPACE)
        self.assertIn("&& !task?.viewer_is_observer && !task?.irrelevant;", TASKS_VIEW)

    def test_pinned_widget_leaves_irrelevant_to_the_section(self):
        # Виджет ведёт задачу по статусам: «В неактуальные» и возврат ушли бы в смену статуса.
        self.assertIn("['edit', 'delete', 'to_backlog', 'irrelevant', 'relevant'].includes(btn.action)", TASKS_VIEW)

    def test_mark_button_sits_with_management_icons_not_in_the_footer(self):
        # Редкое решение суперадмина — значком в шапке (на телефоне — в «⋯»), а не в подвале
        # рядом с кнопками работы; «Снова актуальна» — в подвале.
        self.assertIn("const footerBtns      = btns.filter((btn) => !['edit', 'delete', 'irrelevant'].includes(btn.action));",
                      TASKS_VIEW)
        self.assertIn("<Archive size={15} strokeWidth={2} />", TASKS_VIEW)
        self.assertIn("key: 'irrelevant', label: irrelevantBtn.label,", TASKS_VIEW)
        self.assertIn("if (btn.action === 'relevant') { onRestoreTask?.(task); return; }", TASKS_VIEW)


if __name__ == '__main__':
    unittest.main()
