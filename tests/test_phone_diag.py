# -*- coding: utf-8 -*-
"""Журнал iCORE Phone на сервере (phone_diag/): приём кусков, склейка и выдача — без базы.

Хранилище на настоящем Postgres — tests/test_phone_diag_postgres.py. Строки — в том виде, в каком их
пишет ICoreDiag.cpp телефона; номера, имена и адреса выдуманы.
"""
import base64
import contextlib
import gzip
from datetime import datetime, timezone

import pytest
from flask import Flask

from phone_diag import crypto, logtext, routes, schema
from tests import source_cache


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    """Ключ журнала — производный от JWT_SECRET, как на сервере без своего ключа."""
    monkeypatch.setenv('JWT_SECRET', 'test-jwt-secret')
    monkeypatch.delenv(crypto.ENV_KEY, raising=False)


def _open(row, user_id=412):
    return gzip.decompress(crypto.unseal(row['body_sealed'], crypto.aad(
        user_id, row['machine'], row['file_id'], row['file_offset']))).decode('utf-8')

SAMPLE = (
    "2026-11-29 14:06:38.852 [call] ЗАВЕРШЁН id=2 исходящий разговор=268с\r\n"
    "2026-11-29 14:06:50.185 [pjsip] 14:06:50.185   pjsua_core.c  .RX 1073 bytes Request msg INVITE/cseq=24655:\r\n"
    "INVITE sip:6000@10.0.0.2:5060;ob SIP/2.0\r\n"
    'From: "QueueTest+77000000001" <sip:+77000000001@10.0.0.1>;tag=a\r\n'
    "--end msg--\r\n"
    "2026-11-29 14:06:50.186 [call] ОТКАЗ входящему 486 Busy: Do Not Disturb (DND=1 denyIncoming=button) от +77000000001\r\n"
    "2026-11-29 14:09:13.588 [call] ОТКАЗ входящему 486 Busy: Do Not Disturb (DND=1 denyIncoming=button) от +77000000002\r\n"
)


def b64(raw):
    return base64.b64encode(raw).decode('ascii')


# ── чистая логика ────────────────────────────────────────────────────────────

def test_chunk_is_base64_of_raw_bytes_and_garbage_is_refused():
    raw = SAMPLE.encode('utf-8')
    assert logtext.decode_chunk(b64(raw)) == raw
    for bad in (None, '', '   ', 'не base64 ###'):
        with pytest.raises(logtext.ChunkError) as error:
            logtext.decode_chunk(bad)
        assert error.value.status == 400


def test_chunk_over_the_ceiling_is_413_before_decoding():
    raw = b'x' * (logtext.MAX_CHUNK_BYTES + 1)
    with pytest.raises(logtext.ChunkError) as error:
        logtext.decode_chunk(b64(raw))
    assert error.value.status == 413


def test_span_is_first_and_last_stamped_line_continuations_do_not_count():
    first, last = logtext.line_span(SAMPLE.encode('utf-8'))
    assert first == datetime(2026, 11, 29, 14, 6, 38, 852000)
    assert last == datetime(2026, 11, 29, 14, 9, 13, 588000)
    assert logtext.line_span(b'INVITE sip:1@2 SIP/2.0\r\n--end msg--\r\n') == (None, None)


def test_bom_of_the_first_chunk_is_dropped_only_at_the_start():
    assert logtext.strip_bom(logtext.UTF8_BOM + b'abc') == b'abc'
    assert logtext.strip_bom(b'abc' + logtext.UTF8_BOM) == b'abc' + logtext.UTF8_BOM


def test_without_sip_drops_the_dump_together_with_its_continuation_lines():
    kept = logtext.LineFilter(drop_tags=logtext.SIP_TAGS).feed(SAMPLE)
    assert 'INVITE sip:' not in kept and 'QueueTest' not in kept and '--end msg--' not in kept
    assert kept.count('[call]') == 3


def test_time_window_keeps_continuation_lines_with_their_stamp():
    start, end = logtext.day_window('2026-11-29', '14:06', '14:06')
    kept = logtext.LineFilter(start, end).feed(SAMPLE)
    assert 'QueueTest' in kept, 'дамп SIP принадлежит своей строке [pjsip] — её время в окне'
    assert '+77000000002' not in kept, '14:09 — за окном 14:06–14:07'


