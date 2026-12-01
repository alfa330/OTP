# -*- coding: utf-8 -*-
"""Архив Chat2Desk в «Чатах ОП» (c2d_archive/, scripts/c2d_archive_push.py) — без базы:
склейка чата через полночь, вычисляемые поля, поиск, файлы и подписи, ручки и сборка
суток скриптом переноса. Данные выдуманы.

Запись и чтение на настоящем Postgres — tests/test_c2d_archive_postgres.py.
"""

import gzip
import json
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from flask import Flask, g

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))

from c2d_archive import files, routes, schema, store  # noqa: E402


def msg(mid, created, kind='from_client', text='', **extra):
    base = {'id': mid, 'created': created, 'type': kind, 'text': text, 'request_id': 500,
            'dialog_id': 9, 'client_id': 77, 'channel_id': 3, 'operator_id': 41}
    base.update(extra)
    return base


# ── сообщения и склейка ──────────────────────────────────────────────────────

def test_created_local_is_almaty_and_survey_has_no_type():
    assert store.created_local({'created': '2026-11-16T19:00:00 UTC'}) == datetime(2026, 11, 17, 0, 0)
    assert store.created_local({'created': ''}) is None
    assert store.message_kind({'type': None}) == 'survey'
    assert store.message_kind({'type': 'to_client'}) == 'to_client'


def test_chat_through_midnight_glues_by_id_and_keeps_fields():
    evening = {'key': 'r:500', 'request_id': 500, 'driver_name': 'Асхат', 'phone': '77011234567',
               'start': '2026-11-16T23:58:00', 'stats': {'request_id': 500},
               'messages': [msg(2, '2026-11-16T18:59:00 UTC', text='Здравствуйте'),
                            msg(3, '2026-11-16T18:59:30 UTC', 'to_client', 'Слушаю')]}
    night = {'key': 'r:500', 'request_id': 500, 'driver_name': None, 'operator_name': 'Айгерим',
             'messages': [msg(3, '2026-11-16T18:59:30 UTC', 'to_client', 'Слушаю'),
                          msg(4, '2026-11-16T19:01:00 UTC', text='Спасибо')]}
    merged = store.merge_chat(store.merge_chat(None, evening), night)
    assert [m['id'] for m in merged['messages']] == [2, 3, 4]
    assert merged['driver_name'] == 'Асхат'              # пустое из второй части не затирает
    assert merged['operator_name'] == 'Айгерим'
    assert merged['stats'] == {'request_id': 500}
    row = store.chat_row('r:500', merged)
    assert row['started_at'] == datetime(2026, 11, 16, 23, 58)   # начало — из отчёта, оно раньше
    assert row['ended_at'] == datetime(2026, 11, 17, 0, 1)        # конец — последнее сообщение
    assert row['messages_count'] == 3 and row['service_only'] is False
    assert row['last_text'] == 'Спасибо'                          # строка списка — последняя реплика
    assert 'асхат' in row['search'] and 'спасибо' in row['search']   # поиск — строчными
    assert json.loads(gzip.decompress(row['messages'])) == {'messages': merged['messages'], 'stats': {'request_id': 500}}
    assert store.unpack_chat(row['messages']) == (merged['messages'], {'request_id': 500})
    assert tuple(row) == store.ROW_COLUMNS


def test_service_only_chat_is_hidden_and_counts_files():
    chat = {'messages': [msg(1, '2026-10-02T03:00:00 UTC', 'system', 'Новый оператор чата'),
                         msg(2, '2026-10-02T03:00:01 UTC', None, 'Как вы оцениваете?')]}
    row = store.chat_row('d:9:77:2026-10', store.merge_chat(None, chat))
    assert row['service_only'] is True and row['last_text'] is None
    with_file = {'messages': [msg(1, '2026-10-02T03:00:00 UTC', text='',
                                  _files=[{'path': '2026-10-02/1.jpg', 'label': 'фото'},
                                          {'path': '2026-10-02/1_2.jpg', 'label': 'фото'}])]}
    row = store.chat_row('r:1', store.merge_chat(None, with_file))
    assert row['files_count'] == 2 and row['last_text'] == 'Фото'


# ── поиск ────────────────────────────────────────────────────────────────────

