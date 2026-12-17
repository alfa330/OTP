# -*- coding: utf-8 -*-
"""Категории заявок в IT (IC-4 заново, шаг 1 — форма; владелец 02.12.2026).

«…добавить моменты касательно выбора РМ и т.д в нижней части где стоят + … добавить выбор
категории сразу сверху и так же что бы эти категории мог корректировать руководитель айти и
суперадмины». Доска ITH — обычный канбан «Задач»; категория и массовость дают приоритет и срок
по ТЗ, они ложатся в обычные поля задачи.

Что защищаем (без базы):
  • it_tickets/workflow.py — справочник: чтение терпит битое, сохранение отказывает понятно;
  • helpdesk.ticket_plan — приоритет и срок считает сервер, обязательные поля категории,
    скриншот вместо текста ошибки, ночной Disaster; без категории или не на ITH — как раньше;
  • helpdesk.record_task_ticket — категория и массовость в журнале, срочность журнала по ТЗ;
  • it_tickets/routes.py — категории правят руководитель IT и суперадмин, отказ — 403/400;
  • tasks/routes.py — план до загрузки файлов, отказ плана — 400, план задаёт приоритет и срок.
"""
import ast
import copy
import json
import logging
import re
import types
import unittest
from datetime import datetime
from pathlib import Path

from it_tickets import helpdesk
from it_tickets import workflow as w

ROOT = Path(__file__).resolve().parents[1]
TASK_ROUTES = ROOT / 'tasks' / 'routes.py'
IT_ROUTES = ROOT / 'it_tickets' / 'routes.py'


class RequestSettingsTests(unittest.TestCase):
    def test_nothing_saved_gives_the_tz_categories(self):
        settings = w.request_settings(None)
        self.assertEqual([t['id'] for t in settings['types']], list(w.DEFAULT_TYPES))
        self.assertEqual(settings['systems'], list(w.DEFAULT_SYSTEMS))
        self.assertEqual(settings['programs'], [])

    def test_broken_rows_are_skipped_on_read(self):
        settings = w.request_settings({'types': [
            'строка', {'id': '', 'name': 'Без кода', 'template': 'other'},
            {'id': 'a', 'name': '  Гарнитура   не  работает ', 'template': 'hardware', 'executor_id': 7},
            {'id': 'a', 'name': 'Повтор кода', 'template': 'other'},
            {'id': 'b', 'name': 'Чужой набор', 'template': 'nope'},
            {'id': 'c', 'name': 'Исполнитель-флаг', 'template': 'other', 'executor_id': True},
            {'id': 'd', 'name': 'Исполнитель-строка', 'template': 'other', 'executor_id': '7'},
        ], 'systems': [' iCore ', 'iCore', '', 'Почта'], 'programs': 'не список'})
        self.assertEqual(settings['types'], [
            {'id': 'a', 'name': 'Гарнитура не работает', 'template': 'hardware', 'executor_id': 7},
            {'id': 'c', 'name': 'Исполнитель-флаг', 'template': 'other'},
            {'id': 'd', 'name': 'Исполнитель-строка', 'template': 'other'},
        ])
        self.assertEqual(settings['systems'], ['iCore', 'Почта'])
        self.assertEqual(settings['programs'], [])

    def test_nothing_usable_falls_back_to_defaults(self):
        self.assertEqual(w.request_settings({'types': [{'id': 'x', 'name': '', 'template': 'other'}]})['types'],
                         w.default_types())


