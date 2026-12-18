# -*- coding: utf-8 -*-
"""Что оператору можно в звонке из iCORE Phone (phone_controls, владелец 18.12.2026): перевод, конференция, запись на свой
компьютер, видео, импорт и экспорт контактов — и кому видна СЗоВ в списке «кому перевести». Люди выдуманы."""
import ast
import logging
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import phone_controls  # noqa: E402
from tests import source_cache  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ControlsTests(unittest.TestCase):

    NOBODY = {'video': False, 'contacts_io': False, 'messages': False, 'voicemail': False}

    def test_szov_has_no_transfer_conference_or_own_recording(self):
        self.assertEqual(phone_controls.controls_for('szov', 'sv'), {
            'transfer': False, 'conference': False, 'record': False, 'local_log': True, 'settings': True,
            'copy_incoming': True, **self.NOBODY})
        self.assertEqual(phone_controls.controls_for(' SZOV ', 'sv'), phone_controls.controls_for('szov', 'sv'))

    def test_others_keep_calls_but_nobody_has_video_contacts_export_messages_or_voicemail(self):
        for code in ('op', 'tez', '', None):
            self.assertEqual(phone_controls.controls_for(code), {
                'transfer': True, 'conference': True, 'record': True, 'local_log': True, 'settings': True,
                'copy_incoming': False, **self.NOBODY}, code)

    def test_operators_have_no_log_on_disk_and_no_phone_settings(self):
        for role in ('operator', 'trainee', ' Operator '):
            controls = phone_controls.controls_for('op', role)
            self.assertEqual((controls['local_log'], controls['settings'], controls['transfer']), (False, False, True))
        for role in ('sv', 'admin', 'super_admin', None):
            self.assertTrue(phone_controls.controls_for('szov', role)['settings'], role)

    def test_only_sales_osnova_may_transfer_to_szov(self):
        self.assertTrue(phone_controls.may_transfer_to_szov('op', 'osnova'))
        for code, group in (('op', 'potok'), ('op', 'yar'), ('op', None), ('szov', 'osnova'), ('tez', 'osnova')):
            self.assertFalse(phone_controls.may_transfer_to_szov(code, group), (code, group))

    def test_team_button_only_for_sales_osnova_and_only_when_the_queue_exists(self):
        env = {phone_controls.TEAM_QUEUE_ENV: ' 3100 '}
        self.assertEqual(phone_controls.transfer_team('op', 'osnova', env), {'number': '3100', 'title': 'Перевод на ТП'})
        for code, group in (('op', 'potok'), ('szov', 'osnova'), ('tez', None)):
            self.assertIsNone(phone_controls.transfer_team(code, group, env), (code, group))
        # Очередь на станции ещё не заведена (или в переменной не номер) — кнопки нет.
        for value in ('', '31 00', 'ТП', None):
            self.assertIsNone(phone_controls.transfer_team('op', 'osnova', {phone_controls.TEAM_QUEUE_ENV: value}))

    def test_colleagues_of_szov_are_hidden_from_everyone_else(self):
        rows = [(1, 'Продавцова Ая', '6701', 'Отдел продаж', 35), (2, 'Линейная Анна', '1001', 'СЗоВ', 1),
                (3, 'Без отдела', '6702', '', None)]
        codes = {35: 'op', 1: 'szov'}
        ids = lambda kept: [row[0] for row in kept]
        self.assertEqual(ids(phone_controls.filter_colleagues(rows, 'op', 'osnova', codes)), [1, 2, 3])
        self.assertEqual(ids(phone_controls.filter_colleagues(rows, 'op', 'potok', codes)), [1, 3])
        self.assertEqual(ids(phone_controls.filter_colleagues(rows, 'tez', None, codes)), [1, 3])


