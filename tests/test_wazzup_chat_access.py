"""«Чаты ОП» в режиме обработки: кому раздел открыт и чем это подтверждается.

Правила — wazzup/access.py, проводка — bot_schedule2.py (_wazzup_chat_access и
гарды). Функции монолита исполняются настоящие, вырезанные из исходника: копия
правила в тесте проверяла бы саму себя.
"""
import ast
import base64
import hashlib
import hmac
import unittest
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from tests import source_cache
from wazzup import access

ROOT = Path(__file__).resolve().parents[1]
BOT_SOURCE = (source_cache.monolith_flat_path()).read_text(encoding='utf-8-sig')
APP_SOURCE = (ROOT / 'src' / 'App.jsx').read_text(encoding='utf-8')

SECRET = 'unit-test-secret'
SESSION = '11111111-2222-3333-4444-555555555555'
NOW = datetime(2026, 10, 8, 9, 0, tzinfo=timezone.utc)


def _load(names, namespace):
    """Объявления верхнего уровня bot_schedule2.py — в namespace, как они написаны."""
    wanted = set(names)
    for node in source_cache.parse(BOT_SOURCE).body:
        targets = []
        if isinstance(node, ast.FunctionDef):
            targets = [node.name]
        elif isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
        if wanted & set(targets):
            exec(compile(ast.Module(body=[node], type_ignores=[]), 'bot_schedule2.py', 'exec'),
                 namespace)
            wanted -= set(targets)
    assert not wanted, f'не найдено в bot_schedule2.py: {sorted(wanted)}'
    return namespace


class VerifierRuleTests(unittest.TestCase):
    def test_who_is_a_verifier(self):
        cases = [
            # роль, отдел, модель дня, статус -> верификатор?
            (('operator', 'op', 'op_verificator', 'working'), True),
            (('Operator', ' OP ', 'OP_VERIFICATOR', None), True),
            # Группа решает, а не отдел: «Основа» и «Поток» пишут клиентам из своих программ.
            (('operator', 'op', 'op_osnova', 'working'), False),
            (('operator', 'op', 'op_potok', 'working'), False),
            (('operator', 'op', '', 'working'), False),
            # Модель та же, отдел чужой — такого быть не должно, и доступа он не даёт.
            (('operator', 'szov', 'op_verificator', 'working'), False),
            # Стажёру QR портал не выдаёт; супервайзер и глава идут своей дорогой.
            (('trainee', 'op', 'op_verificator', 'working'), False),
            (('sv', 'op', 'op_verificator', 'working'), False),
            (('admin', 'op', 'op_verificator', 'working'), False),
            (('operator', 'op', 'op_verificator', 'fired'), False),
            (('operator', 'op', 'op_verificator', 'dismissal'), False),
        ]
        for args, expected in cases:
            with self.subTest(args=args):
                self.assertEqual(access.is_verifier(*args), expected)

    def test_only_super_admins_process_without_the_gate(self):
        """Решение владельца 08.10.2026: «пока что суперадмины»."""
        self.assertTrue(access.processes_without_gate('super_admin', 'working'))
        self.assertTrue(access.processes_without_gate('SUPER_ADMIN'))
        for role in ('admin', 'sv', 'operator', 'trainer', '', None):
            self.assertFalse(access.processes_without_gate(role, 'working'), role)
        for status in ('fired', 'dismissal'):
            self.assertFalse(access.processes_without_gate('super_admin', status), status)

    def test_icore_author_key(self):
        self.assertEqual(access.icore_author_id(241), 'icore:241')
        self.assertTrue(access.is_icore_author('icore:241'))
        # Автор самого Wazzup — число строкой, «Поток» — 'potok:<имя>'.
        for other in ('12345678', 'potok:иванов иван', '', None):
            self.assertFalse(access.is_icore_author(other), other)


