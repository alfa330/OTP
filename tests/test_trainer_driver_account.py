"""Случайный аккаунт водителя на каждый звонок (владелец, 30.11.2026).

Сюжет дела остаётся, а «кто звонит» — свой у каждого звонка. Здесь проверяется
то, на чём это держится:
  — из одного seed всегда тот же водитель (браузер открывает дело, сервер
    отвечает репликами водителя — и это обязан быть один человек);
  — в деле не остаётся ни следа водителя из файла: старый номер в журнале
    звонков или в истории обращений выдал бы «двух водителей» в одной CRM;
  — ИИ-водитель знает о себе ровно то, что стажёр видит в CRM;
  — данные вымышлены: учебный диапазон номеров, ИИН по правилам, но случайный.
"""

import json
import re
import unittest

from voice_trainer import driver_account as accounts
from voice_trainer import scenarios

from tests.test_trainer_access import client_for


def _strings(value):
    if isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, str):
        yield value


class SeedTest(unittest.TestCase):
    def test_seed_is_a_positive_31_bit_integer(self):
        self.assertEqual(42, accounts.parse_seed(42))
        self.assertEqual(42, accounts.parse_seed('42'))
        self.assertEqual(accounts.SEED_MAX, accounts.parse_seed(str(accounts.SEED_MAX)))
        for bad in (0, -1, accounts.SEED_MAX + 1, '', 'abc', '1e5', '4 2', None, True, 3.5,
                    '99999999999', {'x': 1}):
            self.assertIsNone(accounts.parse_seed(bad), repr(bad))


class AccountTest(unittest.TestCase):
    def test_same_seed_same_driver_other_seed_other_driver(self):
        first = scenarios.driver_account('payout_angry', 777)
        again = scenarios.driver_account('payout_angry', 777)
        other = scenarios.driver_account('payout_angry', 778)
        self.assertEqual(first, again)
        self.assertNotEqual(first['phone'], other['phone'])

    def test_fields_look_like_crm_data(self):
        for key in scenarios.SCENARIOS:
            for seed in range(1, 60):
                acc = scenarios.driver_account(key, seed)
                self.assertRegex(acc['phone'], r'^77\d{2}555[1-9]\d{3}$')
                self.assertEqual(acc['phone_pretty'], accounts.phone_pretty(acc['phone']))
                self.assertTrue(accounts.iin_is_valid(acc['iin']), acc['iin'])
                # 7-я цифра ИИН — мужчина (3 — XX век, 5 — XXI).
                self.assertIn(acc['iin'][6], '35')
                day, month, year = acc['birth'].split('.')
                self.assertEqual(acc['iin'][:6], f'{year[2:]}{month}{day}')
                self.assertRegex(acc['license'], r'^[A-Z]{2}\d{6}$')
                self.assertRegex(acc['contractor_id'], r'^[0-9a-f]{32}$')
                self.assertTrue(5_200_000 <= acc['crm_id'] <= 5_699_999)
                self.assertTrue(1_100_000 <= acc['driver_no'] <= 1_299_999)
                self.assertRegex(acc['plate'], r'^\d{3} [A-Z]{3} 02$')
                self.assertEqual('Алматы', acc['park']['city'])
                self.assertEqual(acc['callsign'], acc['first'])

    def test_age_and_language_follow_the_persona(self):
        # seed 1 — тестовый профиль владельца (один на все сценарии), случайные — от 2.
        for seed in range(2, 40):
            kk = scenarios.driver_account('vague_kk', seed)
            self.assertTrue(kk['middle'].endswith('ұлы'), kk['middle'])
            self.assertGreaterEqual(accounts.REF_YEAR - int(kk['birth'][-4:]), 51)
            calm = scenarios.driver_account('cancel_calm', seed)
            self.assertLessEqual(accounts.REF_YEAR - int(calm['birth'][-4:]), 44)

    def test_previous_phone_only_where_the_story_has_a_phone_change(self):
        self.assertIsNotNone(scenarios.driver_account('payout_angry', 5)['phone_prev'])
        self.assertIsNone(scenarios.driver_account('cancel_calm', 5)['phone_prev'])
        acc = scenarios.driver_account('payout_angry', 5)
        self.assertNotEqual(acc['phone'], acc['phone_prev'])

    def test_iin_check_digit_matches_the_published_rule(self):
        # Пример из открытых описаний алгоритма: 870101300012 — веса 1…11.
        digits = [int(c) for c in '87010130001']
        expected = sum(d * w for d, w in zip(digits, range(1, 12))) % 11
        self.assertEqual(expected, accounts.iin_check_digit('87010130001'))
        self.assertFalse(accounts.iin_is_valid('87010130001' + str((expected + 1) % 10)))

    def test_numbers_are_dictated_in_words(self):
        self.assertEqual('восемь, семьсот один, пятьсот пятьдесят пять, сорок семь, двенадцать',
                         accounts.dictate_phone('77015554712'))
        self.assertEqual('сегіз, жеті жүз бір, бес жүз елу бес, қырық жеті, он екі',
                         accounts.dictate_phone('77015554712', 'kk'))
        self.assertEqual('ноль пять', accounts.say_group('05'))
        self.assertEqual('нөл нөл', accounts.say_group('00', 'kk'))
        self.assertEqual('сто', accounts.number_words(100))
        self.assertEqual('жүз', accounts.number_words(100, 'kk'))
        self.assertEqual('девятьсот девяносто девять', accounts.number_words(999))