class CleanRequestSettingsTests(unittest.TestCase):
    def _clean(self, types_, executors=(5,), **extra):
        return w.clean_request_settings(dict({'types': types_}, **extra), executors)

    def test_refusals_are_plain_russian(self):
        cases = [
            ({'types': 'нет'}, 'хотя бы одна'),
            ({'types': []}, 'хотя бы одна'),
            ({'types': [{'name': 'x', 'template': 'other'}] * 101}, 'не больше 100'),
            ({'types': [{'name': '   ', 'template': 'other'}]}, 'Укажите название категории №1'),
            ({'types': [{'name': 'я' * 161, 'template': 'other'}]}, 'длиннее 160'),
            ({'types': [{'name': 'Другое', 'template': 'other'}, {'name': 'другое ', 'template': 'other'}]}, 'уже есть'),
            ({'types': [{'name': 'Принтер', 'template': 'printer'}]}, 'набор полей'),
            ({'types': [{'name': 'Принтер', 'template': 'hardware', 'executor_id': 9}]}, 'не из исполнителей'),
            ({'types': [{'name': 'Принтер', 'template': 'hardware', 'executor_id': 'кто-то'}]}, 'исполнителя'),
            ({'types': ['строка']}, 'Проверьте категории'),
        ]
        for payload, message in cases:
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, message):
                    w.clean_request_settings(payload, (5,))

    def test_codes_stay_and_missing_or_repeated_are_made(self):
        clean = self._clean([
            {'id': 'hardware', 'name': ' Не  работает оборудование ', 'template': 'hardware', 'executor_id': '5'},
            {'id': '', 'name': 'Гарнитура', 'template': 'hardware', 'executor_id': ''},
            {'id': 'hardware', 'name': 'Повтор кода', 'template': 'other'},
        ])
        self.assertEqual(clean['types'], [
            {'id': 'hardware', 'name': 'Не работает оборудование', 'template': 'hardware', 'executor_id': 5},
            {'id': 'hardware-2', 'name': 'Гарнитура', 'template': 'hardware'},
            {'id': 'other-3', 'name': 'Повтор кода', 'template': 'other'},
        ])

    def test_directories_are_trimmed_and_deduplicated(self):
        clean = self._clean([{'name': 'Другое', 'template': 'other'}],
                            systems=[' iCore', 'iCore ', '', 'Битрикс'], programs=['MicroSIP'] * 3)
        self.assertEqual(clean['systems'], ['iCore', 'Битрикс'])
        self.assertEqual(clean['programs'], ['MicroSIP'])
        self.assertEqual(self._clean([{'name': 'Другое', 'template': 'other'}])['systems'], list(w.DEFAULT_SYSTEMS))


class _PlanDb:
    def __init__(self, code='ITH', types_=None, night_ok=False):
        self.code = code
        self.types = types_
        self.night_ok = night_ok
        self.night_checks = 0

    def get_task_project_code(self, project_id):
        return self.code

    def get_it_ticket_request_settings(self):
        return w.request_settings({'types': self.types} if self.types else None), 3

    def it_ticket_night_disaster_allowed(self, user_id, role):
        self.night_checks += 1
        return self.night_ok


DAY = datetime(2026, 12, 2, 10, 0)
NIGHT = datetime(2026, 12, 2, 23, 30)
HARDWARE = {'equipment': 'Гарнитура', 'inventory': 'INV-1', 'workplace': 'РМ 14 ОП', 'symptom': 'Нет звука',
            'can_move': 'Да'}


def _plan(db, meta, *, files=(), now=DAY, role='operator'):
    raw = meta if isinstance(meta, str) or meta is None else json.dumps(meta, ensure_ascii=False)
    return helpdesk.ticket_plan(db, raw_meta=raw, project_id='4', files=list(files), requester_id=7,
                                requester_role=role, now=now)


