# -*- coding: utf-8 -*-
"""Записи разговоров ОП для журнала оценок: заказ → мост → облако.

Что закреплено:
  * запись признаётся записью этого звонка и этого оператора только при совпадении
    внутреннего номера и клиента (external-/out-) либо uniqueid файла с linkedid (q-):
    станция подставляет ссылку по номеру клиента и у трети входящих отдаёт файл чужого
    агента той же группы вызова;
  * мост ходит за файлом ТОЛЬКО через локальный прокси записей (хост из ссылки станции
    отбрасывается), 404 — финальный «missing», прочее — «error»; наружу не бросает;
  * ручки моста: заказы выдаются партиями, приём записи кладёт файл через store_audio,
    отказ фиксируется, без store_audio приём отказывает, а мусор в base64 — 400;
  * проводка в монолите: источник 'cdr' у звонковых направлений ОП, обе кнопки
    (журнал и «ИИ-оценка») ветвятся на отдел продаж, store_audio передан разделу.
"""

import base64
import json
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from flask import Flask

from cdr import routes as cdr_routes, touches as T
from cdr_bridge import agent as bridge_mod
from tests import source_cache

ROOT = Path(__file__).resolve().parents[1]
TOKEN = 'test-bridge-token-0123456789'
LINKEDID = '1789533127.1074887'
REC = 'http://192.168.88.251/recordings/2026/09/16/'


class RecordingOwnershipTests(unittest.TestCase):
    def test_agent_leg_matches_ext_and_client(self):
        url = REC + 'external-6728-+77773714269-20260916-093225-1789533145.1074889.wav'
        self.assertTrue(T.recording_belongs_to(url, '6728', '7773714269', LINKEDID))
        # чужой агент той же группы вызова — файл не этого оператора
        self.assertFalse(T.recording_belongs_to(url, '6665', '7773714269', LINKEDID))
        # другой клиент
        self.assertFalse(T.recording_belongs_to(url, '6728', '7001112233', LINKEDID))

    def test_outgoing_leg_matches_ext_and_client(self):
        url = REC + 'out-4503*+77474491762-6665-20260916-000617-1789499177.1073847.wav'
        self.assertTrue(T.recording_belongs_to(url, '6665', '7474491762', '1789499177.1073847'))
        self.assertFalse(T.recording_belongs_to(url, '6360', '7474491762', '1789499177.1073847'))

    def test_queue_leg_is_tied_to_the_call_by_uniqueid(self):
        url = REC + 'q-3041-+77056864862-20260916-011548-1789503348.1073940.wav'
        self.assertTrue(T.recording_belongs_to(url, '6665', '7056864862', '1789503348.1073940'))
        self.assertFalse(T.recording_belongs_to(url, '6665', '7056864862', '1789503412.1073950'))

    def test_garbage_is_not_trusted(self):
        self.assertFalse(T.recording_belongs_to('', '6665', '7056864862', LINKEDID))
        self.assertFalse(T.recording_belongs_to(REC + 'unknown-form.wav', '6665', '7056864862', LINKEDID))
        self.assertFalse(T.recording_belongs_to(REC + 'external-6665-+77056864862-20260916-011548-1.1.wav',
                                                '', '7056864862', LINKEDID))


class _Response:
    def __init__(self, status=200, content=b'', content_type='audio/x-wav'):
        self.status_code = status
        self.content = content
        self.headers = {'Content-Type': content_type} if content_type else {}


class _RecordsSession:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.urls = []

    def get(self, url, timeout=None):
        self.urls.append(url)
        if self.error:
            raise self.error
        return self.response


