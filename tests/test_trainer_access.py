"""Гейт раздела «Тренажёр»: супер-админ и тренер, и проверка стоит на сервере.

Раздел тестовый, но раздаёт браузеру ключи к платным внешним сервисам, поэтому
цена ошибки в правах здесь не «увидел лишний экран», а «потратил чужую квоту».
Спрятанный пункт меню доступом не является — раздел открывается прямым адресом,
и отвечать «нет» обязан сервер. Тренер добавлен 25.09.2026 (задача #362).
"""

import contextlib
import re
import json
import unittest
from pathlib import Path
from tests import source_cache

ROOT = Path(__file__).resolve().parents[1]


def _is_trainer(value):
    """Та же трактовка, что передаёт монолит: _normalize_user_role(role) == 'trainer'."""
    return str(value or '').strip().lower() == 'trainer'


class Cursor:
    """Курсор-заглушка: отдаёт заранее заданного пользователя, запросы копит."""

    def __init__(self, user_row):
        self.user_row = user_row
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append(' '.join(str(sql).split()))

    def fetchone(self):
        return self.user_row

    def fetchall(self):
        return []


class Db:
    def __init__(self, user_row):
        self.cursor = Cursor(user_row)

    def _get_cursor(self):
        @contextlib.contextmanager
        def cm():
            yield self.cursor
        return cm()


def client_for(role, *, requester_id=7, wire_trainer=True):
    from flask import Flask
    from voice_trainer.routes import build_trainer_blueprint

    extra = {'is_trainer_role': _is_trainer} if wire_trainer else {}
    app = Flask(__name__)
    app.register_blueprint(build_trainer_blueprint(
        db=Db((requester_id, 'Тест', role)),
        require_api_key=lambda f: f,
        build_cors_preflight_response=lambda: ('', 204),
        resolve_requester=lambda: (requester_id, None, None),
        # Та же нормализация, что в монолите: 'superadmin' и 'super admin' —
        # это тот же super_admin.
        is_super_admin_role=lambda value: str(value or '').strip().lower().replace(
            '-', '_').replace(' ', '_') == 'super_admin',
        env=lambda key, default=None: {'SONIOX_API_KEY': 'x',
                                       'GEMINI_API_KEY': 'y'}.get(key, default),
        **extra,
    ))
    return app.test_client()