class TicketPlanTests(unittest.TestCase):
    def test_without_category_or_off_the_board_nothing_changes(self):
        db = _PlanDb()
        for meta in (None, 'не json', '[]', {}, {'kind': ''}, {'kind': '  '}, {'profile': 'op', 'fields': {}}):
            with self.subTest(meta=meta):
                self.assertIsNone(_plan(db, meta))
        self.assertIsNone(_plan(_PlanDb(code='BE'), {'kind': 'hardware', 'impact': 'Только я', 'details': HARDWARE}))
        self.assertIsNone(_plan(_PlanDb(code=None), {'kind': 'hardware', 'impact': 'Только я', 'details': HARDWARE}))

    def test_priority_and_due_come_from_the_tz(self):
        plan = _plan(_PlanDb(), {'kind': 'hardware', 'impact': 'Только я', 'details': HARDWARE})
        self.assertEqual(plan['level'], 'Medium')
        self.assertEqual(plan['priority'], 'normal')
        # Medium — 12 рабочих часов в окне 9–21: с 10:00 — завтра в 10:00.
        self.assertEqual(plan['due_at'], datetime(2026, 12, 3, 10, 0))
        self.assertEqual(plan['kind']['id'], 'hardware')
        self.assertEqual(plan['values']['inventory'], 'INV-1')
        whole = _plan(_PlanDb(), {'kind': 'hardware', 'impact': 'Весь отдел или линия', 'details': HARDWARE})
        self.assertEqual((whole['level'], whole['priority']), ('High', 'urgent'))
        self.assertEqual(whole['due_at'], datetime(2026, 12, 2, 18, 0), 'High — 8 часов подряд')
        # Сроки SLA (ТЗ §4) — от создания: реакция, восстановление (только High/Disaster), решение.
        self.assertEqual(whole['sla'], {'level': 'High', 'opened_at': DAY, 'response_due': datetime(2026, 12, 2, 10, 15),
                                        'restore_due': datetime(2026, 12, 2, 12, 0), 'solve_due': datetime(2026, 12, 2, 18, 0)})
        self.assertEqual(plan['sla']['restore_due'], None, 'у Medium восстановления нет')
        self.assertEqual(plan['sla']['response_due'], datetime(2026, 12, 2, 11, 0))

    def test_category_from_the_settings_uses_its_field_set(self):
        db = _PlanDb(types_=[{'id': 'headset', 'name': 'Гарнитура', 'template': 'hardware'}])
        self.assertEqual(_plan(db, {'kind': 'headset', 'impact': 'Только я', 'details': HARDWARE})['level'], 'Medium')
        with self.assertRaisesRegex(ValueError, 'категории больше нет'):
            _plan(db, {'kind': 'hardware', 'impact': 'Только я', 'details': HARDWARE})

    def test_required_fields_and_impact(self):
        with self.assertRaisesRegex(ValueError, 'Инвентарный номер'):
            _plan(_PlanDb(), {'kind': 'hardware', 'impact': 'Только я', 'details': dict(HARDWARE, inventory=' ')})
        with self.assertRaisesRegex(ValueError, 'Масштаб'):
            _plan(_PlanDb(), {'kind': 'hardware', 'impact': 'Половина', 'details': HARDWARE})
        # «Масштаб» по желанию (владелец 11.12): без ответа — приоритет по категории.
        for meta in ({'kind': 'hardware', 'details': HARDWARE}, {'kind': 'hardware', 'impact': '', 'details': HARDWARE},
                     {'kind': 'hardware', 'impact': None, 'details': HARDWARE}):
            with self.subTest(meta=meta):
                plan = _plan(_PlanDb(), meta)
                self.assertEqual((plan['level'], plan['priority'], plan['impact']), ('Medium', 'normal', ''))
        with self.assertRaisesRegex(ValueError, 'Что не работает'):
            _plan(_PlanDb(), {'kind': 'hardware', 'impact': 'Только я', 'details': 'не словарь'})

    def test_screenshot_replaces_the_error_text(self):
        software = {'program': 'MicroSIP', 'symptom': 'Ошибка', 'scale': 'У одного', 'first_at': '2026-12-02T09:30'}
        meta = {'kind': 'software', 'impact': 'Только я', 'details': software}
        with self.assertRaisesRegex(ValueError, 'скриншот'):
            _plan(_PlanDb(), meta, files=[types.SimpleNamespace(mimetype='application/pdf')])
        self.assertEqual(_plan(_PlanDb(), meta, files=[types.SimpleNamespace(mimetype='image/png')])['level'], 'Medium')

    def test_night_disaster_only_from_the_shift_lead(self):
        office = {'kind': 'other', 'impact': 'Весь офис', 'details': {}}
        db = _PlanDb(night_ok=False)
        with self.assertRaisesRegex(ValueError, 'Ночью Disaster'):
            _plan(db, office, now=NIGHT)
        self.assertEqual(_plan(_PlanDb(night_ok=True), office, now=NIGHT)['level'], 'Disaster')
        day_db = _PlanDb(night_ok=False)
        self.assertEqual(_plan(day_db, office)['priority'], 'critical')
        self.assertEqual(day_db.night_checks, 0, 'днём старшего не спрашиваем')


class _JournalDb:
    def __init__(self):
        self.calls = []

    def record_it_ticket(self, **kwargs):
        self.calls.append(kwargs)
        return {'id': 1}