class QrTokenTests(unittest.TestCase):
    def test_round_trip(self):
        token, expires_at = access.build_qr_token(SECRET, SESSION, 241, now=NOW)
        self.assertEqual(expires_at, NOW + timedelta(seconds=access.QR_TTL_SECONDS))
        claims = access.decode_qr_token(SECRET, access.QR_PREFIX + token, now=NOW)
        self.assertEqual(claims, {'session_id': SESSION, 'user_id': 241, 'expires_at': expires_at})

    def test_prefix_is_optional_and_case_insensitive(self):
        """В поле ручного ввода приносят и голый токен, и строку в другом регистре."""
        token, _ = access.build_qr_token(SECRET, SESSION, 241, now=NOW)
        for raw in (token, 'otpw:' + token, '  OTPW:' + token + '  ', 'OTPW:' + token.lower()):
            with self.subTest(raw=raw[:12]):
                self.assertEqual(access.decode_qr_token(SECRET, raw, now=NOW)['user_id'], 241)
        self.assertTrue(access.is_chat_qr('otpw:abc'))
        self.assertFalse(access.is_chat_qr('OTPQ:abc'))

    def test_expired_code_is_named_as_such(self):
        token, expires_at = access.build_qr_token(SECRET, SESSION, 241, now=NOW)
        for moment in (expires_at, expires_at + timedelta(seconds=1)):
            with self.assertRaises(access.QrError) as caught:
                access.decode_qr_token(SECRET, token, now=moment)
            self.assertEqual(caught.exception.reason, 'expired')
        access.decode_qr_token(SECRET, token, now=expires_at - timedelta(seconds=1))

    def test_tampered_and_foreign_codes_are_rejected(self):
        token, _ = access.build_qr_token(SECRET, SESSION, 241, now=NOW)
        raw = bytearray(base64.b32decode(token + '=' * (-len(token) % 8)))
        raw[18] ^= 0x01                              # чужой сотрудник в том же коде
        forged = base64.b32encode(bytes(raw)).decode().rstrip('=')
        for bad, reason in ((forged, 'signature'), ('', 'format'), ('OTPW:', 'format'),
                            ('не base32!', 'format'), (token[:-4], 'format'), (token + 'AAAA', 'format')):
            with self.subTest(bad=bad[:10]):
                with self.assertRaises(access.QrError) as caught:
                    access.decode_qr_token(SECRET, bad, now=NOW)
                self.assertEqual(caught.exception.reason, reason)
        with self.assertRaises(access.QrError) as caught:
            access.decode_qr_token('another-secret', token, now=NOW)
        self.assertEqual(caught.exception.reason, 'signature')

    def test_general_qr_does_not_open_chats_and_vice_versa(self):
        """Два ключа — два кода. Иначе требование о коде главы отдела обходилось бы
        подтверждением любого другого раздела: тот же скан, только без кода."""
        namespace = {'hmac': hmac, 'hashlib': hashlib, 'base64': base64, 'uuid': uuid,
                     'datetime': datetime, 'timezone': timezone, 'timedelta': timedelta,
                     'SENSITIVE_QR_SECRET': SECRET, 'SENSITIVE_QR_TTL_SECONDS': 300,
                     '_decode_legacy_sensitive_qr_token': lambda token: (_ for _ in ()).throw(
                         ValueError('Invalid QR token format'))}
        _load(('SENSITIVE_QR_BODY_BYTES', 'SENSITIVE_QR_SIGNATURE_BYTES', '_sensitive_qr_signature',
               '_build_sensitive_qr_token', '_decode_sensitive_qr_token'), namespace)
        general, _ = namespace['_build_sensitive_qr_token'](SESSION, 241)
        self.assertEqual(namespace['_decode_sensitive_qr_token'](general)['user_id'], 241)
        with self.assertRaises(access.QrError) as caught:
            access.decode_qr_token(SECRET, general)
        self.assertEqual(caught.exception.reason, 'signature')

        chat, _ = access.build_qr_token(SECRET, SESSION, 241)
        with self.assertRaises(ValueError):
            namespace['_decode_sensitive_qr_token'](chat)