def test_search_clause_words_phone_and_request():
    sql, params = store.search_clause('Айгерим  ГАЗ_66!')
    assert "to_tsquery('simple', %s)" in sql and params == ['айгерим:* & газ:* & 66:*']
    sql, params = store.search_clause('8 700 555 12 34')
    assert 'phone LIKE %s' in sql and '%7005551234%' in params
    assert sql.startswith('id IN (SELECT id FROM c2d_archive_chats WHERE ') and ' UNION ' in sql
    sql, params = store.search_clause('12345678')
    assert 'request_id = %s' in sql and 12345678 in params
    assert store.search_clause('') == ('', [])
    assert store.search_clause('!!!') == ('FALSE', [])          # искать нечего — пусто, не весь архив
    assert store.phone_digits('87011234567') == '77011234567'


def test_cursor_roundtrip_and_garbage():
    when = datetime(2026, 11, 17, 10, 5, 3)
    assert store.decode_cursor(store.encode_cursor(when, 42)) == (when, 42)
    assert store.decode_cursor('мусор') is None


# ── файлы ────────────────────────────────────────────────────────────────────

def test_file_kinds_and_safe_types():
    assert files.kind('2026-11-17/1.jpg') == 'photo'
    assert files.kind('2026-11-17/1.MP3') == 'audio'
    assert files.kind('2026-11-17/1.mp4') == 'video'
    assert files.kind('2026-11-17/1.pdf') == 'pdf'
    assert files.kind('2026-11-17/1.docx') == 'file'
    # Чужой html и сертификат — не открываются в браузере, только скачиваются.
    assert files.content_type('x/1.html') == 'application/octet-stream'
    assert files.content_type('x/1.p12') == 'application/octet-stream'


class _Blob:
    calls = []

    def __init__(self, name):
        self.name = name

    def generate_signed_url(self, **kwargs):
        _Blob.calls.append((self.name, kwargs))
        return f'https://signed/{self.name}?n={len(_Blob.calls)}'


class _Client:
    def bucket(self, name):
        return SimpleNamespace(blob=lambda path: _Blob(f'{name}/{path}'))


def test_signer_caches_and_marks_disposition():
    _Blob.calls = []
    built = []
    signer = files.Signer(lambda: built.append(1) or _Client(), bucket=lambda: 'bkt')
    first = signer.url('2026-11-17/1.jpg')
    assert first == signer.url('2026-11-17/1.jpg')       # тот же адрес — кэш браузера живёт
    signer.url('2026-11-17/2.html')
    assert len(built) == 1 and len(_Blob.calls) == 2
    assert _Blob.calls[0][1]['response_disposition'].startswith('inline')
    assert _Blob.calls[1][1]['response_disposition'].startswith('attachment')
    assert _Blob.calls[1][1]['response_type'] == 'application/octet-stream'


def test_display_message_signs_paths_and_keeps_vendor_link():
    signer = SimpleNamespace(url=lambda path: f'https://signed/{path}')
    shown = store.display_message(msg(7, '2026-11-17T05:00:00 UTC', 'to_client', 'Фото прав', _who='Динара',
                                      _files=[{'path': '2026-11-17/7.jpg', 'label': 'фото'},
                                              {'url': 'https://storage-02.chat2desk.kz/a/b.pdf?x=1',
                                               'label': 'PDF'}]), signer)
    assert shown['at'] == '2026-11-17T10:00:00' and shown['who'] == 'Динара'
    assert shown['files'][0] == {'kind': 'photo', 'label': 'фото', 'name': '7.jpg',
                                 'url': 'https://signed/2026-11-17/7.jpg'}
    assert shown['files'][1]['kind'] == 'pdf'
    assert shown['files'][1]['url'] == 'https://storage-02.chat2desk.kz/a/b.pdf?x=1'


# ── ручки ────────────────────────────────────────────────────────────────────

def _app(monkeypatch, *, super_admin=True, user_id=5, scope=None):
    class Db:
        class _Cursor:
            def __enter__(self):
                return object()

            def __exit__(self, *exc):
                return False

        def _get_cursor(self):
            return self._Cursor()

    monkeypatch.setattr(schema, 'ensure_schema', lambda db: True)
    seen = {}

    def save_chats(_cursor, chats):
        seen['chats'] = chats
        return len(chats), 0

    monkeypatch.setattr(store, 'save_chats', save_chats)
    monkeypatch.setattr(store, 'save_meta', lambda cur, meta: seen.setdefault('meta', meta))
    monkeypatch.setattr(store, 'save_day', lambda cur, day, uid: seen.setdefault('day', (day, uid)))
    monkeypatch.setattr(store, 'summary', lambda cur: {'chats': 1})

    def require(fn):
        def wrapper(*args, **kwargs):
            g.user_id = user_id
            g.auth_scope = scope
            return fn(*args, **kwargs)
        wrapper.__name__ = fn.__name__
        return wrapper

    app = Flask(__name__)
    app.register_blueprint(routes.build_c2d_archive_blueprint(
        db=Db(), require_api_key=require,
        is_super_admin=lambda uid: super_admin, get_gcs_client=lambda: None,
        signer=SimpleNamespace(url=lambda path: path)))
    return app.test_client(), seen


