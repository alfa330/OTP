# -*- coding: utf-8 -*-
"""Правка задачи меняет её файлы (владелец 04.12.2026: «после постановки задачи при
попытке изменить и заменить файл прикреплённый — не получается»).

Прежде окно «Редактирование задачи» файлов не показывало, а PATCH /api/tasks/<id>
понимал только JSON: заменить файл постановки было нечем. Теперь правка приходит
multipart («payload» — поля задачи JSON-ом, «files» — новые файлы) и списком
remove_attachment_ids убирает прежние.

Здесь:
  * НАСТОЯЩАЯ ручка PATCH (тело из tasks/routes.py AST'ом, база, бакет и Telegram
    подставлены): новые файлы — в бакет до записи и в edit_task; правка не прошла —
    они убраны из бакета; прошла — из бакета уходят убранные;
  * НАСТОЯЩИЙ SQL помощников Database на локальном Postgres (TASK_PROJECTS_TEST_PORT):
    убирается только файл постановки этой задачи — не файл сдачи, не файл уточнения
    и не чужой задачи;
  * что окно правки шлёт файлы и убранные id.
"""
import ast
import contextlib
import json
import logging
import os
import re
import textwrap
import unittest
import uuid
from io import BytesIO
from pathlib import Path

import pytest
from flask import Flask, g, jsonify, request

from tests import source_cache

ROOT = Path(__file__).resolve().parents[1]
ROUTES_PATH = ROOT / 'tasks' / 'routes.py'
ROUTES_SOURCE = ROUTES_PATH.read_text(encoding='utf-8')
DATABASE_SOURCE = source_cache.database_flat_path().read_text(encoding='utf-8-sig')
SCHEMA_SOURCE = (ROOT / 'db' / 'schema.py').read_text(encoding='utf-8')
VIEW = (ROOT / 'src' / 'components' / 'tasks' / 'TasksView.jsx').read_text(encoding='utf-8')


def _route_namespace():
    module = ast.parse(ROUTES_SOURCE)
    route = next(node for node in ast.walk(module)
                 if isinstance(node, ast.FunctionDef) and node.name == 'handle_single_task')
    route.decorator_list = []
    import task_projects
    namespace = {'jsonify': jsonify, 'request': request, 'g': g, 'logging': logging, 'json': json,
                 'task_projects': task_projects}
    for name in ('_normalize_user_role',):
        node = next((item for item in ast.walk(module)
                     if isinstance(item, ast.FunctionDef) and item.name == name), None)
        if node is not None:
            exec(textwrap.dedent(ast.get_source_segment(ROUTES_SOURCE, node)), namespace)
    namespace.setdefault('_normalize_user_role', lambda role: str(role or '').strip().lower())
    exec(compile(ast.Module(body=[route], type_ignores=[]), str(ROUTES_PATH), 'exec'), namespace)
    return namespace


