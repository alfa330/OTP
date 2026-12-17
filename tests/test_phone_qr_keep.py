# -*- coding: utf-8 -*-
"""QR iCORE Phone у Тез КЦ держится 72 часа на компьютере (владелец 17.12.2026): правило и проводка.

Постановка: «в айкорфоне для тез кц сделать так, чтобы даже после выхода с телефона кюар сохранялся,
после скана действия кюара 72 часа; только для тез кц».

SQL — срок, цепочка по компьютеру, обрыв — исполняется в tests/test_phone_qr_keep_postgres.py. Здесь:
  * правило phone_qr/keep.py: кому 72 часа, когда переносить и что сбой не роняет ни вход, ни выдачу;
  * монолит: вход переносит QR, обе выдачи (скан и «Открыть доступ» в «Сессиях») пишут срок одним
    правилом, предпросмотр его называет, запрос кода дописывает компьютер сессиям до выкладки;
  * экраны: подтверждение в «QR доступ» не обещает телефону Тез «после повторного входа — снова»,
    карточка «Сессий» показывает срок и перенос.
"""
import ast
import sys
import textwrap
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from phone_qr import keep  # noqa: E402
from tests import source_cache  # noqa: E402

BOT_PATH = source_cache.monolith_flat_path()
VIEW_PATH = ROOT / 'src' / 'components' / 'qr' / 'QrAccessView.jsx'
SESSIONS_PATH = ROOT / 'src' / 'components' / 'sessions' / 'SessionUserModal.jsx'
PC = '{6F1C2B9A-0D3E-4C55-9A21-7B3E5D2F8C10}'


def _profile(value):
    calls = []

    def profile_of(user_id):
        calls.append(user_id)
        if isinstance(value, Exception):
            raise value
        return value

    profile_of.calls = calls
    return profile_of


class _Db:
    """База в объёме, который зовёт phone_qr/keep.py."""

    def __init__(self, source=None, kept=None, fail=None):
        self.source, self.kept, self.fail = source, kept, fail
        self.calls = []

    def find_phone_qr_to_keep(self, session_id, user_id, device_id):
        self.calls.append(('find', session_id, user_id, device_id))
        if self.fail == 'find':
            raise RuntimeError('база недоступна')
        return self.source

    def keep_phone_qr(self, session_id, user_id, source, actor_role, ip_address=None, user_agent=None):
        self.calls.append(('keep', session_id, user_id, source, actor_role, ip_address, user_agent))
        if self.fail == 'keep':
            raise RuntimeError('база недоступна')
        return self.kept

    def set_session_icore_device(self, session_id, user_id, device_id):
        self.calls.append(('device', session_id, user_id, device_id))
        if self.fail == 'device':
            raise RuntimeError('база недоступна')
        return True


class GrantKeepHoursTests(unittest.TestCase):
    """Срок выдачи: 72 часа — только сессии телефона того, кто работает в Тез КЦ."""

    def test_tez_phone_session_keeps_72_hours(self):
        self.assertEqual(keep.KEEP_HOURS, 72)
        hours = keep.grant_keep_hours(user_id=20, session={'icore_device_id': PC}, profile_of=_profile('tez'))
        self.assertEqual(hours, 72)

    def test_without_computer_it_lives_with_the_session(self):
        """Браузер и телефон до 3.22.76 компьютера не знают — как раньше, а отдел даже не спрашивается."""
        for session in (None, {}, {'icore_device_id': None}, {'icore_device_id': 'x'},
                        {'icore_device_id': 'не GUID; DROP'}):
            profile_of = _profile('tez')
            self.assertIsNone(keep.grant_keep_hours(user_id=20, session=session, profile_of=profile_of), session)
            self.assertEqual(profile_of.calls, [])

    def test_only_tez(self):
        for profile in ('remote_cc', 'activation', None, 'TEZ '):
            self.assertIsNone(keep.grant_keep_hours(user_id=20, session={'icore_device_id': PC},
                                                    profile_of=_profile(profile)), profile)

    def test_broken_profile_falls_back_to_the_session(self):
        self.assertIsNone(keep.grant_keep_hours(user_id=20, session={'icore_device_id': PC},
                                                profile_of=_profile(RuntimeError('нет базы'))))
        self.assertIsNone(keep.grant_keep_hours(user_id=20, session={'icore_device_id': PC}, profile_of=None))