class BridgeAudioTests(unittest.TestCase):
    def setUp(self):
        self.posts = []
        config = {'portal': 'http://portal', 'token': 'tok', 'station': 'http://127.0.0.1:8081',
                  'login': '', 'password': '', 'records': 'http://127.0.0.1:8082',
                  'live_interval': '0'}
        self.bridge = bridge_mod.Bridge(config, station=object())
        self.bridge._post = lambda path, payload: self.posts.append((path, payload)) or {'jobs': []}

    def job(self, url=REC + 'external-6728-+77773714269-20260916-093225-1789533145.1074889.wav'):
        return {'id': 7, 'linkedid': LINKEDID, 'recording_url': url}

    def test_file_goes_to_the_portal_as_base64_via_the_local_proxy(self):
        self.bridge.records_session = _RecordsSession(_Response(200, b'RIFF....WAVE'))
        self.assertTrue(self.bridge.do_audio(self.job()))
        # хост станции отброшен, путь ушёл в прокси записей на шлюзе
        self.assertEqual(self.bridge.records_session.urls, [
            'http://127.0.0.1:8082/rec/recordings/2026/09/16/'
            'external-6728-+77773714269-20260916-093225-1789533145.1074889.wav'])
        path, payload = self.posts[-1]
        self.assertEqual(path, 'audio')
        self.assertEqual(payload['status'], 'ok')
        self.assertEqual(payload['job_id'], 7)
        self.assertEqual(payload['content_type'], 'audio/x-wav')
        self.assertEqual(base64.b64decode(payload['audio_b64']), b'RIFF....WAVE')
        self.assertEqual(payload['bytes'], 12)

    def test_missing_file_is_final_and_other_errors_are_not(self):
        self.bridge.records_session = _RecordsSession(_Response(404, b''))
        self.assertFalse(self.bridge.do_audio(self.job()))
        self.assertEqual(self.posts[-1][1]['status'], 'missing')
        self.bridge.records_session = _RecordsSession(_Response(502, b''))
        self.assertFalse(self.bridge.do_audio(self.job()))
        self.assertEqual(self.posts[-1][1]['status'], 'error')
        self.bridge.records_session = _RecordsSession(error=bridge_mod.requests.exceptions.ConnectionError('нет'))
        self.assertFalse(self.bridge.do_audio(self.job()))
        self.assertIn('сервер записей', self.posts[-1][1]['error'])

    def test_bad_link_never_reaches_the_records_proxy(self):
        session = _RecordsSession(_Response(200, b'x'))
        self.bridge.records_session = session
        for url in ('http://192.168.88.251/../etc/passwd.wav', 'http://192.168.88.251/recordings/a.exe', ''):
            self.assertFalse(self.bridge.do_audio(self.job(url)))
            self.assertEqual(self.posts[-1][1]['status'], 'error')
        self.assertEqual(session.urls, [])

    def test_oversized_file_is_refused(self):
        self.bridge.records_session = _RecordsSession(_Response(200, b'x' * (bridge_mod.MAX_RECORD_BYTES + 1)))
        self.assertFalse(self.bridge.do_audio(self.job()))
        self.assertIn('размер', self.posts[-1][1]['error'])

    def test_content_type_falls_back_to_the_extension(self):
        self.bridge.records_session = _RecordsSession(_Response(200, b'x', content_type='application/octet-stream'))
        self.bridge.do_audio(self.job())
        self.assertEqual(self.posts[-1][1]['content_type'], 'audio/wav')

    def test_jobs_are_polled_and_a_broken_job_does_not_stop_the_rest(self):
        answers = iter([{'jobs': [self.job(''), self.job()]}])
        self.bridge._post = lambda path, payload: (self.posts.append((path, payload))
                                                   or (next(answers) if path == 'audio_poll' else {}))
        self.bridge.records_session = _RecordsSession(_Response(200, b'RIFF'))
        self.assertTrue(self.bridge.do_audio_jobs())
        statuses = [p['status'] for path, p in self.posts if path == 'audio']
        self.assertEqual(statuses, ['error', 'ok'])

    def test_failures_alone_are_not_work(self):
        # Иначе мост шёл бы за следующим заказом без паузы и сжигал попытки за секунды.
        self.bridge._post = lambda path, payload: (self.posts.append((path, payload))
                                                   or ({'jobs': [self.job()]} if path == 'audio_poll' else {}))
        self.bridge.records_session = _RecordsSession(_Response(403, b''))
        self.assertFalse(self.bridge.do_audio_jobs())
        self.assertEqual(self.posts[-1][1]['status'], 'error')

    def test_portal_outage_on_poll_is_not_fatal(self):
        def failing(path, payload):
            raise RuntimeError('портал лёг')
        self.bridge._post = failing
        self.assertFalse(self.bridge.do_audio_jobs())


class _FakeCursor:
    def execute(self, sql, params=None):
        pass

    def fetchone(self):
        return None

    def fetchall(self):
        return []


class _FakeDb:
    def _get_cursor(self):
        @contextmanager
        def scope():
            yield _FakeCursor()
        return scope()


class _Recorder:
    """Двойник слоя SQL для ручек записей."""

    def __init__(self):
        self.jobs = {7: {'id': 7, 'linkedid': LINKEDID, 'recording_url': REC + 'x.wav',
                         'imported_call_id': 555, 'status': 'running', 'attempts': 1}}
        self.claimed = []
        self.done = []
        self.failed = []

    def claim_audio_jobs(self, cursor, agent_id, limit=3):
        self.claimed.append((agent_id, limit))
        return [dict(self.jobs[7], attempts=1)]

    def audio_job(self, cursor, job_id):
        return self.jobs.get(job_id)

    def mark_audio_done(self, cursor, job_id, audio_path, audio_bytes):
        self.done.append((job_id, audio_path, audio_bytes))

    def mark_audio_failed(self, cursor, job_id, error, missing=False):
        self.failed.append((job_id, error, missing))