def test_archive_reads_only_super_admins_and_aru(monkeypatch):
    """Владелец 01.12.2026: «доступы … у Ару Омаровой и у суперадминов» — id 1 и роль super_admin."""
    from c2d_archive import access
    assert access.READER_USER_IDS == frozenset({1})
    client, _ = _app(monkeypatch, super_admin=True, user_id=5)
    assert client.get('/api/c2d_archive/summary').get_json() == {'chats': 1}
    client, _ = _app(monkeypatch, super_admin=False, user_id=1)                  # Омарова Ару
    assert client.get('/api/c2d_archive/summary').status_code == 200
    client, _ = _app(monkeypatch, super_admin=False, user_id=5)                  # админ, глава ОП, СВ…
    assert client.get('/api/c2d_archive/dialogs').status_code == 403
    assert client.get('/api/c2d_archive/dialogs/9').status_code == 403
    client, _ = _app(monkeypatch, super_admin=True, user_id=1, scope='wazzup_chat')  # окно CRM, MCP
    assert client.get('/api/c2d_archive/summary').status_code == 403
    assert access.may_read(None, lambda uid: True) is False
    assert access.may_read('мусор', lambda uid: True) is False


def test_import_only_super_admin_and_gzip_body(monkeypatch):
    client, _ = _app(monkeypatch, super_admin=False)
    assert client.post('/api/c2d_archive/import', json={'chats': []}).status_code == 403
    client, seen = _app(monkeypatch)
    body = {'chats': [{'key': 'r:1', 'messages': [msg(1, '2026-11-17T05:00:00 UTC')]}],
            'day': {'day': '2026-11-17', 'vendor_total': 1, 'saved': 1, 'ok': True},
            'meta': {'operators': []}}
    response = client.post('/api/c2d_archive/import', data=gzip.compress(json.dumps(body).encode()),
                           headers={'Content-Type': 'application/json', 'Content-Encoding': 'gzip'})
    assert response.status_code == 200, response.get_data(as_text=True)
    assert seen['chats'][0]['key'] == 'r:1' and seen['day'] == (body['day'], 5)
    bad = client.post('/api/c2d_archive/import', data=b'not json', headers={'Content-Type': 'application/json'})
    assert bad.status_code == 400
    bad_day = client.post('/api/c2d_archive/import', json={'chats': [], 'day': {'day': '17.11.2026'}})
    assert bad_day.status_code == 400


# ── скрипт переноса ──────────────────────────────────────────────────────────

def test_push_builds_day_chats_with_operator_and_files(tmp_path):
    import c2d_archive_push as push
    arch = push.archive_module()
    cache = arch.Cache(str(tmp_path / 'cache'))
    day = datetime(2026, 11, 17).date()
    photo = 'https://storage-02.chat2desk.kz/x/photo.jpg'
    lost = 'https://storage-02.chat2desk.kz/x/lost.pdf'
    cache.save('day-2026-11-17', {
        'day': '2026-11-17', 'vendor_total': 4, 'saved': 4, 'ok': True, 'report_days': ['2026-11-17'],
        'messages': [
            msg(10, '2026-11-17T04:00:00 UTC', text='Здравствуйте', photo=photo, attachments=[]),
            msg(11, '2026-11-17T04:01:00 UTC', 'to_client', 'Добрый день', operator_id=41),
            msg(12, '2026-11-17T04:02:00 UTC', 'comment', 'проверить', operator_id=41, pdf=lost),
            msg(13, '2026-11-17T04:03:00 UTC', 'system', 'Чат закрыт', request_id=None),
        ]})
    cache.save('stats-2026-11-17', [{'request_id': 500, 'client_id': 77, 'client_name': 'Асхат',
                                    'phone': '77011234567', 'operator_name': 'Айгерим Тестова',
                                    'request_start': '2026-11-17 08:59:30', 'reaction_time': 30,
                                    'rating_scale_score': ''}])
    archive = tmp_path / 'archive'
    (archive / '2026-11' / 'files' / '2026-11-17').mkdir(parents=True)
    (archive / '2026-11' / 'files' / '2026-11-17' / '10.jpg').write_bytes(b'jpg')
    chats, day_info = push.day_payload_chats(arch, cache, day, {41: 'Оператор Тестов'}, {3: 'Jana Taxi'},
                                             str(archive))
    assert day_info == {'day': '2026-11-17', 'vendor_total': 4, 'saved': 4, 'ok': True}
    by_key = {chat['key']: chat for chat in chats}
    assert set(by_key) == {'r:500', 'd:9:77:2026-11'}
    chat = by_key['r:500']
    assert (chat['park'], chat['driver_name'], chat['phone'], chat['operator_name']) == (
        'Jana Taxi', 'Асхат', '77011234567', 'Айгерим Тестова')
    assert chat['start'] == '2026-11-17T08:59:30' and chat['reaction_sec'] == 30 and chat['rating'] is None
    first, answer, note = chat['messages']
    assert first['_files'] == [{'path': '2026-11-17/10.jpg', 'label': 'фото'}]
    assert answer['_who'] == 'Оператор Тестов' and '_files' not in answer
    assert note['_files'] == [{'url': lost, 'label': 'PDF'}]      # не скачан — ссылка Chat2Desk


