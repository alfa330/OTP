"""Личные доски (задача IC-8, ТЗ §05; владелец 07.12.2026: «реализуем именно личные доски,
адаптируй под здешний наш формат») — на настоящей схеме.

Отдельная пустая база на локальном Postgres (TASK_PROJECTS_TEST_PORT; без него тест пропускается):
- доска заводится сама при первом входе в раздел, одна на человека, ключ P<id>;
- задачи на неё ставит только владелец и только себе — суперадмин тоже нет;
- видят её задачи руководители владельца — глава его отдела и «Руководитель» из карточки
  (users.supervisor_id) — и суперадмин; коллега и глава другого отдела — нет; наблюдатель —
  только свою задачу; руководитель только смотрит;
- в переключателе чужая личная доска — только когда на ней есть видимые задачи;
- ни настроек, ни состава, ни заявок у личной доски нет;
- без проекта задачу не ставит никто (09.12.2026): у кого других досок нет — ставит себе на личную;
- под доской проекта — фильтр «Личные доски» её людей (07.12.2026): суперадмин видит всех,
  руководитель — только своих по иерархии, рядовой фильтра не получает;
- чужую личную задачу никто, кроме её участников, не меняет и не удаляет — и суперадмин тоже.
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
time.tzset = getattr(time, 'tzset', lambda: None)
import database
db = database.db

def sql(query, params=(), fetch=None):
    with db._get_cursor() as cur:
        cur.execute(query, params)
        if fetch == 'one':
            return cur.fetchone()
        if fetch == 'all':
            return cur.fetchall()

dept = {}
for code in ('pbone', 'pbtwo'):
    dept[code] = sql("INSERT INTO departments (code, slug, name) VALUES (%s, %s, %s) RETURNING id",
                     (code, code, code.upper()), 'one')[0]
U, ROLE = {}, {}
for login, role, d in (('root', 'super_admin', None), ('head', 'sv', 'pbone'), ('owner', 'sv', 'pbone'),
                       ('colleague', 'sv', 'pbone'), ('boss', 'sv', 'pbtwo'), ('other_head', 'sv', 'pbtwo'),
                       ('watcher', 'sv', 'pbtwo'), ('loner', 'sv', None)):
    U[login] = sql("""INSERT INTO users (name, role, login, password_hash, department_id, is_active, status)
                      VALUES (%s, %s, %s, 'x', %s, TRUE, 'working') RETURNING id""",
                   (login.title(), role, login, dept.get(d)), 'one')[0]
    ROLE[login] = role
sql("UPDATE departments SET head_user_id = %s WHERE id = %s", (U['head'], dept['pbone']))
sql("UPDATE departments SET head_user_id = %s WHERE id = %s", (U['other_head'], dept['pbtwo']))
# «Руководитель» из карточки владельца — человек из другого отдела.
sql("UPDATE users SET supervisor_id = %s WHERE id = %s", (U['boss'], U['owner']))

def attempt(fn):
    try:
        return fn()
    except (PermissionError, LookupError, ValueError) as error:
        return type(error).__name__ + ':' + str(error)

def projects(login):
    return db.get_task_projects(U[login], ROLE[login])

result = {}
first = projects('owner')
again = projects('owner')
board = first['personal_board_id']
result['created_once'] = [board == again['personal_board_id'],
                          sql("SELECT count(*) FROM task_projects WHERE board_type = 'personal' AND owner_user_id = %s",
                              (U['owner'],), 'one')[0]]
own = next(p for p in first['projects'] if p['id'] == board)
result['own_board'] = [own['code'], own['access'], own['can_create'], own['can_manage_members'],
                       own['is_own_personal'], own['owner_user_id'] == U['owner']]
result['personal_board_id_matches'] = first['personal_board_id'] == board

def create(login, assignees, project=board, watchers=None):
    return db.create_task('Личная задача', None, 'task', None, U[login],
                          assignee_ids=[U[a] for a in assignees], project_id=project,
                          watcher_ids=[U[w] for w in (watchers or [])], requester_role=ROLE[login])['id']

task = create('owner', ['owner'], watchers=['watcher'])
result['task_key'] = db.get_task_key(task)
result['owner_for_colleague'] = attempt(lambda: create('owner', ['colleague']))
result['colleague_on_owner_board'] = attempt(lambda: create('colleague', ['colleague']))
result['root_on_owner_board'] = attempt(lambda: create('root', ['owner']))

def sees(login, project=None):
    data = db.get_tasks_for_requester(U[login], ROLE[login], project_id=project, include_summary=False)
    return [t['id'] for t in data['tasks']] == [task]

def reads(login):
    with db._get_cursor() as cur:
        return (db._task_visible_for_requester(ROLE[login], U[login], U['owner'], [(U['owner'], 'sv', None)])
                or db._task_observable_tx(cur, ROLE[login], U[login], task, U['owner']))

def acts(login):
    with db._get_cursor() as cur:
        return db._task_actor_tx(cur, ROLE[login], U[login], task, U['owner'], [(U['owner'], 'sv', None)])

result['list'] = {login: sees(login, board) for login in
                  ('owner', 'head', 'boss', 'root', 'watcher', 'colleague', 'other_head', 'loner')}
result['all_boards'] = {login: sees(login) for login in ('head', 'boss', 'colleague')}
result['card'] = {login: reads(login) for login in ('head', 'boss', 'root', 'colleague', 'other_head')}
result['head_acts'] = acts('head')

def personal_in_switcher(login):
    return sorted([p['owner_user_id'] == U['owner'], p['access'], p['can_create'], p['can_manage_members']]
                  for p in projects(login)['projects']
                  if p['board_type'] == 'personal' and p['owner_user_id'] == U['owner'])

result['switcher'] = {login: personal_in_switcher(login) for login in ('head', 'boss', 'root', 'colleague')}
result['joinable_has_personal'] = any(b['id'] == board for b in projects('colleague')['joinable'])
result['update_locked'] = attempt(lambda: db.update_task_project(board, U['root'], 'super_admin', name='Моя'))
result['join_locked'] = attempt(lambda: db.request_task_project_join(board, U['colleague'], 'sv'))
# «Личные доски» под доской проекта: состав — владелец и коллега (отдел pbone), чужой
# «Руководитель» владельца boss — участником.
team = db.create_task_project(U['root'], 'super_admin', 'PBX', 'Проект', department_id=dept['pbone'],
                              members=[{'user_id': U['owner'], 'access_level': 'member', 'is_executor': True},
                                       {'user_id': U['colleague'], 'access_level': 'member', 'is_executor': True},
                                       {'user_id': U['boss'], 'access_level': 'member', 'is_executor': False}])['id']
colleague_board = projects('colleague')['personal_board_id']
colleague_task = db.create_task('Личная коллеги', None, 'task', None, U['colleague'], assignee_ids=[U['colleague']],
                                project_id=colleague_board, requester_role='sv')['id']
def can_view_personal(login):
    return next(p['can_view_personal'] for p in projects(login)['projects'] if p['id'] == team)
result['can_view_personal'] = {login: can_view_personal(login) for login in ('root', 'head', 'boss', 'colleague')}
def personal_people(login):
    project = next(p for p in projects(login)['projects'] if p['id'] == team)
    return sorted(person['name'] for person in project['personal_people'])
result['personal_people'] = {login: personal_people(login) for login in ('root', 'head', 'boss', 'colleague')}
def personal_view(login):
    data = db.get_tasks_for_requester(U[login], ROLE[login], project_id=team, section_id='personal',
                                      include_summary=False)
    return sorted(t['subject'] for t in data['tasks'])
result['personal_view'] = {login: personal_view(login) for login in ('root', 'head', 'boss', 'colleague')}
# Один человек в «Личных досках» проекта — тем же выбором сотрудника, что над любой доской.
result['personal_view_one'] = sorted(t['subject'] for t in db.get_tasks_for_requester(
    U['root'], 'super_admin', project_id=team, section_id='personal', person_id=U['colleague'],
    person_scope='any', include_summary=False)['tasks'])

# Только смотреть: суперадмин, руководитель; поручитель, которого позвал сам владелец, — участник.
asked = db.create_task('Поручено руководителем', None, 'task', None, U['owner'], assignee_ids=[U['owner']],
                       project_id=board, requested_by_id=U['head'], requester_role='sv')['id']
def acts_on(login, task_id):
    with db._get_cursor() as cur:
        cur.execute("SELECT created_by, requested_by_id FROM tasks WHERE id = %s", (task_id,))
        created_by, requested_by = cur.fetchone()
        scope = db._task_assignee_scope_tx(cur, task_id)
        return db._task_actor_tx(cur, ROLE[login], U[login], task_id, created_by, scope, requested_by)
result['acts'] = {'root': acts_on('root', task), 'head': acts_on('head', task), 'owner': acts_on('owner', task),
                  'head_as_requester': acts_on('head', asked)}
result['root_deletes'] = attempt(lambda: db.delete_task(task, U['root'], 'super_admin'))
def observer_flag(login, task_id):
    data = db.get_tasks_for_requester(U[login], ROLE[login], task_id=task_id, include_summary=False)
    return data['tasks'][0]['viewer_is_observer']
result['observer'] = {'root': observer_flag('root', task), 'owner': observer_flag('owner', task),
                      'head_as_requester': observer_flag('head', asked)}
# Без проекта задачу не ставит никто (владелец 09.12.2026: «по логике нельзя ставить задачи
# с исполнителями, если не выбран проект»): кому, кроме личной, ставить некуда — ставит себе
# на личную доску, другому — никак (до 09.12 ставил без проекта, без ключа).
loner_board = projects('loner')['personal_board_id']
result['loner_without_project'] = attempt(lambda: db.create_task(
    'Без доски', None, 'task', None, U['loner'], assignee_ids=[U['loner']], requester_role='sv')['id'])
result['loner_for_colleague'] = attempt(lambda: db.create_task(
    'Коллеге без доски', None, 'task', None, U['loner'], assignee_ids=[U['colleague']], requester_role='sv')['id'])
result['loner_on_personal_board'] = db.get_task_key(db.create_task(
    'Себе на личную', None, 'task', None, U['loner'], assignee_ids=[U['loner']], project_id=loner_board,
    requester_role='sv')['id']) == 'P%s-1' % U['loner']
# Старая задача без проекта (до 09.12): правится как была, людей меняют только вместе с проектом.
legacy = sql("""INSERT INTO tasks (subject, assigned_to, created_by, status, created_at, updated_at)
                VALUES ('Старая без проекта', %s, %s, 'assigned', now(), now()) RETURNING id""",
             (U['colleague'], U['loner']), 'one')[0]
sql("INSERT INTO task_assignees (task_id, user_id) VALUES (%s, %s)", (legacy, U['colleague']))
result['legacy_subject'] = attempt(lambda: db.edit_task(legacy, U['loner'], 'sv', subject='Старая — правка') is not None)
result['legacy_same_people'] = attempt(
    lambda: db.edit_task(legacy, U['loner'], 'sv', assignee_ids=[U['colleague']]) is not None)
result['legacy_other_people'] = attempt(lambda: db.edit_task(legacy, U['loner'], 'sv', assignee_ids=[U['loner']]))
result['legacy_people_with_project'] = attempt(lambda: db.edit_task(
    legacy, U['loner'], 'sv', assignee_ids=[U['loner']], project_id=loner_board) is not None)
result['legacy_key'] = db.get_task_key(legacy) == 'P%s-2' % U['loner']
print('RESULT ' + json.dumps(result, ensure_ascii=False))
'''


@unittest.skipUnless(PORT, 'TASK_PROJECTS_TEST_PORT — порт одноразового локального Postgres')
class PersonalBoardScenarioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg2

        name = 'otp_personal_boards_' + uuid.uuid4().hex[:10]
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

    def test_board_is_created_once_and_belongs_to_its_owner(self):
        self.assertEqual(self.result['created_once'], [True, 1])
        code, access, can_create, can_manage, is_own, is_owner = self.result['own_board']
        self.assertRegex(code, r'^P\d+$')
        self.assertEqual([access, can_create, can_manage, is_own, is_owner], ['owner', True, False, True, True])
        self.assertTrue(self.result['personal_board_id_matches'])
        self.assertEqual(self.result['task_key'], code + '-1')

    def test_only_the_owner_puts_tasks_there_and_only_for_himself(self):
        self.assertEqual(self.result['owner_for_colleague'], 'ValueError:PERSONAL_BOARD_SELF_ONLY')
        self.assertEqual(self.result['colleague_on_owner_board'], 'ValueError:PROJECT_FORBIDDEN')
        self.assertEqual(self.result['root_on_owner_board'], 'ValueError:PROJECT_FORBIDDEN')

    def test_managers_see_it_colleagues_do_not(self):
        self.assertEqual(self.result['list'], {
            'owner': True, 'head': True, 'boss': True, 'root': True, 'watcher': True,
            'colleague': False, 'other_head': False, 'loner': False,
        })
        # И во «Все проекты» — тем же охватом.
        self.assertEqual(self.result['all_boards'], {'head': True, 'boss': True, 'colleague': False})
        self.assertEqual(self.result['card'], {
            'head': True, 'boss': True, 'root': True, 'colleague': False, 'other_head': False,
        })
        # Руководитель только смотрит.
        self.assertFalse(self.result['head_acts'])

    def test_switcher_and_settings(self):
        switcher = self.result['switcher']
        self.assertEqual(switcher['head'], [[True, 'personal', False, False]])
        self.assertEqual(switcher['boss'], [[True, 'personal', False, False]])
        self.assertEqual(switcher['root'], [[True, 'personal', False, False]])
        self.assertEqual(switcher['colleague'], [])
        self.assertFalse(self.result['joinable_has_personal'])
        self.assertEqual(self.result['update_locked'], 'PermissionError:PERSONAL_BOARD_LOCKED')
        self.assertEqual(self.result['join_locked'], 'ValueError:PERSONAL_BOARD_LOCKED')

    def test_nobody_creates_a_task_without_project(self):
        # Владелец 09.12.2026: без проекта задачу не ставит никто — ни себе, ни другому.
        self.assertEqual(self.result['loner_without_project'], 'ValueError:PROJECT_REQUIRED')
        self.assertEqual(self.result['loner_for_colleague'], 'ValueError:PROJECT_REQUIRED')
        # Себе — на свою личную доску, с ключом P<id>.
        self.assertTrue(self.result['loner_on_personal_board'])

    def test_old_task_without_project_changes_people_only_with_a_project(self):
        self.assertTrue(self.result['legacy_subject'])
        self.assertTrue(self.result['legacy_same_people'])
        self.assertEqual(self.result['legacy_other_people'], 'ValueError:PROJECT_REQUIRED')
        # Вместе с проектом — можно: задача встаёт на доску со своим ключом.
        self.assertTrue(self.result['legacy_people_with_project'])
        self.assertTrue(self.result['legacy_key'])

    def test_project_personal_view_follows_hierarchy(self):
        self.assertEqual(self.result['can_view_personal'],
                         {'root': True, 'head': True, 'boss': True, 'colleague': False})
        # Выбор в «Личных досках» — сотрудники проекта, видные по иерархии (себя в нём нет).
        self.assertEqual(self.result['personal_people'], {
            'root': ['Boss', 'Colleague', 'Head', 'Owner'],
            'head': ['Colleague', 'Owner'],
            'boss': ['Owner'],
            'colleague': [],
        })
        view = self.result['personal_view']
        # Вид снят до задачи «Поручено руководителем» — у владельца в нём одна личная.
        owner_tasks = ['Личная задача']
        # Суперадмин — личные задачи всех людей проекта; глава отдела — своих; «Руководитель»
        # из карточки — только своего человека; рядовой коллега — только свою.
        self.assertEqual(view['root'], sorted(owner_tasks + ['Личная коллеги']))
        self.assertEqual(view['head'], sorted(owner_tasks + ['Личная коллеги']))
        self.assertEqual(view['boss'], sorted(owner_tasks))
        self.assertEqual(view['colleague'], ['Личная коллеги'])
        self.assertEqual(self.result['personal_view_one'], ['Личная коллеги'])

    def test_nobody_but_participants_changes_a_personal_task(self):
        self.assertEqual(self.result['acts'],
                         {'root': False, 'head': False, 'owner': True, 'head_as_requester': True})
        self.assertEqual(self.result['root_deletes'], 'PermissionError:PERSONAL_TASK_READ_ONLY')
        self.assertEqual(self.result['observer'], {'root': True, 'owner': False, 'head_as_requester': False})


if __name__ == '__main__':
    unittest.main()