class AudioRouteTests(unittest.TestCase):
    def setUp(self):
        self.recorder = _Recorder()
        patcher = mock.patch.object(cdr_routes, 'queries', self.recorder)
        patcher.start()
        self.addCleanup(patcher.stop)
        token_patch = mock.patch.object(cdr_routes.config, 'agent_token', return_value=TOKEN)
        token_patch.start()
        self.addCleanup(token_patch.stop)
        self.stored = []

        def store_audio(linkedid, audio_bytes, content_type, imported_call_id):
            self.stored.append((linkedid, audio_bytes, content_type, imported_call_id))
            return 'bucket/Uploads/freepbx-%s.wav' % linkedid
        self.store_audio = store_audio
        self.client = self._client(store_audio)

    def _client(self, store_audio, archived_audio=None, copy_archived_audio=None):
        app = Flask(__name__)
        app.register_blueprint(cdr_routes.build_cdr_blueprint(
            db=_FakeDb(), require_api_key=lambda fn: fn,
            build_cors_preflight_response=lambda: ('', 204),
            resolve_requester=lambda: (1, None, None), store_audio=store_audio,
            archived_audio=archived_audio, copy_archived_audio=copy_archived_audio))
        app.config['TESTING'] = True
        return app.test_client()

    def post(self, path, payload, client=None):
        return (client or self.client).post(
            '/api/cdr/agent/' + path, data=json.dumps(payload),
            headers={'Content-Type': 'application/json', 'X-Agent-Token': TOKEN})

    def test_poll_hands_out_claimed_jobs(self):
        response = self.post('audio_poll', {'agent_id': 'gw-1'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()['jobs'],
                         [{'id': 7, 'linkedid': LINKEDID, 'recording_url': REC + 'x.wav'}])
        self.assertEqual(self.recorder.claimed, [('gw-1', cdr_routes.AUDIO_JOBS_PER_POLL)])

    def test_received_file_is_stored_and_the_job_closed(self):
        body = base64.b64encode(b'RIFF....WAVE').decode('ascii')
        response = self.post('audio', {'job_id': 7, 'status': 'ok', 'content_type': 'audio/x-wav',
                                       'audio_b64': body})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertEqual(self.stored, [(LINKEDID, b'RIFF....WAVE', 'audio/x-wav', 555)])
        self.assertEqual(self.recorder.done, [(7, 'bucket/Uploads/freepbx-%s.wav' % LINKEDID, 12)])

    def test_bridge_failure_is_recorded_missing_is_final(self):
        response = self.post('audio', {'job_id': 7, 'status': 'missing', 'error': 'нет файла'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.recorder.failed, [(7, 'нет файла', True)])
        self.post('audio', {'job_id': 7, 'status': 'error', 'error': 'сервер записей ответил 502'})
        self.assertEqual(self.recorder.failed[-1], (7, 'сервер записей ответил 502', False))
        self.assertEqual(self.stored, [])

    def test_garbage_and_unknown_job_are_400(self):
        self.assertEqual(self.post('audio', {'job_id': 7, 'audio_b64': '***'}).status_code, 400)
        self.assertEqual(self.post('audio', {'job_id': 99, 'audio_b64': 'QUJD'}).status_code, 400)
        self.assertEqual(self.post('audio', {'status': 'ok'}).status_code, 400)
        self.assertEqual(self.stored, [])

    def test_storage_failure_returns_the_job_to_the_queue(self):
        def broken(*args):
            raise RuntimeError('облако недоступно')
        client = self._client(broken)
        response = self.post('audio', {'job_id': 7, 'audio_b64': 'QUJD'}, client=client)
        self.assertEqual(response.status_code, 500)
        self.assertEqual(self.recorder.failed[-1][0], 7)
        self.assertFalse(self.recorder.failed[-1][2])

    def test_without_storage_the_portal_refuses(self):
        client = self._client(None)
        response = self.post('audio', {'job_id': 7, 'audio_b64': 'QUJD'}, client=client)
        self.assertEqual(response.status_code, 500)
        self.assertEqual(self.recorder.done, [])

    # ── станции файла нет — архив в облаке (переезд АТС 11.12.2026) ─────────────
    #
    # 15.12.2026: через портал архивный файл больше не идёт. На проде скачивание из облака в трети
    # случаев висело 55–208 секунд, и звонки за 1–10 декабря журнал ждал минутами.

    ARCHIVED = ('otp-archive/2026/12/05/x.wav', 1540524)

    def _archive(self, found=None, error=None, copy_error=None):
        asked = []
        self.copied = []

        def archived_audio(recording_url):
            asked.append(recording_url)
            if error:
                raise error
            return found

        def copy_archived_audio(archive_path, linkedid, imported_call_id):
            self.copied.append((archive_path, linkedid, imported_call_id))
            if copy_error:
                raise copy_error
            return 'bucket/Uploads/freepbx-%s.wav' % linkedid
        return self._client(self.store_audio, archived_audio, copy_archived_audio), asked

    def missing(self, client):
        return self.post('audio', {'job_id': 7, 'status': 'missing', 'error': 'нет файла'}, client=client)

    def test_journal_gets_a_copy_made_by_the_cloud_itself(self):
        client, asked = self._archive(found=self.ARCHIVED)
        response = self.missing(client)
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertEqual(response.get_json()['source'], 'archive')
        self.assertEqual(asked, [REC + 'x.wav'], 'в архив — по ссылке заказа')
        self.assertEqual(self.copied, [(self.ARCHIVED[0], LINKEDID, 555)], 'копия — той же строке пула')
        self.assertEqual(self.recorder.done, [(7, 'bucket/Uploads/freepbx-%s.wav' % LINKEDID, 1540524)])
        self.assertEqual(self.stored, [], 'файл через портал не идёт')
        self.assertEqual(self.recorder.failed, [], 'заказ не закрыт «нет файла»')

    def test_section_plays_the_archive_object_itself(self):
        self.recorder.jobs[7].update(imported_call_id=None, requested_by=3)
        client, _asked = self._archive(found=self.ARCHIVED)
        self.assertEqual(self.missing(client).get_json()['audio_path'], self.ARCHIVED[0])
        self.assertEqual(self.recorder.done, [(7, self.ARCHIVED[0], 1540524)])
        self.assertEqual((self.copied, self.stored), ([], []), 'слушать можно без копии — и без ожидания')

    def test_missing_everywhere_stays_missing(self):
        client, asked = self._archive(found=None)
        self.assertEqual(self.missing(client).status_code, 200)
        self.assertEqual(len(asked), 1)
        self.assertEqual(self.recorder.failed, [(7, 'нет файла', True)])
        self.assertEqual((self.copied, self.stored), ([], []))

    def test_archive_outage_keeps_the_old_answer(self):
        client, _asked = self._archive(error=RuntimeError('403 Forbidden'))
        self.assertEqual(self.missing(client).status_code, 200, 'отказ архива не роняет приём отказа моста')
        self.assertEqual(self.recorder.failed, [(7, 'нет файла', True)])
        self.assertEqual(self.recorder.done, [])

    def test_copy_that_failed_is_retried(self):
        client, _asked = self._archive(found=self.ARCHIVED, copy_error=RuntimeError('облако недоступно'))
        self.assertEqual(self.missing(client).status_code, 200)
        job_id, error, missing = self.recorder.failed[-1]
        self.assertEqual(job_id, 7)
        self.assertFalse(missing, 'запись есть — заказ вернётся мосту, а не закроется «нет файла»')
        self.assertIn('из архива', error)
        self.assertEqual(self.recorder.done, [])

    def test_journal_is_never_given_the_archive_object(self):
        """Строку журнала удаляют вместе с файлом (_delete_call_record_blob): путь в архив у неё
        стёр бы саму архивную запись. Копировать нечем — лучше «нет файла», как раньше."""
        client = self._client(self.store_audio, lambda url: self.ARCHIVED, None)
        self.missing(client)
        self.assertEqual(self.recorder.done, [])
        self.assertEqual(self.recorder.failed, [(7, 'нет файла', True)])

    def test_other_failures_never_go_to_the_archive(self):
        client, asked = self._archive(found=self.ARCHIVED)
        self.post('audio', {'job_id': 7, 'status': 'error', 'error': 'сервер записей ответил 502'}, client=client)
        self.assertEqual(asked, [], 'станция не ответила — это не «файла нет», повторит мост')
        self.assertEqual(self.recorder.failed, [(7, 'сервер записей ответил 502', False)])


OLD_REC = ('http://192.168.88.251/recordings/2026/12/07/'
           'out-4242*+77015550001-6740-20261207-101500-1796600000.1.wav')
NEW_REC = ('http://192.168.88.251/recordings/2026/12/15/'
           'out-4242*+77015550001-6740-20261215-101500-1797300000.1.wav')
ARCHIVED_OLD = ('otp-freepbx-archive/2026/12/07/out-4242*+77015550001-6740-20261207-101500-1796600000.1.wav',
                1103084)


class _JobMarks:
    """Двойник cdr.queries для cdr/before_move.py: только то, чем он закрывает заказ."""

    def __init__(self):
        self.done = []
        self.failed = []

    def mark_audio_done(self, cursor, job_id, audio_path, audio_bytes):
        self.done.append((job_id, audio_path, audio_bytes))

    def mark_audio_failed(self, cursor, job_id, error, missing=False):
        self.failed.append((job_id, error, missing))


class BeforeMoveTests(unittest.TestCase):
    """Запись до переезда АТС (11.12.2026 04:19) — из архива сразу или «нет нигде», без моста.

    18.12.2026: мост завис, и журнал оценок не открывал звонки за 7.12, хотя они лежали в архиве:
    портал шёл в архив, только услышав от моста «файла нет»."""

    def job(self, **fields):
        job = {'id': 7829, 'linkedid': LINKEDID, 'recording_url': OLD_REC, 'imported_call_id': 22913,
               'status': 'pending', 'attempts': 0, 'audio_path': None, 'error': None, 'requested_by': None}
        job.update(fields)
        return job

    def settle(self, job, found=ARCHIVED_OLD, error=None, copy_error=None, copy=True):
        from cdr import before_move
        self.marks, self.asked, self.copied = _JobMarks(), [], []
        log = mock.Mock()

        def archived_audio(recording_url):
            self.asked.append(recording_url)
            if error:
                raise error
            return found

        def copy_archived_audio(archive_path, linkedid, imported_call_id):
            self.copied.append((archive_path, linkedid, imported_call_id))
            if copy_error:
                raise copy_error
            return 'my-app-audio-uploads/uploads/freepbx-%s.wav' % linkedid
        answer = before_move.settle(_FakeDb(), self.marks, job, archived_audio,
                                    copy_archived_audio if copy else None, log)
        log.exception.assert_not_called()
        return answer

    def test_journal_record_before_the_move_is_copied_from_the_archive(self):
        state, path = self.settle(self.job())
        self.assertEqual((state, path), ('done', 'my-app-audio-uploads/uploads/freepbx-%s.wav' % LINKEDID))
        self.assertEqual(self.asked, [OLD_REC])
        self.assertEqual(self.copied, [(ARCHIVED_OLD[0], LINKEDID, 22913)], 'журналу — копия, не сам архив')
        self.assertEqual(self.marks.done, [(7829, path, 1103084)])
        self.assertEqual(self.marks.failed, [])

    def test_section_record_before_the_move_plays_the_archive_object(self):
        state, path = self.settle(self.job(imported_call_id=None, requested_by=3))
        self.assertEqual((state, path), ('done', ARCHIVED_OLD[0]))
        self.assertEqual(self.copied, [], '«Касаниям» копия не нужна')
        self.assertEqual(self.marks.done, [(7829, ARCHIVED_OLD[0], 1103084)])

    def test_orders_burnt_on_bridge_errors_are_settled_too(self):
        """11–15.12 мост не доставал станцию: заказы журнала за 1–10.12 сгорели «error», и в архив
        за ними никто не пошёл, хотя записи там есть (330 строк на 18.12)."""
        for status in ('error', 'missing', 'running'):
            state, _path = self.settle(self.job(status=status, attempts=3, error='No route to host'))
            self.assertEqual(state, 'done', status)

    def test_absent_everywhere_is_said_at_once(self):
        from cdr import before_move, recordings
        state, path = self.settle(self.job(), found=None)
        self.assertEqual((state, path), ('missing', None))
        self.assertEqual(self.marks.failed, [(7829, before_move.NOT_IN_ARCHIVE, True)], 'финал, не повтор')
        self.assertEqual(self.marks.done, [])
        self.assertEqual(recordings.message_of({'status': 'missing', 'recording_url': OLD_REC}),
                         recordings.TEXT_OLD_STATION, 'человеку — «осталась на старом хранилище»')
        # Уже закрытый «нет файла» заново не пишется: экран спрашивает часто.
        self.assertEqual(self.settle(self.job(status='missing'), found=None), ('missing', None))
        self.assertEqual(self.marks.failed, [])

    def test_archive_outage_leaves_the_order_to_the_bridge(self):
        self.assertEqual(self.settle(self.job(), error=RuntimeError('403 Forbidden')), (None, None))
        self.assertEqual((self.marks.done, self.marks.failed), ([], []), 'не ответил — не значит «нет»')

    def test_copy_failure_leaves_the_order_to_the_bridge(self):
        self.assertEqual(self.settle(self.job(), copy_error=RuntimeError('облако недоступно')), (None, None))
        self.assertEqual((self.marks.done, self.marks.failed), ([], []))
        self.assertEqual(self.settle(self.job(), copy=False), (None, None), 'копировать нечем — архив журналу не отдаём')
        self.assertEqual(self.marks.done, [])

    def test_new_station_records_still_go_to_the_bridge(self):
        self.assertEqual(self.settle(self.job(recording_url=NEW_REC)), (None, None))
        self.assertEqual(self.asked, [], 'запись новой станции везёт мост — в архиве её нет')

    def test_ready_garbage_and_empty_orders_are_left_alone(self):
        for job in (self.job(status='done', audio_path='b/x.wav'), self.job(recording_url='http://x/чужое.wav'),
                    self.job(recording_url=None), None):
            self.assertEqual(self.settle(job), (None, None), job)
            self.assertEqual(self.asked, [])

    def test_day_of_the_move_is_decided_by_the_minute(self):
        from cdr import before_move
        day = 'http://x/recordings/2026/12/11/external-6740-+77015550001-20261211-%s-1.1.wav'
        self.assertTrue(before_move.is_before_move(day % '031500'))
        self.assertFalse(before_move.is_before_move(day % '091500'))
        self.assertTrue(before_move.is_before_move('http://x/recordings/2026/11/20/q-3001-+77015550001-x.wav'),
                        'нет времени в имени — решает папка дня')


class ArchiveNameTests(unittest.TestCase):
    """Имя объекта в архиве — `ГГГГ/ММ/ДД/<файл как на станции>`, хост ссылки не важен."""

    def test_station_links_map_to_day_and_file(self):
        from cdr import archive
        name = 'out-3333*77015550001-6722-20261210-193700-1796913420.133912.wav'
        for host in ('http://192.168.88.251', 'http://185.249.195.157', ''):
            self.assertEqual(archive.object_name('%s/recordings/2026/12/10/%s' % (host, name)),
                             '2026/12/10/' + name)
        self.assertEqual(archive.object_name('http://x/recordings/2026/12/01/external-6728-%2B77015550001-'
                                             '20261201-093225-1789533145.1074889.wav'),
                         '2026/12/01/external-6728-+77015550001-20261201-093225-1789533145.1074889.wav',
                         '%-коды раскрываются: в архиве имена как на станции')
        self.assertEqual(archive.object_name('http://x/recordings/2026/12/05/q-3001-+77015550001-x.mp3'),
                         '2026/12/05/q-3001-+77015550001-x.mp3')

    def test_anything_else_is_not_looked_up(self):
        from cdr import archive
        for url in (None, '', 'http://x/recordings/2026/12/10/', 'http://x/recordings/2026/12/10/a.txt',
                    'http://x/recordings/2026/12/10/../../secret.wav', 'http://x/other/2026/12/10/a.wav',
                    'http://x/recordings/26/12/10/a.wav', 'http://x/recordings/2026/12/10/sub/a.wav',
                    'http://x/recordings/2026/12/10/.hidden.wav'):
            self.assertIsNone(archive.object_name(url), url)


class WiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = (source_cache.monolith_flat_path()).read_text(encoding='utf-8-sig')
        cls.journal = (ROOT / 'src' / 'call_evaluation' / 'main.jsx').read_text(encoding='utf-8-sig')
        cls.schema = (ROOT / 'cdr' / 'schema.py').read_text(encoding='utf-8-sig')

    def test_sales_call_directions_get_the_cdr_source(self):
        self.assertIn("CDR_RANDOM_CALL_MODELS = {'op_osnova', 'op_potok', 'op_yandex_reg'}", self.source)
        self.assertIn("elif _code == CDR_CALL_DISTRIBUTION_DEPARTMENT_CODE and _model in CDR_RANDOM_CALL_MODELS:",
                      self.source)
        self.assertIn("_source = 'cdr'", self.source)

    def test_both_buttons_branch_on_the_sales_department(self):
        journal = self.source[self.source.index('def fetch_random_evaluation_call'):]
        journal = journal[:journal.index('\n\n\n')]
        self.assertIn('CDR_CALL_DISTRIBUTION_DEPARTMENT_CODE', journal)
        self.assertIn('_cdr_random_call(', journal)
        ai_qa = self.source[self.source.index("elif department == CDR_CALL_DISTRIBUTION_DEPARTMENT_CODE:"):]
        self.assertIn('response = _cdr_random_call(', ai_qa[:800])

    def test_pool_rows_are_marked_and_audio_is_ordered_from_the_bridge(self):
        body = self.source[self.source.index('def _cdr_random_call'):]
        body = body[:body.index('\n\n\n')]
        self.assertIn('notes=f"{source}:{requester_id}:cdr"', body)
        self.assertIn('cdr_touches.recording_belongs_to(', body)
        self.assertIn('cdr_queries.enqueue_audio_job(', body)
        self.assertIn('"audio_pending": True', body)

    def test_journal_gets_the_order_state_while_the_cloud_copy_is_pending(self):
        """Пока копии в облаке нет, ручка аудио отдаёт состояние заказа: едет, не отдали, файла
        нет. Ссылка станции осталась только для вкладок, открытых до 15.12.2026: её адрес мёртв
        с переездом АТС, но без поля прежний журнал перестаёт ждать запись."""
        body = self.source[self.source.index('def _cdr_pending_recording'):]
        body = body[:body.index('\n\n\n')]
        self.assertIn("endswith(':cdr')", body)

        @contextmanager
        def cursor():
            yield object()
        job = {'status': 'missing', 'error': 'файла нет на сервере записей', 'attempts': 1, 'audio_path': None,
               'recording_url': REC.replace('09/16', '09/17') + 'out-4242*+77015550001-6740-20260917-090000-1.1.wav'}
        space = {'db': mock.Mock(_get_cursor=cursor), 'logging': mock.Mock()}
        exec(body, space)  # noqa: S102 — своя функция из своего исходника
        with mock.patch('cdr.queries.audio_job_status_for_imported', return_value=job) as lookup:
            answer = space['_cdr_pending_recording'](555, {'notes': 'random:7:cdr'})
            self.assertEqual(lookup.call_args.args[1], 555)
            self.assertEqual((answer['state'], answer['cloud'], answer['lan_url']),
                             ('missing', 'missing', job['recording_url']))
            self.assertIn('до переезда АТС', answer['message'])
            job.update(status='running', error=None)
            answer = space['_cdr_pending_recording'](555, {'notes': 'random:7:cdr'})
            self.assertEqual((answer['state'], answer['message']), ('waiting', ''))
            self.assertIsNone(space['_cdr_pending_recording'](555, {'notes': 'random:7:binotel'}))
        endpoint = self.source[self.source.index('def get_imported_call_audio_file'):]
        endpoint = endpoint[:endpoint.index('\n\n\n')]
        self.assertIn('"status": "pending_cloud"', endpoint)
        self.assertIn('_cdr_pending_recording(imported_id, rec)', endpoint)

    def test_storage_is_handed_to_the_cdr_section(self):
        self.assertIn('store_audio=_cdr_store_audio,', self.source)
        self.assertIn("return 'freepbx-%s.%s' % (re.sub(r'[^0-9A-Za-z.]', '_', str(linkedid)), extension)", self.source)
        self.assertIn('CREATE TABLE IF NOT EXISTS cdr_audio_jobs', self.schema)

    def test_archive_of_the_old_station_is_handed_to_the_cdr_section(self):
        self.assertIn('archived_audio=_cdr_archived_audio,', self.source)
        self.assertIn('copy_archived_audio=_cdr_copy_archived_audio,', self.source)
        self.assertIn("or 'otp-freepbx-archive'", self.source)

    def _archive_functions(self, cloud):
        """Настоящие функции архива из монолита на подставном облаке."""
        import re as re_module
        import textwrap
        space = {'get_gcs_client': lambda: cloud, 'FREEPBX_RECORDINGS_ARCHIVE_BUCKET': 'otp-archive', 're': re_module,
                 'secure_filename': lambda name: name, 'db': mock.Mock(),
                 'os': mock.Mock(getenv=lambda name, default=None: {'GOOGLE_CLOUD_STORAGE_BUCKET': 'records',
                                                                    'UPLOAD_FOLDER': 'uploads/'}.get(name, default))}
        for name in ('_signed_audio_response_type', '_external_record_blob_path', '_cdr_record_filename',
                     '_cdr_archived_audio', '_cdr_copy_archived_audio'):
            start = self.source.index('def %s(' % name)
            start = self.source.rindex('\n', 0, start) + 1
            lines = self.source[start:].split('\n')
            indent = len(lines[0]) - len(lines[0].lstrip())
            size = next((n for n, line in enumerate(lines[1:], 1)
                         if line.strip() and len(line) - len(line.lstrip()) <= indent), len(lines))
            exec(textwrap.dedent('\n'.join(lines[:size])), space)  # noqa: S102 — свой исходник
        return space

    def test_archive_lookup_names_the_object_and_never_downloads_it(self):
        """Записи до переезда АТС 11.12.2026 — в бакете архива по имени `ГГГГ/ММ/ДД/<файл>`."""
        blob = mock.Mock(size=1540524, spec=['size'])     # download_* у двойника нет — вызов упал бы
        bucket = mock.Mock(get_blob=mock.Mock(return_value=blob))
        cloud = mock.Mock(bucket=mock.Mock(return_value=bucket))
        space = self._archive_functions(cloud)
        name = 'out-4242*+77015550001-6740-20261205-141100-1796400000.1.wav'
        self.assertEqual(space['_cdr_archived_audio']('http://192.168.88.251/recordings/2026/12/05/' + name),
                         ('otp-archive/2026/12/05/' + name, 1540524))
        cloud.bucket.assert_called_once_with('otp-archive')
        self.assertEqual(bucket.get_blob.call_args.args, ('2026/12/05/' + name,))
        bucket.get_blob.return_value = None
        self.assertIsNone(space['_cdr_archived_audio']('http://x/recordings/2026/12/05/' + name))
        cloud.bucket.reset_mock()
        self.assertIsNone(space['_cdr_archived_audio']('http://x/чужое.wav'))
        cloud.bucket.assert_not_called()

    def test_journal_copy_is_made_inside_the_cloud_until_it_is_complete(self):
        target = mock.Mock(spec=['content_type', 'rewrite'])
        target.rewrite.side_effect = [('дальше', 1, 2), (None, 2, 2)]
        source = object()
        blobs = {('otp-archive', '2026/12/05/x.wav'): source, ('records', 'uploads/freepbx-1.1.wav'): target}
        cloud = mock.Mock(bucket=lambda bucket: mock.Mock(blob=lambda name: blobs[(bucket, name)]))
        space = self._archive_functions(cloud)
        path = space['_cdr_copy_archived_audio']('otp-archive/2026/12/05/x.wav', '1.1', 555)
        self.assertEqual(path, 'records/uploads/freepbx-1.1.wav', 'имя и место — как у записи от моста')
        self.assertEqual([call.args[0] is source for call in target.rewrite.call_args_list], [True, True])
        self.assertEqual(target.rewrite.call_args_list[1].kwargs['token'], 'дальше')
        self.assertEqual(target.content_type, 'audio/wav')
        space['db'].set_imported_call_audio_path.assert_called_once_with(555, path)

    def test_journal_takes_records_before_the_move_from_the_archive_itself(self):
        """Настоящая _ensure_imported_call_audio: запись до переезда АТС — копия из архива сразу,
        мост не нужен; нет её в архиве — «нет файла» сразу; запись новой станции — заказ мосту."""
        body = self.source[self.source.index('def _ensure_imported_call_audio('):]
        body = body[:body.index('\n\n\n')]

        @contextmanager
        def cursor():
            yield object()
        asked, copied = [], []
        found = {'answer': ARCHIVED_OLD}

        def archived_audio(recording_url):
            asked.append(recording_url)
            if isinstance(found['answer'], Exception):
                raise found['answer']
            return found['answer']

        def copy_archived_audio(archive_path, linkedid, imported_call_id):
            copied.append((archive_path, linkedid, imported_call_id))
            return 'records/uploads/freepbx-%s.wav' % linkedid
        logging_mock = mock.Mock()
        space = {'db': mock.Mock(_get_cursor=cursor), 'logging': logging_mock,
                 '_cdr_archived_audio': archived_audio, '_cdr_copy_archived_audio': copy_archived_audio}
        exec(body, space)  # noqa: S102 — своя функция из своего исходника
        rec = {'audio_path': None, 'external_id': LINKEDID, 'notes': 'distribution:auto:cdr', 'operator_id': 717}
        job = {'id': 7829, 'linkedid': LINKEDID, 'recording_url': OLD_REC, 'imported_call_id': 22913,
               'status': 'pending', 'attempts': 0, 'audio_path': None, 'error': None, 'requested_by': None}

        def run(job_now):
            with mock.patch('cdr.queries.audio_job_for_imported', return_value=job_now) as lookup, \
                    mock.patch('cdr.queries.mark_audio_done') as done, \
                    mock.patch('cdr.queries.mark_audio_failed') as failed, \
                    mock.patch('cdr.queries.retry_audio_job', return_value=False) as retry, \
                    mock.patch('cdr.queries.hurry_audio_job') as hurry:
                answer = space['_ensure_imported_call_audio'](22913, rec)
                self.assertEqual(lookup.call_args.args[1], 22913)
                return answer, done, failed, retry, hurry

        answer, done, failed, retry, hurry = run(job)
        self.assertEqual(answer, 'records/uploads/freepbx-%s.wav' % LINKEDID)
        self.assertEqual(copied, [(ARCHIVED_OLD[0], LINKEDID, 22913)])
        self.assertEqual(done.call_args.args[1:], (7829, answer, 1103084))
        retry.assert_not_called()
        hurry.assert_not_called()
        logging_mock.exception.assert_not_called()

        found['answer'] = None
        answer, done, failed, retry, hurry = run(job)
        self.assertIsNone(answer)
        self.assertEqual(failed.call_args.kwargs, {'missing': True})
        retry.assert_not_called()
        hurry.assert_not_called()

        found['answer'] = RuntimeError('архив не ответил')
        answer, done, failed, retry, hurry = run(job)
        self.assertIsNone(answer)
        retry.assert_called_once()
        hurry.assert_called_once()
        done.assert_not_called()

        asked.clear()
        answer, done, failed, retry, hurry = run(dict(job, recording_url=NEW_REC))
        self.assertIsNone(answer)
        self.assertEqual(asked, [], 'новую станцию в архиве не ищем')
        retry.assert_called_once()
        hurry.assert_called_once()
        logging_mock.exception.assert_not_called()

    def test_nightly_distribution_for_sales_exists_and_skips_verifiers(self):
        """Третье зеркало норма-добора: источник 'cdr' у отдела продаж, прогон после ночного
        синка статусов, кнопка запуска ветвится синхронно; «Верификатор» вне деления."""
        self.assertIn("CDR_CALL_DISTRIBUTION_DEPARTMENT_CODE: 'cdr',", self.source)
        sync = self.source[self.source.index('def sync_cdr_evaluation_calls'):]
        sync = sync[:sync.index('\n\n\n')]
        for needle in ('get_operator_call_evaluation_targets_for_month', 'get_imported_calls_status_counts_by_operator',
                       'get_operator_score_aggregates_for_month', 'recording_belongs_to(',
                       'enqueue_audio_job(', 'notes=f"distribution:{importer_id or \'auto\'}:cdr"'):
            self.assertIn(needle, sync, needle)
        operators = self.source[self.source.index('def _cdr_distribution_operators'):]
        operators = operators[:operators.index('\n\n\n')]
        self.assertIn('def _cdr_distribution_operators(department_id, models=CDR_RANDOM_CALL_MODELS):', operators)
        self.assertIn("info.get('model') not in models", operators)
        self.assertNotIn('op_verificator', "CDR_RANDOM_CALL_MODELS = {'op_osnova', 'op_potok', 'op_yandex_reg'}")
        self.assertIn("lambda: sync_cdr_evaluation_calls(triggered_by='scheduler-after-status')", self.source)
        run = self.source[self.source.index('def call_distribution_run'):]
        run = run[:run.index('\n\n\n')]
        self.assertIn("if source == 'cdr':", run)
        self.assertIn('result = sync_cdr_evaluation_calls(', run)

    def test_journal_modal_knows_the_cdr_source(self):
        self.assertIn("const isCdr = source === 'cdr';", self.journal)
        self.assertIn('const ownDurations = isBinotel || isCdr;', self.journal)
        self.assertIn('const boundToMonth = isBinotel || isCdr;', self.journal)
        # семидневный потолок — только Binotel
        self.assertIn('const spanTooLong = isBinotel && rcSpanDays', self.journal)


if __name__ == '__main__':
    unittest.main()
