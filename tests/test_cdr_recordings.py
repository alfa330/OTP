# -*- coding: utf-8 -*-
"""Запись звонка прямо в «Касаниях» и быстрый заказ записей мосту (15.12.2026).

Отдел продаж: «в «Касаниях» при нажатии на звонок запись не открывается на сайте
http://192.168.88.251/», а в «Журнале оценок» записи приезжают с задержкой в две-три минуты.
Что закреплено:
  * наружу ссылка на запись — адрес плеера раздела, а не станции: в таблице, в «Сделках» и в
    файлах Excel;
  * нажатие: готовая запись — ссылка сразу, иначе заказ, первый в очереди; отказ сказан словами, запись до
    переезда АТС объясняется иначе, чем пропавшая;
  * опрос моста: с `wait` портал держит ответ, пока заказа нет, и отдаёт по одному; мост до 1.8.0
    получает партию сразу, как раньше;
  * мост: записи везёт свой поток, основной цикл о них больше не спрашивает, портал без длинного
    опроса не получает шторма запросов.

Сети и базы нет: слой `queries` подменён двойником; SQL очереди — на настоящем Postgres,
tests/test_cdr_recording_queue_postgres.py. Телефоны учебные (7XX555XXXX).
"""

import json
import threading
import unittest
from contextlib import contextmanager
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from unittest import mock

from flask import Flask
from openpyxl import load_workbook

from cdr import queries as real_queries, recordings as R, routes as cdr_routes
from cdr_bridge import agent as bridge_mod
from tests import source_cache

ROOT = Path(__file__).resolve().parents[1]
TOKEN = 'test-bridge-token-0123456789'
LINKEDID = '1797256431.151727'
STATION = 'http://192.168.88.251/recordings/2026/12/15/'
REC = STATION + 'out-4242*+77015550001-6740-20261215-141100-1797256431.151727.wav'
OLD_REC = ('http://192.168.88.251/recordings/2026/11/20/'
           'out-4242*+77015550001-6740-20261120-141100-1795160000.1.wav')
PORTAL = 'https://icorehub.kz'
ADMIN = {'user_id': 7, 'name': 'Админ', 'role': 'super_admin', 'department_id': None,
         'department_code': None, 'headed_department_ids': [], 'headed_department_codes': []}


class RulesTests(unittest.TestCase):
    def test_states(self):
        self.assertEqual(R.state_of({'status': 'pending', 'error': None}), R.WAITING)
        self.assertEqual(R.state_of({'status': 'running'}), R.WAITING)
        self.assertEqual(R.state_of({'status': 'done', 'audio_path': 'b/x.wav'}), R.READY)
        self.assertEqual(R.state_of({'status': 'done', 'audio_path': None}), R.FAILED,
                         'закрыт без файла — играть нечего')
        self.assertEqual(R.state_of({'status': 'missing'}), R.MISSING)
        self.assertEqual(R.state_of({'status': 'error', 'error': '502'}), R.FAILED)
        self.assertEqual(R.state_of({'status': 'pending', 'attempts': 1, 'error': '502'}), R.FAILED,
                         'после отказа заказ ждёт повтора минуты — человеку это не «едет»')

    def test_old_station_is_explained_differently(self):
        self.assertEqual(R.message_of({'status': 'missing', 'recording_url': OLD_REC}), R.TEXT_OLD_STATION)
        self.assertEqual(R.message_of({'status': 'missing', 'recording_url': REC}), R.TEXT_MISSING)
        # В сам день переезда решает минута из имени файла, а не папка дня.
        for stamp, text in (('031500', R.TEXT_OLD_STATION), ('091500', R.TEXT_MISSING)):
            url = ('http://x/recordings/2026/12/11/external-6740-+77015550001-20261211-%s-1.1.wav' % stamp)
            self.assertEqual(R.message_of({'status': 'missing', 'recording_url': url}), text, stamp)
        self.assertEqual(R.message_of({'status': 'missing', 'recording_url': None}), R.TEXT_MISSING)
        self.assertEqual(R.message_of({'status': 'error'}), R.TEXT_FAILED)
        self.assertEqual(R.message_of({'status': 'running'}), '')

    def test_station_moved_at_the_same_moment_the_day_rewrite_uses(self):
        self.assertIn(R.STATION_MOVED_AT, real_queries.STATION_SWITCHES.values())

    def test_portal_link(self):
        self.assertEqual(R.portal_link(PORTAL + '/', LINKEDID),
                         PORTAL + '/?view=touches&rec=1797256431.151727')
        self.assertNotIn('"', R.portal_link(PORTAL, '1" onclick="x'))