class AccessTest(unittest.TestCase):
    def test_operator_gets_403_on_every_entry_point(self):
        client = client_for('operator')
        for method, path in (('get', '/api/trainer/ping'),
                             ('get', '/api/trainer/scenarios'),
                             ('get', '/api/trainer/sessions'),
                             ('post', '/api/trainer/tokens')):
            response = getattr(client, method)(path)
            self.assertEqual(403, response.status_code, f'{method} {path}')
            self.assertEqual('TRAINER_FORBIDDEN', response.get_json().get('code'))

    def test_admin_is_not_enough(self):
        """Обычный админ раздел не открывает: он тратит платные квоты."""
        response = client_for('admin').get('/api/trainer/scenarios')
        self.assertEqual(403, response.status_code)

    def test_super_admin_passes(self):
        response = client_for('super_admin').get('/api/trainer/scenarios')
        self.assertEqual(200, response.status_code)
        self.assertTrue(response.get_json()['scenarios'])

    def test_trainer_passes_every_entry_point(self):
        """Задача #362 (25.09.2026): тренер участвует в разработке звонка ИИ."""
        client = client_for('trainer')
        for method, path in (('get', '/api/trainer/ping'),
                             ('get', '/api/trainer/scenarios'),
                             ('get', '/api/trainer/sessions')):
            response = getattr(client, method)(path)
            self.assertEqual(200, response.status_code, f'{method} {path}')

    def test_trainer_is_closed_when_the_predicate_is_not_wired(self):
        """Без is_trainer_role раздел остаётся за одним супер-админом: ошибка
        подключения обязана закрывать, а не открывать."""
        response = client_for('trainer', wire_trainer=False).get('/api/trainer/scenarios')
        self.assertEqual(403, response.status_code)
        self.assertEqual('TRAINER_FORBIDDEN', response.get_json().get('code'))
        self.assertEqual(200, client_for('super_admin', wire_trainer=False)
                         .get('/api/trainer/scenarios').status_code)

    def test_trainer_predicate_does_not_open_the_section_to_others(self):
        """Тренер добавлен рядом с супер-админом, а не «всем от тренера и выше»:
        админ, супервайзер и оператор по-прежнему получают 403."""
        for role in ('admin', 'sv', 'operator', 'trainee', ''):
            response = client_for(role).get('/api/trainer/scenarios')
            self.assertEqual(403, response.status_code, role)

    def test_monolith_wires_the_trainer_with_the_shared_normalizer(self):
        """Роль тренера трактует монолит, а не раздел — та же причина, что у
        супер-админа (см. test_role_is_delegated_verbatim_to_the_shared_check)."""
        source = (source_cache.monolith_flat_path()).read_text(encoding='utf-8')
        start = source.index('app.register_blueprint(build_trainer_blueprint(')
        block = source[start:source.index('))', start)]
        self.assertIn('is_super_admin_role=_is_super_admin_role,', block)
        self.assertIn("is_trainer_role=lambda role: _normalize_user_role(role) == 'trainer',", block)

    def test_frontend_twin_matches_the_server_rule(self):
        """Пункт меню, разделитель и экран решает один предикат, и он
        буквально повторяет серверное правило: супер-админ, роль тренера или
        стажёра (08.12.2026, за QR — traineeSectionLocked)."""
        app = (ROOT / 'src' / 'App.jsx').read_text(encoding='utf-8')
        self.assertIn(
            "const canAccessVoiceTrainerSection = isSuperAdmin || currentUserRole === 'trainer'"
            " || currentUserRole === 'trainee';", app)
        self.assertIn("canAccessVoiceTrainerSection && deptAllowsInner('voice_trainer'),", app)
        self.assertIn('{view === "voice_trainer" && canAccessVoiceTrainerSection && (traineeSectionLocked ? (', app)
        self.assertNotIn('isSuperAdmin && deptAllowsInner(\'voice_trainer\')', app)
        self.assertNotIn('view === "voice_trainer" && isSuperAdmin', app)
        item = app.index("handleSidebarViewNavigation(e, 'voice_trainer')")
        gate = app.rfind('&& (', 0, item)
        self.assertEqual(app[app.rfind('{', 0, gate) + 1:gate].strip(), 'canAccessVoiceTrainerSection')
        # Тренер без раздела в своём списке был бы выкинут гардом вида в «Опросы».
        trainer_views = re.search(r'TRAINER_ALLOWED_VIEWS = Object\.freeze\(\[(.*?)\]\)', app, re.S)
        self.assertIn("'voice_trainer'", trainer_views.group(1))

    def test_role_is_delegated_verbatim_to_the_shared_check(self):
        """Раздел НЕ трактует роль сам, а отдаёт её проверке из монолита.

        Своя копия нормализации разошлась бы с общей молча: в проекте
        'superadmin', 'super-admin' и 'super admin' — это тот же super_admin, и
        знать об этом обязана одна функция, а не каждый раздел.
        """
        from flask import Flask
        from voice_trainer.routes import build_trainer_blueprint

        seen = []

        def spy(role):
            seen.append(role)
            return True

        app = Flask(__name__)
        app.register_blueprint(build_trainer_blueprint(
            db=Db((7, 'Тест', 'Super Admin')),
            require_api_key=lambda f: f,
            build_cors_preflight_response=lambda: ('', 204),
            resolve_requester=lambda: (7, None, None),
            is_super_admin_role=spy,
            env=lambda key, default=None: default,
        ))
        response = app.test_client().get('/api/trainer/scenarios')
        self.assertEqual(200, response.status_code)
        self.assertEqual(['Super Admin'], seen)

    def test_auth_error_is_not_turned_into_403(self):
        """Ошибку авторизации нельзя подменять отказом в правах: иначе
        протухший токен выглядит как «раздел вам не положен»."""
        from flask import Flask
        from voice_trainer.routes import build_trainer_blueprint

        app = Flask(__name__)
        app.register_blueprint(build_trainer_blueprint(
            db=Db(None),
            require_api_key=lambda f: f,
            build_cors_preflight_response=lambda: ('', 204),
            resolve_requester=lambda: (None, None, ('Unauthorized', 401)),
            is_super_admin_role=lambda value: True,
            env=lambda key, default=None: default,
        ))
        response = app.test_client().get('/api/trainer/scenarios')
        self.assertEqual(401, response.status_code)

    def test_unknown_user_is_404_not_500(self):
        from flask import Flask
        from voice_trainer.routes import build_trainer_blueprint

        app = Flask(__name__)
        app.register_blueprint(build_trainer_blueprint(
            db=Db(None),
            require_api_key=lambda f: f,
            build_cors_preflight_response=lambda: ('', 204),
            resolve_requester=lambda: (999, None, None),
            is_super_admin_role=lambda value: True,
            env=lambda key, default=None: default,
        ))
        response = app.test_client().get('/api/trainer/scenarios')
        self.assertEqual(404, response.status_code)