class FakeEditDb:
    def __init__(self):
        self.calls = []
        self.error = None
        self.removed = []

    def edit_task(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        changed = []
        if kwargs.get('new_attachments') or kwargs.get('remove_attachment_ids'):
            changed.append('attachments')
        return {'task_id': kwargs['task_id'], 'updated': bool(changed), 'changed_fields': changed,
                'removed_attachments': list(self.removed),
                'added_attachments_count': len(kwargs.get('new_attachments') or [])}


class EditRouteTest(unittest.TestCase):
    def setUp(self):
        self.ns = _route_namespace()
        self.db = FakeEditDb()
        self.uploaded = []
        self.cleaned = []
        self.deleted = []
        self.ns.update({
            'db': self.db,
            '_task_route_guard': self._guard,
            '_upload_task_attachments_to_gcs': self._upload,
            '_cleanup_task_uploaded_blobs': lambda bucket, paths: self.cleaned.append((bucket, list(paths))),
            '_delete_task_attachment_blobs_from_gcs': self._delete,
            # Уведомлений в этих проверках нет: исполнителей задача не знает.
            '_fetch_task_notification_context': lambda task_id: None,
            '_telegram_exception_text': str,
            '_truncate_for_telegram': lambda text, limit: str(text)[:limit],
        })
        self.app = Flask(__name__)

    def _guard(self):
        g.effective_task_role = 'admin'
        return 40, (40, None, 'Постановщик', 'admin'), None, None

    def _upload(self, files, stage='initial'):
        names = [item.filename for item in files]
        self.uploaded.append((names, stage))
        attachments = [{'file_name': name, 'storage_type': 'gcs', 'gcs_bucket': 'b',
                        'gcs_blob_path': f'TaskAttachments/{name}', 'file_size': 3} for name in names]
        return attachments, [a['gcs_blob_path'] for a in attachments], 'bucket-object'

    def _delete(self, attachments):
        self.deleted.extend(attachments)
        return []

    def _patch(self, **kwargs):
        with self.app.test_request_context('/api/tasks/458', method='PATCH', **kwargs):
            response = self.ns['handle_single_task'](458)
            response, status = response if isinstance(response, tuple) else (response, 200)
            return status, response.get_json()

    def _multipart(self, payload, files=()):
        data = {'payload': json.dumps(payload)}
        if files:
            data['files'] = [(BytesIO(b'abc'), name) for name in files]
        return self._patch(data=data, content_type='multipart/form-data')

    def test_replace_file_uploads_new_and_removes_old(self):
        self.db.removed = [{'id': 5, 'file_name': 'старый.pdf', 'storage_type': 'gcs',
                            'gcs_bucket': 'b', 'gcs_blob_path': 'TaskAttachments/old.pdf', 'thumb_blob_path': None}]
        status, payload = self._multipart({'subject': 'Тема', 'remove_attachment_ids': [5]}, files=['новый.pdf'])
        self.assertEqual(status, 200, payload)
        self.assertEqual(self.uploaded, [(['новый.pdf'], 'initial')])
        [call] = self.db.calls
        self.assertEqual(call['subject'], 'Тема')
        self.assertEqual(call['remove_attachment_ids'], [5])
        self.assertEqual([a['file_name'] for a in call['new_attachments']], ['новый.pdf'])
        # Старый файл уходит из бакета только после записи, новые — остаются.
        self.assertEqual([a['id'] for a in self.deleted], [5])
        self.assertEqual(self.cleaned, [])
        # Пути бакета убранных файлов наружу не отдаются.
        self.assertNotIn('removed_attachments', payload['task'])

    def test_files_alone_are_a_valid_edit(self):
        status, payload = self._multipart({}, files=['скрин.png'])
        self.assertEqual(status, 200, payload)
        self.assertEqual(len(self.db.calls[0]['new_attachments']), 1)
        self.assertNotIn('remove_attachment_ids', self.db.calls[0])

    def test_removal_alone_is_a_valid_json_edit(self):
        status, _payload = self._patch(json={'remove_attachment_ids': [7, 8]})
        self.assertEqual(status, 200)
        self.assertEqual(self.db.calls[0]['remove_attachment_ids'], [7, 8])
        self.assertNotIn('new_attachments', self.db.calls[0])
        self.assertEqual(self.uploaded, [])

    def test_refused_edit_takes_new_files_back_out_of_the_bucket(self):
        self.db.error = PermissionError('ONLY_CREATOR_CAN_EDIT')
        status, _payload = self._multipart({'subject': 'Тема'}, files=['новый.pdf'])
        self.assertEqual(status, 403)
        self.assertEqual(self.cleaned, [('bucket-object', ['TaskAttachments/новый.pdf'])])
        self.assertEqual(self.deleted, [])

    def test_invalid_ids_are_400_and_files_cleaned(self):
        self.db.error = ValueError('INVALID_ATTACHMENT_IDS')
        status, payload = self._multipart({'remove_attachment_ids': ['x']}, files=['новый.pdf'])
        self.assertEqual(status, 400)
        self.assertIn('remove_attachment_ids', payload['error'])
        self.assertEqual(len(self.cleaned), 1)

    def test_broken_payload_is_400_without_upload(self):
        status, _payload = self._patch(data={'payload': '{not json'}, content_type='multipart/form-data')
        self.assertEqual(status, 400)
        self.assertEqual(self.uploaded, [])
        self.assertEqual(self.db.calls, [])

    def test_plain_json_edit_is_unchanged(self):
        status, _payload = self._patch(json={'subject': 'Тема'})
        self.assertEqual(status, 200)
        [call] = self.db.calls
        self.assertNotIn('new_attachments', call)
        self.assertNotIn('remove_attachment_ids', call)
        self.assertEqual(self.uploaded, [])


class EditFormWiringTest(unittest.TestCase):
    def test_edit_modal_passes_files_to_the_composer(self):
        modal = VIEW.split('{/* Edit Modal */}', 1)[1][:3000]
        self.assertIn('files={editFiles}', modal)
        self.assertIn('onFilesChange={setEditFiles}', modal)

    def test_submit_sends_files_multipart_and_removed_ids(self):
        submit = VIEW.split('const submitEditTask = useCallback', 1)[1][:3000]
        self.assertIn("payload.remove_attachment_ids = removeAttachmentIds", submit)
        self.assertIn("requestBody.append('payload', JSON.stringify(payload))", submit)
        self.assertIn("requestBody.append('files', file)", submit)
        self.assertIn('taskUploadRefusal(newFiles)', submit)

    def test_only_setup_files_are_offered_for_removal(self):
        opener = VIEW.split('const openEditModal = useCallback', 1)[1][:2500]
        self.assertIn('!att.message_id', opener)
        self.assertIn("!== 'result'", opener)

    def test_edit_notification_names_the_files(self):
        self.assertIn("'attachments': 'файлы'", ROUTES_SOURCE)


# ── Настоящий SQL на локальном Postgres ──────────────────────────────────────

PORT = os.environ.get('TASK_PROJECTS_TEST_PORT')
NAMES = ['_insert_task_initial_attachments_tx', '_normalize_task_attachment_ids',
         '_remove_task_initial_attachments_tx']


def _attachments_ddl():
    create = re.search(r'(CREATE TABLE IF NOT EXISTS task_attachments \(.*?\);)', SCHEMA_SOURCE, flags=re.S)
    assert create
    return create.group(1) + '''
        ALTER TABLE task_attachments ADD COLUMN IF NOT EXISTS message_id INTEGER;
        ALTER TABLE task_attachments ADD COLUMN IF NOT EXISTS thumb_blob_path TEXT;
    '''


def _build_database():
    module = source_cache.parse(DATABASE_SOURCE)
    database_class = next(node for node in module.body
                          if isinstance(node, ast.ClassDef) and node.name == 'Database')
    lines = DATABASE_SOURCE.splitlines(keepends=True)
    body = {}
    for node in database_class.body:
        if isinstance(node, ast.FunctionDef) and node.name in NAMES:
            first = min([node.lineno] + [item.lineno for item in node.decorator_list])
            body[node.name] = textwrap.dedent(''.join(lines[first - 1:node.end_lineno]))
    missing = set(NAMES) - set(body)
    assert not missing, f'в Database нет: {sorted(missing)}'
    namespace = {}
    exec('class FakeDatabase:\n' + ''.join(textwrap.indent(body[name], '    ') + '\n' for name in NAMES), namespace)
    return namespace['FakeDatabase']()


def test_attachment_ids_are_normalized():
    database = _build_database()
    assert database._normalize_task_attachment_ids(None) == []
    assert database._normalize_task_attachment_ids([5, '5', 7]) == [5, 7]
    for bad in ('5', [0], [-1], ['x'], [True], {'id': 5}):
        with pytest.raises(ValueError, match='INVALID_ATTACHMENT_IDS'):
            database._normalize_task_attachment_ids(bad)


@contextlib.contextmanager
def _cursor(schema):
    import psycopg2
    conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres', connect_timeout=3)
    cur = conn.cursor()
    try:
        cur.execute("SET statement_timeout TO '10s'")
        cur.execute('SET search_path TO ' + schema)
        yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


@pytest.fixture
def pg():
    if not PORT:
        pytest.skip('needs local PostgreSQL (TASK_PROJECTS_TEST_PORT)')
    name = 'task_edit_files_test_' + uuid.uuid4().hex[:10]
    with _cursor('public') as base:
        base.execute('CREATE SCHEMA ' + name)
    try:
        with _cursor(name) as cursor:
            cursor.execute('''
                CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL);
                CREATE TABLE tasks (id integer PRIMARY KEY);
                INSERT INTO users (id, name) VALUES (40, 'Постановщик'), (41, 'Исполнитель');
                INSERT INTO tasks (id) VALUES (458), (459);
            ''' + _attachments_ddl())
            yield cursor, _build_database()
    finally:
        with _cursor('public') as base:
            base.execute('DROP SCHEMA %s CASCADE' % name)


def _file(name, path):
    return {'file_name': name, 'content_type': 'application/pdf', 'storage_type': 'gcs',
            'gcs_bucket': 'b', 'gcs_blob_path': path, 'file_size': 10, 'thumb_blob_path': None}


def test_only_setup_files_of_this_task_are_removed(pg):
    cur, database = pg
    assert database._insert_task_initial_attachments_tx(
        cur, 458, [_file('старый.pdf', 'p/old.pdf'), _file('второй.pdf', 'p/two.pdf')], 40) == 2
    cur.execute("SELECT id FROM task_attachments WHERE task_id = 458 ORDER BY id")
    old_id, keep_id = [row[0] for row in cur.fetchall()]
    # Файл сдачи, файл уточнения и файл другой задачи правкой не убираются.
    cur.execute("""
        INSERT INTO task_attachments (task_id, file_name, storage_type, gcs_bucket, gcs_blob_path, attachment_kind)
        VALUES (458, 'сдача.pdf', 'gcs', 'b', 'p/result.pdf', 'result') RETURNING id
    """)
    result_id = cur.fetchone()[0]
    cur.execute("""
        INSERT INTO task_attachments (task_id, file_name, storage_type, gcs_bucket, gcs_blob_path, message_id)
        VALUES (458, 'уточнение.pdf', 'gcs', 'b', 'p/msg.pdf', 77) RETURNING id
    """)
    message_file_id = cur.fetchone()[0]
    database._insert_task_initial_attachments_tx(cur, 459, [_file('чужой.pdf', 'p/other.pdf')], 41)
    cur.execute("SELECT id FROM task_attachments WHERE task_id = 459")
    other_id = cur.fetchone()[0]

    removed = database._remove_task_initial_attachments_tx(
        cur, 458, [old_id, result_id, message_file_id, other_id, 999999])
    assert [(row['id'], row['gcs_blob_path']) for row in removed] == [(old_id, 'p/old.pdf')]
    assert removed[0]['storage_type'] == 'gcs'

    cur.execute("SELECT id FROM task_attachments ORDER BY id")
    assert [row[0] for row in cur.fetchall()] == [keep_id, result_id, message_file_id, other_id]
    assert database._remove_task_initial_attachments_tx(cur, 458, []) == []


def test_new_setup_file_is_written_as_initial_by_the_editor(pg):
    cur, database = pg
    database._insert_task_initial_attachments_tx(cur, 458, [_file('новый.pdf', 'p/new.pdf'),
                                                            {'file_name': 'без пути', 'storage_type': 'gcs'}], 41)
    cur.execute("SELECT file_name, attachment_kind, uploaded_by, gcs_blob_path FROM task_attachments")
    assert cur.fetchall() == [('новый.pdf', 'initial', 41, 'p/new.pdf')]