def test_filter_state_passes_from_chunk_to_chunk():
    # Граница куска разрезала дамп SIP: продолжение во втором куске — того же [pjsip].
    head, tail = SAMPLE.split('From: ')
    line_filter = logtext.LineFilter(drop_tags=logtext.SIP_TAGS)
    kept = line_filter.feed(head) + line_filter.feed('From: ' + tail)
    assert 'QueueTest' not in kept and '--end msg--' not in kept
    line_filter.reset()
    assert line_filter.feed('--end msg--\r\n') == '--end msg--\r\n', 'после reset хвост ничей — без окна берём'


def test_day_window_to_includes_its_minute_and_rejects_nonsense():
    start, end = logtext.day_window('2026-11-29', '12:30', '15:10')
    assert (start, end) == (datetime(2026, 11, 29, 12, 30), datetime(2026, 11, 29, 15, 11))
    assert logtext.day_window('2026-11-29') == (datetime(2026, 11, 29), datetime(2026, 11, 30))
    for args in (('2026-11-29', '15:00', '14:00'), ('2026-11-29', '25:00', None), ('29.11.2026',)):
        with pytest.raises(ValueError):
            logtext.day_window(*args)


def test_phone_text_fields_lose_control_characters_and_are_cut():
    assert logtext.clean_meta(' RM87\r\n\x00', 64) == 'RM87'
    assert logtext.clean_meta('x' * 100, 64) == 'x' * 64
    assert logtext.clean_meta(None, 10) == ''


def test_query_finds_by_part_of_name_login_and_sip_prefix():
    item = {'name': 'Тестова Анна Сергеевна', 'login': 'testova', 'sip_number': '6766'}
    assert routes.matches_query(item, 'анна')
    assert routes.matches_query(item, 'TESTOVA')
    assert routes.matches_query(item, '67')
    assert not routes.matches_query(item, '76')
    assert routes.matches_query(item, '')


def test_of_several_accounts_on_one_number_the_uploading_one_wins(monkeypatch):
    users = [{'id': 1, 'name': 'Старый', 'login': 'old', 'sip_number': '6766', 'status': 'fired'},
             {'id': 2, 'name': 'Новый', 'login': 'new', 'sip_number': '6766', 'status': 'working'}]
    monkeypatch.setattr(routes.store, 'find_users', lambda cursor, **kw: list(users))
    monkeypatch.setattr(routes.store, 'last_upload_by_user', lambda cursor, ids: {})
    assert routes.resolve_user(None, {'sip': '6766'})['id'] == 2, 'без выгрузок — работающий'
    seen = {1: datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)}
    monkeypatch.setattr(routes.store, 'last_upload_by_user', lambda cursor, ids: seen)
    assert routes.resolve_user(None, {'sip': '6766'})['id'] == 1, 'журнал шлёт телефон этой учётки'
    with pytest.raises(ValueError):
        routes.resolve_user(None, {})


def _chunk(text, machine='RM87', file_id='F1', offset=0, raw_bytes=None, version='3.22.72', user_id=412):
    raw = text.encode('utf-8')
    first, _last = logtext.line_span(raw)
    return {'machine': machine, 'win_user': 'a.testova', 'version': version, 'file_id': file_id,
            'file_offset': offset, 'raw_bytes': len(raw) if raw_bytes is None else raw_bytes,
            'first_line_at': first,
            'body_sealed': crypto.seal(gzip.compress(raw), crypto.aad(user_id, machine, file_id, offset))}


def test_log_is_glued_by_machine_and_marks_what_never_reached_the_server():
    one = _chunk(SAMPLE, offset=0)
    two = _chunk("2026-11-29 15:00:00.000 [stat] применяем «Активный»\r\n", offset=one['raw_bytes'] + 500)
    other = _chunk("2026-11-29 16:00:00.000 [sys] телефон закрывается\r\n", machine='RM90', file_id='F9')
    text, lines = routes.build_log_text([one, two, other], None, None, user_id=412)
    assert text.startswith('==== машина RM87 · a.testova · iCORE Phone 3.22.72 ====\n')
    assert 'пропуск в выгрузке: 500 Б журнала не дошло до сервера' in text
    assert '==== машина RM90' in text and text.index('RM90') > text.index('применяем')
    assert lines == SAMPLE.count('\r\n') + 2


