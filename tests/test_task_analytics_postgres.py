"""Задачи сотрудников у руководителя, переносы срока и «Аналитика» (IC-8; владелец 14.12.2026:
«да делай» — открыть руководителю задачи его людей на чужих досках только для просмотра,
аналитика отдельной вкладкой, причина обязательна при переносе срока) — на настоящей схеме.

Отдельная пустая база на локальном Postgres (TASK_PROJECTS_TEST_PORT; без него тест пропускается):
- руководитель (глава отдела сотрудника и «Руководитель» из его карточки) видит задачи сотрудника
  на чужой доске — где тот постановщик, поручитель или исполнитель, — но не всю доску и не задачи,
  где сотрудник только наблюдатель; коллега сотрудника и глава другого отдела — не видят;
- руководитель только смотрит: действовать нельзя и админу раздела; карточка приходит с флагом
  «только просмотр»; в переключателе чужая доска — уровнем 'subordinates', без состава и постановки;
- список по набору id (за числом «Аналитики») не отдаёт невидимого;
- срок: первый срок записывается при постановке и когда срок дали впервые; перенос позже и
  снятие — только с причиной, раньше — без; каждая смена — строка журнала и пункт «Истории»;
- «Аналитика»: охват — как у списка, режимы по иерархии, переносы считаются, Excel собирается.
"""
import json
import os
import subprocess
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PORT = os.environ.get('TASK_PROJECTS_TEST_PORT')