class PersonalizeTest(unittest.TestCase):
    def test_driver_from_the_file_disappears_everywhere(self):
        for key in scenarios.SCENARIOS:
            base = scenarios.public_case(key)
            person = base['contractor']
            old = [person['phone'], person['phone_pretty'], person['license'], person['id'],
                   ' '.join([person['last'], person['first'], person['middle']]), base['car']['plate']]
            old += [c['from'] for c in base['changes'] if c.get('field') == 'Телефон']
            for seed in (1, 99, 123456):
                case = scenarios.public_case(key, seed)
                acc = scenarios.driver_account(key, seed)
                text = json.dumps(case, ensure_ascii=False)
                for value in old:
                    self.assertNotIn(value, text, f'{key}/{seed}: остался «{value}»')
                c = case['contractor']
                self.assertEqual((acc['last'], acc['first'], acc['middle']), (c['last'], c['first'], c['middle']))
                self.assertEqual(acc['phone'], c['phone'])
                self.assertEqual(acc['phone'], case['call']['phone'])
                self.assertEqual(acc['phone_pretty'], case['call']['phone_pretty'])
                self.assertEqual(acc['iin'], c['iin'])
                self.assertEqual(acc['crm_id'], c['crm_id'])
                self.assertEqual(acc['park']['crm'], case['park']['name'])
                self.assertEqual(acc['park']['fleet'], case['park']['fleet_name'])
                self.assertEqual(seed, case['seed'])
                # Журнал звонков, история обращений и список исполнителей — с новым номером.
                for call in case['oktell']['journal']:
                    self.assertEqual(acc['phone_pretty'], call['phone'])
                for ticket in case['crm']['tickets']:
                    self.assertEqual(acc['phone_pretty'], ticket['phone'])
                hero = [x for x in case['contractors'] if x['id'] == acc['contractor_id']]
                self.assertEqual(1, len(hero), f'{key}: героя нет в списке Диспетчерской')
                self.assertEqual(acc['full_name'], hero[0]['name'])

    def test_story_stays(self):
        """Меняется только «кто»: суммы, заказы и смены условий — из файла."""
        base = scenarios.public_case('payout_angry')
        case = scenarios.public_case('payout_angry', 31337)
        self.assertEqual(base['transactions'], case['transactions'])
        self.assertEqual(base['orders'], case['orders'])
        self.assertEqual(base['contractor']['balance'], case['contractor']['balance'])
        change = case['changes'][0]
        acc = scenarios.driver_account('payout_angry', 31337)
        self.assertEqual('Телефон', change['field'])
        self.assertEqual(acc['phone_prev_pretty'], change['from'])
        self.assertEqual(acc['phone_pretty'], change['to'])
        # Чужие исполнители с той же фамилией не переименованы.
        others = [x['name'] for x in case['contractors'] if x['id'] != acc['contractor_id']]
        self.assertIn('Оспанов Бекзат Нурланович', others)

    def test_plate_keeps_the_digits_the_persona_remembers(self):
        case = scenarios.public_case('cancel_calm', 2024)
        self.assertTrue(case['car']['plate'].startswith('847 '), case['car']['plate'])
        self.assertNotIn('XXX', case['car']['plate'])

    def test_file_case_is_untouched(self):
        before = json.dumps(scenarios.load_case('vague_kk'), ensure_ascii=False, sort_keys=True)
        scenarios.public_case('vague_kk', 5)
        after = json.dumps(scenarios.load_case('vague_kk'), ensure_ascii=False, sort_keys=True)
        self.assertEqual(before, after)


