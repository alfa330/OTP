# -*- coding: utf-8 -*-
"""«Публиковать только в подразделы» — тумблер ветки отдела (владелец 04.12.2026).

Владелец: «по разделу Вики, у нас есть структура, и в случае если это отдел,
нужно сделать так, чтобы в настройках включить переключатель, что сюда
публиковать нельзя, а опубликовать в подраздел».

Что сторожится:

  * тумблер бывает только у ветки отдела: у должности его нет, и раздел,
    переставший быть веткой, теряет флаг вместе с отделом;
  * правкой считается ОТЛИЧИЕ от текущего — форма шлёт флаг при каждом
    сохранении, и переименование не должно писать его в журнал;
  * статью в такую ветку не кладёт НИ ОДНА дверь: создание, правка набора
    разделов, «Добавить в раздел», перенос, копия, «Перенос» из старой вики,
    импорт из Яндекс Про и статья из ответа на вопрос оператора;
  * вынуть статью из ветки можно всегда, а уже лежащая там статья
    сохраняется, как прежде;
  * отказ по разделам в правке статьи приходит ДО записи текста: ответ 4xx
    транзакцию не откатывает, и сохранённое перед отказом осталось бы в базе.

Наборы герметичные: боевая база не читается.
"""

import re
import unittest
from pathlib import Path

from tests import test_wiki_article_move as move_suite
from tests.test_wiki_routes import _RouteHarness, make_context
from tests.test_wiki_section_ai_opt_out import _Stubs, section_row
from wiki import edit as wiki_edit
from wiki import schema as wiki_schema
from wiki import structure

try:
    from flask import Flask
except ImportError:  # pragma: no cover
    Flask = None

ROOT = Path(__file__).resolve().parents[1]

# Боевое дерево: 1 «Коммерческий директор» → 19 «СЗоВ» (ветка отдела 1).
ANCHOR, SZOV, SZOV_DEPARTMENT = 1, 19, 1


def _source(*parts):
    return (ROOT.joinpath(*parts)).read_text(encoding='utf-8')


# ─────────────────────────────────────────────────────────────────────────────
# Тумблер в настройках раздела
# ─────────────────────────────────────────────────────────────────────────────