def test_env_file_reads_multiline_service_account(tmp_path):
    import c2d_archive_push as push
    env = tmp_path / '.env'
    env.write_text('A=1\n#c\nGOOGLE_APPLICATION_CREDENTIALS_CONTENT=\n{\n  "type": "service_account",\n'
                   '  "project_id": "p"\n}\nB=2\n', encoding='utf-8')
    values = push.read_env_file(str(env))
    assert values['A'] == '1' and values['B'] == '2'
    assert json.loads(values['GOOGLE_APPLICATION_CREDENTIALS_CONTENT'])['project_id'] == 'p'


def test_chunks_split_by_size():
    import c2d_archive_push as push
    chats = [{'key': f'r:{i}', 'messages': [{'text': 'х' * 4000}]} for i in range(10)]
    parts = list(push.chunked(chats, limit=3000))
    assert sum(len(p) for p in parts) == 10 and len(parts) > 1


def test_vendor_html_template_becomes_text_list():
    text = 'Пришлите: <ol>\n<li>Город</li>\n<li>Фото прав</li>\n</ol>Спасибо &amp; до связи'
    assert store.plain_text(text) == 'Пришлите: \n1. Город\n2. Фото прав\nСпасибо & до связи'
    assert store.plain_text('<ul><li>а</li><li>б</li></ul>') == '• а\n• б'
    # Обычный текст — как есть, даже с угловыми скобками и амперсандом.
    assert store.plain_text('5 < 6 & <текст>') == '5 < 6 & <текст>'
    shown = store.display_message(msg(1, '2026-11-17T05:00:00 UTC', 'to_client', '<ol><li>x</li></ol>'), None)
    assert shown['text'] == '1. x'


def test_operator_falls_back_to_first_answer():
    chat = {'messages': [msg(1, '2026-11-17T05:00:00 UTC', text='Здравствуйте'),
                         msg(2, '2026-11-17T05:01:00 UTC', 'comment', 'внутр.', _who='Айгерим'),
                         msg(3, '2026-11-17T05:02:00 UTC', 'to_client', 'Слушаю', _who='Оператор Второй')]}
    row = store.chat_row('r:1', store.merge_chat(None, chat))
    assert row['operator_name'] == 'Оператор Второй' and 'второй' in row['search']
    with_stats = dict(chat, operator_name='Тестова')
    assert store.chat_row('r:1', store.merge_chat(None, with_stats))['operator_name'] == 'Тестова'


def test_search_words_are_split_in_python():
    assert store.search_words('Подключите «Яндекс Про», №48213; водитель—партнёр, ЁЛКА_2') == [
        'подключите', 'яндекс', 'про', '48213', 'водитель', 'партнер', 'елка', '2']
    chat = {'driver_name': 'Алёна', 'park': 'Jana Taxi', 'messages': [msg(1, '2026-10-01T04:00:00 UTC',
                                                                          text='«Тест»')]}
    assert store.search_text(chat) == 'алена jana taxi тест'
    assert store.search_clause('!!') == ('FALSE', [])
    assert store.search_clause('Ёлка')[1] == ['елка:*']


class _Response:
    def __init__(self, status_code):
        self.status_code = status_code
        self.text = ''


class _FakePortal:
    """Портал, который на первый POST отвечает 413 (тело велико), дальше — 200."""

    def __init__(self, done_days=()):
        self.posts = []
        self.done_days = list(done_days)
        self.user_name = 'Тест'

    def get(self, path):
        return {'day_rows': [{'day': day, 'ok': True} for day in self.done_days], 'from': None, 'to': None,
                'days': 0, 'days_ok': 0, 'chats': 0, 'messages': 0, 'files': 0}

    def post_gz(self, path, payload):
        self.posts.append(payload)
        return _Response(413 if len(self.posts) == 1 else 200)


