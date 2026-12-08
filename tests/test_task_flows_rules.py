"""«Процессы» раздела «Задачи» (владелец 08.12.2026: «flow задачи») — правила без базы.

task_flows/rules.py: шаблон из конструктора, поля запуска, пункты задачи этапа и
когда этап считается закрытым; task_flows/crypto.py: пароль в базе только шифротекстом.
"""
import os
import unittest
from unittest import mock

from task_flows import crypto, rules


def _step(**extra):
    step = {
        'key': 't1', 'title': 'Учётки IT', 'project_id': 4, 'assignees': 'all',
        'items': [
            {'key': 'i1', 'title': 'Учётка корп. чата', 'fields': [
                {'key': 'f1', 'label': 'Логин', 'type': 'text'},
                {'key': 'f2', 'label': 'Пароль', 'type': 'secret'},
            ]},
            {'key': 'i2', 'title': 'Face ID'},
        ],
    }
    step.update(extra)
    return step


def _definition(*stages):
    return {'stages': [{'title': 'Этап', 'steps': list(steps)} for steps in stages] or [{'steps': [_step()]}]}


class DefinitionTests(unittest.TestCase):
    def test_example_from_the_owner_normalizes(self):
        definition = rules.normalize_definition({
            'title_label': 'Кого оформляем',
            'launch_fields': [{'label': 'Дата выхода'}, {'label': '   '}],
            'stages': [{'title': 'Учётные записи', 'steps': [_step()]}],
        })
        self.assertEqual(definition['title_label'], 'Кого оформляем')
        self.assertEqual([field['label'] for field in definition['launch_fields']], ['Дата выхода'])
        step = definition['stages'][0]['steps'][0]
        self.assertEqual(step['assignees'], 'all')
        self.assertEqual(step['priority'], 'normal')
        self.assertEqual((step['delay_minutes'], step['deadline_minutes']), (0, 0))
        login, password = step['items'][0]['fields']
        # Поле без отметки — обязательное.
        self.assertEqual((login['type'], login['required']), ('text', True))
        self.assertEqual((password['type'], password['required']), ('secret', True))
        self.assertEqual(step['items'][1]['fields'], [])

    def test_keys_are_kept_or_created_and_never_repeat(self):
        definition = rules.normalize_definition({'stages': [{'steps': [
            {'title': 'А', 'project_id': 1, 'items': [{'title': 'x'}]},
            {'key': 'mine', 'title': 'Б', 'project_id': 2},
        ]}]})
        steps = definition['stages'][0]['steps']
        self.assertTrue(steps[0]['key'].startswith('t'))
        self.assertEqual(steps[1]['key'], 'mine')
        with self.assertRaisesRegex(ValueError, 'FLOW_DUPLICATE_KEY'):
            rules.normalize_definition({'stages': [{'steps': [
                {'key': 'same', 'title': 'А', 'project_id': 1},
                {'key': 'same', 'title': 'Б', 'project_id': 2},
            ]}]})

    def test_rejections(self):
        cases = [
            ({'stages': []}, 'FLOW_NO_STAGES'),
            ({'stages': [{'steps': []}]}, 'FLOW_STAGE_EMPTY'),
            ({'stages': [{'steps': [{'title': '', 'project_id': 1}]}]}, 'FLOW_STEP_TITLE_REQUIRED'),
            ({'stages': [{'steps': [{'title': 'А'}]}]}, 'FLOW_STEP_BOARD_REQUIRED'),
            ({'stages': [{'steps': [{'title': 'А', 'project_id': 1, 'assignees': 'кто-то'}]}]},
             'FLOW_STEP_ASSIGNEES_INVALID'),
            ({'stages': [{'steps': [{'title': 'А', 'project_id': 1, 'delay_minutes': -5}]}]}, 'FLOW_TIMING_INVALID'),
            ({'stages': [{'steps': [{'title': 'А', 'project_id': 1,
                                     'deadline_minutes': rules.MAX_DEADLINE_MINUTES + 1}]}]}, 'FLOW_TIMING_INVALID'),
            ({'stages': [{'steps': [{'title': 'А', 'project_id': 1, 'items': [
                {'title': 'п', 'fields': [{'label': 'x', 'type': 'number'}]}]}]}]}, 'FLOW_FIELD_TYPE_INVALID'),
            ({'stages': [{'steps': [{'title': 'А', 'project_id': 1, 'items': [
                {'title': '', 'fields': [{'label': 'Логин'}]}]}]}]}, 'FLOW_ITEM_TITLE_REQUIRED'),
            ({'stages': [{'steps': [{'title': 'А', 'project_id': 1}]}] * (rules.MAX_STAGES + 1)},
             'FLOW_TOO_MANY_STAGES'),
            ('не словарь', 'FLOW_INVALID'),
        ]
        for raw, code in cases:
            with self.subTest(code=code):
                with self.assertRaisesRegex(ValueError, code):
                    rules.normalize_definition(raw)

    def test_chosen_assignees_keep_order_and_drop_repeats(self):
        step = rules.normalize_definition({'stages': [{'steps': [
            {'title': 'А', 'project_id': 1, 'assignees': [7, '3', 7, 0]}]}]})['stages'][0]['steps'][0]
        self.assertEqual(step['assignees'], [7, 3])
        empty = rules.normalize_definition({'stages': [{'steps': [
            {'title': 'А', 'project_id': 1, 'assignees': []}]}]})['stages'][0]['steps'][0]
        self.assertEqual(empty['assignees'], 'all')

    def test_launchers_are_required(self):
        with self.assertRaisesRegex(ValueError, 'FLOW_LAUNCHERS_REQUIRED'):
            rules.normalize_launchers([], [])
        self.assertEqual(rules.normalize_launchers([3, '3', 'x'], [5]), ([3], [5]))

    def test_every_error_code_has_words(self):
        source = open(rules.__file__, encoding='utf-8').read()
        import re
        for code in set(re.findall(r"'(FLOW_[A-Z_]+)'", source)):
            self.assertTrue(rules.error_message(code), code)