class TelegramCodeTests(unittest.TestCase):
    def test_code_is_six_digits(self):
        for _ in range(200):
            code = access.new_code()
            self.assertRegex(code, r'^\d{6}$')

    def test_typed_code_is_normalised(self):
        for raw, expected in (('482915', '482915'), (' 482 915 ', '482915'), ('48-29-15', '482915'),
                              (482915, '482915'), ('48291', None), ('4829155', None), ('', None),
                              (None, None), ('abcdef', None), ('4 8 2 9 1 5' + ' ' * 20, '482915'),
                              # Шесть цифр, выуженные из чужого длинного текста, кодом не считаем.
                              ('заказ 48 от 29 числа, 15 тенге', None)):
            with self.subTest(raw=raw):
                self.assertEqual(access.normalize_code(raw), expected)

    def test_hash_is_bound_to_its_scan(self):
        first, second = uuid.uuid4(), uuid.uuid4()
        stored = access.hash_code(SECRET, first, '482915')
        self.assertNotIn('482915', stored)
        self.assertTrue(access.code_matches(SECRET, first, '482915', stored))
        self.assertFalse(access.code_matches(SECRET, first, '482916', stored))
        # Тот же код к другому скану не подходит.
        self.assertFalse(access.code_matches(SECRET, second, '482915', stored))
        self.assertFalse(access.code_matches('other-secret', first, '482915', stored))
        self.assertFalse(access.code_matches(SECRET, first, '482915', None))


class _StateCursor:
    """Отвечает на единственный запрос load_operator_state заранее заданной строкой."""

    def __init__(self, rows, calls):
        self.rows, self.calls, self.row = rows, calls, None

    def execute(self, sql, params):
        self.calls.append(params)
        self.row = self.rows.get(params['user_id'])

    def fetchone(self):
        return self.row


class OperatorStateTests(unittest.TestCase):
    def _state(self, row, session_id=SESSION):
        calls = []
        state = access.load_operator_state(_StateCursor({7: row}, calls), 7, session_id,
                                           date(2026, 10, 8), 367)
        return state, calls[0]

    def test_verifier_with_confirmed_session(self):
        state, params = self._state(('operator', 'working', 'op', 'op_verificator', True))
        self.assertEqual(state, {'verifier': True, 'potok': False, 'unlocked': True})
        self.assertEqual((params['day'], params['sales_department_id'], params['session_id']),
                         (date(2026, 10, 8), 367, SESSION))

    def test_verifier_without_confirmation_is_locked(self):
        state, _ = self._state(('operator', 'working', 'op', 'op_verificator', False))
        self.assertEqual(state, {'verifier': True, 'potok': False, 'unlocked': False})

    def test_confirmation_does_not_make_anyone_a_verifier(self):
        """Строка доступа осталась, а человека перевели в другую группу."""
        state, _ = self._state(('operator', 'working', 'op', 'op_osnova', True))
        self.assertEqual(state, {'verifier': False, 'potok': False, 'unlocked': False})

    def test_potok_group_is_its_own_mode_behind_the_same_qr(self):
        """Группа «Поток» (владелец, 20.10.2026): не верификатор, но тот же замок."""
        state, _ = self._state(('operator', 'working', 'op', 'op_potok', True))
        self.assertEqual(state, {'verifier': False, 'potok': True, 'unlocked': True})
        state, _ = self._state(('operator', 'working', 'op', 'op_potok', False))
        self.assertEqual(state, {'verifier': False, 'potok': True, 'unlocked': False})
        for row in (('sv', 'working', 'op', 'op_potok', True), ('operator', 'fired', 'op', 'op_potok', True),
                    ('operator', 'working', 'szov', 'op_potok', True)):
            state, _ = self._state(row)
            self.assertEqual(state, {'verifier': False, 'potok': False, 'unlocked': False}, row)

    def test_session_id_is_cleaned(self):
        self.assertEqual(access.clean_session_id(SESSION.upper()), SESSION)
        self.assertEqual(access.clean_session_id(uuid.UUID(SESSION)), SESSION)
        for missing in (None, '', 'None', 'not-a-session', 12345, '1234'):
            self.assertIsNone(access.clean_session_id(missing), missing)

    def test_no_session_means_locked_and_does_not_break_the_query(self):
        for missing in (None, '', 'None', 'not-a-session'):
            state, params = self._state(('operator', 'working', 'op', 'op_verificator', True), missing)
            self.assertEqual(state, {'verifier': True, 'potok': False, 'unlocked': False})
            uuid.UUID(params['session_id'])          # в запрос ушёл разбираемый uuid, не пустая строка

    def test_unknown_user(self):
        state, _ = self._state(None)
        self.assertEqual(state, {'verifier': False, 'potok': False, 'unlocked': False})

    def test_query_reads_the_group_of_the_day_first(self):
        sql = ' '.join(access._OPERATOR_STATE_SQL.split())
        self.assertIn('COALESCE(gm.calculation_model_code, dir.calculation_model_code', sql)
        self.assertIn('gom.start_date <= %(day)s::date', sql)
        # Доступ живёт только вместе с живой сессией.
        self.assertIn('s.revoked_at IS NULL', sql)
        self.assertIn("s.expires_at > (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')", sql)
        self.assertIn('a.revoked_at IS NULL', sql)
        # Обычный QR портала тоже открывает чаты (09.10.2026) — но только своей сессии.
        self.assertIn('AND s.user_id = u.id', sql)
        self.assertIn('AND (s.sensitive_data_unlocked OR EXISTS (SELECT 1 FROM wazzup_chat_access a', sql)