def test_push_part_splits_on_413_and_sends_day_once_last():
    import c2d_archive_push as push
    portal = _FakePortal()
    chats = [{'key': f'r:{i}', 'messages': []} for i in range(4)]
    push.push_part(portal, chats, {'day': '2026-11-17', 'ok': True}, {'operators': []})
    accepted = portal.posts[1:]
    assert [len(p['chats']) for p in accepted] == [2, 2]
    assert [p['day'] for p in accepted] == [None, {'day': '2026-11-17', 'ok': True}]   # сутки — с последней
    assert [p['meta'] for p in accepted] == [{'operators': []}, None]                     # справочники — раз


def test_push_data_skips_accepted_days(tmp_path, monkeypatch):
    import c2d_archive_push as push
    arch = push.archive_module()
    cache = arch.Cache(str(tmp_path / 'cache'))
    for day in ('2026-11-16', '2026-11-17'):
        cache.save(f'day-{day}', {'day': day, 'vendor_total': 1, 'saved': 1, 'ok': True, 'report_days': [day],
                                  'messages': [msg(int(day[-2:]), f'{day}T04:00:00 UTC', text='Привет')]})
    portal = _FakePortal(done_days=['2026-11-16'])
    portal.post_gz = lambda path, payload: portal.posts.append(payload) or _Response(200)
    monkeypatch.setattr(push, 'Portal', lambda *args, **kwargs: portal)
    args = SimpleNamespace(cache=str(tmp_path / 'cache'), portal='http://stand', day_from='2026-11-16',
                           day_to='2026-11-17', archive=str(tmp_path / 'archive'), redo=False)
    assert push.push_data(args, {}) == 0
    assert [p['day']['day'] for p in portal.posts if p['day']] == ['2026-11-17']        # 16.11 уже принят


def test_location_and_empty_message_are_kept():
    shown = store.display_message(msg(5, '2026-10-01T04:00:00 UTC', text='', coordinates='77.064231 43.336013'), None)
    assert shown['location'] == {'lat': 43.336013, 'lon': 77.064231}
    assert store.display_message(msg(6, '2026-10-01T04:00:00 UTC', text=''), None)['location'] is None
    assert store.location('не координаты') is None and store.location('200 10') is None


def test_message_sides_like_chat2desk():
    """Ответ водителя на опрос (цифра) приходит без вида, как и сам опрос, — он слева."""
    side = lambda kind, text='': store.direction(msg(1, '2026-10-01T04:00:00 UTC', kind, text))  # noqa: E731
    assert side('from_client', 'Привет') == 'in' and side('to_client', 'Здравствуйте') == 'out'
    assert side('comment', 'проверить') == 'out' and side('autoreply', 'Ждите') == 'out'
    assert side('system', 'Чат закрыт') == 'system'
    assert side(None, ' 5 ') == 'in' and side(None, 'Как вы оцениваете работу оператора?') == 'out'
    assert side(None, 'Благодарим за оценку!') == 'out'


def test_client_card_from_request_stats():
    card = store.client_card({'assigned_name': 'Асхат', 'client_country': 'Казахстан', 'client_region': '',
                              'client_comment': ' https://fleet.example/1 ', 'client_tags': 'vip; новый',
                              'client_custom_fields': '{"Город": "Алматы", "Авто": null}',
                              'channel_phone': '77000000003'}, 'Асхат Нурланов')
    assert card == {'assigned_name': 'Асхат', 'country': 'Казахстан', 'region': None,
                    'comment': 'https://fleet.example/1', 'tags': ['vip', 'новый'],
                    'fields': [['Город', 'Алматы']], 'channel_phone': '77000000003'}
    # Присвоенное имя, совпавшее с именем, и служебное «[wa_…]» не показываются.
    assert store.client_card({'assigned_name': 'Асхат'}, 'Асхат')['assigned_name'] is None
    assert store.client_card({'assigned_name': '[wa_dialog] KZ.1'}, 'Асхат')['assigned_name'] is None
    assert store.client_card(None, None)['fields'] == []
    assert store.client_card({'client_custom_fields': 'не JSON'}, None)['fields'] == [['Поля карточки', 'не JSON']]


def test_stats_time_is_local_unless_utc():
    assert store.stats_time('2026-11-17 23:59:29') == datetime(2026, 11, 17, 23, 59, 29)
    assert store.stats_time('2026-11-17T18:59:29 UTC') == datetime(2026, 11, 17, 23, 59, 29)
    assert store.stats_time('') is None and store.stats_time('мусор') is None