@unittest.skipIf(Flask is None, 'flask не установлен')
class SectionSwitchTest(_Stubs, _RouteHarness, unittest.TestCase):
    """PATCH/POST /sections — тот, кто правит структуру."""

    def _client(self, row, context=None, manage_sections=()):
        client, cursor = self.build(context or make_context('super_admin'),
                                    manage_sections=manage_sections)
        cursor.fetchone.return_value = row
        cursor.rowcount = 1
        self.stub()
        return client, cursor

    def _branch(self, **kw):
        return section_row(parent=ANCHOR, department=SZOV_DEPARTMENT, name='СЗоВ', **kw)

    def test_switched_on_for_a_department_branch(self):
        client, _ = self._client(self._branch())
        response = client.patch('/api/wiki/sections/%d' % SZOV, json={
            'name': 'СЗоВ', 'department_id': SZOV_DEPARTMENT, 'no_direct_articles': True})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertIs(self.updated[-1][1]['no_direct_articles'], True)
        self.assertIs(self.logged_details('section.update')[0]['no_direct_articles'], True)

    def test_switched_off(self):
        client, _ = self._client(self._branch(subsections_only=True))
        response = client.patch('/api/wiki/sections/%d' % SZOV, json={
            'department_id': SZOV_DEPARTMENT, 'no_direct_articles': False})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertIs(self.updated[-1][1]['no_direct_articles'], False)

    def test_saving_the_form_again_is_not_a_change(self):
        """Форма шлёт флаг всегда — переименование его не трогает и не пишет."""
        client, _ = self._client(self._branch(subsections_only=True))
        response = client.patch('/api/wiki/sections/%d' % SZOV, json={
            'name': 'СЗоВ (КЦ)', 'department_id': SZOV_DEPARTMENT,
            'no_direct_articles': True})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertNotIn('no_direct_articles', self.updated[-1][1])

    def test_a_position_has_no_such_switch(self):
        """Раздел-должность — это и есть место, куда кладут статьи."""
        client, _ = self._client(section_row(parent=SZOV, name='Оператор'))
        response = client.patch('/api/wiki/sections/4', json={
            'name': 'Оператор', 'department_id': None, 'no_direct_articles': True})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertNotIn('no_direct_articles', self.updated[-1][1])

    def test_dropping_the_department_drops_the_flag(self):
        """Иначе раздел остался бы запертым, а тумблера, чтобы снять флаг, в форме нет."""
        client, _ = self._client(self._branch(subsections_only=True))
        response = client.patch('/api/wiki/sections/%d' % SZOV,
                                json={'department_id': None})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        fields = self.updated[-1][1]
        self.assertIs(fields['no_direct_articles'], False)
        self.assertEqual(fields['section_kind'], 'common')

    def test_a_string_is_not_a_switch(self):
        for raw in ('true', 1, None):
            with self.subTest(raw=raw):
                client, _ = self._client(self._branch())
                client.patch('/api/wiki/sections/%d' % SZOV, json={
                    'name': 'СЗоВ', 'department_id': SZOV_DEPARTMENT,
                    'no_direct_articles': raw})
                self.assertNotIn('no_direct_articles', self.updated[-1][1])

    def test_branch_holder_may_switch_it(self):
        """Тумблер ничего не открывает — только говорит, куда в своей же ветке
        кладут статьи, — и держателю ветки он доступен, как и сам отдел ветки."""
        client, _ = self._client(self._branch(),
                                 context=make_context('admin', department_id=1),
                                 manage_sections=(ANCHOR, SZOV))
        response = client.patch('/api/wiki/sections/%d' % SZOV, json={
            'name': 'СЗоВ', 'department_id': SZOV_DEPARTMENT, 'no_direct_articles': True})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertIs(self.updated[-1][1]['no_direct_articles'], True)

    def test_new_branch_can_start_closed(self):
        client, cursor = self._client(None)
        cursor.fetchone.return_value = ('active',)        # пространство живо
        response = client.post('/api/wiki/sections', json={
            'name': 'ОП', 'space_id': 11, 'department_id': 367,
            'no_direct_articles': True})
        self.assertEqual(response.status_code, 201, response.get_data(as_text=True))
        self.assertIs(self.created[0]['no_direct_articles'], True)
        self.assertIs(self.logged_details('section.create')[0]['no_direct_articles'], True)

    def test_new_position_never_starts_closed(self):
        """И запись журнала молчит о состоянии по умолчанию."""
        for payload in ({'no_direct_articles': True}, {'no_direct_articles': 'true'}, {}):
            with self.subTest(payload=payload):
                client, cursor = self._client(None)
                cursor.fetchone.return_value = ('active',)
                response = client.post('/api/wiki/sections', json=dict(
                    {'name': 'Оператор', 'space_id': 11}, **payload))
                self.assertEqual(response.status_code, 201)
                self.assertIs(self.created[0]['no_direct_articles'], False)
                self.assertNotIn('no_direct_articles',
                                 self.logged_details('section.create')[0])


# ─────────────────────────────────────────────────────────────────────────────
# Двери статей
# ─────────────────────────────────────────────────────────────────────────────

# Каркас — тот же, что у переноса (test_wiki_article_move.MoveRouteTest.build):
# слой данных подменён, проверяются решения. Раздел 12 играет ветку «СЗоВ» с
# тумблером, 3 и 9 — обычные должности.
CLOSED, SOURCE, TARGET = 12, 3, 9
FULL = move_suite.FULL_RULE
RULES = {SOURCE: [FULL], TARGET: [FULL], CLOSED: [FULL]}