class CrmWindowRuleTests(unittest.TestCase):
    """Окно CRM (владелец, 23.10.2026: «дать доступ писать через crm всем кто есть в crm»)."""

    def test_crm_mode_is_for_those_who_do_not_write_here_themselves(self):
        applies = access.crm_window_applies
        self.assertTrue(applies({'mode': None}), 'раздела нет')
        self.assertTrue(applies({'mode': access.MODE_FULL, 'can_process': False}), 'только смотрит')
        for own in ({'mode': access.MODE_OPERATOR, 'locked': True}, {'mode': access.MODE_POTOK},
                    {'mode': access.MODE_FULL, 'can_process': True}):
            self.assertFalse(applies(own), own)

    def test_no_session_means_no_crm_window_and_no_query(self):
        calls = []
        cursor = SimpleNamespace(execute=lambda sql, params: calls.append(params))
        for missing in (None, '', 'None', 'not-a-session'):
            self.assertEqual(access.load_crm_window_state(cursor, 7, missing), {'crm': False, 'unlocked': False})
        self.assertEqual(calls, [])

    def test_lock_is_the_live_own_session_opened_by_the_link_or_the_qr(self):
        sql = ' '.join(access._CRM_WINDOW_SQL.split())
        self.assertIn('FROM wazzup_crm_sessions c WHERE c.session_id = %(session_id)s::uuid AND c.user_id = %(user_id)s', sql)
        self.assertIn('s.revoked_at IS NULL', sql)
        self.assertIn("s.expires_at > (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')", sql)
        self.assertIn('AND (s.sensitive_data_unlocked OR EXISTS (SELECT 1 FROM wazzup_chat_access a', sql)


# ── _wazzup_chat_access и гарды: настоящие функции монолита ───────────────────

USERS = {
    # id: (роль, статус)
    1: ('super_admin', 'working'),
    2: ('admin', 'working'),            # глобальный админ
    3: ('admin', 'working'),            # глава ОП
    4: ('sv', 'working'),               # СВ ОП
    5: ('operator', 'working'),         # верификатор, доступ подтверждён
    6: ('operator', 'working'),         # верификатор, доступ не подтверждён
    7: ('operator', 'working'),         # оператор «Основы»
    8: ('operator', 'working'),         # оператор СЗоВ
    9: ('super_admin', 'fired'),
    10: ('operator', 'working'),        # группа «Поток», доступ подтверждён
    11: ('operator', 'working'),        # группа «Поток», доступ не подтверждён
    12: ('accounting_manager', 'working'),  # раздела в портале нет
}
FULL_AUDIENCE = {1, 2, 3, 4, 9}
OPERATOR_STATES = {5: {'verifier': True, 'potok': False, 'unlocked': True},
                   6: {'verifier': True, 'potok': False, 'unlocked': False},
                   10: {'verifier': False, 'potok': True, 'unlocked': True},
                   11: {'verifier': False, 'potok': True, 'unlocked': False}}
# Сессии окна CRM (владелец, 23.10.2026): 2 — по ссылке, 12 — вход паролем до QR.
CRM_WINDOWS = {2: {'crm': True, 'unlocked': True}, 12: {'crm': True, 'unlocked': False}}