class KeepOnLoginTests(unittest.TestCase):
    """Вход телефона: перенос — только Тез КЦ, только с этого компьютера, и вход не падает никогда."""

    def _login(self, db, profile_of, device=PC):
        return keep.keep_on_login(db, user_id=20, session_id='new', device_id=device, profile_of=profile_of,
                                  ip_address='10.0.0.5', user_agent='iCORE Phone')

    def test_no_computer_no_queries(self):
        for device in (None, '', 'x', '../../etc'):
            db = _Db(source='old')
            self.assertIsNone(self._login(db, _profile('tez'), device=device))
            self.assertEqual(db.calls, [])

    def test_nothing_to_keep_does_not_ask_the_department(self):
        db = _Db(source=None)
        profile_of = _profile('tez')
        self.assertIsNone(self._login(db, profile_of))
        self.assertEqual(db.calls, [('find', 'new', 20, PC)], 'компьютер записывает сам поиск')
        self.assertEqual(profile_of.calls, [], 'у большинства входов цепочки нет — отдел не нужен')

    def test_tez_gets_the_scan_of_this_computer(self):
        db = _Db(source='old', kept={'unlocked_by': 10, 'until': 'потом'})
        self.assertEqual(self._login(db, _profile('tez')), {'unlocked_by': 10, 'until': 'потом'})
        self.assertEqual(db.calls[-1], ('keep', 'new', 20, 'old', 'qr_keep', '10.0.0.5', 'iCORE Phone'))

    def test_other_departments_keep_nothing(self):
        for profile in ('remote_cc', 'activation', None, RuntimeError('нет базы')):
            db = _Db(source='old', kept={'unlocked_by': 10})
            self.assertIsNone(self._login(db, _profile(profile)), profile)
            self.assertNotIn('keep', [call[0] for call in db.calls], profile)

    def test_database_failure_never_breaks_login(self):
        for fail in ('find', 'keep'):
            db = _Db(source='old', kept={'unlocked_by': 10}, fail=fail)
            self.assertIsNone(self._login(db, _profile('tez')), fail)


class RememberDeviceTests(unittest.TestCase):
    def test_writes_only_a_real_computer_id(self):
        db = _Db()
        self.assertFalse(keep.remember_device(db, user_id=20, session_id='s', device_id='x'))
        self.assertEqual(db.calls, [])
        self.assertTrue(keep.remember_device(db, user_id=20, session_id='s', device_id=PC))
        self.assertEqual(db.calls, [('device', 's', 20, PC)])

    def test_failure_is_swallowed(self):
        self.assertFalse(keep.remember_device(_Db(fail='device'), user_id=20, session_id='s', device_id=PC))


# ── Монолит ──────────────────────────────────────────────────────────────────

def _bot():
    source = BOT_PATH.read_text(encoding='utf-8-sig')
    return source, source_cache.parse(source)


def _function(module, name):
    return next(n for n in module.body if isinstance(n, ast.FunctionDef) and n.name == name)


def _calls(node, name):
    return [n for n in ast.walk(node) if isinstance(n, ast.Call)
            and getattr(n.func, 'id', getattr(n.func, 'attr', None)) == name]


def _exec_function(name, namespace):
    source, module = _bot()
    exec(textwrap.dedent(ast.get_source_segment(source, _function(module, name))), namespace)
    return namespace[name]