# ── шифрование (владелец 01.12.2026: «чтобы все данные передавались и хранились безопасно») ─────────

def test_sealed_piece_hides_the_journal_and_opens_only_for_its_own_row():
    plain = gzip.compress(SAMPLE.encode('utf-8'))
    bound = crypto.aad(412, 'RM87', 'F1', 0)
    sealed = crypto.seal(plain, bound)
    assert sealed[:2] == bytes([crypto.VERSION, crypto.KEY_DERIVED])
    assert plain not in sealed and b'QueueTest' not in sealed
    assert crypto.unseal(sealed, bound) == plain
    assert crypto.seal(plain, bound) != sealed, 'nonce свой у каждого куска'
    for other in (crypto.aad(413, 'RM87', 'F1', 0), crypto.aad(412, 'RM90', 'F1', 0),
                  crypto.aad(412, 'RM87', 'F2', 0), crypto.aad(412, 'RM87', 'F1', 1)):
        with pytest.raises(ValueError):
            crypto.unseal(sealed, other)
    broken = sealed[:-1] + bytes([sealed[-1] ^ 1])
    with pytest.raises(ValueError):
        crypto.unseal(broken, bound)
    with pytest.raises(ValueError):
        crypto.unseal(b'\x09' + sealed[1:], bound)


def test_own_key_is_used_once_set_and_older_pieces_stay_readable(monkeypatch):
    bound = crypto.aad(412, 'RM87', 'F1', 0)
    before = crypto.seal(b'old', bound)
    monkeypatch.setenv(crypto.ENV_KEY, base64.b64encode(b'k' * 32).decode('ascii'))
    after = crypto.seal(b'new', bound)
    assert after[1] == crypto.KEY_OWN and before[1] == crypto.KEY_DERIVED
    assert crypto.unseal(before, bound) == b'old' and crypto.unseal(after, bound) == b'new'
    monkeypatch.setenv(crypto.ENV_KEY, 'просто фраза, не base64')
    assert crypto.unseal(crypto.seal(b'phrase', bound), bound) == b'phrase'
    # Цена ключа из JWT_SECRET: без своего ключа смена секрета делает прежние куски нечитаемыми.
    monkeypatch.delenv(crypto.ENV_KEY)
    monkeypatch.setenv('JWT_SECRET', 'rotated')
    with pytest.raises(ValueError):
        crypto.unseal(before, bound)


def test_without_any_key_nothing_is_sealed(monkeypatch):
    monkeypatch.delenv('JWT_SECRET')
    assert not crypto.key_ready()
    with pytest.raises(crypto.KeyMissing):
        crypto.seal(b'x', crypto.aad(1, 'M', 'F', 0))


def test_unreadable_piece_is_marked_and_the_rest_is_still_given():
    good = _chunk(SAMPLE, offset=0)
    stranger = _chunk("2026-11-29 15:00:00.000 [stat] чужой кусок\r\n", offset=good['raw_bytes'], user_id=999)
    text, lines = routes.build_log_text([good, stranger], None, None, user_id=412)
    assert 'кусок журнала (' in text and 'не прочитан' in text
    assert 'чужой кусок' not in text and 'QueueTest' in text
    assert lines == SAMPLE.count('\r\n')


# ── ручки ────────────────────────────────────────────────────────────────────