class _FakeCursor:
    def execute(self, sql, params=None):
        pass

    def fetchone(self):
        return (1,)

    def fetchall(self):
        return []


class _FakeDb:
    def _get_cursor(self):
        @contextmanager
        def scope():
            yield _FakeCursor()
        return scope()


class _Queries:
    """Двойник cdr.queries для ручек записи. Лишнее имя — падение, а не молчаливый None."""

    def __init__(self, ctx=ADMIN):
        self.ctx = ctx
        self.touch = {'linkedid': LINKEDID, 'phone': '7015550001', 'ext': '6740',
                      'started_at': datetime(2026, 12, 15, 14, 11, 0), 'call_type': 'Исходящий',
                      'talk_seconds': 160, 'recording_url': REC, 'hangup_side': ''}
        self.job = {'id': 31, 'linkedid': LINKEDID, 'recording_url': REC, 'imported_call_id': None,
                    'status': 'pending', 'attempts': 0, 'audio_path': None, 'error': None,
                    'requested_by': 7}
        self.ordered = []
        self.claims = []
        self.queue = []
        self.marks = []
        self.last_seen = '2026-12-15T14:10:40'

    def load_access_context(self, cursor, user_id):
        return dict(self.ctx)

    def load_directory(self, cursor):
        return {'6740': {'periods': [{'since': None, 'name': 'Учебный Оператор', 'direction': 'Основа ОП'}]}}

    def directory_updated_at(self, cursor):
        return datetime(2026, 12, 15, 9, 0, 0)

    def now_almaty(self):
        return datetime(2026, 12, 15, 14, 11, 0)

    def today_almaty(self):
        return date(2026, 12, 15)

    def agent_state(self, cursor):
        return {'connected': True, 'last_seen_at': self.last_seen}

    def touch_by_linkedid(self, cursor, linkedid):
        return dict(self.touch) if self.touch and linkedid == self.touch['linkedid'] else None

    def order_recording(self, cursor, linkedid, recording_url, requested_by, again=False):
        self.ordered.append((linkedid, recording_url, requested_by, again))
        return dict(self.job)

    def audio_job(self, cursor, job_id):
        return dict(self.job) if job_id == self.job['id'] else None

    def mark_audio_done(self, cursor, job_id, audio_path, audio_bytes):
        self.marks.append(('done', job_id, audio_path, audio_bytes))
        self.job.update(status='done', audio_path=audio_path, error=None)

    def mark_audio_failed(self, cursor, job_id, error, missing=False):
        self.marks.append(('failed', job_id, error, missing))
        self.job.update(status='missing' if missing else 'pending', error=error)

    def claim_audio_jobs(self, cursor, agent_id, limit=3):
        # queue — что очередь ответит на каждый взгляд по порядку: заказ или None («пусто»).
        self.claims.append((agent_id, limit))
        job = self.queue.pop(0) if self.queue else None
        return [job] if job else []


