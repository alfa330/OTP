# -*- coding: utf-8 -*-
"""Уведомления по заявкам в IT (IC-4, ТЗ §9) без базы: тексты, очередь Telegram, разводка.

Правила на настоящем SQL — tests/test_it_ticket_notices_postgres.py (нужен локальный Postgres, в CI
пропускается); здесь — то, что обязано держаться везде: текст как на доске, поведение очереди при
сбоях Telegram, хуки в транзакциях задачи и задание worker раз в минуту своим потоком.
"""
import re
import unittest
from datetime import datetime

from it_tickets import notices
from tests import source_cache

ROOT = source_cache.ROOT


def _read(*parts):
    return ROOT.joinpath(*parts).read_text(encoding='utf-8-sig')


def _method(source, name):
    start = source.index(f'    def {name}(')
    end = source.find('\n    def ', start + 10)
    return source[start:end if end > 0 else None]


class TextTests(unittest.TestCase):
    def test_minutes_like_the_board(self):
        # Те же примеры, что у formatSlaMinutes в tests/helpdesk_sla.test.mjs.
        self.assertEqual(notices.format_minutes(45), '45 мин')
        self.assertEqual(notices.format_minutes(60), '1 ч')
        self.assertEqual(notices.format_minutes(70), '1 ч 10 мин')
        self.assertEqual(notices.format_minutes(-125), '−2 ч 5 мин')
        self.assertEqual(notices.format_minutes(24 * 60 + 180), '1 д 3 ч')
        self.assertEqual(notices.format_minutes(None), '0 мин')

    def test_moment_today_or_with_date(self):
        now = datetime(2026, 12, 3, 9, 0)
        self.assertEqual(notices.format_moment(datetime(2026, 12, 3, 14, 26), now), '14:26')
        self.assertEqual(notices.format_moment(datetime(2026, 12, 4, 10, 5), now), '04.12 10:05')
        self.assertEqual(notices.format_moment(None, now), '')

    def test_names_and_title(self):
        self.assertEqual(notices.short_name('Иванов Иван Иванович'), 'Иванов И.')
        self.assertEqual(notices.short_name('Айгерим'), 'Айгерим')
        self.assertEqual(notices.short_name(None), '')
        self.assertEqual(notices.title('ith', 42, '  Нет   интернета '), 'ITH-42 · Нет интернета')
        self.assertEqual(notices.title(None, None, ''), 'Заявка в IT')

    def test_telegram_text_is_escaped(self):
        text = notices.telegram_html({'level': 'High', 'title': 'ITH-7 · <b>x</b>', 'body': 'a & b < c'})
        self.assertEqual(text, '🟠 <b>ITH-7 · &lt;b&gt;x&lt;/b&gt;</b>\na &amp; b &lt; c')
        self.assertEqual(notices.telegram_html({'title': 'T', 'body': ''}), '<b>T</b>\n')


class _Response:
    def __init__(self, status_code):
        self.status_code = status_code


class QueueTests(unittest.TestCase):
    """send_pending — без базы: fetch/mark/send подменены."""

    def _run(self, items, answers, link=lambda item: 'https://portal.test/?view=tasks&task=ITH-1'):
        marks, sent = [], []

        def send(chat_id, text, markup):
            sent.append((chat_id, markup))
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return _Response(answer)

        stats = notices.send_pending(fetch=lambda limit: list(items), mark=lambda i, state: marks.append((i, state)),
                                     send=send, link_for=link)
        return stats, marks, sent

    @staticmethod
    def _item(notice_id, chat_id=500, live=True):
        return {'id': notice_id, 'task_id': 9, 'kind': 'warn', 'body': 'b', 'chat_id': chat_id, 'title': 't',
                'key': 'ITH-1', 'level': 'High', 'live': live}

    def test_live_with_chat_is_sent_rest_dropped_without_sending(self):
        stats, marks, sent = self._run([self._item(1, live=False), self._item(2, chat_id=None), self._item(3)],
                                       [200])
        self.assertEqual(stats, {'sent': 1, 'dropped': 2, 'retry': 0})
        self.assertEqual(marks, [(1, 'dropped'), (2, 'dropped'), (3, 'sent')])
        self.assertEqual(sent, [(500, {'inline_keyboard': [[{'text': 'Открыть заявку',
                                                             'url': 'https://portal.test/?view=tasks&task=ITH-1'}]]})])

    def test_blocked_bot_is_dropped_and_the_queue_goes_on(self):
        stats, marks, _ = self._run([self._item(1), self._item(2), self._item(3)], [403, 400, 200])
        self.assertEqual(marks, [(1, 'dropped'), (2, 'dropped'), (3, 'sent')])
        self.assertEqual(stats['sent'], 1)

    def test_network_error_retries_and_stops_the_batch(self):
        stats, marks, sent = self._run([self._item(1), self._item(2)], [TimeoutError('read timed out')])
        self.assertEqual((marks, len(sent)), ([(1, 'retry')], 1))
        self.assertEqual(stats['retry'], 1)

    def test_telegram_failure_retries_and_429_waits(self):
        self.assertEqual(self._run([self._item(1), self._item(2)], [502])[1], [(1, 'retry')])
        stats, marks, sent = self._run([self._item(1), self._item(2)], [429])
        self.assertEqual((stats, marks, len(sent)), ({'sent': 0, 'dropped': 0, 'retry': 0}, [], 1))

    def test_message_goes_without_a_link_if_the_link_fails(self):
        def broken(item):
            raise RuntimeError('Working outside of request context.')

        stats, _, sent = self._run([self._item(1)], [200], link=broken)
        self.assertEqual((stats['sent'], sent[0][1]), (1, None))