class JournalTests(unittest.TestCase):
    def _record(self, plan):
        db = _JournalDb()
        meta = json.dumps({'profile': 'op', 'category': 'Телефония', 'subcategory': 'Нет звука',
                           'priority': 'critical', 'fields': {'Рабочее место': 'РМ 3'}}, ensure_ascii=False)
        helpdesk.record_task_ticket(db, raw_meta=meta, created={'id': 9, 'key': 'ITH-9'}, subject='Нет звука',
                                    description='Текст', requester_id=7, requester_name='Тест', plan=plan)
        return db.calls[0]

    def test_category_impact_and_tz_priority_go_to_the_journal(self):
        plan = _plan(_PlanDb(), {'kind': 'hardware', 'impact': 'Только я', 'details': HARDWARE})
        row = self._record(plan)
        self.assertEqual(row['priority'], 'medium', 'срочность журнала — по ТЗ, не от ИИ')
        self.assertEqual(row['fields']['Категория'], 'Не работает оборудование')
        self.assertEqual(row['fields']['Сколько людей не может работать'], 'Только я')
        self.assertEqual(row['fields']['inventory'], 'INV-1')
        self.assertEqual(row['fields']['Рабочее место'], 'РМ 3', 'поля ИИ остаются')

    def test_without_impact_the_journal_has_no_impact_line(self):
        row = self._record(_plan(_PlanDb(), {'kind': 'hardware', 'impact': '', 'details': HARDWARE}))
        self.assertEqual(row['fields']['Категория'], 'Не работает оборудование')
        self.assertNotIn('Сколько людей не может работать', row['fields'])
        self.assertEqual(row['priority'], 'medium')

    def test_without_plan_the_journal_is_as_before(self):
        row = self._record(None)
        self.assertEqual(row['priority'], 'critical')
        self.assertNotIn('Категория', row['fields'])


def _nested_function(path, builder_name, function_name):
    module = ast.parse(path.read_text(encoding='utf-8-sig'))
    builder = next(node for node in module.body
                   if isinstance(node, ast.FunctionDef) and node.name == builder_name)
    return next(node for node in ast.walk(builder)
                if isinstance(node, ast.FunctionDef) and node.name == function_name)


def _load(path, builder, name, namespace):
    node = copy.deepcopy(_nested_function(path, builder, name))
    node.decorator_list = []
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), 'exec'), namespace)
    return namespace[name]


class _HeadDb:
    def __init__(self, head=False, fail=False):
        self.head, self.fail, self.calls = head, fail, 0

    def is_it_department_head(self, user_id):
        self.calls += 1
        if self.fail:
            raise RuntimeError('boom')
        return self.head


class EditRightsTests(unittest.TestCase):
    def _editable(self, db):
        return _load(IT_ROUTES, 'build_it_tickets_blueprint', '_it_ticket_request_types_editable',
                     {'db': db, 'logging': logging})

    def test_superadmin_and_it_head_only(self):
        db = _HeadDb(head=False)
        self.assertTrue(self._editable(db)(7, 'super_admin'))
        self.assertEqual(db.calls, 0)
        self.assertFalse(self._editable(db)(7, 'admin'), 'админ не IT — не правит')
        self.assertFalse(self._editable(db)(7, 'sv'))
        self.assertTrue(self._editable(_HeadDb(head=True))(7, 'admin'))
        with self.assertLogs(level=logging.WARNING):
            self.assertFalse(self._editable(_HeadDb(fail=True))(7, 'admin'))

    def _update(self, *, editable, error=None, body=None):
        saved = []

        class Db:
            def set_it_ticket_request_settings(self, payload, revision, updated_by):
                if error:
                    raise error
                saved.append((payload, revision, updated_by))

        namespace = {
            'db': Db(), 'logging': logging,
            'request': types.SimpleNamespace(get_json=lambda silent=True: body),
            'jsonify': lambda payload: payload,
            '_it_ticket_authorize': lambda **kwargs: (7, None, 'admin', None),
            '_it_ticket_request_types_editable': lambda requester_id, role: editable,
            '_it_ticket_request_payload': lambda requester_id, role: {'request_revision': 2},
        }
        handler = _load(IT_ROUTES, 'build_it_tickets_blueprint', 'it_ticket_request_types_update', namespace)
        return handler(), saved

    def test_update_refuses_without_rights(self):
        (payload, code), saved = self._update(editable=False, body={'types': [], 'revision': 1})
        self.assertEqual(code, 403)
        self.assertEqual(saved, [])

    def test_update_saves_with_revision_and_author(self):
        (payload, code), saved = self._update(editable=True, body={'types': [1], 'revision': 1})
        self.assertEqual(code, 200)
        self.assertEqual(payload['request_revision'], 2)
        self.assertEqual(saved, [({'types': [1], 'revision': 1}, 1, 7)])

    def test_update_refusal_is_400_with_its_text(self):
        (payload, code), _saved = self._update(editable=True, body={}, error=ValueError('Категории уже изменили'))
        self.assertEqual((code, payload['error']), (400, 'Категории уже изменили'))

    def test_board_pass_is_not_needed_for_editing(self):
        node = _nested_function(IT_ROUTES, 'build_it_tickets_blueprint', 'it_ticket_request_types_update')
        calls = [ast.unparse(call) for call in ast.walk(node)
                 if isinstance(call, ast.Call) and ast.unparse(call.func) == '_it_ticket_authorize']
        self.assertEqual(calls, ['_it_ticket_authorize()'])