SCENARIO = r'''
import json, time
from datetime import datetime, timedelta
time.tzset = getattr(time, 'tzset', lambda: None)
import database
import task_analytics_export
from openpyxl import load_workbook
db = database.db

def sql(query, params=(), fetch=None):
    with db._get_cursor() as cur:
        cur.execute(query, params)
        if fetch == 'one':
            return cur.fetchone()
        if fetch == 'all':
            return cur.fetchall()

dept = {}
for code in ('sbone', 'sbtwo'):
    dept[code] = sql("INSERT INTO departments (code, slug, name) VALUES (%s, %s, %s) RETURNING id",
                     (code, code, code.upper()), 'one')[0]
U, ROLE = {}, {}
for login, role, d in (('root', 'super_admin', None), ('head', 'sv', 'sbone'), ('emp', 'sv', 'sbone'),
                       ('colleague', 'sv', 'sbone'), ('boss', 'sv', 'sbtwo'), ('other_head', 'sv', 'sbtwo'),
                       ('outsider', 'sv', 'sbtwo'), ('outsider2', 'sv', 'sbtwo'), ('emp2', 'sv', None),
                       ('admin_boss', 'admin', None)):
    U[login] = sql("""INSERT INTO users (name, role, login, password_hash, department_id, is_active, status)
                      VALUES (%s, %s, %s, 'x', %s, TRUE, 'working') RETURNING id""",
                   (login.title(), role, login, dept.get(d)), 'one')[0]
    ROLE[login] = role
sql("UPDATE departments SET head_user_id = %s WHERE id = %s", (U['head'], dept['sbone']))
sql("UPDATE departments SET head_user_id = %s WHERE id = %s", (U['other_head'], dept['sbtwo']))
# «Руководитель» из карточки: у сотрудника — человек другого отдела; у emp2 — админ раздела.
sql("UPDATE users SET supervisor_id = %s WHERE id = %s", (U['boss'], U['emp']))
sql("UPDATE users SET supervisor_id = %s WHERE id = %s", (U['admin_boss'], U['emp2']))

def attempt(fn):
    try:
        return fn()
    except (PermissionError, LookupError, ValueError) as error:
        return type(error).__name__ + ':' + str(error)

# Чужая доска: отдел sbtwo, в составе — люди sbtwo, сотрудник emp и emp2; глава sbone не в составе.
board = db.create_task_project(
    U['root'], 'super_admin', 'SBX', 'Чужая доска', department_id=dept['sbtwo'],
    members=[{'user_id': U[login], 'access_level': 'member', 'is_executor': True}
             for login in ('outsider', 'outsider2', 'emp', 'emp2')])['id']

def create(login, subject, assignees, watchers=None, requested_by=None, due_at=None):
    return db.create_task(subject, None, 'task', None, U[login], assignee_ids=[U[a] for a in assignees],
                          project_id=board, watcher_ids=[U[w] for w in (watchers or [])],
                          requested_by_id=U[requested_by] if requested_by else None,
                          requester_role=ROLE[login], due_at=due_at)['id']

T = {
    'to_emp': create('outsider', 'Сотруднику', ['emp']),
    'between_others': create('outsider', 'Между чужими', ['outsider2']),
    'emp_watches': create('outsider', 'Сотрудник наблюдает', ['outsider2'], watchers=['emp']),
    'by_emp': create('emp', 'От сотрудника', ['outsider']),
    'emp_requested': create('outsider', 'По просьбе сотрудника', ['outsider2'], requested_by='emp'),
    'to_emp2': create('outsider', 'Сотруднику админа', ['emp2']),
}
name_of = {task_id: key for key, task_id in T.items()}

def visible(login, **extra):
    data = db.get_tasks_for_requester(U[login], ROLE[login], include_summary=False, **extra)
    return sorted(name_of[t['id']] for t in data['tasks'] if t['id'] in name_of)

result = {}
result['list'] = {login: visible(login) for login in
                  ('head', 'boss', 'colleague', 'other_head', 'admin_boss', 'emp')}
result['board_filter'] = visible('head', project_id=board)
result['ids_filter'] = visible('head', task_ids=[T['to_emp'], T['between_others']])

def reads(login, key):
    task_id = T[key]
    with db._get_cursor() as cur:
        cur.execute("SELECT created_by, requested_by_id FROM tasks WHERE id = %s", (task_id,))
        created_by, requested_by = cur.fetchone()
        scope = db._task_assignee_scope_tx(cur, task_id)
        return (db._task_visible_for_requester(ROLE[login], U[login], created_by, scope, requested_by)
                or db._task_observable_tx(cur, ROLE[login], U[login], task_id, created_by))

def acts(login, key):
    task_id = T[key]
    with db._get_cursor() as cur:
        cur.execute("SELECT created_by, requested_by_id FROM tasks WHERE id = %s", (task_id,))
        created_by, requested_by = cur.fetchone()
        scope = db._task_assignee_scope_tx(cur, task_id)
        return db._task_actor_tx(cur, ROLE[login], U[login], task_id, created_by, scope, requested_by)

result['card'] = {f'{login}:{key}': reads(login, key) for login, key in (
    ('head', 'to_emp'), ('head', 'between_others'), ('head', 'emp_watches'), ('head', 'emp_requested'),
    ('boss', 'by_emp'), ('colleague', 'to_emp'), ('admin_boss', 'to_emp2'), ('admin_boss', 'to_emp'))}
result['acts'] = {f'{login}:{key}': acts(login, key) for login, key in (
    ('head', 'to_emp'), ('boss', 'to_emp'), ('admin_boss', 'to_emp2'), ('other_head', 'to_emp'),
    ('emp', 'to_emp'))}

def observer(login, key):
    data = db.get_tasks_for_requester(U[login], ROLE[login], task_id=T[key], include_summary=False)
    return data['tasks'][0]['viewer_is_observer']
result['observer'] = {f'{login}:{key}': observer(login, key) for login, key in (
    ('head', 'to_emp'), ('admin_boss', 'to_emp2'), ('emp', 'to_emp'))}
result['head_moves_card'] = attempt(lambda: db.update_task_board_state(
    T['to_emp'], U['head'], 'sv', is_backlog=True))
result['admin_moves_card'] = attempt(lambda: db.update_task_board_state(
    T['to_emp2'], U['admin_boss'], 'admin', is_backlog=True))

def switcher(login):
    entry = next((p for p in db.get_task_projects(U[login], ROLE[login])['projects'] if p['id'] == board), None)
    return None if entry is None else [entry['access'], entry['can_create'], entry['can_manage_members'],
                                       len(entry['members']), entry['task_count']]
result['switcher'] = {login: switcher(login) for login in ('head', 'boss', 'colleague', 'outsider')}
result['head_can_join'] = any(b['id'] == board for b in db.get_task_projects(U['head'], 'sv')['joinable'])

# ── Сроки ─────────────────────────────────────────────────────────────────
base = datetime(2026, 12, 20, 18, 0)
due_task = create('outsider', 'Со сроком', ['outsider2'], due_at=base.isoformat())
def initial(task_id):
    return sql("SELECT initial_due_at FROM tasks WHERE id = %s", (task_id,), 'one')[0]
def due_rows(task_id):
    return [[str(r[0])[:16] if r[0] else None, str(r[1])[:16] if r[1] else None, r[2]]
            for r in sql("SELECT old_due_at, new_due_at, reason FROM task_due_changes WHERE task_id = %s ORDER BY id",
                         (task_id,), 'all')]
result['initial_at_create'] = str(initial(due_task))[:16]
result['later_without_reason'] = attempt(lambda: db.edit_task(
    due_task, U['outsider'], 'sv', due_at=(base + timedelta(days=2)).isoformat()))
result['later_with_reason'] = attempt(lambda: bool(db.edit_task(
    due_task, U['outsider'], 'sv', due_at=(base + timedelta(days=2)).isoformat(), due_reason='  ждём   доступ ')))
result['earlier_without_reason'] = attempt(lambda: bool(db.edit_task(
    due_task, U['outsider'], 'sv', due_at=(base + timedelta(days=1)).isoformat())))
result['same_minute'] = attempt(lambda: bool(db.update_task_board_state(
    due_task, U['outsider'], 'sv', due_at=(base + timedelta(days=1, seconds=30)).isoformat())))
result['clear_without_reason'] = attempt(lambda: db.update_task_board_state(due_task, U['outsider'], 'sv', due_at=None))
result['clear_with_reason'] = attempt(lambda: bool(db.update_task_board_state(
    due_task, U['outsider'], 'sv', due_at=None, due_reason='срок снят на планёрке')))
result['due_rows'] = due_rows(due_task)
result['initial_after_moves'] = str(initial(due_task))[:16]
history = db.get_tasks_for_requester(U['outsider'], 'sv', task_id=due_task, include_summary=False)['tasks'][0]['history']
result['history'] = [[item['status_code'], item.get('comment'), (item.get('new_due_at') or '')[:16]] for item in history]

no_due = create('outsider', 'Без срока', ['outsider2'])
result['initial_without_due'] = initial(no_due)
result['first_due_no_reason'] = attempt(lambda: bool(db.edit_task(
    no_due, U['outsider'], 'sv', due_at=base.isoformat())))
result['initial_after_first_due'] = str(initial(no_due))[:16]

# ── «Аналитика» ───────────────────────────────────────────────────────────
def report(login, **query):
    return db.get_task_analytics(U[login], ROLE[login], query)
def ids_of(rep, key='total'):
    metric = next(m for m in rep['metrics'] if m['key'] == key)
    return sorted(name_of.get(i, 'other') for i in metric.get('ids') or [])
head_all = report('head')
result['analytics_head_default'] = head_all['mode']
result['analytics_head_all'] = ids_of(head_all)
result['analytics_head_modes'] = [m['value'] for m in head_all['modes']]
# Разбивки и выбор сотрудника — только зоны главы (ТЗ §03–04): исполнители чужих отделов строками не идут.
result['analytics_head_people_rows'] = sorted(row['name'] for row in head_all['groups']['people'])
result['analytics_head_department_rows'] = sorted(row['name'] for row in head_all['groups']['departments'])
result['analytics_head_people_options'] = sorted(o['label'] for o in head_all['options']['people'])
boss_rep = report('boss')
result['analytics_boss_default'] = boss_rep['mode']
result['analytics_boss_people_rows'] = sorted(row['name'] for row in boss_rep['groups']['people'])
colleague_rep = report('colleague')
result['analytics_colleague_default'] = colleague_rep['mode']
result['analytics_colleague_groups'] = [colleague_rep['groups']['people'], colleague_rep['groups']['departments'],
                                        colleague_rep['options']['people'], colleague_rep['options']['departments']]
root_rep = report('root')
result['analytics_root'] = [root_rep['mode'], root_rep['mode_label'],
                            sorted(set(ids_of(root_rep)) - {'other'}),
                            sorted(row['name'] for row in root_rep['groups']['people'])]
result['analytics_head_subordinates'] = ids_of(report('head', mode='subordinates'))
result['analytics_head_sub_authors'] = ids_of(report('head', mode='subordinates', sub_role='author'))
result['analytics_head_department'] = ids_of(report('head', mode='department'))
result['analytics_head_directions'] = {row['id']: row['total'] for row in
                                       report('head', mode='department')['groups']['directions']}
result['analytics_boss_modes'] = [m['value'] for m in report('boss')['modes']]
result['analytics_colleague_modes'] = [m['value'] for m in report('colleague')['modes']]
result['analytics_colleague_cannot_force'] = report('colleague', mode='department')['mode']
outsider_rep = report('outsider', mode='author', date_from='2026-12-01', date_to='2026-12-31', basis='created')
postponed = next(m for m in outsider_rep['metrics'] if m['key'] == 'postponements')
result['analytics_postponements'] = postponed['value']
result['analytics_board_filter'] = ids_of(report('head', project_ids=str(board)))
book = load_workbook(task_analytics_export.build_workbook(db.get_task_analytics(
    U['outsider'], 'sv', {'mode': 'author'}, include_tasks=True)))
result['export_sheets'] = book.sheetnames
result['export_moves'] = [book['Переносы срока'].cell(row=row, column=5).value for row in (2, 3, 4)]
print('RESULT ' + json.dumps(result, ensure_ascii=False, default=str))
'''