class CaseTest(unittest.TestCase):
    """Дело водителя для учебной CRM: только public, только свои сценарии."""

    def test_every_scenario_has_its_case_and_only_public_leaves(self):
        from voice_trainer import scenarios
        client = client_for('trainer')
        for key in scenarios.SCENARIOS:
            response = client.get(f'/api/trainer/cases/{key}')
            self.assertEqual(200, response.status_code, key)
            data = response.get_json()
            self.assertEqual(key, data['key'])
            self.assertNotIn('private', data, 'ответ дела ушёл в браузер')
            for leak in ('answer', 'checks', 'root_cause'):
                self.assertNotIn(leak, json.dumps(data, ensure_ascii=False), f'{key}: {leak}')
            # Звонок приходит с номера водителя из его же карточки.
            self.assertEqual(data['call']['phone'], data['contractor']['phone'], key)

    def test_unknown_key_and_path_tricks_are_404(self):
        client = client_for('trainer')
        for key in ('nope', '..%2Fschema', 'README', 'payout_angry.json'):
            self.assertEqual(404, client.get(f'/api/trainer/cases/{key}').status_code, key)

    def test_case_is_behind_the_section_gate(self):
        response = client_for('operator').get('/api/trainer/cases/payout_angry')
        self.assertEqual(403, response.status_code)


class PingTest(unittest.TestCase):
    def test_ping_reports_missing_keys_instead_of_failing_silently(self):
        """Раздел зависит от трёх внешних сервисов, и молчаливый отказ одного
        выглядит как «оно не работает». Пусть видно, чего именно нет."""
        response = client_for('super_admin').get('/api/trainer/ping')
        body = response.get_json()
        self.assertEqual(200, response.status_code)
        self.assertTrue(body['keys']['soniox'])
        self.assertTrue(body['keys']['gemini'])
        self.assertFalse(body['keys']['claude'])      # в env заглушки его нет
        self.assertEqual(['driver', 'mentor'], body['modes'])
        self.assertIn('stt_per_min', body['rates'])


class ScenarioTest(unittest.TestCase):
    def test_every_scenario_hides_its_cause(self):
        """Смысл тренажёра в том, что водитель НЕ помогает. Если сценарий
        выкладывает причину сразу, тренировать нечего."""
        from voice_trainer import scenarios

        for key, scenario in scenarios.SCENARIOS.items():
            self.assertIn('ТОЛЬКО если спрос', scenario['persona'],
                          f'сценарий {key} не прячет детали')
            self.assertTrue(scenario['expected'], f'у сценария {key} нет критериев разбора')

    def test_common_rules_forbid_helping(self):
        from voice_trainer import scenarios

        # Роль водителя — ЕДИНСТВЕННАЯ в системе, которой помогать запрещено:
        # решение владельца от 22.08.2026, когда мастер-промпт всех остальных
        # помощников, наоборот, обязали стараться помочь. Проверяем без оглядки
        # на регистр: заголовки правил пишутся прописными.
        self.assertIn('никогда не помогаешь оператору', scenarios.COMMON.lower())
        # И правило обязано доезжать до модели, а не просто лежать в файле.
        self.assertIn('никогда не помогаешь оператору',
                      scenarios.system_prompt('cancel_calm').lower())