class PromptTest(unittest.TestCase):
    def test_driver_knows_what_the_crm_shows(self):
        acc = scenarios.driver_account('payout_angry', 4242)
        prompt = scenarios.system_prompt('payout_angry', acc)
        for value in (acc['full_name'], acc['phone_pretty'], acc['iin'], acc['license'],
                      acc['park']['crm'], acc['phone_prev_pretty'], acc['plate']):
            self.assertIn(value, prompt)
        self.assertIn(accounts.dictate_phone(acc['phone']), prompt)
        # Общие блоки — первыми: кэш промпта общий у всех звонков сценария.
        self.assertTrue(prompt.startswith(scenarios.system_prompt('payout_angry')))

    def test_plate_is_said_without_latin_letters(self):
        """Проверка голосом 30.11.2026: тестовый «218 TES 02» прозвучал как
        «тэ е S» — буквы S не было в словаре произношения."""
        latin = re.compile('[A-Za-z]')
        for letter in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ':
            said = accounts.say_plate(f'218 {letter * 3} 02')
            self.assertIsNone(latin.search(said), f'{letter}: «{said}»')
        acc = scenarios.driver_account('payout_angry', accounts.TEST_SEED)
        said = accounts.say_plate(acc['plate'])
        self.assertIn('тэ е эс', said)
        self.assertIn(f'«{said}»', scenarios.system_prompt('payout_angry', acc))

    def test_kazakh_driver_dictates_in_kazakh(self):
        acc = scenarios.driver_account('vague_kk', 11)
        prompt = scenarios.system_prompt('vague_kk', acc)
        self.assertIn(accounts.dictate_phone(acc['phone'], 'kk'), prompt)

    def test_without_seed_the_prompt_is_the_old_one(self):
        self.assertNotIn('ТВОИ ДАННЫЕ', scenarios.system_prompt('cancel_calm'))
        self.assertIsNone(scenarios.driver_account('cancel_calm', None))
        self.assertIsNone(scenarios.driver_account('nope', 5))

    def test_reviewer_knows_who_really_called(self):
        acc = scenarios.driver_account('cancel_calm', 9)
        prompt = scenarios.review_prompt('cancel_calm', acc)
        self.assertIn(acc['full_name'], prompt)
        self.assertIn(acc['phone_pretty'], prompt)
        self.assertNotIn(acc['full_name'], scenarios.review_prompt('cancel_calm'))


class RouteTest(unittest.TestCase):
    def test_case_with_seed_is_personalized_and_still_has_no_private(self):
        client = client_for('trainer')
        response = client.get('/api/trainer/cases/payout_angry?seed=555')
        self.assertEqual(200, response.status_code)
        data = response.get_json()
        acc = scenarios.driver_account('payout_angry', 555)
        self.assertEqual(acc['phone'], data['contractor']['phone'])
        self.assertEqual(acc['phone'], data['call']['phone'])
        text = json.dumps(data, ensure_ascii=False)
        for leak in ('private', 'root_cause', 'wrong_but_tempting'):
            self.assertNotIn(leak, text)

    def test_bad_seed_is_400_not_a_silent_default_driver(self):
        client = client_for('trainer')
        for bad in ('abc', '0', '-5', '99999999999', ''):
            response = client.get(f'/api/trainer/cases/cancel_calm?seed={bad}')
            self.assertEqual(400, response.status_code, bad)

    def test_session_stores_the_seed_and_the_reply_prompt_uses_it(self):
        """POST /sessions пишет seed в trainer_sessions.driver_seed, а реплика
        водителя строит промпт с этим аккаунтом."""
        from flask import Flask
        from voice_trainer.routes import build_trainer_blueprint

        class Cursor:
            def __init__(self):
                self.executed = []
                self.rows = []

            def execute(self, sql, params=None):
                text = ' '.join(str(sql).split())
                self.executed.append((text, params))
                if text.startswith('SELECT id, name, role'):
                    self.rows = [(7, 'Тест', 'trainer')]
                elif text.startswith('INSERT INTO trainer_sessions'):
                    self.rows = [(91, None)]
                elif text.startswith('SELECT id, mode, scenario_key, status, user_id, driver_seed'):
                    self.rows = [(91, 'driver', 'payout_angry', 'active', 7, 4321)]
                elif 'INSERT INTO trainer_turns' in text:
                    self.rows = [(1,)]
                else:
                    self.rows = []

            def fetchone(self):
                return self.rows[0] if self.rows else None

            def fetchall(self):
                return list(self.rows)

        import contextlib
        cursor = Cursor()

        class Db:
            def _get_cursor(self):
                @contextlib.contextmanager
                def cm():
                    yield cursor
                return cm()

        seen = {}
        app = Flask(__name__)
        app.register_blueprint(build_trainer_blueprint(
            db=Db(), require_api_key=lambda f: f,
            build_cors_preflight_response=lambda: ('', 204),
            resolve_requester=lambda: (7, None, None),
            is_super_admin_role=lambda value: False,
            is_trainer_role=lambda value: str(value) == 'trainer',
            # Несуществующий провайдер: реплика не уходит в сеть, а промпт
            # всё равно собирается — его и проверяем.
            env=lambda key, default=None: {'TRAINER_LLM_CHAIN': 'offline'}.get(key, default)))
        client = app.test_client()

        response = client.post('/api/trainer/sessions', json={'mode': 'driver', 'scenario': 'payout_angry',
                                                               'seed': 4321})
        self.assertEqual(200, response.status_code, response.get_data(as_text=True))
        sql, params = next((sql, p) for sql, p in cursor.executed if sql.startswith('INSERT INTO trainer_sessions'))
        self.assertIn('driver_seed', sql)
        self.assertEqual(4321, params[-1])

        # Мусорный seed не пишется: разговор идёт с водителем без своих данных.
        cursor.executed.clear()
        client.post('/api/trainer/sessions', json={'mode': 'driver', 'scenario': 'payout_angry',
                                                   'seed': 'drop table'})
        params = next(p for sql, p in cursor.executed if sql.startswith('INSERT INTO trainer_sessions'))
        self.assertIsNone(params[-1])

        original = scenarios.system_prompt

        def spy(key, account=None):
            seen['account'] = account
            return original(key, account)

        scenarios.system_prompt = spy
        try:
            response = client.post('/api/trainer/sessions/91/turn', json={'text': 'Здравствуйте'})
        finally:
            scenarios.system_prompt = original
        self.assertEqual(503, response.status_code)
        self.assertIn('account', seen, 'промпт водителя не строился')
        self.assertEqual(scenarios.driver_account('payout_angry', 4321), seen['account'])


