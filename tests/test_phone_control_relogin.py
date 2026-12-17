# -*- coding: utf-8 -*-
"""Смена АТС сотруднику СЗоВ — телефон переходит на неё (phone_control/relogin.py).

Супервайзер посадил человека на линию обзвона (Binotel), снял с неё (линия СЗоВ на FreePBX, 12.2026) или
переключил «Вход». Телефон 3.22.83+ переходит сам по команде station; прежний берёт учётку только при входе —
не выйдя из аккаунта, он остался бы на прежней станции с провайдером новой: статусы ушли бы мимо, а номер
стоял бы в очереди без паузы.
"""

import contextlib
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from phone_control import relogin, rules

NOW = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)


def device(**fields):
    base = {'user_id': 7, 'device_id': '{AAAAAAAA-0000-4000-8000-000000000001}', 'claimed_at': NOW - timedelta(hours=1),
            'superseded_at': None, 'logged_out_at': None, 'stream_id': 's1', 'stream_at': NOW - timedelta(seconds=30),
            'stream_closed_at': None, 'last_seen_at': NOW - timedelta(seconds=20)}
    base.update(fields)
    return base


class _Cursor:
    def __init__(self, sessions):
        self.sessions = sessions

    def execute(self, sql, params=None):
        self.sql = sql

    def fetchall(self):
        return [(session,) for session in self.sessions]


class _Db:
    def __init__(self, sessions=()):
        self.sessions = list(sessions)
        self.revoked = []

    @contextlib.contextmanager
    def _get_cursor(self):
        yield _Cursor(self.sessions)

    def revoke_user_sessions_bulk(self, ids):
        self.revoked += ids
        return len(ids)


class ReloginTests(unittest.TestCase):

    def run_request(self, devices, answers=(), sessions=()):
        """answers — состояния команды по опросам; возвращает (итог, создана ли команда, база)."""
        db = _Db(sessions)
        created = []
        states = list(answers)

        def create(cursor, **kwargs):
            created.append(kwargs)
            return {'id': 5}

        with mock.patch.object(relogin.store, 'db_now', lambda cursor: NOW), \
                mock.patch.object(relogin.store, 'devices_for', lambda cursor, ids: {7: devices}), \
                mock.patch.object(relogin.store, 'create_command', create), \
                mock.patch.object(relogin.store, 'command', lambda cursor, command_id: states.pop(0) if states else {}):
            result = relogin.request(db, 7, created_by=3, sleep=lambda seconds: None)
        return result, created, db

    def test_live_phone_logs_out(self):
        result, created, db = self.run_request([device()], [{}, {'done_at': NOW, 'result': rules.RESULT_OK}])
        self.assertEqual(result, relogin.SENT)
        self.assertEqual((created[0]['kind'], created[0]['user_id'], created[0]['created_by']), (rules.KIND_LOGOUT, 7, 3))
        self.assertEqual(db.revoked, [], 'живому телефону сессию не рвём: он выйдет сам и отчитается')

    def test_phone_in_a_call_refuses_and_the_supervisor_is_told(self):
        result, _created, _db = self.run_request([device()], [{'done_at': NOW, 'result': rules.RESULT_REJECTED}])
        self.assertEqual(result, relogin.BUSY)

    def test_silent_phone_is_not_waited_for_long(self):
        result, _created, _db = self.run_request([device()], [])
        self.assertEqual(result, relogin.SENT, 'команда ждёт телефон сама — запрос руководителя не висит')

    def test_switched_off_phone_will_ask_to_sign_in(self):
        off = device(stream_id=None, stream_at=None, last_seen_at=NOW - timedelta(hours=9))
        result, created, db = self.run_request([off], sessions=['s-1', 's-2'])
        self.assertEqual((result, created, db.revoked), (relogin.NEXT_START, [], ['s-1', 's-2']))

    def test_new_phone_moves_by_itself(self):
        for version in ('3.22.83', '3.23.0', '4.0'):
            result, created, db = self.run_request([device(version=version)], [{'done_at': NOW, 'result': rules.RESULT_OK}])
            self.assertEqual((result, created[0]['kind'], db.revoked), (relogin.MOVED, rules.KIND_STATION, []), version)
        for version in ('3.22.82', '', None):
            _result, created, _db = self.run_request([device(version=version)], [{'done_at': NOW, 'result': rules.RESULT_OK}])
            self.assertEqual(created[0]['kind'], rules.KIND_LOGOUT, version)

    def test_new_phone_switched_off_keeps_its_session(self):
        """Он сверится с сервером при запуске и перейдёт — заставлять входить заново незачем."""
        off = device(version='3.22.83', stream_id=None, stream_at=None, last_seen_at=NOW - timedelta(hours=9))
        result, created, db = self.run_request([off], sessions=['s-1'])
        self.assertEqual((result, created, db.revoked), (relogin.MOVES_LATER, [], []))

    def test_supervisor_menu_does_not_offer_the_station_command(self):
        self.assertNotIn(rules.KIND_STATION, rules.KINDS)

    def test_person_without_a_phone_is_left_alone(self):
        result, created, db = self.run_request([])
        self.assertEqual((result, created, db.revoked), (relogin.NOTHING, [], []))

    def test_replaced_computer_gets_no_command(self):
        replaced = device(superseded_at=NOW - timedelta(minutes=5))
        result, created, _db = self.run_request([replaced], sessions=['s-1'])
        self.assertEqual((result, created), (relogin.NEXT_START, []))


if __name__ == '__main__':
    unittest.main()