class FakeDb:
    @contextlib.contextmanager
    def _get_cursor(self):
        yield object()


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(schema, 'ensure_schema', lambda db: True)
    monkeypatch.setattr(routes, '_maybe_prune', lambda db: None)
    for name in ('ICORE_PHONE_DIAG_UPLOAD', 'ICORE_PHONE_DIAG_INTERVAL_SEC', 'ICORE_PHONE_DIAG_DAILY_MB',
                 'ICORE_PHONE_DIAG_RETENTION_DAYS'):
        monkeypatch.delenv(name, raising=False)
    who = {'id': 412, 'role': 'operator'}
    stored = []
    state = {'received': 0, 'stored': stored, 'who': who, 'chunks': [], 'access': []}

    def insert_chunk(cursor, **row):
        key = (row['machine'], row['file_id'], row['file_offset'])
        if row['file_id'] and any((r['machine'], r['file_id'], r['file_offset']) == key for r in stored):
            return False
        stored.append(row)
        return True

    def piece_length(cursor, machine, file_id, offset):
        return next((r['raw_bytes'] for r in stored
                     if (r['machine'], r['file_id'], r['file_offset']) == (machine, file_id, offset)), None)

    def previous_line_at(cursor, machine, file_id, offset):
        earlier = [r for r in stored if (r['machine'], r['file_id']) == (machine, file_id)
                   and r['file_offset'] < offset and r['last_at'] is not None]
        return max(earlier, key=lambda r: r['file_offset'])['last_at'] if earlier else None

    monkeypatch.setattr(routes.store, 'insert_chunk', insert_chunk)
    monkeypatch.setattr(routes.store, 'piece_length', piece_length)
    monkeypatch.setattr(routes.store, 'previous_line_at', previous_line_at)
    monkeypatch.setattr(routes.store, 'received_bytes_since', lambda cursor, user_id, hours=24: state['received'])
    monkeypatch.setattr(routes.store, 'find_users', lambda cursor, **kw: [
        {'id': 412, 'name': 'Тестова Анна', 'login': 'testova', 'sip_number': '6766', 'status': 'working'}])
    monkeypatch.setattr(routes.store, 'chunks_between', lambda cursor, user_id, start, end: list(state['chunks']))
    monkeypatch.setattr(routes.store, 'log_access', lambda cursor, **row: state['access'].append(row))

    app = Flask(__name__)
    for bp in routes.build_phone_diag_blueprints(
            db=FakeDb(), require_api_key=lambda f: f, preflight=lambda: ('', 204),
            resolve_requester=lambda: (who['id'], (who['id'], 'Имя', 'login', who['role']), None),
            is_super_admin=lambda requester_id, requester: requester[3] == 'super_admin'):
        app.register_blueprint(bp)
    state['client'] = app.test_client()
    return state


def _upload(api, raw, **extra):
    body = {'data': b64(raw), 'file': 'icore-diag.log', 'file_id': 'F1', 'offset': 0, 'machine': 'RM87',
            'win_user': 'a.testova', 'version': '3.22.72'}
    body.update(extra)
    return api['client'].post('/api/operator/phone_diag', json=body)


def test_upload_is_stored_under_the_token_user_with_its_span(api, monkeypatch):
    monkeypatch.setenv('ICORE_PHONE_DIAG_INTERVAL_SEC', '120')
    raw = logtext.UTF8_BOM + SAMPLE.encode('utf-8')
    response = _upload(api, raw, user_id=999)
    assert response.status_code == 200
    assert response.get_json() == {'status': 'success', 'stored': True, 'duplicate': False, 'enabled': True,
                                   'next_s': 120}
    row = api['stored'][0]
    assert row['user_id'] == 412, 'чей журнал — решает токен, не тело запроса'
    assert row['raw_bytes'] == len(raw), 'сырой размер с BOM — по нему сервер видит пропуски между кусками'
    assert _open(row) == SAMPLE
    assert b'QueueTest' not in row['body_sealed'], 'в базу уходит только шифротекст'
    assert row['first_at'] == datetime(2026, 11, 29, 14, 6, 38, 852000)
    assert (row['machine'], row['win_user'], row['version']) == ('RM87', 'a.testova', '3.22.72')


def test_without_a_key_the_piece_is_refused_not_stored_open(api, monkeypatch):
    monkeypatch.delenv('JWT_SECRET')
    response = _upload(api, SAMPLE.encode('utf-8'))
    assert response.status_code == 503
    assert api['stored'] == []