class VoiceTest(unittest.TestCase):
    """Голос собеседника — мужской у ВСЕХ персонажей.

    Пол голосов Gemini в документации не указан, поэтому набор отобран замером
    основного тона (22.08.2026). Проверка была не лишней: Fenrir при мужском
    имени дал 229 Гц, а прежний дефолт Kore — 167 Гц, то есть водитель говорил
    женским голосом.
    """

    def test_every_scenario_speaks_with_a_male_voice(self):
        from voice_trainer import scenarios

        for key, scenario in scenarios.SCENARIOS.items():
            voice = scenario.get('voice')
            self.assertIn(voice, scenarios.MALE_VOICES,
                          f'у сценария {key} голос {voice} не из мужского набора')

    def test_mentor_voice_is_male_too(self):
        from voice_trainer import scenarios

        self.assertIn(scenarios.MENTOR_VOICE, scenarios.MALE_VOICES)

    def test_male_set_stays_below_the_female_range(self):
        """Порог, а не список имён: если кто-то добавит голос с высоким тоном,
        тест обязан упасть, а не молча пропустить его в набор."""
        from voice_trainer import scenarios

        # Порог теперь не «мужской диапазон вообще», а замеренный по НАШИМ
        # водителям: 220 боевых записей Oktell дали медиану 131 Гц и p90 163.
        # Голос выше этого в трубке звучит не как водитель.
        for voice, f0 in scenarios.MALE_VOICES.items():
            self.assertLess(f0, 163, f'{voice}: {f0} Гц — выше p90 живых водителей')

    def test_every_driver_scenario_has_a_speaking_manner(self):
        """У каждого персонажа своя манера речи, и она доезжает до синтеза.

        Замер 22.08.2026: указание стиля исполняется моделью (темп 1,60 против
        2,62 слов/с) и опускает основной тон со 134-178 Гц до 113-131 — то есть
        в коридор живых водителей. Без стиля голос сам по себе туда не попадает.
        """
        from voice_trainer import scenarios

        for key in scenarios.SCENARIOS:
            self.assertIn(key, scenarios.TTS_STYLE, f'у сценария {key} нет манеры речи')
            head = scenarios.say_exactly(key)
            self.assertIn(scenarios.TTS_STYLE[key], head)
            # Команда «произнеси ровно» обязана быть ПОСЛЕДНЕЙ строкой перед
            # текстом, иначе модель зачитывает вслух сам стиль.
            self.assertTrue(head.rstrip().endswith(scenarios.SAY_EXACTLY.strip()))
        # У наставника своя манера — она нужна ему ради ТЕМПА: по жалобе
        # владельца он говорил слишком медленно.
        self.assertIn(scenarios.MENTOR_STYLE, scenarios.say_exactly(None, 'mentor'))
        # А без режима и сценария — ровно то, что было: голая команда.
        self.assertEqual(scenarios.SAY_EXACTLY, scenarios.say_exactly(None))

    def test_personas_contain_nothing_the_prompt_forbids(self):
        """Факты персонажа произносят ВСЛУХ — значит в них нельзя ни латиницы,
        ни цифр знаками.

        Пункт 19 промпта это запрещает, но сами персонажи содержали ровно то,
        что он запрещает: «машина Kia Rio, госномер 847 KZA 02», «карта Kaspi»,
        «сумма 84 500 тенге». Это не фон, а список фактов, которые стажёр по
        заданию обязан выяснить, — то есть они звучат в каждом прогоне.
        """
        import re

        from voice_trainer import scenarios

        for key, scenario in scenarios.SCENARIOS.items():
            for field in ('persona', 'opening'):
                found = re.findall(r'[A-Za-z]{2,}|\d', scenario[field])
                self.assertEqual([], found,
                                 f'{key}.{field}: синтез прочтёт это кашей — {found}')

    def test_scenarios_use_distinct_voices(self):
        """Персонажи должны различаться на слух, иначе сценарии сливаются."""
        from voice_trainer import scenarios

        voices = [s['voice'] for s in scenarios.SCENARIOS.values()]
        self.assertEqual(len(voices), len(set(voices)))


if __name__ == '__main__':
    unittest.main()


# ─────────────────────────────────────────────────────────────────────────────
# Стажёр (решение владельца 08.12.2026): «Тренажёр» — один из четырёх его
# разделов, за QR, который открывает тренер; в журнале — только свои звонки.
# ─────────────────────────────────────────────────────────────────────────────

def _is_trainee(value):
    """Та же трактовка, что передаёт монолит: _normalize_user_role(role) == 'trainee'."""
    return str(value or '').strip().lower() == 'trainee'


class OwnershipCursor(Cursor):
    """Пользователь — как у Cursor; вопрос «чей звонок» отвечает по owner_of."""

    def __init__(self, user_row, owner_of):
        super().__init__(user_row)
        self.owner_of = owner_of
        self.params = []
        self._last = ''

    def execute(self, sql, params=None):
        super().execute(sql, params)
        self.params.append(params)
        self._last = ' '.join(str(sql).split())

    def fetchone(self):
        if self._last.startswith('SELECT 1 FROM trainer_sessions WHERE id = %s AND user_id = %s'):
            session_id, user_id = self.params[-1]
            return (1,) if self.owner_of.get(session_id) == user_id else None
        return super().fetchone()