class TaskRouteTests(unittest.TestCase):
    """План заявки — до загрузки файлов; отказ — 400; план задаёт приоритет и срок задачи."""

    def setUp(self):
        self.handler = _nested_function(TASK_ROUTES, 'build_tasks_blueprint', 'handle_tasks')

    def _call(self, dotted):
        for node in ast.walk(self.handler):
            if isinstance(node, ast.Call) and ast.unparse(node.func) == dotted:
                return node
        self.fail(f'нет вызова {dotted}')

    def test_plan_before_upload_and_refusal_is_400(self):
        plan = self._call('it_ticket_helpdesk.ticket_plan')
        upload = self._call('_upload_task_attachments_to_gcs')
        self.assertLess(plan.lineno, upload.lineno, 'отказ плана не оставляет файлов в хранилище')
        guard = max((node for node in ast.walk(self.handler)
                     if isinstance(node, ast.Try) and plan in ast.walk(node)), key=lambda node: node.lineno)
        handler = guard.handlers[0]
        self.assertEqual(ast.unparse(handler.type), 'ValueError')
        self.assertIn('400', ast.unparse(handler))

    def test_plan_sets_priority_due_and_goes_to_the_journal(self):
        source = ast.unparse(self.handler)
        self.assertIn("priority = ticket_plan['priority']", source)
        self.assertIn("due_at_raw = ticket_plan['due_at']", source)
        record = self._call('it_ticket_helpdesk.record_task_ticket')
        self.assertIn('plan=ticket_plan', ast.unparse(record))
        self.assertIn("response_payload['helpdesk_priority'] = ticket_plan['level']", source)

    def test_plan_level_is_stored_on_the_task(self):
        # Владелец 03.12.2026: «уровни опасности тоже отображались» — уровень ТЗ в задаче.
        create = self._call('db.create_task')
        keywords = {kw.arg: ast.unparse(kw.value) for kw in create.keywords}
        self.assertEqual(keywords['it_level'], "ticket_plan['level'] if ticket_plan else None")


TASKS_DB = ROOT / 'db' / 'tasks.py'


def _method(source, name):
    module = ast.parse(source)
    mixin = next(node for node in module.body if isinstance(node, ast.ClassDef) and node.name == 'TasksMixin')
    return next(node for node in mixin.body if isinstance(node, ast.FunctionDef) and node.name == name)


def _top_level_items(text):
    """Столбцы SELECT по запятым верхнего уровня (скобки CASE/подзапросов не режем)."""
    items, depth, start = [], 0, 0
    for index, char in enumerate(text):
        if char == '(':
            depth += 1
        elif char == ')':
            depth -= 1
        elif char == ',' and depth == 0:
            items.append(text[start:index].strip())
            start = index + 1
    items.append(text[start:].strip())
    return items