def _user_tuple(user_id):
    role, status = USERS[user_id]
    row = [None] * 20
    row[0], row[2], row[3], row[11] = user_id, f'User {user_id}', role, status
    return tuple(row)


# Режимы аккаунта «Тез» — их считает _tez_chat_access_state (свои тесты — test_tez_chats_access.py).
TEZ_STATES = {
    20: {'user_id': 20, 'mode': 'tez', 'locked': False, 'can_process': True, 'channels': None, 'account': 'tez'},
    21: {'user_id': 21, 'mode': 'tez', 'locked': True, 'can_process': False, 'channels': None, 'account': 'tez'},
    2: {'user_id': 2, 'mode': 'full', 'locked': False, 'can_process': False, 'channels': None, 'account': 'tez'},
}


class ChatAccessWiringTests(unittest.TestCase):
    def setUp(self):
        self.state_calls = []
        self.window_calls = []
        self.windows = dict(CRM_WINDOWS)
        self.account = 'op'
        self.broken_state = False
        self.broken_window = False
        test = self

        class _Db:
            @staticmethod
            def get_user(id=None):
                return _user_tuple(id) if id in USERS else None

            @contextmanager
            def _get_cursor(self):
                yield object()

        def load_operator_state(cursor, user_id, session_id, day, sales_department_id):
            test.state_calls.append((user_id, session_id, sales_department_id))
            if test.broken_state:
                raise RuntimeError('pool timeout')
            return OPERATOR_STATES.get(user_id, {'verifier': False, 'potok': False, 'unlocked': False})

        def load_crm_window_state(cursor, user_id, session_id):
            test.window_calls.append((user_id, session_id))
            if test.broken_window:
                raise RuntimeError('pool timeout')
            return test.windows.get(user_id, {'crm': False, 'unlocked': False})

        wazzup_access = SimpleNamespace(
            MODE_FULL=access.MODE_FULL, MODE_OPERATOR=access.MODE_OPERATOR,
            MODE_POTOK=access.MODE_POTOK, MODE_CRM=access.MODE_CRM, GATED_MODES=access.GATED_MODES,
            MODE_TEZ=access.MODE_TEZ, TEZ_ACCOUNT=access.TEZ_ACCOUNT, MODE_ACCOUNTS=access.MODE_ACCOUNTS,
            POTOK_CHANNEL_IDS=access.POTOK_CHANNEL_IDS, CRM_CHANNEL_IDS=access.CRM_CHANNEL_IDS,
            processes_without_gate=access.processes_without_gate,
            crm_window_applies=access.crm_window_applies,
            load_operator_state=load_operator_state, load_crm_window_state=load_crm_window_state)
        self.tez_calls = []

        def tez_state(user_id):
            # «Чаты Тез» (18.12.2026): свои правила — здесь только то, что они спрашиваются отдельно.
            test.tez_calls.append(user_id)
            return TEZ_STATES.get(user_id, {'user_id': user_id, 'mode': None, 'locked': False,
                                            'can_process': False, 'channels': None, 'account': 'tez'})
        self.g = SimpleNamespace(user_id=None)
        self.namespace = {
            'g': self.g, 'db': _Db(), 'wazzup_access': wazzup_access,
            'wazzup_embed_auth': SimpleNamespace(SCOPE='crm_embed'),
            '_request_session_id': lambda: SESSION,
            'jsonify': lambda payload: payload,
            'logging': SimpleNamespace(exception=lambda *a, **k: None),
            'datetime': datetime, 'ZoneInfo': __import__('zoneinfo').ZoneInfo,
            'AI_QA_OP_DEPARTMENT_ID': 367,
            '_normalize_user_role': lambda role: str(role or '').strip().lower(),
            '_current_session_id_from_access_token': lambda: SESSION,
            '_verifier_chats_guard': lambda: (
                (self.g.user_id, None) if self.g.user_id in FULL_AUDIENCE
                else (None, ({'error': 'forbidden'}, 403))),
            '_wazzup_account_arg': lambda: self.account,
            '_wazzup_request_account': lambda: self.account,
            '_tez_chat_access_state': tez_state,
        }
        _load(('_wazzup_chat_access', '_wazzup_chat_reader_guard'), self.namespace)

    def _as(self, user_id, scope=None):
        self.g.__dict__.clear()
        self.g.user_id = user_id
        if scope:
            self.g.auth_scope = scope
        return self.namespace['_wazzup_chat_access']()

    def test_modes_table(self):
        expected = {
            # кто: (режим, закрыт, может писать)
            1: ('full', False, True),           # супер-админ пишет без подтверждения
            2: ('full', False, False),          # админ — просмотр, как раньше
            3: ('full', False, False),          # глава ОП — просмотр
            4: ('full', False, False),          # СВ ОП — просмотр
            5: ('operator', False, True),
            6: ('operator', True, False),
            7: (None, False, False),
            8: (None, False, False),
            9: ('full', False, False),          # уволенный супер-админ не пишет
            10: ('potok', False, True),         # «Поток» после QR пишет
            11: ('potok', True, False),         # «Поток» до QR — замок
            12: (None, False, False),           # в портале раздела нет
            None: (None, False, False),
        }
        for user_id, (mode, locked, can_process) in expected.items():
            with self.subTest(user_id=user_id):
                state = self._as(user_id)
                self.assertEqual((state['mode'], state['locked'], state['can_process']),
                                 (mode, locked, can_process))
                self.assertEqual(state['user_id'], user_id)
                # Свои каналы — только у «Потока»: +77070253322 (владелец, 20.10.2026).
                self.assertEqual(state['channels'],
                                 access.POTOK_CHANNEL_IDS if mode == 'potok' else None)

    def test_full_audience_is_not_asked_about_the_gate(self):
        """Прежней аудитории раздела запрос про группу и подтверждение не нужен."""
        self._as(2)
        self.assertEqual(self.state_calls, [])
        self._as(5)
        self.assertEqual(self.state_calls, [(5, SESSION, 367)])

    def test_computed_once_per_request(self):
        self._as(5)
        for _ in range(3):
            self.namespace['_wazzup_chat_access']()
            self.namespace['_wazzup_chat_reader_guard']()
        self.assertEqual(len(self.state_calls), 1)

    def test_database_failure_closes_the_section(self):
        self.broken_state = True
        state = self._as(5)
        self.assertEqual((state['mode'], state['can_process']), (None, False))

    def test_reader_guard(self):
        guard = self.namespace['_wazzup_chat_reader_guard']
        forbidden = (None, ({'error': 'forbidden'}, 403))
        for user_id in (1, 2, 3, 4):
            self._as(user_id)
            self.assertEqual(guard(), (user_id, None), user_id)
        self._as(5)
        self.assertEqual(guard(), (5, None))
        self._as(10)
        self.assertEqual(guard(), (10, None))
        for locked_id in (6, 11):
            self._as(locked_id)
            requester, error = guard()
            self.assertIsNone(requester)
            self.assertEqual(error[1], 403)
            self.assertEqual(error[0]['code'], 'CHAT_ACCESS_LOCKED')
        for user_id in (7, 8, None):
            self._as(user_id)
            self.assertEqual(guard(), forbidden, user_id)

    def test_verifier_reads_only_the_op_account(self):
        """«Поток» ведут другие люди — верификатору его нет ни на экране, ни в ручках."""
        guard = self.namespace['_wazzup_chat_reader_guard']
        for account in ('potok', None):
            self.account = account
            for gated in (5, 10):
                self._as(gated)
                self.assertEqual(guard(), (None, ({'error': 'forbidden'}, 403)), (gated, account))
            self._as(2)
            self.assertEqual(guard(), (2, None), account)

    # ── «Чаты Тез» (владелец, 18.12.2026) ──

    def test_tez_account_has_its_own_rule_and_never_leaks_into_op(self):
        """Аккаунт 'tez' считается своим правилом; верификатор и «Поток» его не видят, а оператор
        Тез не видит «op» и «Поток» — ни списком, ни ручками."""
        guard = self.namespace['_wazzup_chat_reader_guard']
        forbidden = (None, ({'error': 'forbidden'}, 403))
        self.account = 'tez'
        self._as(20)
        self.assertEqual(guard(), (20, None))
        self._as(21)
        requester, error = guard()
        self.assertIsNone(requester)
        self.assertEqual((error[1], error[0]['code']), (403, 'CHAT_ACCESS_LOCKED'))
        for op_people in (5, 10, 3, 4):
            self._as(op_people)
            self.assertEqual(guard(), forbidden, op_people)
        self.assertEqual(self.state_calls, [], 'правило верификатора у «Тез» не спрашивается')
        # Оператор Тез в аккаунтах Wazzup: режима нет — отказ.
        for account in ('op', 'potok'):
            self.account = account
            self._as(20)
            self.assertEqual(guard(), forbidden, account)

    def test_tez_and_op_rules_are_computed_once_each_per_request(self):
        self._as(2)
        self.account = 'tez'
        for _ in range(3):
            self.namespace['_wazzup_chat_access']()
            self.namespace['_wazzup_chat_reader_guard']()
        self.account = 'op'
        self.namespace['_wazzup_chat_access']()
        self.assertEqual(self.tez_calls, [2])

    # ── окно CRM (владелец, 23.10.2026: «дать доступ писать через crm всем кто есть в crm») ──

    def test_crm_window_session_writes_to_the_crm_number(self):
        crm = 'crm_embed'
        # Админ смотрит в портале, а в окне CRM по ссылке пишет — только в номер CRM.
        state = self._as(2, crm)
        self.assertEqual((state['mode'], state['locked'], state['can_process'], state['channels']),
                         ('crm', False, True, access.CRM_CHANNEL_IDS))
        # Раздела в портале нет вовсе: после входа паролем — замок до QR, потом пишет.
        state = self._as(12, crm)
        self.assertEqual((state['mode'], state['locked'], state['can_process']), ('crm', True, False))
        self.windows[12] = {'crm': True, 'unlocked': True}
        self.assertEqual(self._as(12, crm)['can_process'], True)
        # Сессия окна, но не из CRM (нет пометки: окно открыли без подписи CRM) — как было.
        self.assertEqual(self._as(7, crm)['mode'], None)
        self.assertEqual(self.window_calls[-1], (7, SESSION))

    def test_own_rights_win_over_the_crm_window(self):
        """Верификатор остаётся со сменой и всеми каналами, «Поток» — со своим каналом,
        супер-админ — со всем; окно CRM у них даже не спрашивается."""
        self.windows.update({1: {'crm': True, 'unlocked': True}, 5: {'crm': True, 'unlocked': True},
                             10: {'crm': True, 'unlocked': True}})
        self.assertEqual((self._as(1, 'crm_embed')['mode'], self._as(1, 'crm_embed')['channels']), ('full', None))
        self.assertEqual((self._as(5, 'crm_embed')['mode'], self._as(5, 'crm_embed')['channels']), ('operator', None))
        self.assertEqual(self._as(10, 'crm_embed')['mode'], 'potok')
        self.assertEqual(self.window_calls, [])

    def test_portal_sessions_never_ask_about_the_crm_window(self):
        for user_id in (2, 7, 12):
            self._as(user_id)
        self.assertEqual(self.window_calls, [])
        self.assertEqual(self._as(2)['mode'], 'full')

    def test_crm_window_lock_and_account_go_through_the_reader_guard(self):
        guard = self.namespace['_wazzup_chat_reader_guard']
        self._as(12, 'crm_embed')
        requester, error = guard()
        self.assertIsNone(requester)
        self.assertEqual((error[1], error[0]['code']), (403, 'CHAT_ACCESS_LOCKED'))
        self._as(2, 'crm_embed')
        self.assertEqual(guard(), (2, None))
        self.account = 'potok'
        self._as(2, 'crm_embed')
        self.assertEqual(guard(), (None, ({'error': 'forbidden'}, 403)), 'окну CRM — только «op»')

    def test_crm_window_check_failure_keeps_the_portal_rights(self):
        self.broken_window = True
        state = self._as(2, 'crm_embed')
        self.assertEqual((state['mode'], state['can_process'], state['channels']), ('full', False, None))
        self.assertEqual(self._as(12, 'crm_embed')['mode'], None)