NEXT_DAY = (
    "2026-12-01 09:18:50.266 [sys] ======== iCORE Phone 3.22.72 ========\r\n"
    "  машина: STAND-PC\r\n"
    "2026-12-01 09:19:38.049 [stat] применяем «Активный»: DND=0\r\n"
)


def test_split_by_day_cuts_right_before_the_first_stamp_of_the_new_day():
    raw = logtext.UTF8_BOM + (SAMPLE + NEXT_DAY).encode('utf-8')
    bounds = logtext.split_by_day(raw)
    assert len(bounds) == 2 and bounds[0][0] == 0 and bounds[-1][1] == len(raw)
    first, second = (raw[a:b] for a, b in bounds)
    assert first.endswith(b'+77000000002\r\n'), 'продолжения дампа остаются со своей строкой'
    assert second.startswith(b'2026-12-01 09:18:50.266 [sys]')
    assert logtext.split_by_day(SAMPLE.encode('utf-8')) == [(0, len(SAMPLE.encode('utf-8')))]
    assert logtext.split_by_day(b'--end msg--\r\n') == [(0, 13)]


def test_piece_over_midnight_is_stored_by_days(api):
    raw = (SAMPLE + NEXT_DAY).encode('utf-8')
    assert _upload(api, raw, offset=1000).get_json()['stored'] is True
    rows = api['stored']
    assert [(r['file_offset'], r['first_at'].date().isoformat(), r['last_at'].date().isoformat()) for r in rows] == [
        (1000, '2026-11-29', '2026-11-29'), (1000 + len(SAMPLE.encode('utf-8')), '2026-12-01', '2026-12-01')]
    assert sum(r['raw_bytes'] for r in rows) == len(raw)


def test_longer_repeat_of_a_stored_piece_keeps_only_its_new_tail(api):
    head = SAMPLE.encode('utf-8')
    assert _upload(api, head).get_json()['stored'] is True
    # Ответ потерялся, телефон прислал с того же места снова — файл за это время дорос.
    longer = head + "2026-11-29 14:10:00.000 [call] новая строка\r\n".encode('utf-8')
    payload = _upload(api, longer).get_json()
    assert (payload['stored'], payload['duplicate']) == (True, False)
    tail = api['stored'][-1]
    assert (tail['file_offset'], tail['raw_bytes']) == (len(head), len(longer) - len(head))
    assert _open(tail) == "2026-11-29 14:10:00.000 [call] новая строка\r\n"


def test_piece_of_dump_continuations_takes_the_time_of_the_previous_piece(api):
    head = SAMPLE.encode('utf-8')
    _upload(api, head)
    _upload(api, b'Via: SIP/2.0/UDP 10.0.0.1:5060\r\n--end msg--\r\n', offset=len(head))
    tail = api['stored'][-1]
    assert tail['first_at'] == tail['last_at'] == datetime(2026, 11, 29, 14, 9, 13, 588000)


def test_same_piece_again_is_not_a_second_row(api):
    raw = SAMPLE.encode('utf-8')
    assert _upload(api, raw).get_json()['stored'] is True
    again = _upload(api, raw).get_json()
    assert (again['stored'], again['duplicate']) == (False, True)
    assert len(api['stored']) == 1


def test_switched_off_upload_drops_the_piece_and_asks_once_an_hour(api, monkeypatch):
    monkeypatch.setenv('ICORE_PHONE_DIAG_UPLOAD', '0')
    payload = _upload(api, SAMPLE.encode('utf-8')).get_json()
    assert payload == {'status': 'success', 'stored': False, 'enabled': False, 'next_s': 3600}
    assert api['stored'] == []


def test_over_the_daily_ceiling_the_piece_is_dropped(api, monkeypatch):
    monkeypatch.setenv('ICORE_PHONE_DIAG_DAILY_MB', '1')
    api['received'] = 1024 * 1024
    payload = _upload(api, SAMPLE.encode('utf-8')).get_json()
    assert (payload['stored'], payload['reason'], payload['next_s']) == (False, 'quota', 3600)
    assert api['stored'] == []


