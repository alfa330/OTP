"""Стажёру в вики — только тренажёры (решение владельца 08.12.2026).

«На данный момент сделай чтобы у стажерского аккаунта были разделы: Вики — только с
возможностью использования тренажёров…»; все четыре раздела стажёра — за QR, который
открывает тренер. Здесь — вики со стороны сервера:

  * периметр чтения стажёра сужен до статей типа «Тренажёр» — в одном месте,
    articles._VISIBLE_ARTICLES_SQL, поэтому список, поиск, главная, статья по слагу и
    наставник «Тренажёра» отдают одно и то же;
  * двери вики без статей (помощник, справочники, новости, правка) стажёру закрыты
    перечнем TRAINERS_ONLY_ROUTES, а не исключениями;
  * с 10.12.2026 закрыты и статьи: «в вики заходят, а там только тренажёры, описание
    и запуск» — витрина тренажёров живёт в коде портала, и стажёру в вики открыты
    только вход (/ping, /me) и учёт прохождения;
  * замок QR спрашивает стажёра в любом отделе;
  * /ping говорит интерфейсу trainers_only — тем же правилом.
"""

import re
import unittest
from pathlib import Path

from wiki import access as wiki_access
from wiki import articles as wiki_articles
from wiki import queries

from tests.test_wiki_routes import Flask, _RouteHarness, make_context

ROOT = Path(__file__).resolve().parents[1]


def _ctx(role, *, headed=()):
    return {
        'user_id': 42, 'otp_role': role, 'headed_department_ids': list(headed),
        'capabilities': {}, 'role_capabilities': {}, 'publish_sections': (),
    }


class RuleTest(unittest.TestCase):

    def test_only_the_trainee_and_never_a_head(self):
        self.assertTrue(wiki_access.trainers_only('trainee'))
        self.assertTrue(wiki_access.trainers_only(' Trainee '))
        self.assertFalse(wiki_access.trainers_only('trainee', is_department_head=True))
        for role in ('operator', 'trainer', 'sv', 'admin', 'super_admin', 'hr_manager',
                     'accounting_manager', 'marketing_manager', '', None):
            self.assertFalse(wiki_access.trainers_only(role), role)

    def test_reading_perimeter_is_narrowed_to_trainers(self):
        self.assertEqual(wiki_access.reader_article_types('trainee'), ('trainer',))
        self.assertIsNone(wiki_access.reader_article_types('trainee', is_department_head=True))
        self.assertIsNone(wiki_access.reader_article_types('operator'))
        # Тип «Тренажёр» — тот самый, что знает схема (CHECK на article_type).
        from wiki.schema import ARTICLE_TYPES
        self.assertIn('trainer', ARTICLE_TYPES)

    def test_subject_params_carry_the_narrowing(self):
        subjects = wiki_access.collect_subjects(user_id=42, otp_role='trainee')
        params = lambda ctx: wiki_articles._subject_params(ctx, subjects, {1})  # noqa: E731
        self.assertEqual(params(_ctx('trainee'))['only_types'], ['trainer'])
        self.assertIsNone(params(_ctx('trainee', headed=(5,)))['only_types'])
        self.assertIsNone(params(_ctx('operator'))['only_types'])
        # Контекст без должности (старые заглушки) — периметр не сужен.
        bare = _ctx('operator')
        del bare['otp_role']
        self.assertIsNone(params(bare)['only_types'])

    def test_visible_sql_narrows_the_already_counted_perimeter(self):
        sql = ' '.join(wiki_articles._VISIBLE_ARTICLES_SQL.split())
        self.assertIn('AND (%(only_types)s::text[] IS NULL OR a.article_type = ANY(%(only_types)s::text[]))', sql)
        # Условие — последним через AND: оно только сужает, ничего не открывает.
        self.assertTrue(sql.rstrip().endswith('= ANY(%(only_types)s::text[]))'))

    def test_qr_lock_asks_the_trainee_everywhere(self):
        for code in (None, 'szov', 'development', 'remote_cc'):
            self.assertTrue(wiki_access.requires_sensitive_qr('trainee', department_code=code), code)
        self.assertFalse(wiki_access.requires_sensitive_qr('trainee', is_department_head=True))