class _RouteCase(unittest.TestCase):
    def setUp(self):
        self.queries = _Queries()
        for patcher in (mock.patch.object(cdr_routes, 'queries', self.queries),
                        mock.patch.object(cdr_routes.schema, 'schema_is_ready', lambda cursor: True),
                        mock.patch.object(cdr_routes.config, 'agent_keys_raw', lambda: ''),
                        mock.patch.object(cdr_routes.config, 'agent_token', lambda: TOKEN)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.signed = []
        self.client = self.make_client()

    def make_client(self, sign_audio='default', portal_url=PORTAL, archived_audio=None, copy_archived_audio=None):
        def sign(audio_path):
            self.signed.append(audio_path)
            return 'https://storage.test/%s?sig=1' % audio_path
        app = Flask(__name__)
        app.register_blueprint(cdr_routes.build_cdr_blueprint(
            db=_FakeDb(), require_api_key=lambda fn: fn,
            build_cors_preflight_response=lambda: ('', 204),
            resolve_requester=lambda: (7, None, None),
            sign_audio=sign if sign_audio == 'default' else sign_audio,
            audio_ttl_seconds=900, portal_url=portal_url,
            archived_audio=archived_audio, copy_archived_audio=copy_archived_audio))
        app.config['TESTING'] = True
        return app.test_client()

    def order(self, client=None, **body):
        return (client or self.client).post('/api/cdr/recording', json=dict({'linkedid': LINKEDID}, **body))


class OrderTests(_RouteCase):
    def test_click_orders_the_station_file_and_says_wait(self):
        response = self.order()
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        data = response.get_json()
        self.assertEqual((data['id'], data['state'], data['bridge_connected']), (31, 'waiting', True))
        self.assertNotIn('url', data)
        # Заказ — по ссылке станции из базы, от имени нажавшего.
        self.assertEqual(self.queries.ordered, [(LINKEDID, REC, 7, False)])
        self.assertEqual(data['call'], {
            'linkedid': LINKEDID, 'phone': '7015550001', 'started_at': '2026-12-15 14:11:00', 'ext': '6740',
            'operator': 'Учебный Оператор', 'direction': 'Основа ОП', 'call_type': 'Исходящий',
            'talk_seconds': 160})
        self.assertNotIn('192.168', response.get_data(as_text=True), 'адрес станции наружу не уходит')

    def test_ready_recording_comes_with_a_link_at_once(self):
        self.queries.job.update(status='done', audio_path='bucket/Uploads/freepbx-1.wav')
        data = self.order().get_json()
        self.assertEqual(data['state'], 'ready')
        self.assertEqual(data['url'], 'https://storage.test/bucket/Uploads/freepbx-1.wav?sig=1')
        self.assertEqual(data['expires_in'], 900)
        self.assertEqual(self.signed, ['bucket/Uploads/freepbx-1.wav'])

    def test_ready_without_a_signer_is_a_refusal_not_an_empty_player(self):
        self.queries.job.update(status='done', audio_path='bucket/x.wav')
        for signer in (None, lambda path: None):
            data = self.order(self.make_client(sign_audio=signer)).get_json()
            self.assertEqual((data['state'], data['message']), ('failed', R.TEXT_FAILED))
            self.assertNotIn('url', data)

    def test_again_is_passed_only_when_asked_explicitly(self):
        self.order(again=True)
        self.order(again='1')
        self.order()
        self.assertEqual([item[3] for item in self.queries.ordered], [True, False, False])

    def test_call_without_talk_is_not_ordered(self):
        self.queries.touch['talk_seconds'] = 0
        data = self.order().get_json()
        self.assertEqual((data['state'], data['message'], data['id']), ('missing', R.TEXT_NO_TALK, None))
        self.assertEqual(self.queries.ordered, [], 'файл такого звонка пуст — мост за ним не ходит')

    def test_unknown_call_and_empty_body(self):
        self.assertEqual(self.client.post('/api/cdr/recording', json={'linkedid': '9.9'}).status_code, 404)
        self.assertEqual(self.client.post('/api/cdr/recording', json={}).status_code, 400)
        self.assertEqual(self.queries.ordered, [])

    def test_silent_bridge_is_named(self):
        self.queries.last_seen = '2026-12-15T13:00:00'
        self.assertIs(self.order().get_json()['bridge_connected'], False)

    def test_section_stays_closed_for_strangers(self):
        self.queries.ctx = dict(ADMIN, role='operator', department_code='op')
        self.assertEqual(self.order().status_code, 403)
        self.assertEqual(self.client.get('/api/cdr/recording/31').status_code, 403)
        self.assertEqual(self.queries.ordered, [])


class StateTests(_RouteCase):
    def state(self, job_id=31):
        return self.client.get('/api/cdr/recording/%d' % job_id)

    def test_waiting_then_ready(self):
        self.assertEqual(self.state().get_json(), {'id': 31, 'state': 'waiting', 'bridge_connected': True})
        self.queries.job.update(status='done', audio_path='bucket/x.wav')
        self.assertEqual(self.state().get_json()['url'], 'https://storage.test/bucket/x.wav?sig=1')

    def test_refusals_are_explained(self):
        self.queries.job.update(status='missing')
        self.assertEqual(self.state().get_json(), {'id': 31, 'state': 'missing', 'message': R.TEXT_MISSING})
        self.queries.job.update(recording_url=OLD_REC)
        self.assertEqual(self.state().get_json()['message'], R.TEXT_OLD_STATION)
        self.queries.job.update(status='pending', attempts=1, error='сервер записей ответил 502')
        data = self.state().get_json()
        self.assertEqual((data['state'], data['message']), ('failed', R.TEXT_FAILED))
        self.assertNotIn('502', self.state().get_data(as_text=True), 'техническую причину человеку не показываем')

    def test_unknown_order(self):
        self.assertEqual(self.state(99).status_code, 404)


class BeforeMoveRouteTests(_RouteCase):
    """Запись до переезда АТС (11.12.2026) — из архива сразу, без моста (cdr/before_move.py).

    18.12.2026: мост завис, и старые записи ждали его без конца, хотя станция их не отдаст: до
    переезда она их не писала, а в архиве в облаке они лежали."""

    DEC7 = ('http://192.168.88.251/recordings/2026/12/07/'
            'out-4242*+77015550001-6740-20261207-101500-1796600000.1.wav')
    ARCHIVED = ('otp-freepbx-archive/2026/12/07/out-4242*+77015550001-6740-20261207-101500-1796600000.1.wav',
                1103084)

    def setUp(self):
        super().setUp()
        self.queries.touch['recording_url'] = self.DEC7
        self.queries.job['recording_url'] = self.DEC7
        self.asked = []
        self.answer = self.ARCHIVED

    def archive_client(self):
        def archived_audio(recording_url):
            self.asked.append(recording_url)
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer
        return self.make_client(archived_audio=archived_audio,
                                copy_archived_audio=lambda *args: self.fail('«Касаниям» копия не нужна'))

    def test_click_plays_the_archive_at_once(self):
        data = self.order(self.archive_client()).get_json()
        self.assertEqual((data['state'], data['url']), ('ready', 'https://storage.test/%s?sig=1' % self.ARCHIVED[0]))
        self.assertEqual(self.asked, [self.DEC7])
        self.assertEqual(self.queries.marks, [('done', 31, self.ARCHIVED[0], 1103084)])
        self.assertNotIn('bridge_connected', data, 'мост тут ни при чём — и молчащий не мешает')

    def test_absent_everywhere_is_said_at_once(self):
        self.answer = None
        data = self.order(self.archive_client()).get_json()
        self.assertEqual((data['state'], data['message']), ('missing', R.TEXT_OLD_STATION))
        self.assertEqual([mark[0] for mark in self.queries.marks], ['failed'])
        self.assertIs(self.queries.marks[0][3], True, '«нет файла» — финал, мосту не передаётся')

    def test_archive_outage_waits_for_the_bridge_as_before(self):
        self.answer = RuntimeError('403 Forbidden')
        data = self.order(self.archive_client()).get_json()
        self.assertEqual((data['state'], data['bridge_connected']), ('waiting', True))
        self.assertEqual(self.queries.marks, [])

    def test_waiting_old_order_settles_on_the_next_look(self):
        """Заказ, поставленный до выкладки, ждёт моста: опрос экрана решает его сам."""
        client = self.archive_client()
        data = client.get('/api/cdr/recording/31').get_json()
        self.assertEqual((data['state'], data['url']), ('ready', 'https://storage.test/%s?sig=1' % self.ARCHIVED[0]))

    def test_new_station_and_settled_orders_are_not_looked_up(self):
        self.queries.touch['recording_url'] = self.queries.job['recording_url'] = REC
        client = self.archive_client()
        self.assertEqual(self.order(client).get_json()['state'], 'waiting')
        self.queries.job.update(recording_url=self.DEC7, status='missing')
        self.assertEqual(client.get('/api/cdr/recording/31').get_json()['state'], 'missing')
        self.queries.job.update(status='pending', attempts=1, error='сервер записей ответил 502')
        self.assertEqual(client.get('/api/cdr/recording/31').get_json()['state'], 'failed')
        self.assertEqual(self.asked, [], 'в архив — только за ждущей записью до переезда')
        self.assertEqual(self.queries.marks, [])


class LongPollTests(_RouteCase):
    JOB = {'id': 5, 'linkedid': LINKEDID, 'recording_url': REC, 'attempts': 1}

    def poll(self, **body):
        return self.client.post('/api/cdr/agent/audio_poll', json=dict({'agent_id': 'gw-1'}, **body),
                                headers={'X-Agent-Token': TOKEN})

    def setUp(self):
        super().setUp()
        self.now = 100.0
        self.slept = []

        def sleep(seconds):
            self.slept.append(seconds)
            self.now += seconds
        clock = mock.Mock(monotonic=lambda: self.now, sleep=sleep)
        patcher = mock.patch.object(cdr_routes, 'time', clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_waiting_bridge_gets_the_job_as_soon_as_it_appears(self):
        self.queries.queue = [None, None, dict(self.JOB)]     # два пустых взгляда, потом заказ
        data = self.poll(wait=20).get_json()
        self.assertEqual(data, {'jobs': [{'id': 5, 'linkedid': LINKEDID, 'recording_url': REC}], 'wait': 20})
        self.assertEqual(self.slept, [cdr_routes.AUDIO_RECHECK_SECONDS] * 2)
        self.assertEqual({limit for _agent, limit in self.queries.claims}, {1},
                         'по одному: срочный заказ ждёт одну чужую запись, а не партию')

    def test_empty_queue_answers_at_the_deadline(self):
        data = self.poll(wait=5).get_json()
        self.assertEqual(data, {'jobs': [], 'wait': 5})
        self.assertEqual(sum(self.slept), 5)

    def test_old_bridge_is_answered_at_once_with_a_batch(self):
        self.queries.queue = [None]
        data = self.poll().get_json()
        self.assertEqual(data, {'jobs': []}, 'без поля wait — мост до 1.8.0 его и не ждёт')
        self.assertEqual(self.slept, [])
        self.assertEqual(self.queries.claims, [('gw-1', cdr_routes.AUDIO_JOBS_PER_POLL)])

    def test_wait_is_capped_and_garbage_is_no_wait(self):
        self.assertEqual(self.poll(wait=10 ** 6).get_json()['wait'], cdr_routes.AUDIO_WAIT_MAX_SECONDS)
        self.assertEqual(self.poll(wait=-4).get_json()['wait'], 0)
        for garbage in ('сколько-нибудь', float('nan'), [], {}):
            self.assertIsNone(cdr_routes._audio_wait(garbage), garbage)


class LinkTests(_RouteCase):
    """Ссылка на запись наружу — адрес плеера раздела."""

    def _touch(self, talk, linkedid):
        return {'started_at': '2026-12-15 14:11:00', 'answered_at': '', 'phone': '7015550001', 'ext': '6740',
                'call_type': 'Исходящий', 'result': 'Разговор' if talk else 'Не ответил', 'talk_seconds': talk,
                'dial_seconds': 20, 'queue': '', 'recording_url': REC, 'has_recording': talk > 0,
                'linkedid': linkedid, 'legs': 1, 'queued_at': '', 'ivr_seconds': None, 'wait_seconds': None,
                'line_number': '', 'ring_ms': None}

    def setUp(self):
        super().setUp()
        rows = [self._touch(42, '1.1'), self._touch(0, '1.2')]
        for name, value in {
                'day_states': lambda *a, **k: [], 'enqueue_days': lambda *a, **k: 0,
                'line_queue_rows': lambda *a, **k: [], 'station_line_names': lambda *a, **k: {},
                'count_touches': lambda *a, **k: 2, 'park_keys': lambda *a, **k: [],
                'select_touches': lambda *a, **k: [dict(row) for row in rows],
                'iter_touches': lambda *a, **k: iter([dict(row) for row in rows]),
                'summary': lambda *a, **k: {'total': 2, 'talks': 1, 'with_recording': 1},
                'filter_values': lambda *a, **k: {}, 'operator_stats': lambda *a, **k: [],
                'daily_stats': lambda *a, **k: [], 'breakdown': lambda *a, **k: []}.items():
            setattr(self.queries, name, value)

    def test_table_rows(self):
        response = self.client.get('/api/cdr/period?date_from=2026-12-15&date_to=2026-12-15&sync=0')
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        rows = response.get_json()['touches']
        self.assertEqual(rows[0]['recording_url'], PORTAL + '/?view=touches&rec=1.1',
                         'вкладка, открытая до обновления, рисует её ссылкой — и попадает в плеер')
        self.assertEqual([row['has_recording'] for row in rows], [True, False])
        self.assertNotIn('192.168', response.get_data(as_text=True))

    def test_without_portal_url_the_station_link_stays(self):
        client = self.make_client(portal_url=None)
        rows = client.get('/api/cdr/period?date_from=2026-12-15&date_to=2026-12-15&sync=0').get_json()['touches']
        self.assertEqual(rows[0]['recording_url'], REC)

    def test_workbook_links_to_the_player_and_only_where_there_is_talk(self):
        response = self.client.get('/api/cdr/export?date_from=2026-12-15&date_to=2026-12-15')
        self.assertEqual(response.status_code, 200)
        book = load_workbook(BytesIO(response.data))
        sheet = book['Касания']
        header = [cell.value for cell in sheet[1]]
        link, has = header.index('Ссылка на запись') + 1, header.index('Есть запись') + 1
        self.assertEqual(sheet.cell(2, link).hyperlink.target, PORTAL + '/?view=touches&rec=1.1')
        self.assertEqual((sheet.cell(2, link).value, sheet.cell(2, has).value), ('запись', 'да'))
        self.assertEqual((sheet.cell(3, link).value, sheet.cell(3, has).value), (None, 'нет'))
        context = ' '.join(str(cell.value) for row in book['Контекст'].iter_rows() for cell in row if cell.value)
        self.assertIn('открывает её в iCORE', context)
        self.assertNotIn('внутренней сети', context)


class QueueChoiceTests(unittest.TestCase):
    """order_recording: какой заказ достаётся нажавшему. Запросы — двойник курсора; сами они
    проверены на настоящем Postgres (tests/test_cdr_recording_queue_postgres.py), но в CI его нет."""

    class Cursor:
        def __init__(self, rows):
            self.rows = rows
            self.log = []

        def execute(self, sql, params=None):
            self.log.append((' '.join(sql.split()), params))

        def fetchall(self):
            return self.rows

        def fetchone(self):
            return (77,)

        def writes(self):
            return [sql.split(' ')[0] for sql, _params in self.log if not sql.startswith('SELECT')]

    def choose(self, *jobs, again=False):
        rows = [(job.get('id', 1), LINKEDID, REC, job.get('imported'), job['status'], job.get('attempts', 0),
                 job.get('path'), job.get('error'), job.get('by')) for job in jobs]
        cursor = self.Cursor(rows)
        return real_queries.order_recording(cursor, LINKEDID, REC, 7, again=again), cursor

    def test_ready_recording_of_anyone_is_taken_without_a_write(self):
        job, cursor = self.choose({'id': 9, 'status': 'missing', 'by': 7},
                                  {'id': 5, 'status': 'done', 'imported': 100, 'path': 'b/x.wav'})
        self.assertEqual((job['id'], job['audio_path'], cursor.writes()), (5, 'b/x.wav', []))

    def test_coming_one_is_hurried_not_duplicated(self):
        for status in ('pending', 'running'):
            job, cursor = self.choose({'id': 5, 'status': status, 'imported': 100})
            self.assertEqual((job['id'], cursor.writes()), (5, ['UPDATE']), status)
            self.assertEqual(cursor.log[-1][1], (real_queries.AUDIO_AT_SCREEN, 5, real_queries.AUDIO_AT_SCREEN))

    def test_refused_or_absent_starts_an_order_of_its_own(self):
        for jobs in ((), ({'status': 'missing', 'imported': 100},), ({'status': 'error', 'imported': 100},),
                     ({'status': 'pending', 'attempts': 1, 'error': '502', 'imported': 100},),
                     ({'status': 'missing'},)):     # последний — разбор «Маркетинга»: ни журнала, ни человека
            job, cursor = self.choose(*jobs)
            self.assertEqual((job['id'], job['status'], cursor.writes()), (77, 'pending', ['INSERT']), jobs)
            self.assertEqual(cursor.log[-1][1], (LINKEDID, REC, None, 7, real_queries.AUDIO_AT_SCREEN))

    def test_again_restarts_only_its_own(self):
        mine = {'id': 8, 'status': 'done', 'path': 'b/gone.wav', 'by': 3}
        journal = {'id': 9, 'status': 'done', 'path': 'b/gone.wav', 'imported': 100, 'by': 3}
        job, cursor = self.choose(journal, mine, again=True)
        self.assertEqual((job['id'], job['status'], job['requested_by']), (8, 'pending', 7))
        self.assertEqual((cursor.writes(), cursor.log[-1][1][-1]), (['UPDATE'], 8))
        job, cursor = self.choose(journal, again=True)
        self.assertEqual((job['id'], cursor.writes()), (77, ['INSERT']))

    def test_people_first_then_by_time(self):
        cursor = self.Cursor([])
        real_queries.claim_audio_jobs(cursor, 'gw', 1)
        sql, params = cursor.log[0]
        self.assertIn('ORDER BY priority DESC, requested_at', sql)
        self.assertIn('CASE WHEN priority > 0 THEN %(human_stale)s ELSE %(stale)s END', sql)
        self.assertLess(params['human_stale'], params['stale'])
        self.assertLess(real_queries.AUDIO_BATCH, real_queries.AUDIO_ORDERED)
        self.assertLess(real_queries.AUDIO_ORDERED, real_queries.AUDIO_AT_SCREEN)


class BridgeThreadTests(unittest.TestCase):
    """Мост 1.8.0: записи — своим потоком."""

    def setUp(self):
        config = {'portal': 'http://portal.invalid', 'token': 'tok', 'station': 'http://127.0.0.1:8081',
                  'login': '', 'password': '', 'records': 'http://127.0.0.1:8082', 'live_interval': '0'}
        self.bridge = bridge_mod.Bridge(config, station=object())
        self.posts = []
        self.answers = {}
        self.bridge._post = self._post

    def _post(self, path, payload):
        self.posts.append((path, payload))
        answer = self.answers.get(path, {})
        if isinstance(answer, Exception):
            raise answer
        return answer

    def _records(self, status):
        response = mock.Mock(status_code=status, content=b'RIFF', headers={'Content-Type': 'audio/x-wav'})
        self.bridge.records_session = mock.Mock(get=mock.Mock(return_value=response))

    def test_round_waits_on_the_portal_and_goes_straight_back(self):
        self.answers['audio_poll'] = {'jobs': [], 'wait': 20}
        self.assertEqual(self.bridge.audio_round(), 0, 'ждал портал — пауза не нужна')
        self.assertEqual(self.posts, [('audio_poll', {'agent_id': self.bridge.agent_id,
                                                      'wait': bridge_mod.AUDIO_WAIT_SECONDS})])
        self.answers['audio_poll'] = {'jobs': [{'id': 1, 'linkedid': '1.1', 'recording_url': REC}], 'wait': 20}
        self._records(200)
        self.assertEqual(self.bridge.audio_round(), 0)
        self.assertEqual(self.posts[-1][1]['status'], 'ok')

    def test_portal_without_long_poll_is_not_stormed(self):
        self.answers['audio_poll'] = {'jobs': []}
        self.assertEqual(self.bridge.audio_round(), bridge_mod.AUDIO_PLAIN_PAUSE_SECONDS)

    def test_station_refusal_pauses_but_a_missing_file_does_not(self):
        self.answers['audio_poll'] = {'jobs': [{'id': 1, 'linkedid': '1.1', 'recording_url': REC}], 'wait': 20}
        self._records(502)
        self.assertEqual(self.bridge.audio_round(), bridge_mod.AUDIO_FAILED_PAUSE_SECONDS)
        self._records(404)
        self.assertEqual(self.bridge.audio_round(), 0, '«файла нет» — ответ, следующий заказ не ждёт')
        self.assertEqual(self.posts[-1][1]['status'], 'missing')

    def test_worker_survives_portal_outage_with_a_growing_pause(self):
        slept = []
        worker = bridge_mod.AudioWorker(self.bridge, sleep=slept.append)
        self.assertTrue(worker.daemon, 'поток гаснет вместе с мостом')
        self.answers['audio_poll'] = RuntimeError('портал перезапускается')
        for _ in range(6):
            worker.step()
        self.assertEqual(slept, [5, 10, 20, 40, 60, 60])
        self.answers['audio_poll'] = {'jobs': [], 'wait': 20}
        worker.step()
        self.assertEqual(len(slept), 6, 'портал вернулся — без паузы')
        self.answers['audio_poll'] = RuntimeError('снова')
        worker.step()
        self.assertEqual(slept[-1], 5, 'счёт отказов начинается заново')

    def test_main_loop_leaves_recordings_to_the_worker(self):
        self.bridge.audio = object()
        self.assertFalse(self.bridge.tick())
        self.assertEqual([path for path, _payload in self.posts], ['poll'])
        self.bridge.audio = None          # разовый проход (--once) забирает записи сам
        self.bridge.tick()
        self.assertEqual([path for path, _payload in self.posts][-1], 'audio_poll')

    def test_run_starts_the_worker_before_the_loop(self):
        started = []

        class Stop(Exception):
            pass
        with mock.patch.object(bridge_mod.AudioWorker, 'start', lambda worker: started.append(worker)), \
                mock.patch.object(bridge_mod.Bridge, 'tick', side_effect=KeyboardInterrupt):
            self.assertEqual(self.bridge.run(), 0)
        self.assertEqual(len(started), 1)
        self.assertIs(self.bridge.audio, started[0])

    def test_each_thread_has_its_own_portal_session(self):
        mine = self.bridge.session
        self.assertIs(self.bridge.session, mine)
        other = []
        thread = threading.Thread(target=lambda: other.extend([self.bridge.session, self.bridge.session]))
        thread.start()
        thread.join()
        self.assertIs(other[0], other[1])
        self.assertIsNot(other[0], mine, 'requests.Session на два потока не делят')
        self.assertFalse(other[0].trust_env, 'и собирается она теми же правилами')


class WiringTests(unittest.TestCase):
    """Проводка в монолите и на экранах — по тексту: монолит в тесте не поднять."""

    @classmethod
    def setUpClass(cls):
        cls.source = source_cache.monolith_flat_path().read_text(encoding='utf-8-sig')

    def body(self, name):
        text = self.source[self.source.index('def %s(' % name):]
        return text[:text.index('\n\n\n')]

    def test_human_orders_go_before_night_batches(self):
        for name in ('_cdr_random_call', '_cdr_import_touch'):
            self.assertIn('priority=cdr_queries.AUDIO_ORDERED', self.body(name), name)
        for name in ('_ai_qa_sample_cdr_import', 'sync_cdr_evaluation_calls'):
            self.assertIn('enqueue_audio_job(', self.body(name))
            self.assertNotIn('priority=', self.body(name), name)

    def test_opening_a_record_hurries_it_and_repeat_is_explicit(self):
        body = self.body('_ensure_imported_call_audio')
        self.assertIn('cdr_queries.retry_audio_job(cursor, imported_id, force=again)', body)
        self.assertIn('cdr_queries.hurry_audio_job(cursor, imported_id)', body)
        self.assertIn("again=request.args.get('again') == '1'", self.body('get_imported_call_audio_file'))

    def test_section_gets_the_signer_and_the_portal_address(self):
        wiring = self.source[self.source.index('app.register_blueprint(build_cdr_blueprint('):]
        wiring = wiring[:wiring.index('\n    ))')]
        self.assertIn('sign_audio=_signed_audio_url,', wiring)
        self.assertIn('portal_url=TASK_WEB_APP_BASE_URL,', wiring)
        self.assertIn('audio_ttl_seconds=int(AUDIO_SIGNED_URL_TTL.total_seconds()),', wiring)

    def test_no_screen_links_to_the_station_any_more(self):
        for path in ('src/components/cdr/TouchesView.jsx', 'src/components/cdr/DealsView.jsx',
                     'src/call_evaluation/main.jsx'):
            text = (ROOT / path).read_text(encoding='utf-8-sig')
            for gone in ('href={touch.recording_url}', 'lan_url', 'lanUrl', 'из внутренней сети', 'из офисной сети'):
                self.assertNotIn(gone, text, '%s: %s' % (path, gone))

    def test_link_parameter_is_one_on_the_server_and_on_the_screen(self):
        rules = (ROOT / 'src/components/cdr/recordingRules.js').read_text(encoding='utf-8')
        self.assertIn("export const RECORDING_PARAM = 'rec';", rules)
        self.assertIn('&rec=', R.portal_link(PORTAL, LINKEDID))
        app = (ROOT / 'src/App.jsx').read_text(encoding='utf-8-sig')
        self.assertEqual(app.count("if (nextView !== 'touches') url.searchParams.delete('rec');"), 2,
                         'метка живёт только в своём разделе — и в адресе, и в ссылках меню')


if __name__ == '__main__':
    unittest.main()