class MonolithWiringTests(unittest.TestCase):

    def test_profile_is_the_one_the_lock_uses(self):
        """Тез КЦ — тот же профиль обзвона, по которому телефон и закрыт до QR (_operator_is_tez)."""
        service = SimpleNamespace(operator_profile=lambda user_id: 'tez' if user_id == 20 else 'remote_cc')
        profile_of = _exec_function('_phone_qr_profile_of', {'_dial_list_service': service})
        self.assertEqual(profile_of(20), 'tez')
        self.assertEqual(profile_of('21'), 'remote_cc')
        self.assertIsNone(_exec_function('_phone_qr_profile_of', {'_dial_list_service': None})(20))

    def test_grant_keep_hours_goes_through_the_rule(self):
        hours = _exec_function('_phone_qr_grant_keep_hours', {'_phone_qr_profile_of': lambda _uid: 'tez'})
        self.assertEqual(hours(20, {'icore_device_id': PC}), 72)
        self.assertIsNone(hours(20, {'icore_device_id': None}))

    def test_login_helper_reads_the_phone_header(self):
        db = _Db(source=None)
        namespace = {'db': db, '_client_ip': lambda: '10.0.0.5', '_phone_qr_profile_of': lambda _uid: 'tez',
                     'logging': __import__('logging'),
                     'request': SimpleNamespace(headers={'User-Agent': 'Mozilla/5.0'})}
        on_login = _exec_function('_phone_qr_keep_on_login', namespace)
        self.assertIsNone(on_login(20, 'new'))
        self.assertEqual(db.calls, [], 'браузер — ни одного запроса')
        namespace['request'] = SimpleNamespace(headers={'X-ICore-Device': PC, 'User-Agent': 'iCORE Phone'})
        on_login(20, 'new')
        self.assertEqual(db.calls, [('find', 'new', 20, PC)])

    def test_login_helper_never_breaks_login(self):
        def broken_ip():
            raise RuntimeError('заголовки шлюза не разобраны')

        namespace = {'db': _Db(source='old'), '_client_ip': broken_ip, '_phone_qr_profile_of': lambda _uid: 'tez',
                     'logging': __import__('logging'),
                     'request': SimpleNamespace(headers={'X-ICore-Device': PC})}
        self.assertIsNone(_exec_function('_phone_qr_keep_on_login', namespace)(20, 'new'))

    def test_login_keeps_after_the_session_is_created_and_never_for_crm_window(self):
        _source, module = _bot()
        login = _function(module, 'login')
        created = _calls(login, 'create_user_session')
        kept = _calls(login, '_phone_qr_keep_on_login')
        self.assertEqual(len(created), 1)
        self.assertEqual(len(kept), 1, 'перенос QR при входе потерян')
        self.assertGreater(kept[0].lineno, created[0].lineno, 'переносить можно только в созданную сессию')
        self.assertEqual([ast.unparse(arg) for arg in kept[0].args], ['user[0]', 'session_id'])
        guard = next(n for n in ast.walk(login) if isinstance(n, ast.If)
                     and any(isinstance(stmt, ast.Expr) and stmt.value is kept[0] for stmt in n.body))
        self.assertEqual(ast.unparse(guard.test), 'not scope', 'окну CRM перенос не положен')

    def test_both_grants_write_the_term_with_the_same_rule(self):
        """Скан QR и «Открыть доступ» в «Сессиях» — одна выдача: срок телефона Тез у обеих."""
        _source, module = _bot()
        for name, user_arg in (('approve_sensitive_access', 'operator_id'),
                               ('grant_admin_session_sensitive_access', 'target_id')):
            writes = _calls(_function(module, name), 'set_session_sensitive_access')
            self.assertEqual(len(writes), 1, name)
            keep_hours = {kw.arg: ast.unparse(kw.value) for kw in writes[0].keywords}.get('keep_hours', '')
            self.assertTrue(keep_hours.startswith(f'_phone_qr_grant_keep_hours({user_arg}, '), (name, keep_hours))

    def test_preview_names_the_term_before_the_tap(self):
        source, module = _bot()
        preview = ast.get_source_segment(source, _function(module, 'preview_sensitive_access_qr'))
        self.assertIn('"phone_keep_hours": _phone_qr_grant_keep_hours(operator[0], context["session"])', preview)
        self.assertNotIn('set_session_sensitive_access', preview, 'предпросмотр ничего не выдаёт')

    def test_qr_request_fills_the_computer_of_older_sessions(self):
        source, module = _bot()
        body = ast.get_source_segment(source, _function(module, 'request_sensitive_access_qr'))
        self.assertIn('phone_qr_keep.remember_device(', body)
        self.assertIn('if not session.get("icore_device_id") and request.headers.get(\'X-ICore-Device\'):', body)

    def test_sessions_card_gets_the_term(self):
        serialize = _exec_function('_serialize_admin_session', {
            '_serialize_access_event': lambda event: event})
        import datetime
        item = {'session_id': 's', 'user_agent': 'iCORE Phone', 'ip_address': None, 'created_at': None,
                'last_seen_at': None, 'expires_at': None, 'sensitive_data_unlocked': True,
                'sensitive_data_unlocked_until': datetime.datetime(2026, 12, 20, 9, 14)}
        self.assertEqual(serialize(item)['sensitive_data_unlocked_until'], '2026-12-20T09:14:00')
        item.pop('sensitive_data_unlocked_until')
        self.assertIsNone(serialize(item)['sensitive_data_unlocked_until'])


class ScreensTests(unittest.TestCase):

    def test_confirm_screen_tells_the_tez_phone_term(self):
        view = VIEW_PATH.read_text(encoding='utf-8')
        self.assertIn('candidate.phone_keep_hours\n                                        ? livesOnComputer(', view)
        self.assertIn('выхода из iCORE Phone. На другом компьютере его снова придётся подтвердить.', view)
        self.assertIn(': LIVES_FOR_SESSION}', view, 'остальным — прежняя строка «до конца сессии»')

    def test_sessions_card_shows_term_and_carry_over(self):
        card = SESSIONS_PATH.read_text(encoding='utf-8')
        self.assertIn("event.actor_role === 'qr_keep'", card)
        self.assertIn('QR с прошлого входа на этом компьютере', card)
        self.assertIn('действует до ${formatDate(session.sensitive_data_unlocked_until)}', card)
        self.assertEqual(keep.ACTOR_ROLE, 'qr_keep', 'журнал и экран называют перенос одним словом')


if __name__ == '__main__':
    unittest.main()
