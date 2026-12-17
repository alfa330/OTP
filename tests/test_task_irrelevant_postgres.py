"""«Неактуальные» в разделе «Задачи» на настоящей схеме (владелец 17.12.2026: «в разделе задачи
нужно сделать колонку, неактуальные, чтобы суперадмины могли их туда переносить с комментарием»).

Отдельная пустая база на локальном Postgres (TASK_PROJECTS_TEST_PORT; без него тест пропускается):
- переносит и возвращает только суперадмин; перенос — с непустым комментарием до 2000 символов;
- это отметка поверх статуса: статус и бэклог не меняются, updated_at тоже (иначе возврат снова
  зажёг бы в колоколе просмотренное); повтор — без записи;
- пока задача неактуальна, по циклу и по доске её не двигают (смена статуса, бэклог, балл,
  перенос карточки уволенного), а сроки править можно;
- список: без параметра неактуальных нет, «only» — только они, «include» — все, по номеру —
  всегда; сводка их не считает, кроме своей цифры; ответ называет срез;
- о неактуальной не напоминают, её нет в «Ждут вас», колоколе, письме после входа в бота,
  «Аналитике»; шаблон регламента на паузе;
- журнал: перенос и возврат — в «Истории» карточки с комментарием; выгрузка — листом.
Люди выдуманы.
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
from notifications import sources as bell_sources
db = database.db

def sql(query, params=(), fetch=None):
    with db._get_cursor() as cur:
        cur.execute(query, params)
        if fetch == 'one':
            return cur.fetchone()
        if fetch == 'all':
            return cur.fetchall()

dept = sql("INSERT INTO departments (code, slug, name) VALUES ('irr', 'irr', 'IRR') RETURNING id", (), 'one')[0]
U, ROLE = {}, {}
for login, role, telegram in (('root', 'super_admin', 9001), ('admin', 'admin', None), ('boss', 'sv', None),
                              ('worker', 'sv', 9002), ('gone', 'sv', None)):
    U[login] = sql("""INSERT INTO users (name, role, login, password_hash, department_id, is_active, status, telegram_id)
                      VALUES (%s, %s, %s, 'x', %s, TRUE, 'working', %s) RETURNING id""",
                   (login.title(), role, login, dept, telegram), 'one')[0]
    ROLE[login] = role
board = db.create_task_project(
    U['root'], 'super_admin', 'IRR', 'Доска проверки', department_id=dept,
    members=[{'user_id': U[login], 'access_level': 'member', 'is_executor': True}
             for login in ('boss', 'worker', 'gone')])['id']

def attempt(fn):
    try:
        return fn()
    except (PermissionError, LookupError, ValueError) as error:
        return type(error).__name__ + ':' + str(error)

now = db._task_now().replace(microsecond=0)

def create(subject, assignees, due_at=None, reminder=None, **extra):
    return db.create_task(subject, None, 'task', None, U['boss'], assignee_ids=[U[a] for a in assignees],
                          requester_role='sv', due_at=due_at, reminder_minutes_before=reminder,
                          project_id=board, **extra)['id']

T = {
    # Просрочена, исполнитель не начал — «Ждут вас», колокол, письмо после входа.
    'stale': create('Устаревшая', ['worker'], due_at=now - timedelta(days=2)),
    # Срок скоро и напоминание за час — попадает в напоминания.
    'soon': create('Скоро срок', ['worker'], due_at=now + timedelta(minutes=30), reminder=60),
    # Живая соседка — всё о ней остаётся как было.
    'alive': create('Живая', ['worker'], due_at=now - timedelta(days=1)),
    # Карточка уволенного — её суперадмин переносит своим путём.
    'fired': create('Уволенного', ['gone']),
}
# Исполнитель карточки уволенного уволен уже после постановки.
sql("UPDATE users SET status = 'fired' WHERE id = %s", (U['gone'],))
name_of = {task_id: key for key, task_id in T.items()}
result = {}

def names(rows):
    return sorted(name_of.get(row['id'], str(row['id'])) for row in rows)

def listing(login, **params):
    params.setdefault('include_summary', False)
    return db.get_tasks_for_requester(U[login], ROLE[login], **params)

def needs(login):
    return db.get_task_action_needs_summary(U[login])['count']

def bell(login):
    with db._get_cursor() as cur:
        total, items = bell_sources.tasks(cur, {'user_id': U[login]}, 20)
    return sorted(name_of.get(item['id'], str(item['id'])) for item in items)

def reminders():
    return sorted(name_of.get(item['id'], str(item['id']))
                  for item in db.collect_due_task_reminders() if item['kind'] == 'task')

def updated_at(key):
    return str(sql("SELECT updated_at FROM tasks WHERE id = %s", (T[key],), 'one')[0])

result['before'] = {
    'needs_worker': needs('worker'),
    'bell_worker': bell('worker'),
    'reminders': reminders(),
    'waiting_worker': db.get_tasks_waiting_for_assignee(U['worker'])['total'],
}
stale_updated_before = updated_at('stale')

# Кто вправе и что обязательно.
result['rights'] = {
    'worker': attempt(lambda: db.set_task_irrelevant(T['stale'], U['worker'], 'sv', True, 'не нужна')),
    'boss': attempt(lambda: db.set_task_irrelevant(T['stale'], U['boss'], 'sv', True, 'не нужна')),
    'admin': attempt(lambda: db.set_task_irrelevant(T['stale'], U['admin'], 'admin', True, 'не нужна')),
    'no_comment': attempt(lambda: db.set_task_irrelevant(T['stale'], U['root'], 'super_admin', True, None)),
    'blank_comment': attempt(lambda: db.set_task_irrelevant(T['stale'], U['root'], 'super_admin', True, '   ')),
    'long_comment': attempt(lambda: db.set_task_irrelevant(T['stale'], U['root'], 'super_admin', True, 'я' * 2001)),
    'missing_task': attempt(lambda: db.set_task_irrelevant(999999, U['root'], 'super_admin', True, 'нет такой')),
    'restore_by_admin': attempt(lambda: db.set_task_irrelevant(T['stale'], U['admin'], 'admin', False)),
}
result['untouched_after_refusals'] = sql(
    "SELECT irrelevant_at IS NULL FROM tasks WHERE id = %s", (T['stale'],), 'one')[0]

marked = db.set_task_irrelevant(T['stale'], U['root'], 'super_admin', True, '  Дубль задачи HR-7  ')
result['marked'] = {
    'updated': marked['updated'],
    'status': marked['status'],
    'is_backlog': marked['is_backlog'],
    'by': marked['irrelevant']['by'],
    'comment': marked['irrelevant']['comment'],
    'has_at': bool(marked['irrelevant']['at']),
}
again = db.set_task_irrelevant(T['stale'], U['root'], 'super_admin', True, 'другой комментарий')
result['again'] = [again['updated'], again['irrelevant']['comment']]
result['row'] = list(sql("SELECT status, is_backlog, irrelevant_by = %s, irrelevant_comment FROM tasks WHERE id = %s",
                         (U['root'], T['stale']), 'one'))
result['updated_at_kept'] = updated_at('stale') == stale_updated_before
for key in ('soon', 'fired'):
    db.set_task_irrelevant(T[key], U['root'], 'super_admin', True, 'Сняли на планёрке')

# Пока неактуальна — не двигается.
result['frozen'] = {
    'take': attempt(lambda: db.update_task_status(T['stale'], U['worker'], 'sv', 'in_progress')),
    'backlog': attempt(lambda: db.update_task_board_state(T['stale'], U['boss'], 'sv', is_backlog=True)),
    'score': attempt(lambda: db.update_task_board_state(T['stale'], U['root'], 'super_admin', priority_score=2)),
    'fired_move': attempt(lambda: db.move_fired_employee_task(T['fired'], U['root'], 'super_admin', 'done')),
    'estimate': attempt(lambda: db.update_task_board_state(
        T['stale'], U['boss'], 'sv', estimate_minutes=90)['updated']),
}

# Список и сводка.
plain = listing('worker', only_my=True)
result['list'] = {
    'default': names(plain['tasks']),
    'default_filter': plain['irrelevant_filter'],
    'only': names(listing('worker', only_my=True, irrelevant='only')['tasks']),
    'include': names(listing('worker', only_my=True, irrelevant='include')['tasks']),
    'by_id': names(listing('worker', task_id=T['stale'])['tasks']),
    'by_id_filter': listing('worker', task_id=T['stale'])['irrelevant_filter'],
    'by_ids': names(listing('root', task_ids=f"{T['stale']},{T['alive']}")['tasks']),
    'bogus': attempt(lambda: listing('worker', irrelevant='archive')),
    'backlog_tab': names(listing('root', backlog='only')['tasks']),
}
card = listing('worker', task_id=T['stale'])['tasks'][0]
result['card_irrelevant'] = card['irrelevant']
summary = db.get_tasks_for_requester(U['root'], 'super_admin', include_summary=True)['summary']
result['summary'] = {key: summary[key] for key in ('total', 'overdue', 'irrelevant', 'in_progress')}

result['after'] = {
    'needs_worker': needs('worker'),
    'bell_worker': bell('worker'),
    'reminders': reminders(),
    'waiting_worker': db.get_tasks_waiting_for_assignee(U['worker'])['total'],
}

# «Аналитика» суперадмина — без неактуальных.
day = now.date()
report = db.get_task_analytics(U['root'], 'super_admin', {
    'mode': 'all', 'basis': 'created',
    'date_from': (day - timedelta(days=1)).isoformat(), 'date_to': (day + timedelta(days=1)).isoformat(),
}, include_tasks=True)
result['analytics'] = sorted(name_of.get(task['id'], str(task['id'])) for task in report['tasks'])

# Выгрузка — со своими полями.
exported = {row['id']: row for row in db.get_tasks_for_export(U['root'], 'super_admin')}
result['export'] = {
    'stale': [bool(exported[T['stale']]['irrelevant_at']), exported[T['stale']]['irrelevant_by_name'],
              exported[T['stale']]['irrelevant_comment']],
    'alive': [exported[T['alive']]['irrelevant_at'], exported[T['alive']]['irrelevant_comment']],
}

# Шаблон регламента: неактуальный — на паузе, копий не делает.
template = db.create_task('Регламент', None, 'task', None, U['boss'], assignee_ids=[U['worker']],
                          requester_role='sv', is_regulation=True, recurrence_type='daily',
                          recurrence_interval=1, project_id=board)['id']
sql("UPDATE tasks SET recurrence_next_at = %s WHERE id = %s", (now - timedelta(hours=1), template))
db.set_task_irrelevant(template, U['root'], 'super_admin', True, 'Регламент отменили')
db.materialize_due_regulation_tasks()
result['regulation_copies'] = sql("SELECT COUNT(*) FROM tasks WHERE regulation_parent_id = %s", (template,), 'one')[0]

# Возврат: на прежнее место, комментарий по желанию, в «Истории» оба шага.
# Правка оценки выше законно сдвинула updated_at — сверяем с тем, что было перед возвратом.
before_restore = updated_at('stale')
restored = db.set_task_irrelevant(T['stale'], U['root'], 'super_admin', False)
result['restored'] = [restored['updated'], restored['irrelevant'], restored['status']]
result['restore_again'] = db.set_task_irrelevant(T['stale'], U['root'], 'super_admin', False)['updated']
result['updated_at_kept_after_restore'] = updated_at('stale') == before_restore
history = listing('worker', task_id=T['stale'])['tasks'][0]['history']
result['history'] = [[item['status_code'], item['comment'], item['changed_by_name']] for item in history]
result['log_rows'] = [list(row) for row in sql(
    "SELECT is_irrelevant, comment FROM task_irrelevance_changes WHERE task_id = %s ORDER BY id", (T['stale'],), 'all')]
result['take_after_restore'] = db.update_task_status(T['stale'], U['worker'], 'sv', 'in_progress')['status']
result['list_after_restore'] = names(listing('worker', only_my=True)['tasks'])
print('RESULT ' + json.dumps(result, ensure_ascii=False, default=str))
'''


@unittest.skipUnless(PORT, 'TASK_PROJECTS_TEST_PORT — порт одноразового локального Postgres')
class IrrelevantTasksTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg2

        name = 'otp_task_irrelevant_' + uuid.uuid4().hex[:10]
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

    def test_scenario_starts_from_live_tasks(self):
        # Без этого «после» ничего бы не доказывало: до переноса задачи на виду везде.
        before = self.result['before']
        self.assertEqual(before['needs_worker'], 3)
        self.assertEqual(before['bell_worker'], ['alive', 'soon', 'stale'])
        self.assertEqual(before['reminders'], ['soon'])
        self.assertEqual(before['waiting_worker'], 3)

    def test_only_super_admin_moves_and_comment_is_required(self):
        rights = self.result['rights']
        for login in ('worker', 'boss', 'admin'):
            self.assertEqual(rights[login], 'PermissionError:ONLY_SUPER_ADMIN_IRRELEVANT', login)
        self.assertEqual(rights['restore_by_admin'], 'PermissionError:ONLY_SUPER_ADMIN_IRRELEVANT')
        self.assertEqual(rights['no_comment'], 'ValueError:IRRELEVANT_COMMENT_REQUIRED')
        self.assertEqual(rights['blank_comment'], 'ValueError:IRRELEVANT_COMMENT_REQUIRED')
        self.assertEqual(rights['long_comment'], 'ValueError:IRRELEVANT_COMMENT_TOO_LONG')
        self.assertEqual(rights['missing_task'], 'ValueError:TASK_NOT_FOUND')
        self.assertTrue(self.result['untouched_after_refusals'])

    def test_mark_is_a_flag_over_the_status(self):
        marked = self.result['marked']
        self.assertTrue(marked['updated'])
        self.assertEqual([marked['status'], marked['is_backlog']], ['assigned', False])
        self.assertEqual(marked['by']['name'], 'Root')
        # Комментарий — без лишних пробелов по краям.
        self.assertEqual(marked['comment'], 'Дубль задачи HR-7')
        self.assertTrue(marked['has_at'])
        # Повтор ничего не переписывает.
        self.assertEqual(self.result['again'], [False, 'Дубль задачи HR-7'])
        self.assertEqual(self.result['row'], ['assigned', False, True, 'Дубль задачи HR-7'])
        self.assertTrue(self.result['updated_at_kept'])

    def test_irrelevant_task_does_not_move_along_the_cycle(self):
        frozen = self.result['frozen']
        self.assertEqual(frozen['take'], 'ValueError:TASK_IRRELEVANT')
        self.assertEqual(frozen['backlog'], 'ValueError:TASK_IRRELEVANT')
        self.assertEqual(frozen['score'], 'ValueError:TASK_IRRELEVANT')
        self.assertEqual(frozen['fired_move'], 'ValueError:TASK_IRRELEVANT')
        # Оценку и сроки — можно: это не перенос.
        self.assertTrue(frozen['estimate'])

    def test_list_hides_irrelevant_unless_asked(self):
        lst = self.result['list']
        self.assertEqual(lst['default'], ['alive'])
        self.assertEqual(lst['default_filter'], 'exclude')
        self.assertEqual(lst['only'], ['soon', 'stale'])
        self.assertEqual(lst['include'], ['alive', 'soon', 'stale'])
        # По номеру — всегда: ссылка, колокол, карточка за числом «Аналитики».
        self.assertEqual(lst['by_id'], ['stale'])
        self.assertEqual(lst['by_id_filter'], 'include')
        self.assertEqual(lst['by_ids'], ['alive', 'stale'])
        self.assertEqual(lst['bogus'], 'ValueError:INVALID_TASK_IRRELEVANT_FILTER')
        self.assertEqual(lst['backlog_tab'], [])
        card = self.result['card_irrelevant']
        self.assertEqual(card['comment'], 'Дубль задачи HR-7')
        self.assertEqual(card['by']['name'], 'Root')

    def test_summary_counts_irrelevant_separately(self):
        # Живые: alive (просрочена) и регламент ещё не создан; неактуальные: stale, soon, fired.
        self.assertEqual(self.result['summary'], {'total': 1, 'overdue': 1, 'irrelevant': 3, 'in_progress': 0})

    def test_irrelevant_task_disturbs_no_one(self):
        after = self.result['after']
        self.assertEqual(after['needs_worker'], 1)
        self.assertEqual(after['bell_worker'], ['alive'])
        self.assertEqual(after['reminders'], [])
        self.assertEqual(after['waiting_worker'], 1)
        self.assertEqual(self.result['analytics'], ['alive'])
        self.assertEqual(self.result['regulation_copies'], 0)

    def test_export_carries_the_mark(self):
        self.assertEqual(self.result['export']['stale'], [True, 'Root', 'Дубль задачи HR-7'])
        self.assertEqual(self.result['export']['alive'], [None, None])

    def test_restore_puts_task_back_and_history_tells_why(self):
        self.assertEqual(self.result['restored'], [True, None, 'assigned'])
        self.assertFalse(self.result['restore_again'])
        self.assertTrue(self.result['updated_at_kept_after_restore'])
        self.assertEqual(self.result['history'], [
            ['assigned', None, 'Boss'],
            ['irrelevant', 'Дубль задачи HR-7', 'Root'],
            ['relevant', None, 'Root'],
        ])
        self.assertEqual(self.result['log_rows'], [[True, 'Дубль задачи HR-7'], [False, None]])
        self.assertEqual(self.result['take_after_restore'], 'in_progress')
        self.assertEqual(self.result['list_after_restore'], ['alive', 'stale'])


if __name__ == '__main__':
    unittest.main()
