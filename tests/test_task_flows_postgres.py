"""«Процессы» (владелец 08.12.2026: «flow задачи») — на настоящей схеме.

Отдельная пустая база на локальном Postgres (TASK_PROJECTS_TEST_PORT; без него тест пропускается).
Сценарий — пример владельца: оформление стажёра после аттестации.
  этап 1: IT Helpdesk — учётка корп. чата (логин, пароль полями) и Face ID;
  этап 2: разработка — операторская учётка (логин, пароль), СЗоВ — Syntony через 2 часа;
  этап 3: HR — «оформлен» и «пропуск выдан».
Проверяется:
- процессы собирает админ раздела; доска — живая и не личная; исполнители — исполнители доски;
- запускает отдел-инициатор; задача этапа — обычная задача доски отдела, постановщик — запустивший;
- пока обязательные пункты не выполнены, задачу не сдать; пункты заполняет только исполнитель
  и только пока задача не сдана; пароль в базе — шифротекст, открывают инициатор и исполнитель;
- этап закрывается сдачей («На проверке»), следующий открывается сам, «через 2 часа» — заданием;
- возврат на доработку не откатывает открытый этап; удалённая задача этап не держит;
- кто что видит: сторона инициатора — всё, исполнитель следующего этапа — строки без паролей,
  посторонний — ничего;
- отмена, доска без исполнителей и повтор, конфликт ревизий, архив;
- сбой процессов не отменяет смену статуса задачи;
- Telegram — поступившим задачам и запустившему по завершении, один раз.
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
import json, os, time
time.tzset = getattr(time, 'tzset', lambda: None)
os.environ.setdefault('JWT_SECRET', 'flows-test-secret')
import database
from task_flows import notices, rules, service
db = database.db

def sql(query, params=(), fetch=None):
    with db._get_cursor() as cur:
        cur.execute(query, params)
        if fetch == 'one':
            return cur.fetchone()
        if fetch == 'all':
            return cur.fetchall()

def attempt(fn):
    try:
        return fn()
    except (PermissionError, LookupError, ValueError) as error:
        return type(error).__name__ + ':' + str(error)

dept = {}
for code in ('it', 'dev', 'szov', 'hr', 'train', 'other'):
    dept[code] = sql("INSERT INTO departments (code, slug, name) VALUES (%s, %s, %s) RETURNING id",
                     ('fl' + code, 'fl' + code, code.upper()), 'one')[0]
U, ROLE = {}, {}
people = (('root', 'super_admin', None), ('admin', 'admin', None), ('trainer', 'sv', 'train'),
          ('head', 'sv', 'train'), ('it_a', 'sv', 'it'), ('it_b', 'sv', 'it'), ('dev', 'sv', 'dev'),
          ('dev_b', 'sv', 'dev'), ('szov', 'sv', 'szov'), ('hr', 'sv', 'hr'), ('hr_member', 'sv', 'hr'),
          ('outsider', 'sv', 'other'))
for login, role, d in people:
    U[login] = sql("""INSERT INTO users (name, role, login, password_hash, department_id, is_active, status)
                      VALUES (%s, %s, %s, 'x', %s, TRUE, 'working') RETURNING id""",
                   (login.title(), role, 'fl_' + login, dept.get(d)), 'one')[0]
    ROLE[login] = role
sql("UPDATE departments SET head_user_id = %s WHERE id = %s", (U['head'], dept['train']))
sql("UPDATE users SET telegram_id = %s WHERE id = ANY(%s)", ('100', [U['it_a']]))
sql("UPDATE users SET telegram_id = %s WHERE id = %s", ('200', U['trainer']))

def board(code, d, members):
    return db.create_task_project(U['root'], 'super_admin', code, code, department_id=dept[d],
                                  members=[{'user_id': U[m], 'access_level': 'member', 'is_executor': e}
                                           for m, e in members])['id']
B = {
    'ith': board('FLITH', 'it', [('it_a', True), ('it_b', True)]),
    'dev': board('FLDEV', 'dev', [('dev', True), ('dev_b', True)]),
    'szv': board('FLSZV', 'szov', [('szov', True)]),
    'hr': board('FLHR', 'hr', [('hr', True), ('hr_member', False)]),
    'empty': board('FLEMP', 'other', [('outsider', False)]),
}
archived = board('FLARC', 'other', [('outsider', True)])
db.update_task_project(archived, U['root'], 'super_admin', is_archived=True)
personal = db.get_task_projects(U['trainer'], 'sv')['personal_board_id']

def viewer(login):
    return service.load_viewer(db, U[login], ROLE[login])

def definition(extra_stage=None):
    stages = [
        {'title': 'Учётные записи', 'steps': [{
            'key': 'ith', 'title': 'Учётки IT', 'project_id': B['ith'], 'deadline_minutes': 1440,
            'description': 'Заведите учётки и впишите данные',
            'items': [
                {'key': 'chat', 'title': 'Учётка корп. чата', 'fields': [
                    {'key': 'chat_login', 'label': 'Логин', 'type': 'text'},
                    {'key': 'chat_pass', 'label': 'Пароль', 'type': 'secret'}]},
                {'key': 'face', 'title': 'Face ID'},
            ]}]},
        {'title': 'Разработка и СЗоВ', 'steps': [
            {'key': 'dev', 'title': 'Операторская учётка', 'project_id': B['dev'], 'assignees': [U['dev']],
             'priority': 'urgent', 'items': [{'key': 'op', 'title': 'Учётка оператора', 'fields': [
                 {'key': 'op_login', 'label': 'Логин', 'type': 'text'},
                 {'key': 'op_pass', 'label': 'Пароль', 'type': 'secret'}]}]},
            {'key': 'szv', 'title': 'Учётка Syntony', 'project_id': B['szv'], 'delay_minutes': 120,
             'items': [{'key': 'syn', 'title': 'Создана в Syntony'}]},
        ]},
        {'title': 'Кадры', 'steps': [{'key': 'hr', 'title': 'Оформление', 'project_id': B['hr'], 'items': [
            {'key': 'hired', 'title': 'Сотрудник оформлен'}, {'key': 'card', 'title': 'Пропуск выдан'}]}]},
    ]
    if extra_stage:
        stages.append(extra_stage)
    return {'title_label': 'Кого оформляем',
            'launch_fields': [{'key': 'date', 'label': 'Дата выхода', 'required': True}],
            'stages': stages}

payload = {'name': 'Оформление нового сотрудника', 'definition': definition(),
           'launcher_department_ids': [dept['train']], 'launcher_user_ids': []}
result = {}
result['sv_cannot_build'] = attempt(lambda: service.save_template(db, viewer('trainer'), payload))
bad_board = dict(payload, definition=json.loads(json.dumps(definition()).replace(
    '"project_id": %d' % B['szv'], '"project_id": %d' % personal)))
result['personal_board_rejected'] = attempt(lambda: service.save_template(db, viewer('admin'), bad_board))
bad_people = json.loads(json.dumps(payload))
bad_people['definition']['stages'][1]['steps'][0]['assignees'] = [U['hr_member']]
result['stranger_assignee_rejected'] = attempt(lambda: service.save_template(db, viewer('admin'), bad_people))
result['no_launchers'] = attempt(lambda: service.save_template(
    db, viewer('admin'), dict(payload, launcher_department_ids=[], launcher_user_ids=[])))
saved = service.save_template(db, viewer('admin'), payload)
template_id = saved['id']
result['revision'] = saved['revision']
result['stale_revision'] = attempt(lambda: service.save_template(
    db, viewer('admin'), dict(payload, revision=saved['revision'] + 5), template_id))

result['outsider_cannot_launch'] = attempt(lambda: service.launch(db, viewer('outsider'), template_id, 'X', {'date': '1'}))
result['date_required'] = attempt(lambda: service.launch(db, viewer('trainer'), template_id, 'Иванов Иван', {}))
run_id = service.launch(db, viewer('trainer'), template_id, 'Иванов Иван', {'date': '10.12'})
result['head_can_launch'] = isinstance(service.launch(db, viewer('head'), template_id, 'Второй', {'date': '11.12'}), int)

def steps(run):
    return {row[0]: list(row[1:]) for row in sql("""
        SELECT s.step_key, s.state, s.task_id IS NOT NULL, t.status, t.project_id, t.created_by, t.priority
          FROM task_flow_run_steps s LEFT JOIN tasks t ON t.id = s.task_id
         WHERE s.run_id = %s ORDER BY s.stage_index, s.position""", (run,), 'all')}

def step_row(run, key):
    return sql("SELECT id, task_id FROM task_flow_run_steps WHERE run_id = %s AND step_key = %s", (run, key), 'one')

def stage_of(run):
    return list(sql("SELECT status, current_stage FROM task_flow_runs WHERE id = %s", (run,), 'one'))

result['after_launch'] = steps(run_id)
result['stage_after_launch'] = stage_of(run_id)
ith_step, ith_task = step_row(run_id, 'ith')
result['ith_task'] = list(sql("""SELECT t.subject, t.created_by = %s, t.status, t.due_at IS NOT NULL,
                                       (SELECT array_agg(user_id ORDER BY position) FROM task_assignees WHERE task_id = t.id)
                                  FROM tasks t WHERE t.id = %s""", (U['trainer'], ith_task), 'one'))
result['ith_assignees_expected'] = sorted([U['it_a'], U['it_b']])
listed = db.get_tasks_for_requester(U['it_a'], 'sv', task_id=ith_task, include_summary=False)['tasks'][0]
result['list_flow'] = {k: listed['flow'][k] for k in ('name', 'title', 'stage', 'stages')}

def change(login, task, action, **extra):
    return attempt(lambda: db.update_task_status(task, U[login], ROLE[login], action, **extra)['status'])

result['start_ith'] = change('it_a', ith_task, 'in_progress')
result['complete_empty'] = change('it_a', ith_task, 'completed', completion_summary='готово')
result['patch_by_outsider'] = attempt(lambda: service.update_step(db, viewer('outsider'), ith_step, values={'chat_login': 'x'}))
result['patch_by_initiator'] = attempt(lambda: service.update_step(db, viewer('trainer'), ith_step, values={'chat_login': 'x'}))
result['patch_unknown'] = attempt(lambda: service.update_step(db, viewer('it_a'), ith_step, values={'zzz': 'x'}))
service.update_step(db, viewer('it_a'), ith_step, values={'chat_login': 'a.ivanov', 'chat_pass': 'Qq123123&'})
result['complete_half'] = change('it_a', ith_task, 'completed', completion_summary='готово')
service.update_step(db, viewer('it_b'), ith_step, checks={'face': True})
stored = sql("SELECT field_values, secret_values::text FROM task_flow_run_steps WHERE id = %s", (ith_step,), 'one')
result['stored_login'] = stored[0]
result['password_not_in_db'] = 'Qq123123' not in stored[1] and 'f1:' in stored[1]
result['complete_full'] = change('it_a', ith_task, 'completed', completion_summary='готово')
result['after_stage_1'] = steps(run_id)
result['stage_after_1'] = stage_of(run_id)
result['scheduled_in_minutes'] = sql("""
    SELECT ROUND(EXTRACT(EPOCH FROM (s.open_at - s2.opened_at)) / 60)::int
      FROM task_flow_run_steps s, task_flow_run_steps s2
     WHERE s.run_id = %s AND s.step_key = 'szv' AND s2.run_id = s.run_id AND s2.step_key = 'dev'""",
    (run_id,), 'one')[0]
result['locked_after_submit'] = attempt(lambda: service.update_step(db, viewer('it_a'), ith_step, values={'chat_login': 'y'}))
result['return_by_initiator'] = change('trainer', ith_task, 'returned', comment='опечатка в логине')
service.update_step(db, viewer('it_a'), ith_step, values={'chat_login': 'a.ivanov2'})
result['after_return'] = [steps(run_id)['dev'][0], stage_of(run_id)]
result['resubmit'] = change('it_a', ith_task, 'completed', completion_summary='исправил')

result['reveal'] = {login: attempt(lambda login=login: service.reveal_secrets(db, viewer(login), ith_step))
                    for login in ('trainer', 'it_b', 'dev', 'outsider')}
dev_step, dev_task = step_row(run_id, 'dev')
result['dev_task_people'] = sql("SELECT array_agg(user_id) FROM task_assignees WHERE task_id = %s", (dev_task,), 'one')[0] == [U['dev']]

def stage_items(view, stage_index):
    return {step['key']: {'access': step['value_access'],
                          'fields': [[f['label'], f.get('value'), f.get('has_value')]
                                     for item in step.get('items', []) for f in item['fields']]}
            for step in view['stages'][stage_index]['steps']}

dev_view = service.run_detail(db, viewer('dev'), run_id)
result['dev_sees_stage_1'] = stage_items(dev_view, 0)
initiator_view = service.run_detail(db, viewer('trainer'), run_id)
result['initiator_sees_stage_1'] = stage_items(initiator_view, 0)
result['initiator_view'] = [initiator_view['is_initiator'], initiator_view['can_manage'],
                            [s['state'] for s in initiator_view['stages']],
                            initiator_view['launch_values'], initiator_view['title_label']]
result['outsider_detail'] = attempt(lambda: service.run_detail(db, viewer('outsider'), run_id))
block = service.task_block(db, viewer('dev'), dev_task, True)
result['dev_block'] = [block['current_step_id'] == dev_step,
                       next(s for s in block['stages'][1]['steps'] if s['key'] == 'dev')['can_edit']]
result['board_member_block'] = stage_items(service.task_block(db, viewer('dev_b'), dev_task, True), 0)
result['outsider_block'] = attempt(lambda: service.task_block(db, viewer('outsider'), dev_task, False))

# «Через 2 часа»: до срока задание не ставит, после — ставит.
result['tick_early'] = service.tick(db)['opened']
sql("UPDATE task_flow_run_steps SET open_at = open_at - interval '121 minutes' WHERE run_id = %s AND step_key = 'szv'",
    (run_id,))
result['tick_due'] = service.tick(db)['opened']
szv_step, szv_task = step_row(run_id, 'szv')
result['szv_opened'] = steps(run_id)['szv'][:2]

service.update_step(db, viewer('dev'), dev_step, values={'op_login': 'ivanov.op', 'op_pass': 'Pass#1'})
change('dev', dev_task, 'in_progress')
result['dev_done'] = change('dev', dev_task, 'completed', completion_summary='ок')
result['stage_2_half'] = stage_of(run_id)
service.update_step(db, viewer('szov'), szv_step, checks={'syn': True})
result['szv_done'] = change('szov', szv_task, 'in_progress'), change('szov', szv_task, 'completed', completion_summary='ок')
result['stage_after_2'] = stage_of(run_id)
hr_step, hr_task = step_row(run_id, 'hr')
service.update_step(db, viewer('hr'), hr_step, checks={'hired': True, 'card': True})
service.update_step(db, viewer('hr'), hr_step, checks={'card': False})
change('hr', hr_task, 'in_progress')
result['hr_unchecked_blocks'] = change('hr', hr_task, 'completed', completion_summary='ок')
service.update_step(db, viewer('hr'), hr_step, checks={'card': True})
result['hr_done'] = change('hr', hr_task, 'completed', completion_summary='ок')
result['run_done'] = list(sql("SELECT status, finished_at IS NOT NULL, done_notice FROM task_flow_runs WHERE id = %s",
                              (run_id,), 'one'))
result['accept_after_done'] = change('trainer', hr_task, 'accepted')

# Telegram: исполнителям поступивших задач с чатами и запустившему — по одному разу.
sent = []
def fake_send(chat_id, html, markup):
    sent.append([str(chat_id), html.splitlines()[0], bool(markup)])
    class R:
        status_code = 200
    return R()
stats = notices.send_pending(db, send=fake_send, escape=lambda value, limit=None: str(value),
                             task_link=lambda item: 'https://x/?task=%s' % item['key'],
                             run_link=lambda item: 'https://x/?flow_run=%s' % item['run_id'],
                             format_due=lambda value: str(value))
result['telegram'] = sorted(sent)
result['telegram_again'] = notices.send_pending(db, send=fake_send, escape=lambda value, limit=None: str(value),
                                                task_link=lambda item: None, run_link=lambda item: None,
                                                format_due=lambda value: '')

# Обзор вкладки «Процессы» — по сторонам.
def overview(login, status='active'):
    data = service.overview(db, viewer(login), status=status)
    return [data['can_manage'], [t['name'] for t in data['templates']], [t['can_launch'] for t in data['templates']],
            [r['title'] for r in data['runs']], data['counts']]
result['overview'] = {login: overview(login) for login in ('admin', 'trainer', 'head', 'it_a', 'outsider')}
result['overview_done'] = overview('trainer', 'done')[3]

# Отмена второго запуска: ждущие шаги не поступят, поставленная задача остаётся.
second = sql("SELECT id FROM task_flow_runs WHERE title = 'Второй'", (), 'one')[0]
result['cancel_by_outsider'] = attempt(lambda: service.cancel_run(db, viewer('outsider'), second))
service.cancel_run(db, viewer('head'), second)
result['after_cancel'] = steps(second)
result['cancel_again'] = attempt(lambda: service.cancel_run(db, viewer('head'), second))
second_ith = step_row(second, 'ith')[1]
result['cancelled_run_no_gate'] = [change('it_a', second_ith, 'in_progress'),
                                   change('it_a', second_ith, 'completed', completion_summary='ок')]

# Доска без исполнителей — шаг «blocked», после правки доски — «Повторить».
blocked_payload = {'name': 'Пустая доска', 'launcher_department_ids': [], 'launcher_user_ids': [U['trainer']],
                   'definition': {'stages': [{'steps': [{'key': 'e', 'title': 'Кому-то', 'project_id': B['empty']}]}]}}
blocked_template = service.save_template(db, viewer('root'), blocked_payload)['id']
blocked_run = service.launch(db, viewer('trainer'), blocked_template, 'Проба', {})
result['blocked'] = list(sql("SELECT state, blocked_reason FROM task_flow_run_steps WHERE run_id = %s",
                             (blocked_run,), 'one'))
blocked_step = step_row(blocked_run, 'e')[0]
result['retry_still_empty'] = service.retry_step(db, viewer('trainer'), blocked_run, blocked_step)['opened']
db.update_task_project(B['empty'], U['root'], 'super_admin',
                       members=[{'user_id': U['outsider'], 'access_level': 'member', 'is_executor': True}])
result['retry_after_fix'] = service.retry_step(db, viewer('trainer'), blocked_run, blocked_step)['opened']
result['retry_open'] = attempt(lambda: service.retry_step(db, viewer('trainer'), blocked_run, blocked_step))

# Удалённая задача этап не держит: запуск идёт дальше.
two_stage = {'name': 'Два этапа', 'launcher_department_ids': [dept['train']], 'launcher_user_ids': [],
             'definition': {'stages': [{'steps': [{'key': 'a', 'title': 'Первый', 'project_id': B['ith']}]},
                                       {'steps': [{'key': 'b', 'title': 'Второй', 'project_id': B['hr']}]}]}}
two_template = service.save_template(db, viewer('admin'), two_stage)['id']
two_run = service.launch(db, viewer('trainer'), two_template, 'Удаление', {})
db.delete_task(step_row(two_run, 'a')[1], U['root'], 'super_admin')
result['after_delete'] = [stage_of(two_run), steps(two_run)['b'][:2]]

# Сбой процессов (сломанный снимок шаблона) не отменяет смену статуса задачи.
broken_run = service.launch(db, viewer('trainer'), two_template, 'Сбой', {})
sql("""UPDATE task_flow_runs SET definition = jsonb_set(definition, '{stages,1,steps,0,delay_minutes}', '"плохо"')
        WHERE id = %s""", (broken_run,))
broken_task = step_row(broken_run, 'a')[1]
change('it_a', broken_task, 'in_progress')
result['broken'] = [change('it_a', broken_task, 'completed', completion_summary='ок'),
                    sql("SELECT status FROM tasks WHERE id = %s", (broken_task,), 'one')[0], stage_of(broken_run)]

# Архив: процесс в архиве не запускается и запустившим не виден.
service.archive_template(db, viewer('admin'), two_template, True)
result['archived_launch'] = attempt(lambda: service.launch(db, viewer('trainer'), two_template, 'X', {}))
result['archived_hidden'] = 'Два этапа' not in overview('trainer')[1]
result['archive_by_sv'] = attempt(lambda: service.archive_template(db, viewer('trainer'), two_template, False))
print('RESULT ' + json.dumps(result, ensure_ascii=False, default=str))
'''


@unittest.skipUnless(PORT, 'TASK_PROJECTS_TEST_PORT — порт одноразового локального Postgres')
class TaskFlowsScenarioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg2

        name = 'otp_task_flows_' + uuid.uuid4().hex[:10]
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

    def test_only_section_admins_build_processes_with_live_boards_and_their_executors(self):
        r = self.result
        self.assertEqual(r['sv_cannot_build'], 'PermissionError:FLOW_MANAGE_FORBIDDEN')
        self.assertEqual(r['personal_board_rejected'], 'ValueError:FLOW_STEP_BOARD_INVALID')
        self.assertEqual(r['stranger_assignee_rejected'], 'ValueError:FLOW_STEP_ASSIGNEES_INVALID')
        self.assertEqual(r['no_launchers'], 'ValueError:FLOW_LAUNCHERS_REQUIRED')
        self.assertEqual(r['revision'], 1)
        self.assertEqual(r['stale_revision'], 'ValueError:FLOW_REVISION_CONFLICT')

    def test_launch_puts_the_first_stage_on_the_department_board(self):
        r = self.result
        self.assertEqual(r['outsider_cannot_launch'], 'PermissionError:FLOW_LAUNCH_FORBIDDEN')
        self.assertEqual(r['date_required'], 'ValueError:FLOW_LAUNCH_FIELD_REQUIRED')
        self.assertTrue(r['head_can_launch'])
        after = r['after_launch']
        self.assertEqual(after['ith'][:3], ['open', True, 'assigned'])
        for key in ('dev', 'szv', 'hr'):
            self.assertEqual(after[key][:2], ['waiting', False])
        self.assertEqual(r['stage_after_launch'], ['active', 0])
        subject, by_trainer, status, has_due, assignees = r['ith_task']
        self.assertEqual(subject, 'Учётки IT · Иванов Иван')
        self.assertTrue(by_trainer)
        self.assertEqual(status, 'assigned')
        self.assertTrue(has_due)
        self.assertEqual(sorted(assignees), r['ith_assignees_expected'])
        self.assertEqual(r['list_flow'], {'name': 'Оформление нового сотрудника', 'title': 'Иванов Иван',
                                          'stage': 1, 'stages': 3})

    def test_items_gate_submission_and_only_the_executor_fills_them(self):
        r = self.result
        self.assertEqual(r['start_ith'], 'in_progress')
        self.assertEqual(r['complete_empty'], 'ValueError:FLOW_STEP_INCOMPLETE')
        self.assertEqual(r['patch_by_outsider'], 'PermissionError:FLOW_STEP_FORBIDDEN')
        self.assertEqual(r['patch_by_initiator'], 'PermissionError:FLOW_STEP_FORBIDDEN')
        self.assertEqual(r['patch_unknown'], 'ValueError:FLOW_UNKNOWN_ITEM')
        self.assertEqual(r['complete_half'], 'ValueError:FLOW_STEP_INCOMPLETE')
        self.assertEqual(r['stored_login'], {'chat_login': 'a.ivanov'})
        self.assertTrue(r['password_not_in_db'])
        self.assertEqual(r['complete_full'], 'completed')
        self.assertEqual(r['locked_after_submit'], 'ValueError:FLOW_STEP_LOCKED')

    def test_submitted_stage_opens_the_next_and_delay_waits_for_the_job(self):
        r = self.result
        after = r['after_stage_1']
        self.assertEqual(after['dev'][:3], ['open', True, 'assigned'])
        self.assertEqual(after['dev'][5], 'urgent')
        self.assertTrue(r['dev_task_people'])
        self.assertEqual(after['szv'][:2], ['scheduled', False])
        self.assertEqual(after['hr'][:2], ['waiting', False])
        self.assertEqual(r['stage_after_1'], ['active', 1])
        self.assertEqual(r['scheduled_in_minutes'], 120)
        self.assertEqual(r['tick_early'], 0)
        self.assertEqual(r['tick_due'], 1)
        self.assertEqual(r['szv_opened'], ['open', True])

    def test_return_does_not_roll_back_an_opened_stage(self):
        r = self.result
        self.assertEqual(r['return_by_initiator'], 'returned')
        self.assertEqual(r['after_return'], ['open', ['active', 1]])
        self.assertEqual(r['resubmit'], 'completed')

    def test_passwords_open_only_for_the_initiator_side_and_the_executors(self):
        reveal = self.result['reveal']
        self.assertEqual(reveal['trainer'], {'chat_pass': 'Qq123123&'})
        self.assertEqual(reveal['it_b'], {'chat_pass': 'Qq123123&'})
        self.assertEqual(reveal['dev'], 'PermissionError:FLOW_STEP_FORBIDDEN')
        self.assertEqual(reveal['outsider'], 'PermissionError:FLOW_STEP_FORBIDDEN')

    def test_who_sees_what(self):
        r = self.result
        # Исполнитель следующего этапа — строки прошлого этапа, без паролей.
        self.assertEqual(r['dev_sees_stage_1'], {'ith': {'access': 'plain', 'fields': [['Логин', 'a.ivanov2', None]]}})
        self.assertEqual(r['initiator_sees_stage_1'],
                         {'ith': {'access': 'all', 'fields': [['Логин', 'a.ivanov2', None], ['Пароль', None, True]]}})
        is_initiator, can_manage, stage_states, launch_values, title_label = r['initiator_view']
        self.assertTrue(is_initiator)
        self.assertTrue(can_manage)
        self.assertEqual(stage_states, ['done', 'active', 'waiting'])
        self.assertEqual(launch_values, [{'key': 'date', 'label': 'Дата выхода', 'value': '10.12'}])
        self.assertEqual(title_label, 'Кого оформляем')
        self.assertEqual(r['outsider_detail'], 'PermissionError:FLOW_RUN_FORBIDDEN')
        self.assertEqual(r['dev_block'], [True, True])
        # Человек доски, который видит задачу, но не исполняет: ход этапов без значений.
        self.assertEqual(r['board_member_block'], {'ith': {'access': 'none', 'fields': []}})
        self.assertEqual(r['outsider_block'], 'PermissionError:FLOW_RUN_FORBIDDEN')

    def test_run_finishes_when_the_last_stage_is_submitted(self):
        r = self.result
        self.assertEqual(r['dev_done'], 'completed')
        self.assertEqual(r['stage_2_half'], ['active', 1])
        self.assertEqual(r['szv_done'], ['in_progress', 'completed'])
        self.assertEqual(r['stage_after_2'], ['active', 2])
        self.assertEqual(r['hr_unchecked_blocks'], 'ValueError:FLOW_STEP_INCOMPLETE')
        self.assertEqual(r['hr_done'], 'completed')
        self.assertEqual(r['run_done'], ['done', True, 'pending'])
        self.assertEqual(r['accept_after_done'], 'accepted')

    def test_telegram_goes_once(self):
        telegram = self.result['telegram']
        # it_a (чат 100) — задачи этапа 1 двух запусков и «Удаления»/«Сбоя» ниже ещё не было;
        # trainer (чат 200) — «Процесс завершён».
        self.assertIn(['200', '<b>✅ Процесс завершён</b>', True], telegram)
        self.assertIn(['100', '<b>🧩 Новая задача процесса</b>', True], telegram)
        self.assertEqual(self.result['telegram_again'], {'sent': 0, 'dropped': 0, 'retry': 0})

    def test_overview_by_side(self):
        overview = self.result['overview']
        self.assertTrue(overview['admin'][0])
        self.assertEqual(overview['trainer'][1], ['Оформление нового сотрудника'])
        self.assertEqual(overview['trainer'][2], [True])
        self.assertEqual(overview['trainer'][3], ['Второй'])
        self.assertEqual(overview['head'][3], ['Второй'])
        self.assertEqual(overview['trainer'][4]['done'], 1)
        for login in ('it_a', 'outsider'):
            self.assertEqual(overview[login][:4], [False, [], [], []])
        self.assertEqual(self.result['overview_done'], ['Иванов Иван'])

    def test_cancel(self):
        r = self.result
        self.assertEqual(r['cancel_by_outsider'], 'PermissionError:FLOW_RUN_FORBIDDEN')
        after = r['after_cancel']
        self.assertEqual(after['ith'][:3], ['open', True, 'assigned'])
        for key in ('dev', 'szv', 'hr'):
            self.assertEqual(after[key][:2], ['cancelled', False])
        self.assertEqual(r['cancel_again'], 'ValueError:FLOW_RUN_CLOSED')
        # У остановленного запуска пункты сдачу не держат.
        self.assertEqual(r['cancelled_run_no_gate'], ['in_progress', 'completed'])

    def test_blocked_step_and_retry(self):
        r = self.result
        self.assertEqual(r['blocked'], ['blocked', 'no_executors'])
        self.assertFalse(r['retry_still_empty'])
        self.assertTrue(r['retry_after_fix'])
        self.assertEqual(r['retry_open'], 'ValueError:FLOW_STEP_NOT_BLOCKED')

    def test_deleted_task_does_not_hold_the_stage(self):
        self.assertEqual(self.result['after_delete'], [['active', 1], ['open', True]])

    def test_flow_failure_never_cancels_the_status_change(self):
        status, stored, stage = self.result['broken']
        self.assertEqual(status, 'completed')
        self.assertEqual(stored, 'completed')
        self.assertEqual(stage, ['active', 0])

    def test_archive(self):
        r = self.result
        self.assertEqual(r['archived_launch'], 'ValueError:FLOW_ARCHIVED')
        self.assertTrue(r['archived_hidden'])
        self.assertEqual(r['archive_by_sv'], 'PermissionError:FLOW_MANAGE_FORBIDDEN')


if __name__ == '__main__':
    unittest.main()