@unittest.skipUnless(PORT, 'TASK_PROJECTS_TEST_PORT — порт одноразового локального Postgres')
class SubordinateTasksDueChangesAnalyticsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg2

        name = 'otp_task_analytics_' + uuid.uuid4().hex[:10]
        admin = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres')
        admin.autocommit = True
        admin.cursor().execute('CREATE DATABASE ' + name)
        try:
            env = dict(
                os.environ, POSTGRES_HOST='127.0.0.1', POSTGRES_PORT=PORT, POSTGRES_DB=name,
                POSTGRES_USER='postgres', POSTGRES_PASSWORD='', POSTGRES_POOL_MIN_CONN='1',
                POSTGRES_POOL_MAX_CONN='4', RAG_TRACE_REQUIRED='false', PYTHONUTF8='1',
            )
            run = subprocess.run(
                [sys.executable, '-X', 'utf8', '-c', SCENARIO], cwd=ROOT, env=env, capture_output=True,
                text=True, encoding='utf-8', errors='replace', timeout=600,
            )
        finally:
            admin.cursor().execute('DROP DATABASE IF EXISTS %s WITH (FORCE)' % name)
            admin.close()
        lines = [line for line in run.stdout.splitlines() if line.startswith('RESULT ')]
        if run.returncode != 0 or not lines:
            raise AssertionError((run.stdout[-2000:], run.stderr[-4000:]))
        cls.result = json.loads(lines[-1][len('RESULT '):])

    def test_managers_see_their_peoples_tasks_on_a_foreign_board(self):
        self.assertEqual(self.result['list'], {
            # Глава отдела сотрудника: задачи, где сотрудник исполнитель, постановщик или поручитель.
            'head': ['by_emp', 'emp_requested', 'to_emp'],
            # «Руководитель» из карточки — так же, хотя он из другого отдела.
            'boss': ['by_emp', 'emp_requested', 'to_emp'],
            # Коллега сотрудника — ничего: доска ему не открыта.
            'colleague': [],
            # Глава отдела доски видит её всю — как и раньше.
            'other_head': ['between_others', 'by_emp', 'emp_requested', 'emp_watches', 'to_emp', 'to_emp2'],
            # Админ раздела — задачи своего человека, не всю доску.
            'admin_boss': ['to_emp2'],
            # Сам сотрудник — исполнитель доски — видит её всю.
            'emp': ['between_others', 'by_emp', 'emp_requested', 'emp_watches', 'to_emp', 'to_emp2'],
        })
        self.assertEqual(self.result['board_filter'], ['by_emp', 'emp_requested', 'to_emp'])
        # Список по набору id не отдаёт невидимого, даже если id прислали.
        self.assertEqual(self.result['ids_filter'], ['to_emp'])

    def test_watching_does_not_open_the_task_to_the_watchers_manager(self):
        card = self.result['card']
        self.assertTrue(card['head:to_emp'])
        self.assertTrue(card['head:emp_requested'])
        self.assertTrue(card['boss:by_emp'])
        self.assertFalse(card['head:between_others'])
        self.assertFalse(card['head:emp_watches'])
        self.assertFalse(card['colleague:to_emp'])
        self.assertTrue(card['admin_boss:to_emp2'])
        self.assertFalse(card['admin_boss:to_emp'])

    def test_managers_only_look(self):
        acts = self.result['acts']
        self.assertEqual([acts['head:to_emp'], acts['boss:to_emp'], acts['admin_boss:to_emp2']], [False, False, False])
        self.assertTrue(acts['emp:to_emp'])
        self.assertEqual(self.result['observer'], {'head:to_emp': True, 'admin_boss:to_emp2': True, 'emp:to_emp': False})
        self.assertEqual(self.result['head_moves_card'], 'PermissionError:TASK_FORBIDDEN')
        self.assertEqual(self.result['admin_moves_card'], 'PermissionError:TASK_FORBIDDEN')

    def test_foreign_board_in_the_switcher_is_view_only(self):
        switcher = self.result['switcher']
        # Уровень, постановка, состав, сколько людей показано, сколько задач видно.
        self.assertEqual(switcher['head'], ['subordinates', False, False, 0, 3])
        self.assertEqual(switcher['boss'], ['subordinates', False, False, 0, 3])
        self.assertIsNone(switcher['colleague'])
        self.assertEqual(switcher['outsider'][0], 'member')
        # Попроситься в состав руководитель по-прежнему может.
        self.assertTrue(self.result['head_can_join'])

    def test_due_changes_need_a_reason_when_postponed(self):
        r = self.result
        self.assertEqual(r['initial_at_create'], '2026-12-20 18:00')
        self.assertEqual(r['later_without_reason'], 'ValueError:DUE_REASON_REQUIRED')
        self.assertTrue(r['later_with_reason'])
        self.assertTrue(r['earlier_without_reason'])
        self.assertTrue(r['same_minute'])
        self.assertEqual(r['clear_without_reason'], 'ValueError:DUE_REASON_REQUIRED')
        self.assertTrue(r['clear_with_reason'])
        # Каждая смена — строкой; сдвиг на 30 секунд — не смена; причина — без лишних пробелов.
        self.assertEqual(r['due_rows'], [
            ['2026-12-20 18:00', '2026-12-22 18:00', 'ждём доступ'],
            ['2026-12-22 18:00', '2026-12-21 18:00', None],
            ['2026-12-21 18:00', None, 'срок снят на планёрке'],
        ])
        # Первый срок неизменен.
        self.assertEqual(r['initial_after_moves'], '2026-12-20 18:00')
        # «История» карточки: постановка и три смены срока по времени, причина — комментарием.
        self.assertEqual(r['history'][0][0], 'assigned')
        self.assertEqual([item[:2] for item in r['history'][1:]], [
            ['due_changed', 'ждём доступ'], ['due_changed', None], ['due_changed', 'срок снят на планёрке'],
        ])

    def test_first_deadline_is_recorded_when_given_for_the_first_time(self):
        self.assertIsNone(self.result['initial_without_due'])
        self.assertTrue(self.result['first_due_no_reason'])
        self.assertEqual(self.result['initial_after_first_due'], '2026-12-20 18:00')

    def test_analytics_counts_only_what_the_person_sees(self):
        r = self.result
        # Глава отдела по умолчанию — «Мои подразделения» (ТЗ §11).
        self.assertEqual(r['analytics_head_default'], 'department')
        self.assertEqual(r['analytics_head_all'], ['by_emp', 'emp_requested', 'to_emp'])
        self.assertEqual(r['analytics_head_modes'], ['assignee', 'author', 'subordinates', 'department'])
        self.assertEqual(r['analytics_head_subordinates'], ['to_emp'])
        self.assertEqual(r['analytics_head_sub_authors'], ['by_emp', 'emp_requested'])
        self.assertEqual(r['analytics_head_department'], ['by_emp', 'emp_requested', 'to_emp'])
        self.assertEqual(r['analytics_head_directions'], {'internal': 0, 'incoming': 1, 'outgoing': 2, 'external': 0})
        self.assertEqual(r['analytics_boss_modes'], ['assignee', 'author', 'subordinates'])
        self.assertEqual(r['analytics_colleague_modes'], ['assignee', 'author'])
        # Чужой режим не открыть параметром: рядовому — его «Я исполнитель».
        self.assertEqual(r['analytics_colleague_cannot_force'], 'assignee')
        self.assertEqual(r['analytics_board_filter'], ['by_emp', 'emp_requested', 'to_emp'])

    def test_people_and_departments_only_of_the_viewers_zone(self):
        r = self.result
        # Глава: строки и выбор — только его люди и его отдел; исполнители из чужого отдела не идут.
        self.assertEqual(r['analytics_head_people_rows'], ['Emp'])
        self.assertEqual(r['analytics_head_department_rows'], ['SBONE'])
        self.assertEqual(r['analytics_head_people_options'], ['Emp'])
        # «Руководитель» из карточки — «Мои подчинённые» по умолчанию, строка — его подчинённый.
        self.assertEqual((r['analytics_boss_default'], r['analytics_boss_people_rows']), ('subordinates', ['Emp']))
        # Рядовой — свои задачи, без сравнения людей и отделов.
        self.assertEqual(r['analytics_colleague_default'], 'assignee')
        self.assertEqual(r['analytics_colleague_groups'], [None, None, [], []])
        # Суперадмин — «Все подразделения»: все задачи и все исполнители.
        mode, label, named, people = r['analytics_root']
        self.assertEqual((mode, label), ('department', 'Все подразделения'))
        self.assertEqual(named, ['between_others', 'by_emp', 'emp_requested', 'emp_watches', 'to_emp', 'to_emp2'])
        self.assertEqual(people, ['Emp', 'Emp2', 'Outsider', 'Outsider2'])

    def test_analytics_counts_postponements_and_exports(self):
        # Позже — перенос, раньше — нет, снятие — перенос.
        self.assertEqual(self.result['analytics_postponements'], 2)
        # «Я постановщик» — свои задачи: листов сотрудников и отделов нет.
        self.assertEqual(self.result['export_sheets'], ['Показатели', 'Динамика', 'По доскам', 'Задачи',
                                                        'Переносы срока'])
        self.assertEqual(self.result['export_moves'], ['ждём доступ', None, 'срок снят на планёрке'])


if __name__ == '__main__':
    unittest.main()