def trainee_client(role='trainee', *, requester_id=7, locked=False, wire_lock=True, owner_of=None):
    from flask import Flask
    from voice_trainer.routes import build_trainer_blueprint

    db = Db((requester_id, 'Тест', role))
    db.cursor = OwnershipCursor((requester_id, 'Тест', role), owner_of or {})
    extra = {'trainee_qr_locked': (lambda user_id: locked)} if wire_lock else {}
    app = Flask(__name__)
    app.register_blueprint(build_trainer_blueprint(
        db=db,
        require_api_key=lambda f: f,
        build_cors_preflight_response=lambda: ('', 204),
        resolve_requester=lambda: (requester_id, None, None),
        is_super_admin_role=lambda value: str(value or '').strip().lower() == 'super_admin',
        env=lambda key, default=None: {'SONIOX_API_KEY': 'x', 'GEMINI_API_KEY': 'y'}.get(key, default),
        is_trainer_role=_is_trainer,
        is_trainee_role=_is_trainee,
        **extra,
    ))
    return app.test_client(), db.cursor


class TraineeAccessTest(unittest.TestCase):
    ENTRY_POINTS = (('get', '/api/trainer/ping'), ('get', '/api/trainer/scenarios'),
                    ('get', '/api/trainer/sessions'), ('post', '/api/trainer/tokens'))

    def test_trainee_enters_after_qr(self):
        client, _cursor = trainee_client()
        for method, path in (('get', '/api/trainer/ping'), ('get', '/api/trainer/scenarios'),
                             ('get', '/api/trainer/sessions')):
            self.assertEqual(200, getattr(client, method)(path).status_code, path)

    def test_locked_trainee_gets_the_qr_answer_on_every_entry_point(self):
        client, _cursor = trainee_client(locked=True)
        for method, path in self.ENTRY_POINTS:
            response = getattr(client, method)(path)
            self.assertEqual(403, response.status_code, path)
            self.assertEqual('SENSITIVE_ACCESS_REQUIRED', response.get_json().get('code'), path)

    def test_lock_that_is_not_wired_keeps_the_trainee_out(self):
        """Без trainee_qr_locked стажёр считается запертым: ошибка подключения
        закрывает, а не открывает."""
        client, _cursor = trainee_client(wire_lock=False)
        response = client.get('/api/trainer/scenarios')
        self.assertEqual(403, response.status_code)
        self.assertEqual('SENSITIVE_ACCESS_REQUIRED', response.get_json().get('code'))

    def test_trainer_and_super_admin_are_not_asked_for_qr(self):
        for role in ('trainer', 'super_admin'):
            client, _cursor = trainee_client(role, locked=True)
            self.assertEqual(200, client.get('/api/trainer/scenarios').status_code, role)

    def test_operator_still_stays_out(self):
        client, _cursor = trainee_client('operator')
        response = client.get('/api/trainer/scenarios')
        self.assertEqual(403, response.status_code)
        self.assertEqual('TRAINER_FORBIDDEN', response.get_json().get('code'))

    def test_trainee_journal_lists_only_his_calls(self):
        client, cursor = trainee_client(requester_id=7)
        self.assertEqual(200, client.get('/api/trainer/sessions').status_code)
        listing = [params for sql, params in zip(cursor.executed, cursor.params)
                   if 'FROM trainer_sessions s' in sql and 'ORDER BY s.started_at DESC' in sql]
        self.assertEqual(len(listing), 1)
        self.assertEqual(listing[0][-2:], (7, 7))
        # Тренеру журнал — всех: фильтра по человеку нет.
        client, cursor = trainee_client('trainer', requester_id=8)
        client.get('/api/trainer/sessions')
        listing = [params for sql, params in zip(cursor.executed, cursor.params)
                   if 'FROM trainer_sessions s' in sql and 'ORDER BY s.started_at DESC' in sql]
        self.assertEqual(listing[0][-2:], (None, None))

    def test_foreign_call_is_not_found_for_the_trainee(self):
        client, _cursor = trainee_client(requester_id=7, owner_of={41: 9})
        for method, path in (('get', '/api/trainer/sessions/41'), ('get', '/api/trainer/sessions/41/qa'),
                             ('post', '/api/trainer/sessions/41/qa')):
            response = getattr(client, method)(path)
            self.assertEqual(404, response.status_code, path)

    def test_monolith_wires_the_trainee_and_his_lock(self):
        source = (source_cache.monolith_flat_path()).read_text(encoding='utf-8')
        start = source.index('app.register_blueprint(build_trainer_blueprint(')
        block = source[start:source.index('))', start)]
        self.assertIn("is_trainee_role=lambda role: _normalize_user_role(role) == 'trainee',", block)
        self.assertIn('trainee_qr_locked=_trainee_sections_qr_locked,', block)
        lock = source.split('def _trainee_sections_qr_locked(user_id):', 1)[1].split('\ndef ', 1)[0]
        self.assertIn('if _headed_department_id(user_id) is not None:', lock)
        self.assertIn('return not _sensitive_access_granted_for_user(user_id)', lock)