class TaskLevelStorageTests(unittest.TestCase):
    """Уровень ТЗ (tasks.it_level): пишется при создании, отдаётся списком, правка его ведёт."""

    @classmethod
    def setUpClass(cls):
        cls.source = TASKS_DB.read_text(encoding='utf-8-sig')

    def _segment(self, name):
        return ast.get_source_segment(self.source, _method(self.source, name))

    def test_create_writes_only_known_levels(self):
        create = self._segment('create_task')
        self.assertIn('it_level=None', create)
        self.assertIn('it_level_norm = it_level if it_level in self.TASK_IT_LEVELS else None', create)
        insert = create[create.index('INSERT INTO tasks ('):create.index('RETURNING id, created_at, updated_at')]
        columns = _top_level_items(insert[insert.index('(') + 1:insert.index(')')])
        values = insert[insert.index('VALUES (') + len('VALUES ('):insert.rindex(')')]
        self.assertEqual(columns[-1], 'it_level')
        self.assertEqual(len(columns), len(_top_level_items(values)), 'столбцов и значений поровну')
        params = create[create.index('RETURNING id, created_at, updated_at'):]
        params = params[params.index('""", (') + len('""", ('):params.index('))')]
        self.assertEqual(_top_level_items(params)[-1], 'it_level_norm')
        self.assertIn('"it_level": it_level_norm', create)

    def test_list_returns_the_level_from_its_own_column(self):
        listing = self._segment('get_tasks_for_requester')
        select = listing[listing.index('task_query = f"""'):]
        select = select[select.index('SELECT') + len('SELECT'):select.index('FROM tasks t')]
        columns = _top_level_items(select)
        self.assertIn('"it_level": row[{}]'.format(columns.index('t.it_level')), listing)
        # SLA заявки (ТЗ §4) — следом, из LEFT JOIN it_ticket_sla; номер каждого поля — его столбец.
        self.assertIn('LEFT JOIN it_ticket_sla sla ON sla.task_id = t.id', listing)
        # И последняя смена уровня (ТЗ §8: категория с историей изменений; ТЗ §9: комментарий IT).
        for field in ('level', 'opened_at', 'response_due', 'restore_due', 'solve_due', 'taken_at', 'restored_at',
                      'resolved_at', 'paused_at', 'pause_reason', 'pause_comment', 'paused_minutes',
                      'level_from', 'level_changed_at', 'level_note'):
            index = columns.index('sla.' + field)
            self.assertTrue(re.search(r'"%s": [^\n]*row\[%d\]' % (field, index), listing), (field, index))
        # Новые поля — в конце, прежние номера не сдвигаются: за SLA с историей уровня —
        # вид и владелец доски задачи (личная доска, IC-8).
        self.assertEqual(columns[columns.index('sla.level_note') + 1], 'project.board_type')
        self.assertIn('"board_type": row[{}]'.format(columns.index('project.board_type')), listing)
        self.assertIn('"owner_user_id": row[{}]'.format(columns.index('project.owner_user_id')), listing)
        # За доской — отметка «Неактуальна» (17.12.2026), она и замыкает список.
        self.assertEqual(columns[columns.index('project.owner_user_id') + 1:],
                         ['t.irrelevant_at', 't.irrelevant_by', 'irrelevant_user.name', 't.irrelevant_comment'],
                         'новые поля — в конце, прежние номера не сдвигаются')

    def test_sla_follows_every_status_path(self):
        # SLA заявки (ТЗ §4) живёт в той же транзакции, что задача: создание, смена статуса,
        # перенос суперадмином, смена уровня правкой. Триггеров на tasks нет намеренно.
        create = self._segment('create_task')
        self.assertIn('it_sla=None', create)
        self.assertIn('if it_level_norm and it_sla:', create)
        self.assertIn('it_sla_rules.insert_tx(cursor, task_id, it_sla)', create)
        status = self._segment('update_task_status')
        hook = status.index('it_sla_rules.on_status_tx(cursor, task_id, target_status, action_norm, requester_id)')
        self.assertLess(status.index('INSERT INTO task_status_history'), hook)
        fired = self._segment('move_fired_employee_task')
        self.assertIn("it_sla_rules.on_status_tx(cursor, task_id, target_status, 'moved', requester_id)", fired)
        edit = self._segment('edit_task')
        self.assertIn('if it_level_new and priority_new != current_priority:', edit)
        self.assertIn('it_sla_rules.relevel_tx(cursor, task_id, it_level_new, requester_id)', edit)
        schema = (ROOT / 'db' / 'schema.py').read_text(encoding='utf-8-sig')
        self.assertNotIn('ON tasks FOR EACH ROW EXECUTE FUNCTION it_', schema)
        self.assertLess(schema.index('CREATE TABLE IF NOT EXISTS tasks ('),
                        schema.index('CREATE TABLE IF NOT EXISTS it_ticket_sla ('),
                        'таблица SLA ссылается на tasks — заводится после неё (пустая база)')

    def test_edit_moves_the_level_with_the_priority(self):
        edit = self._segment('edit_task')
        self.assertIn('{it_level_sql}', edit)
        self.assertIn('RETURNING updated_at, it_level', edit)
        self.assertIn('"it_level": it_level_new', edit)
        self.assertIn('self.TASK_IT_LEVEL_FOR_PRIORITY_SQL[priority_new]', edit)
        self.assertIn('if priority_new != current_priority and priority_new in self.TASK_IT_LEVEL_FOR_PRIORITY_SQL', edit)


if __name__ == '__main__':
    unittest.main()