def test_bad_pieces_are_refused(api):
    client = api['client']
    assert client.post('/api/operator/phone_diag', json={}).status_code == 400
    assert client.post('/api/operator/phone_diag', json={'data': '###'}).status_code == 400
    assert _upload(api, b'x', offset=-5).status_code == 400
    assert _upload(api, b'x', offset='abc').status_code == 400
    assert _upload(api, b'x' * (logtext.MAX_CHUNK_BYTES + 1)).status_code == 413


@pytest.mark.parametrize('path', ['/api/admin/phone-diag/phones', '/api/admin/phone-diag/days?sip=6766',
                                  '/api/admin/phone-diag/log?sip=6766&date=2026-11-29'])
def test_reading_the_journal_is_for_super_admin_only(api, path):
    api['who']['role'] = 'admin'
    assert api['client'].get(path).status_code == 403


def test_day_log_downloads_as_a_text_file(api):
    api['who']['role'] = 'super_admin'
    api['chunks'] = [_chunk(SAMPLE)]
    response = api['client'].get('/api/admin/phone-diag/log?sip=6766&date=2026-11-29')
    assert response.status_code == 200
    assert response.headers['Content-Type'] == 'text/plain; charset=utf-8'
    assert response.headers['Content-Disposition'] == 'attachment; filename="icore-diag-6766-2026-11-29.log"'
    assert response.headers['Access-Control-Expose-Headers'] == 'Content-Disposition', 'портал на другом адресе'
    body = response.get_data()
    assert body.startswith(logtext.UTF8_BOM), 'журнал открывают «Блокнотом» — как файл на компьютере оператора'
    assert 'QueueTest' in body.decode('utf-8')

    phone = api['client'].get('/api/admin/phone-diag/log?sip=6766&date=2026-11-29&from=14:06&view=phone')
    assert phone.status_code == 200
    assert phone.headers['Content-Disposition'] == 'attachment; filename="icore-diag-6766-2026-11-29-1406-phone.log"'
    text = phone.get_data().decode('utf-8')
    assert 'QueueTest' not in text and 'ОТКАЗ входящему' in text
    # Каждое скачивание — строкой в журнале доступа: кто (из токена), чей, окно и вид.
    assert [(a['admin_id'], a['user_id'], a['view']) for a in api['access']] == [(412, 412, 'all'), (412, 412, 'phone')]
    assert api['access'][1]['start'] == datetime(2026, 11, 29, 14, 6)
    assert response.headers['Cache-Control'] == 'no-store'


def test_journal_is_not_given_without_a_trace_of_who_took_it(api, monkeypatch):
    api['who']['role'] = 'super_admin'
    api['chunks'] = [_chunk(SAMPLE)]

    def broken(cursor, **row):
        raise RuntimeError('база недоступна')

    monkeypatch.setattr(routes.store, 'log_access', broken)
    response = api['client'].get('/api/admin/phone-diag/log?sip=6766&date=2026-11-29')
    assert response.status_code == 500
    assert 'QueueTest' not in response.get_data(as_text=True)


def test_empty_window_is_404_and_bad_date_is_400(api):
    api['who']['role'] = 'super_admin'
    client = api['client']
    assert client.get('/api/admin/phone-diag/log?sip=6766&date=2026-11-29').status_code == 404
    api['chunks'] = [_chunk(SAMPLE)]
    assert client.get('/api/admin/phone-diag/log?sip=6766&date=2026-11-29&from=20:00').status_code == 404
    response = client.get('/api/admin/phone-diag/log?sip=6766&date=29.11.2026')
    assert response.status_code == 400 and 'ГГГГ-ММ-ДД' in response.get_json()['error']


# ── проводка в монолите ──────────────────────────────────────────────────────

def test_monolith_registers_both_blueprints_for_super_admin_by_role():
    source = source_cache.read(source_cache.ROOT / 'bot_schedule2.py')
    start = source.index('from phone_diag.routes import build_phone_diag_blueprints')
    block = source[start:start + 1200]
    assert '_phone_diag_schema.ensure_schema(db)' in block
    assert 'app.register_blueprint(_phone_diag_bp)' in block
    assert '_is_super_admin_role(requester[3])' in block