class LaunchTests(unittest.TestCase):
    def test_title_and_required_fields(self):
        definition = rules.normalize_definition({
            'launch_fields': [{'key': 'a1', 'label': 'Дата выхода', 'required': True},
                              {'key': 'a2', 'label': 'Телефон'}],
            'stages': [{'steps': [_step()]}],
        })
        with self.assertRaisesRegex(ValueError, 'FLOW_RUN_TITLE_REQUIRED'):
            rules.normalize_launch(definition, '  ', {'a1': '10.12'})
        with self.assertRaisesRegex(ValueError, 'FLOW_LAUNCH_FIELD_REQUIRED'):
            rules.normalize_launch(definition, 'Иванов Иван', {'a2': '+7'})
        title, values = rules.normalize_launch(definition, ' Иванов   Иван ', {'a1': '10.12', 'zz': 'чужое'})
        self.assertEqual((title, values), ('Иванов Иван', {'a1': '10.12'}))
        self.assertEqual(rules.launch_value_rows(definition, values),
                         [{'key': 'a1', 'label': 'Дата выхода', 'value': '10.12'}])

    def test_subject_names_the_step_and_the_run(self):
        self.assertEqual(rules.task_subject('Учётки IT', 'Иванов Иван'), 'Учётки IT · Иванов Иван')
        self.assertEqual(len(rules.task_subject('x' * 200, 'y' * 200)), 255)