if __name__ == '__main__':
    unittest.main()


class TestProfileTest(unittest.TestCase):
    """Тестовый профиль владельца (30.11.2026): один и тот же выдуманный водитель
    при любом сценарии — по его номеру владелец проверяет учётку на стенде и на
    проде."""

    def test_same_driver_in_every_scenario(self):
        seen = {scenarios.driver_account(key, accounts.TEST_SEED)['phone'] for key in scenarios.SCENARIOS}
        self.assertEqual({'77775551234'}, seen)
        acc = scenarios.driver_account('cancel_calm', accounts.TEST_SEED)
        self.assertEqual('Ахметов Данияр Ерланович', acc['full_name'])
        self.assertTrue(accounts.iin_is_valid(acc['iin']))
        self.assertEqual('Jana Taxi Алматы', acc['park']['fleet'])
        self.assertTrue(acc['test'])
        self.assertEqual(acc, scenarios.driver_account('cancel_calm', accounts.TEST_SEED))

    def test_story_keeps_its_phone_change(self):
        payout = scenarios.public_case('payout_angry', accounts.TEST_SEED)
        change = payout['changes'][0]
        self.assertEqual('+7 777 555 43 21', change['from'])
        self.assertEqual('+7 777 555 12 34', change['to'])
        self.assertIsNone(scenarios.driver_account('vague_kk', accounts.TEST_SEED)['phone_prev'])

    def test_random_driver_never_gets_the_test_number(self):
        for key in scenarios.SCENARIOS:
            for seed in range(2, 3000):
                acc = scenarios.driver_account(key, seed)
                self.assertNotIn(acc['phone'], ('77775551234', '77775554321'))
                self.assertNotIn(acc.get('phone_prev'), ('77775551234', '77775554321'))

    def test_route_gives_the_test_profile_by_seed_1(self):
        response = client_for('trainer').get('/api/trainer/cases/cancel_calm?seed=1')
        self.assertEqual(200, response.status_code)
        data = response.get_json()
        self.assertEqual('77775551234', data['contractor']['phone'])
        self.assertEqual('+7 777 555 12 34', data['call']['phone_pretty'])
        self.assertEqual('Jana такси', data['park']['name'])

class TestProfileTwinTest(unittest.TestCase):
    def test_frontend_twin_names_the_same_driver(self):
        """Подпись в разделе (driverProfile.js) и сервер — один и тот же водитель."""
        from pathlib import Path
        source = (Path(__file__).resolve().parents[1] / 'src' / 'components' / 'trainer' / 'driverProfile.js').read_text(encoding='utf-8')
        acc = accounts.test_account()
        self.assertIn(f"export const TEST_SEED = {accounts.TEST_SEED};", source)
        self.assertIn(f"export const TEST_PHONE = '{acc['phone_pretty']}';", source)
        self.assertIn(f"export const TEST_NAME = '{acc['full_name']}';", source)