class MonolithTests(unittest.TestCase):
    """Ручки монолита: настоящий текст, двойник — только база."""

    @classmethod
    def setUpClass(cls):
        cls.source = source_cache.read(source_cache.monolith_flat_path())

    def body(self, name):
        start = self.source.index('def %s(' % name)
        return self.source[start:self.source.index('\n\n\n', start)]

    def test_phone_settings_carry_the_controls_and_drop_the_key_on_failure(self):
        tree = source_cache.tree(source_cache.monolith_flat_path())
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == '_icore_phone_controls')

        class Db:
            def __init__(self, answer):
                self.answer = answer

            def get_user_department(self, user_id):
                if isinstance(self.answer, Exception):
                    raise self.answer
                return 1, self.answer

            def get_user(self, id):
                return (id, 'Линейная Анна', 'Анна', 'operator')
        ns = {'logging': logging, '_normalize_user_role': lambda role: str(role or '').strip().lower()}
        exec(compile(ast.Module(body=[node], type_ignores=[]), '<controls>', 'exec'), ns)
        ns['db'] = Db('szov')
        self.assertFalse(ns['_icore_phone_controls'](7)['transfer'])
        self.assertFalse(ns['_icore_phone_controls'](7)['settings'], 'роль оператора доходит до правила')
        ns['db'] = Db(RuntimeError('база недоступна'))
        self.assertIsNone(ns['_icore_phone_controls'](7))
        settings = self.body('operator_sip_settings_endpoint')
        self.assertIn('"controls": _icore_phone_controls(requester_id),', settings)
        self.assertIn('if payload["settings"]["controls"] is None:', settings)

    def test_transfer_list_refuses_szov_before_reading_the_station(self):
        body = self.body('operator_transfer_targets_endpoint')
        refuse = body.index("if not phone_controls.controls_for(department_code)['transfer']:")
        self.assertLess(refuse, body.index('list_colleagues(cursor'))
        self.assertIn('return jsonify({"error": phone_controls.TRANSFER_OFF_TEXT}), 403', body)
        self.assertIn('phone_controls.filter_colleagues(colleagues, department_code, group, codes)', body)

    def test_station_list_is_free_only_and_carries_the_team_button(self):
        body = self.body('operator_transfer_targets_endpoint')
        self.assertIn("only_free=provider == 'asterisk')", body)
        self.assertIn("team = phone_controls.transfer_team(department_code, group) if provider == 'asterisk' else None",
                      body)
        self.assertIn('payload["team"] = team', body)
        # Группа нужна кнопке и тогда, когда коллег на станции не нашлось.
        self.assertIn("if colleagues or str(department_code or '').strip().lower() == phone_controls.SALES:", body)

    def test_phone_settings_carry_dial_lines_for_szov_only(self):
        tree = source_cache.tree(source_cache.monolith_flat_path())
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == '_icore_phone_dial_lines')

        class Db:
            def __init__(self, answer):
                self.answer = answer

            def get_user_department(self, user_id):
                if isinstance(self.answer, Exception):
                    raise self.answer
                return 1, self.answer
        labels = {'7470939729': 'Eki Dongelek'}
        ns = {'logging': logging, '_OKTELL_BILLING_LINE_LABELS': labels}
        exec(compile(ast.Module(body=[node], type_ignores=[]), '<dial_lines>', 'exec'), ns)
        ns['db'] = Db(' SZOV ')
        lines = ns['_icore_phone_dial_lines'](7)
        self.assertIn({'code': '9914', 'number': '7470939729', 'title': 'Eki Dongelek'}, lines)
        ns['db'] = Db('op')
        self.assertEqual(ns['_icore_phone_dial_lines'](7), [])
        ns['db'] = Db(RuntimeError('база недоступна'))
        self.assertIsNone(ns['_icore_phone_dial_lines'](7))
        settings = self.body('operator_sip_settings_endpoint')
        self.assertIn('"dial_lines": _icore_phone_dial_lines(requester_id),', settings)
        self.assertIn('if payload["settings"]["dial_lines"] is None:', settings)


if __name__ == '__main__':
    unittest.main()