@unittest.skipIf(Flask is None, 'flask не установлен')
class ArticleDoorsTest(unittest.TestCase):
    """Ни одна дверь не кладёт статью в ветку «только в подразделы»."""

    build = move_suite.MoveRouteTest.build

    def setUp(self):
        self.asked, self.attached, self.created = [], [], []
        self.updated, self.replaced, self.forked = [], [], []

        def _closed(_cursor, section_ids):
            ids = sorted({int(s) for s in (section_ids or ()) if s})
            self.asked.append(ids)
            return ['СЗоВ'] if CLOSED in ids else []

        patches = (
            ('subsections_only_names', _closed),
            ('attach_section',
             lambda _c, aid, sid: self.attached.append((aid, sid)) or True),
            ('fork_article', lambda _c, sid, **kw: self.forked.append(sid) or 77),
            ('create_article', lambda _c, **kw: self.created.append(kw) or 501),
            ('update_article',
             lambda _c, aid, fields, **kw: self.updated.append((aid, dict(fields)))
             or bool(fields)),
            ('set_sections',
             lambda _c, aid, ids, *a, **k: self.replaced.append((aid, sorted(ids)))),
            ('slug_is_free', lambda _c, _slug: True),
        )
        for name, replacement in patches:
            self.addCleanup(setattr, wiki_edit, name, getattr(wiki_edit, name))
            setattr(wiki_edit, name, replacement)

    def client(self, sections=(SOURCE,)):
        return self.build(rules_by_section=RULES,
                          article=dict(move_suite.ARTICLE, section_ids=list(sections)),
                          wiki_roles=(move_suite.EDITOR_ROLE,))

    def assertRefused(self, response):
        self.assertEqual(response.status_code, 400, response.get_json())
        body = response.get_json()
        self.assertEqual(body.get('code'), 'WIKI_SECTION_SUBSECTIONS_ONLY')
        # Отказ называет раздел и говорит, что делать.
        self.assertIn('«СЗоВ»', body['error'])
        self.assertIn('подраздел', body['error'])

    # ── Создание ─────────────────────────────────────────────────────────
    def test_new_article_is_not_put_into_the_branch(self):
        response = self.client().post('/api/wiki/articles', json={
            'title': 'Регламент', 'section_ids': [TARGET, CLOSED]})
        self.assertRefused(response)
        self.assertEqual(self.created, [])

    def test_new_article_in_a_subsection_is_created(self):
        response = self.client().post('/api/wiki/articles', json={
            'title': 'Регламент', 'section_ids': [TARGET]})
        self.assertEqual(response.status_code, 201, response.get_json())
        self.assertEqual(self.created[0]['section_ids'], [TARGET])
        self.assertEqual(self.asked, [[TARGET]])

    # ── Правка набора разделов в редакторе ───────────────────────────────
    def test_adding_the_branch_is_refused_before_anything_is_written(self):
        """Текст из того же сохранения не записан: 4xx транзакцию не откатывает."""
        response = self.client().patch('/api/wiki/articles/7', json={
            'title': 'Новый заголовок', 'section_ids': [SOURCE, CLOSED]})
        self.assertRefused(response)
        self.assertEqual(self.updated, [])
        self.assertEqual(self.replaced, [])

    def test_article_already_in_the_branch_keeps_it(self):
        """Правило — про новые разделы: лежащую статью сохраняют как прежде."""
        response = self.client(sections=(CLOSED,)).patch('/api/wiki/articles/7', json={
            'section_ids': [CLOSED, TARGET]})
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(self.replaced, [(7, [TARGET, CLOSED])])
        self.assertEqual(self.asked, [[TARGET]])

    def test_article_is_taken_out_of_the_branch(self):
        response = self.client(sections=(CLOSED, TARGET)).patch(
            '/api/wiki/articles/7', json={'section_ids': [TARGET]})
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(self.replaced, [(7, [TARGET])])

    # ── «Добавить в раздел», копия, перенос ──────────────────────────────
    def test_adopt_into_the_branch_is_refused(self):
        response = self.client().post('/api/wiki/articles/7/adopt',
                                      json={'section_id': CLOSED})
        self.assertRefused(response)
        self.assertEqual(self.attached, [])

    def test_fork_into_the_branch_is_refused(self):
        response = self.client().post('/api/wiki/articles/7/fork',
                                      json={'section_id': CLOSED})
        self.assertRefused(response)
        self.assertEqual(self.forked, [])

    def test_move_into_the_branch_is_refused(self):
        response = self.client().post('/api/wiki/articles/7/move', json={
            'from_section_id': SOURCE, 'to_section_id': CLOSED})
        self.assertRefused(response)
        self.assertEqual(self.moved, [])

    def test_move_out_of_the_branch_is_allowed(self):
        """Так статьи из ветки и разносят по подразделам."""
        response = self.client(sections=(CLOSED,)).post('/api/wiki/articles/7/move', json={
            'from_section_id': CLOSED, 'to_section_id': TARGET})
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(self.moved, [(7, CLOSED, TARGET)])
        self.assertEqual(self.asked, [[TARGET]])


# ─────────────────────────────────────────────────────────────────────────────
# Запросы
# ─────────────────────────────────────────────────────────────────────────────

class _Cursor:
    def __init__(self, rows=(), one=None):
        self.calls, self.rows, self.one = [], list(rows), one

    def execute(self, sql, params=None):
        self.calls.append((' '.join(sql.split()), params))

    def fetchall(self):
        return list(self.rows)

    def fetchone(self):
        return self.one