class RulesTests(unittest.TestCase):
    def test_every_kind_has_a_liveness_rule(self):
        # Вид без ветки в RELEVANT_SQL никогда не был бы живым — ни в колоколе, ни в Telegram.
        for kind in notices.KINDS:
            self.assertIn(f"WHEN '{kind}' THEN", notices.RELEVANT_SQL, kind)
        schema = _read('db', 'schema.py')
        table = re.search(r'CREATE TABLE IF NOT EXISTS it_ticket_notices \(.*?\n\s*\);', schema, re.S).group(0)
        self.assertIn("CHECK (kind IN (%s))" % ', '.join(f"'{kind}'" for kind in notices.KINDS), table)

    def test_queue_and_bell_share_one_rule(self):
        source = _read('it_tickets', 'notices.py')
        self.assertIn('WHERE n.user_id = %(user_id)s AND n.read_at IS NULL AND n.bell AND {RELEVANT_SQL}', source)
        self.assertIn('COALESCE({RELEVANT_SQL}, FALSE) AS live', source)


class WiringTests(unittest.TestCase):
    """Хуки — в той же транзакции, что задача; Telegram — только заданием worker."""

    @classmethod
    def setUpClass(cls):
        cls.tasks_db = _read('db', 'tasks.py')
        cls.bot = _read('bot_schedule2.py')

    def test_new_ticket_notice_after_assignees_in_create_task(self):
        create = _method(self.tasks_db, 'create_task')
        sync = create.index('self._sync_task_assignees_tx(cursor, task_id, assignee_ids_norm, added_by=created_by_id)')
        hook = create.index('it_notices.on_created_tx(cursor, task_id, it_level_norm, creator_id=created_by_id,')
        self.assertLess(sync, hook, 'исполнители задачи уже записаны — их не будим второй раз')
        self.assertIn('if it_level_norm and it_sla and not is_backlog_norm:', create)

    def test_relevel_in_edit_notifies_the_requester(self):
        edit = _method(self.tasks_db, 'edit_task')
        relevel = edit.index('it_sla_rules.relevel_tx(cursor, task_id, it_level_new, requester_id)')
        notify = edit.index('it_notices.on_relevel_tx(cursor, task_id, level_before[0], it_level_new,')
        self.assertLess(edit.index('SELECT level FROM it_ticket_sla WHERE task_id = %s'), relevel,
                        'прежний уровень читаем до смены')
        self.assertLess(relevel, notify)

    def test_answer_resumes_waiting_for_user(self):
        message = _method(self.tasks_db, 'create_task_message')
        answer = message.index("elif kind_norm == 'answer':\n                cursor.execute(\"\"\"\n"
                               "                    UPDATE tasks")
        self.assertIn('it_sla_rules.resume_on_answer_tx(cursor, task_id, requester_id, now)', message[answer:])

    def test_route_passes_the_level_and_sends_nothing(self):
        routes = _read('tasks', 'routes.py')
        route = routes[routes.index('def update_task_sla(task_id):'):]
        route = route[:route.index('@bp.route')]
        self.assertIn("level=str(data.get('level') or '').strip() or None,", route)
        self.assertNotIn('_send_telegram', route, 'Telegram в обработчике — только фоном')

    def test_worker_job_every_minute_on_its_own_thread(self):
        self.assertIn("_IT_TICKET_NOTICES_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix='it-ticket-notices')",
                      self.bot)
        self.assertIn('return await loop.run_in_executor(_IT_TICKET_NOTICES_POOL, it_ticket_notices_job)', self.bot)
        job = self.bot[self.bot.index('        run_it_ticket_notices_async,'):]
        job = job[:job.index(')\n')]
        self.assertIn("CronTrigger(minute='*', timezone=ZoneInfo('Asia/Almaty'))", job)
        self.assertIn("id='it_ticket_notices'", job)
        # Вне запроса ссылку строим от адреса из настроек: _build_current_task_deep_link читает заголовки запроса.
        body = self.bot[self.bot.index('def it_ticket_notices_job():'):self.bot.index('async def run_it_ticket_notices_async')]
        self.assertIn("_build_task_deep_link(item['task_id'], task_key=item.get('key'))", body)
        self.assertNotIn('_build_current_task_deep_link', body)

    def test_bell_hides_it_tickets_with_tasks(self):
        self.assertIn("hidden_sources = () if can_see_tasks else ('tasks', 'it_tickets', 'task_board_requests', "
                      "'task_board_access')", self.bot)

    def test_bell_trigger_wakes_holders_when_the_task_changes(self):
        schema = _read('db', 'schema.py')
        tasks_branch = schema[schema.index("ELSIF TG_TABLE_NAME = 'tasks' THEN"):]
        tasks_branch = tasks_branch[:tasks_branch.index("ELSIF TG_TABLE_NAME = 'it_ticket_notices' THEN")]
        self.assertIn("IF to_regclass('it_ticket_notices') IS NOT NULL THEN", tasks_branch)
        self.assertIn('WHERE n.task_id = NEW.id AND n.read_at IS NULL AND n.bell);', tasks_branch)


if __name__ == '__main__':
    unittest.main()