class WiringTextTests(unittest.TestCase):
    """Места, где правило подключено. Сломанная проводка не роняет ни один
    поведенческий тест выше — поэтому сверяем её отдельно."""

    def test_processing_blueprint_uses_the_shared_rule(self):
        call = BOT_SOURCE[BOT_SOURCE.index('app.register_blueprint(build_pilot_blueprint('):]
        call = call[:call.index('wazzup_syntony.start_worker(db)')]
        self.assertIn('guard=_wazzup_chat_reader_guard', call)
        self.assertIn('access=_wazzup_chat_access', call)
        self.assertIn("stream_limit=_env_int('WAZZUP_PILOT_STREAM_LIMIT'", call)

    def test_workspace_blueprint_reuses_the_qr_approval_perimeter(self):
        call = BOT_SOURCE[BOT_SOURCE.index('build_wazzup_workspace_blueprint('):]
        call = call[:call.index('app.register_blueprint(_wazzup_workspace_bp)')]
        self.assertIn('chat_access=_wazzup_chat_access', call)
        self.assertIn('approval_perimeter_error=_sensitive_access_approval_error', call)
        self.assertIn('approver_context=_wazzup_chat_approver_context', call)
        self.assertIn('secret=SENSITIVE_QR_SECRET', call)
        self.assertIn('sales_department_id=AI_QA_OP_DEPARTMENT_ID', call)

    def test_shift_watcher_is_scheduled(self):
        self.assertIn("id='wazzup_workspace_sweep_2min'", BOT_SOURCE)
        self.assertIn('_wazzup_workspace_sweep = _wazzup_workspace_bp.sweep', BOT_SOURCE)

    def test_crm_window_flag_is_about_the_own_session_only(self):
        """Флаг окна CRM — про сессию запроса: только самому вошедшему, только в сессии окна
        и тем же правилом, что доступ (_wazzup_chat_access)."""
        self.assertIn('"wazzup_chat_crm": wazzup_chat_crm,', BOT_SOURCE)
        payload = BOT_SOURCE[BOT_SOURCE.index('def _get_user_payload(user):'):]
        payload = payload[:payload.index('\ndef ', 10)]
        self.assertIn("own_crm_window = (user_id is not None and getattr(g, 'user_id', None) == user_id\n"
                      "                          and getattr(g, 'auth_scope', None) == wazzup_embed_auth.SCOPE)", payload)
        self.assertIn("wazzup_chat_crm = _wazzup_chat_access().get('mode') == wazzup_access.MODE_CRM", payload)

    def test_profile_flag_reaches_the_portal(self):
        self.assertIn('"wazzup_chat_operator": wazzup_chat_operator,', BOT_SOURCE)
        self.assertIn('"wazzup_chat_potok": wazzup_chat_potok,', BOT_SOURCE)
        payload = BOT_SOURCE[BOT_SOURCE.index('def _get_user_payload(user):'):]
        payload = payload[:payload.index('\ndef ', 10)]
        # Флаг считается тем же правилом, что и доступ, — без сессии, только «верификатор ли».
        self.assertIn("wazzup_access.load_operator_state(", payload)
        self.assertIn("['verifier']", payload)
        self.assertIn("str(role or '').strip().lower() == 'operator'", payload)

    def test_frontend_predicate_reads_the_flag(self):
        predicate = APP_SOURCE.split('const canAccessVerifierChatsForUser = (userLike) => {', 1)[1]
        predicate = predicate.split('\n};', 1)[0]
        # Группа «Поток» (20.10.2026) — свой флаг профиля, тот же раздел.
        self.assertIn('if (isWazzupChatOperator(userLike) || isWazzupChatPotok(userLike)) return true;', predicate)
        self.assertIn('userLike?.wazzup_chat_operator ?? userLike?.wazzupChatOperator', APP_SOURCE)
        self.assertIn('userLike?.wazzup_chat_potok ?? userLike?.wazzupChatPotok', APP_SOURCE)
        # Сторож смены смонтирован на весь портал, а не только в разделе.
        self.assertIn('{isWazzupChatOperator(user) && (', APP_SOURCE)
        self.assertIn('<WazzupShiftKeeper', APP_SOURCE)


if __name__ == '__main__':
    unittest.main()