class StepItemTests(unittest.TestCase):
    def setUp(self):
        self.step = rules.normalize_definition({'stages': [{'steps': [_step()]}]})['stages'][0]['steps'][0]

    def test_fields_item_is_done_when_required_fields_are_filled(self):
        item = self.step['items'][0]
        self.assertFalse(rules.item_done(item, {}, {'f1': 'login'}, set()))
        self.assertTrue(rules.item_done(item, {}, {'f1': 'login'}, {'f2'}))
        # Галочка у пункта с полями ничего не решает.
        self.assertFalse(rules.item_done(item, {'i1': True}, {}, set()))

    def test_progress_names_what_is_missing(self):
        self.assertEqual(rules.step_progress(self.step, {}, {}, set()),
                         (0, 2, ['Учётка корп. чата', 'Face ID']))
        self.assertEqual(rules.step_progress(self.step, {'i2': {'by': 1}}, {'f1': 'a'}, {'f2'}), (2, 2, []))

    def test_optional_items_do_not_block(self):
        step = rules.normalize_definition({'stages': [{'steps': [{
            'title': 'А', 'project_id': 1, 'items': [
                {'title': 'Можно не делать', 'required': False},
                {'title': 'Поля по желанию', 'fields': [{'label': 'Заметка', 'required': False}]},
            ]}]}]})['stages'][0]['steps'][0]
        self.assertEqual(rules.step_progress(step, {}, {}, set())[2], [])

    def test_patch_checks_values_and_rejects_strangers(self):
        checks, plain, secret = rules.normalize_step_patch(
            self.step, {'i2': 1}, {'f1': '  a.ivanov ', 'f2': ' Qq 123 '})
        self.assertEqual(checks, {'i2': True})
        self.assertEqual(plain, {'f1': 'a.ivanov'})
        # Пробелы внутри и по краям пароля — его часть.
        self.assertEqual(secret, {'f2': ' Qq 123 '})
        self.assertEqual(rules.normalize_step_patch(self.step, None, {'f1': ''})[1], {'f1': None})
        for checks_raw, values_raw in (({'i1': True}, None), ({'zz': True}, None), (None, {'zz': 'x'}),
                                       ('строка', None)):
            with self.subTest(checks=checks_raw, values=values_raw):
                with self.assertRaisesRegex(ValueError, 'FLOW_UNKNOWN_ITEM'):
                    rules.normalize_step_patch(self.step, checks_raw, values_raw)
        with self.assertRaisesRegex(ValueError, 'FLOW_VALUE_TOO_LONG'):
            rules.normalize_step_patch(self.step, None, {'f1': 'x' * (rules.VALUE_MAX + 1)})


class ProgressTests(unittest.TestCase):
    def test_stage_closes_on_submitted_or_accepted_or_deleted(self):
        self.assertTrue(rules.stage_is_done([('open', 'completed', True), ('open', 'accepted', True)]))
        self.assertTrue(rules.stage_is_done([('open', None, False)]))
        for blocker in (('open', 'in_progress', True), ('open', 'returned', True), ('open', 'assigned', True),
                        ('scheduled', None, False), ('blocked', None, False), ('waiting', None, False),
                        ('cancelled', None, False)):
            with self.subTest(blocker=blocker):
                self.assertFalse(rules.stage_is_done([('open', 'completed', True), blocker]))
        self.assertFalse(rules.stage_is_done([]))

    def test_status_codes(self):
        self.assertEqual(rules.step_status('open', 'completed', True), 'review')
        self.assertEqual(rules.step_status('open', 'returned', True), 'returned')
        self.assertEqual(rules.step_status('open', 'assigned', False), 'deleted')
        self.assertEqual(rules.step_status('scheduled', None, False), 'scheduled')


class CryptoTests(unittest.TestCase):
    def test_password_is_bound_to_its_step_and_field(self):
        with mock.patch.dict(os.environ, {'JWT_SECRET': 'test-secret', crypto.ENV_KEY: ''}):
            token = crypto.encrypt('Qq123123&', 15, 'f2')
            self.assertTrue(token.startswith('f1:'))
            self.assertNotIn('Qq123123', token)
            self.assertEqual(crypto.decrypt(token, 15, 'f2'), 'Qq123123&')
            self.assertIsNone(crypto.decrypt(token, 16, 'f2'))
            self.assertIsNone(crypto.decrypt(token, 15, 'f1'))
            self.assertIsNone(crypto.decrypt('мусор', 15, 'f2'))

    def test_own_key_reads_old_derived_ciphertext(self):
        with mock.patch.dict(os.environ, {'JWT_SECRET': 'test-secret', crypto.ENV_KEY: ''}):
            token = crypto.encrypt('pass', 1, 'f')
        with mock.patch.dict(os.environ, {'JWT_SECRET': 'test-secret', crypto.ENV_KEY: 'своя фраза'}):
            self.assertEqual(crypto.decrypt(token, 1, 'f'), 'pass')
            fresh = crypto.encrypt('pass', 1, 'f')
        with mock.patch.dict(os.environ, {'JWT_SECRET': 'другой', crypto.ENV_KEY: 'своя фраза'}):
            self.assertEqual(crypto.decrypt(fresh, 1, 'f'), 'pass')

    def test_no_key_no_encryption(self):
        with mock.patch.dict(os.environ, {'JWT_SECRET': '', crypto.ENV_KEY: ''}):
            with self.assertRaises(crypto.KeyMissing):
                crypto.encrypt('x', 1, 'f')
            self.assertFalse(crypto.key_ready())


if __name__ == '__main__':
    unittest.main()