class QueriesTest(unittest.TestCase):
    def test_names_of_closed_sections(self):
        cursor = _Cursor(rows=[('СЗоВ',)])
        self.assertEqual(
            wiki_edit.subsections_only_names(cursor, [12, '3', None, 12]), ['СЗоВ'])
        sql, params = cursor.calls[0]
        self.assertIn('no_direct_articles', sql)
        self.assertIn('ANY(%s)', sql)
        self.assertEqual(params, ([3, 12],))

    def test_nothing_asked_for_no_sections(self):
        cursor = _Cursor()
        self.assertEqual(wiki_edit.subsections_only_names(cursor, []), [])
        self.assertEqual(cursor.calls, [])

    def test_fallback_section_is_never_a_closed_branch(self):
        """Статья без раздела не должна получать отказ за выбор, которого не делала."""
        cursor = _Cursor(one=None)
        wiki_edit.default_section_id(cursor)
        self.assertIn('NOT s.no_direct_articles', cursor.calls[0][0])

    def test_structure_answer_carries_the_flag(self):
        cursor = _Cursor(rows=[tuple(range(18)) + (True,)])
        rows = structure.list_sections(cursor)
        self.assertIs(rows[0]['no_direct_articles'], True)
        # Последним: прежние ключи не сдвигаются.
        self.assertEqual(rows[0]['rules_count'], 17)
        self.assertIn('s.no_direct_articles', cursor.calls[0][0])

    def test_created_section_gets_the_flag_only_as_a_branch(self):
        for department_id, expected in ((None, False), (367, True)):
            with self.subTest(department_id=department_id):
                cursor = _Cursor(one=(77,))
                structure.create_section(
                    cursor, space_id=11, parent_section_id=None, name='ОП', slug='op',
                    description=None, icon=None, visibility_scope='restricted',
                    owner_user_id=None, created_by=1, department_id=department_id,
                    no_direct_articles=True)
                self.assertIs(cursor.calls[0][1]['subsections_only'], expected)

    def test_column_is_added_idempotently_with_a_default(self):
        statements = ' '.join(' '.join(s.split()) for s in wiki_schema._ORG_STATEMENTS)
        self.assertIn('ALTER TABLE wiki_sections ADD COLUMN IF NOT EXISTS '
                      'no_direct_articles BOOLEAN NOT NULL DEFAULT FALSE', statements)


# ─────────────────────────────────────────────────────────────────────────────
# Остальные двери, кладущие статью в раздел
# ─────────────────────────────────────────────────────────────────────────────

class OtherDoorsGuardTest(unittest.TestCase):
    """Перенос из старой вики, импорт из Яндекс Про и статья из ответа на вопрос
    оператора спрашивают тот же помощник, что и создание, — до первой записи."""

    def _between(self, text, start, end):
        head = text.index(start)
        return text[head:text.index(end, head)]

    def test_migration_and_yandex_import(self):
        for module, writer in (('routes_migration.py', 'wiki_edit.create_article('),
                               ('routes_yandex_pro.py', 'yandex_sync.import_page(')):
            with self.subTest(module=module):
                text = _source('wiki', module)
                self.assertIn("subsections_only = helpers['subsections_only']", text)
                gate = self._between(text, "section_forbidden(denied, 'создавать статьи в')",
                                     writer)
                self.assertIn('subsections_only(cursor, targets)', gate)

    def test_operator_question_answer(self):
        text = _source('wiki', 'routes_questions.py')
        choices = self._between(text, 'def _section_choices', 'rows = cursor.fetchall()')
        self.assertIn('AND NOT s.no_direct_articles', choices)
        # Черновик (до вызова модели) и выпуск (до SAVEPOINT) — обе двери.
        self.assertEqual(text.count('subsections_only(cursor, [section_id])'), 2)
        publish = self._between(text, "title = _clean(data.get('title'))",
                                "cursor.execute('SAVEPOINT wiki_question_publish')")
        self.assertIn('subsections_only(cursor, [section_id])', publish)

    def test_refusal_names_one_section_or_several(self):
        text = _source('wiki', 'routes_edit.py')
        self.assertTrue(re.search(r'"WIKI_SECTION_SUBSECTIONS_ONLY"', text))
        self.assertIn('выберите его подраздел', text)
        self.assertIn('выберите их подразделы', text)


if __name__ == '__main__':   # pragma: no cover
    unittest.main()