class DoorListTest(unittest.TestCase):
    """Перечень открытых стажёру дверей — пары «шаблон пути, метод», и каждая
    обязана существовать: опечатка в перечне молча закрыла бы стажёру тренажёр."""

    @classmethod
    def setUpClass(cls):
        cls.declared = set()
        for path in sorted((ROOT / 'wiki').glob('routes*.py')):
            source = path.read_text(encoding='utf-8')
            for match in re.finditer(r"@wiki_route\(\s*(['\"])(.+?)\1(.*?)\)\n", source, re.S):
                rule, rest = match.group(2), match.group(3)
                methods = re.search(r"methods=\(([^)]*)\)", rest)
                names = re.findall(r"['\"]([A-Z]+)['\"]", methods.group(1)) if methods else ['GET']
                cls.declared.update((rule, method) for method in names)

    def test_every_door_in_the_list_exists(self):
        self.assertGreater(len(self.declared), 100)
        for door in wiki_access.TRAINERS_ONLY_ROUTES:
            self.assertIn(door, self.declared, door)

    def test_only_the_entrance_and_the_trainer_record_are_open(self):
        """Витрина стажёра — тренажёры из кода: серверу остаётся пустить в раздел и
        записать прохождение (владелец 10.12.2026)."""
        self.assertEqual(wiki_access.TRAINERS_ONLY_ROUTES, frozenset({
            ('/ping', 'GET'), ('/me', 'GET'),
            ('/trainers/runs', 'POST'), ('/trainers/runs/<int:run_id>', 'POST'),
        }))

    def test_articles_search_files_ack_and_favorites_are_closed(self):
        for door in (('/home', 'GET'), ('/structure', 'GET'), ('/articles', 'GET'),
                     ('/articles/<slug>', 'GET'), ('/search', 'GET'), ('/suggest', 'GET'),
                     ('/file/<file_id>/url', 'GET'), ('/videos/<file_id>', 'GET'), ('/ack/my', 'GET'),
                     ('/articles/<int:article_id>/ack/confirm', 'POST'),
                     ('/articles/<int:article_id>/favorite', 'POST'),
                     ('/trainers', 'GET'), ('/trainers/stats', 'GET')):
            self.assertIn(door, self.declared, door)
            self.assertFalse(wiki_access.trainers_only_route_allowed(*door), door)

    def test_assistant_directories_news_and_editing_are_closed(self):
        closed = [door for door in self.declared if door not in wiki_access.TRAINERS_ONLY_ROUTES]
        for rule in ('/ai/chats/<int:chat_id>/ask', '/ai/search', '/parks', '/offices', '/cities',
                     '/questions', '/catalog', '/audit', '/analytics', '/classifier', '/guests'):
            self.assertIn(rule, {door[0] for door in closed}, rule)
        # Ни одной двери записи, кроме учёта тренажёра.
        writes = {door for door in wiki_access.TRAINERS_ONLY_ROUTES if door[1] != 'GET'}
        self.assertEqual({door[0] for door in writes}, {'/trainers/runs', '/trainers/runs/<int:run_id>'})
        self.assertFalse(wiki_access.trainers_only_route_allowed('/articles', 'POST'))
        self.assertFalse(wiki_access.trainers_only_route_allowed('/articles/<int:article_id>', 'PATCH'))

    def test_method_and_rule_are_read_as_written(self):
        self.assertTrue(wiki_access.trainers_only_route_allowed('/ping', 'get'))
        self.assertFalse(wiki_access.trainers_only_route_allowed('/ping/', 'GET'))
        self.assertFalse(wiki_access.trainers_only_route_allowed(None, None))


@unittest.skipIf(Flask is None, 'flask не установлен')
class RouteTest(_RouteHarness, unittest.TestCase):

    def test_trainee_is_turned_away_from_doors_without_trainers(self):
        client, _cursor = self.build(make_context('trainee'))
        for path in ('/api/wiki/parks', '/api/wiki/offices', '/api/wiki/cities', '/api/wiki/questions',
                     '/api/wiki/ai/chats', '/api/wiki/catalog', '/api/wiki/home', '/api/wiki/structure',
                     '/api/wiki/articles', '/api/wiki/articles/kak-podpisat', '/api/wiki/search?q=avr'):
            response = client.get(path)
            self.assertEqual(response.status_code, 403, path)
            self.assertEqual(response.get_json()['code'], 'WIKI_TRAINERS_ONLY', path)

    def test_operator_and_trainee_head_are_not_turned_away_by_this_rule(self):
        for context in (make_context('operator'), make_context('trainee', headed=(7,))):
            client, _cursor = self.build(context)
            response = client.get('/api/wiki/parks')
            self.assertNotEqual((response.get_json() or {}).get('code'), 'WIKI_TRAINERS_ONLY', context)

    def test_ping_tells_the_interface(self):
        client, _cursor = self.build(make_context('trainee'))
        response = client.get('/api/wiki/ping')
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertIs(response.get_json()['trainers_only'], True)
        client, _cursor = self.build(make_context('operator'))
        self.assertIs(client.get('/api/wiki/ping').get_json()['trainers_only'], False)

    def test_gate_stands_after_the_qr_lock_and_before_capabilities(self):
        source = (ROOT / 'wiki' / 'routes.py').read_text(encoding='utf-8')
        qr = source.index('"code": "SENSITIVE_ACCESS_REQUIRED"')
        door = source.index('wiki_access.trainers_only_route_allowed(rule, request.method)')
        caps = source.index('gate = (context[\'role_capabilities\'] if capability_from_role')
        self.assertLess(qr, door)
        self.assertLess(door, caps)


class HistoryFlagTest(unittest.TestCase):
    def test_article_says_whether_the_history_door_is_open(self):
        """Кнопку «История» экран рисует по признаку сервера: стажёру дверь
        истории закрыта перечнем, и кнопка отвечала бы отказом."""
        source = (ROOT / 'wiki' / 'routes_articles.py').read_text(encoding='utf-8')
        self.assertIn("article['can_view_history'] = not wiki_access.trainers_only(", source)
        for door in wiki_access.TRAINERS_ONLY_ROUTES:
            self.assertNotIn('history', door[0], door)


class QueriesUntouchedTest(unittest.TestCase):
    def test_context_carries_the_headed_departments_the_rule_reads(self):
        """Правило читает headed_department_ids контекста вики — тот же ключ, по
        которому замок QR узнаёт главу (routes.wiki_route)."""
        source = Path(queries.__file__).read_text(encoding='utf-8')
        self.assertIn("'headed_department_ids'", source)


if __name__ == '__main__':
    unittest.main()
