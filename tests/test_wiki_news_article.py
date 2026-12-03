# -*- coding: utf-8 -*-
"""«Новость → статья» (просьба владельца 03.12.2026).

Что закрепляется:
  * похожие статьи — по смыслу и не ниже порога помощника, близость статьи —
    лучшая из её кусков; без вектора — находки по словам и совет «новая»;
  * правка статьи по новости — своим промптом (новость дополняет статью, а не
    заменяет её), числа новости — законный источник;
  * новая статья — сборкой из текста и фото новости, с запасным названием;
  * двери: права на статью у кандидатов, отказ без «Поддержки ИИ», фото —
    только тому, кто вправе править новость, запись в журнал.

Ни базы, ни сети, ни настоящей модели: модель — заглушка, база — подмены.
"""

import unittest
from unittest import mock

from wiki.ai import authoring
from wiki.ai import news_article
from wiki.ai import revise
from wiki.ai.answer import STRICT_FLOOR


def stub(answer, seen=None):
    def generate_fn(system, user, **kwargs):
        if seen is not None:
            seen['system'] = system
            seen['user'] = user
        return answer, {'provider': 'test', 'model': 'stub', 'finish': 'STOP'}
    return generate_fn


def row(article_id, similarity=None, title='Статья', heading='', slug=None):
    return {'article_id': article_id, 'title': title, 'slug': slug or 's%d' % article_id,
            'heading_path': heading, 'similarity': similarity}


class PickSimilarTest(unittest.TestCase):
    def test_below_the_floor_is_not_offered(self):
        picked = news_article.pick_similar(
            [row(1, STRICT_FLOOR + 0.05), row(2, STRICT_FLOOR - 0.01)], degraded=False)
        self.assertEqual([item['article_id'] for item in picked], [1])

    def test_article_closeness_is_its_best_chunk_not_the_first(self):
        # Первым пришёл кусок, найденный по слову, — без близости. Соседний
        # кусок той же статьи близок по смыслу: статья обязана попасть в список.
        picked = news_article.pick_similar(
            [row(7, None, heading='Общее'), row(7, 0.81, heading='Штрафы')],
            degraded=False)
        self.assertEqual(len(picked), 1)
        self.assertAlmostEqual(picked[0]['similarity'], 0.81)
        self.assertEqual(picked[0]['heading_path'], 'Штрафы')

    def test_closest_first_and_at_most_three(self):
        rows = [row(1, 0.74), row(2, 0.9), row(3, 0.8), row(4, 0.77), row(5, 0.95)]
        picked = news_article.pick_similar(rows, degraded=False)
        self.assertEqual([item['article_id'] for item in picked], [5, 2, 3])

    def test_without_vector_lexical_order_is_kept(self):
        picked = news_article.pick_similar(
            [row(4), row(2), row(4), row(9), row(1)], degraded=True)
        self.assertEqual([item['article_id'] for item in picked], [4, 2, 9])
        self.assertIsNone(picked[0]['similarity'])

    def test_find_similar_survives_the_embedding_outage(self):
        found = {'rows': [row(3)], 'degraded': True}
        with mock.patch.object(news_article.ai_embed, 'embed_query',
                               side_effect=RuntimeError('нет ключа')), \
             mock.patch.object(news_article.ai_retrieve, 'search_hybrid',
                               return_value=found) as search:
            candidates, degraded = news_article.find_similar(
                object(), article_ids={3}, title='Штрафы', body_html='<p>С 1 декабря 500 ₸</p>')
        self.assertTrue(degraded)
        self.assertEqual([item['article_id'] for item in candidates], [3])
        self.assertIsNone(search.call_args.kwargs['query_vector'])
        self.assertIn('С 1 декабря 500', search.call_args.kwargs['query'])

    def test_empty_news_does_not_search(self):
        with mock.patch.object(news_article.ai_retrieve, 'search_hybrid') as search:
            self.assertEqual(news_article.find_similar(
                object(), article_ids={1}, title='', body_html='<p></p>'), ([], False))
        search.assert_not_called()


class SuggestTest(unittest.TestCase):
    def test_update_only_an_editable_close_article(self):
        candidates = [dict(row(1, 0.9), can_edit=False), dict(row(2, 0.8), can_edit=True)]
        self.assertEqual(news_article.suggest(candidates),
                         {'action': 'update', 'article_id': 2})

    def test_otherwise_a_new_article(self):
        self.assertEqual(news_article.suggest([dict(row(1, None), can_edit=True)]),
                         {'action': 'create'})
        self.assertEqual(news_article.suggest([]), {'action': 'create'})


ARTICLE = ('<h1>Штрафы</h1><p>За отмену заказа — 300 ₸.</p>'
           '<h1>Как оспорить</h1><p>Напишите в поддержку.</p>')
NEWS = '<p>Уважаемые коллеги! С 1 декабря штраф за отмену заказа — 500 ₸ вместо 300 ₸.</p>'


class UpdateFromNewsTest(unittest.TestCase):
    def test_news_prompt_and_both_sources(self):
        seen = {}
        result = revise.update_from_news(
            current_title='Штрафы', current_html=ARTICLE,
            news_title='Новый штраф с 1 декабря', news_html=NEWS,
            generate_fn=stub('\n'.join([
                'ИЗМЕНЕНИЯ:',
                '- штраф за отмену: 300 ₸ → 500 ₸ (с 1 декабря)',
                'СТАТЬЯ:',
                '<h1>Штрафы</h1><p>За отмену заказа — 500 ₸ (с 1 декабря).</p>'
                '<h1>Как оспорить</h1><p>Напишите в поддержку.</p>']), seen))
        self.assertEqual(seen['system'], revise.NEWS_PROMPT)
        self.assertIn('НОВОСТЬ «Новый штраф с 1 декабря»', seen['user'])
        self.assertIn('500 ₸ вместо 300 ₸', seen['user'])
        self.assertIn('500 ₸', result['content'])
        self.assertEqual(len(result['changes']), 1)
        # 500 и «1 декабря» пришли из новости — это не выдумка модели.
        self.assertFalse([w for w in result['warnings'] if 'Числа' in w], result['warnings'])

    def test_invented_number_is_still_caught(self):
        result = revise.update_from_news(
            current_title='Штрафы', current_html=ARTICLE,
            news_title='Новый штраф', news_html=NEWS,
            generate_fn=stub('\n'.join([
                'ИЗМЕНЕНИЯ:', '- штраф изменён',
                'СТАТЬЯ:',
                '<h1>Штрафы</h1><p>За отмену заказа — 700 ₸.</p>'
                '<h1>Как оспорить</h1><p>Напишите в поддержку.</p>'])))
        self.assertTrue(any('700' in w for w in result['warnings']), result['warnings'])

    def test_prompt_keeps_unrelated_text_and_drops_salutations(self):
        # Две вещи, ради которых у новости свой промпт, а не «новая версия
        # документа»: молчание новости — не повод удалять, обращение — не справка.
        self.assertIn('не устарело', revise.NEWS_PROMPT)
        self.assertIn('Уважаемые коллеги', revise.NEWS_PROMPT)
        self.assertNotEqual(revise.NEWS_PROMPT, revise.UPDATE_PROMPT)


class DraftCreateTest(unittest.TestCase):
    URL = '/api/wiki/file/0b7c2a8e-3f1d-4c55-9a51-2d3e4f5a6b7c'

    def test_title_instruction_and_photos_reach_the_model(self):
        seen = {}
        result = news_article.draft_create(
            title='Новый штраф с 1 декабря', body_html=NEWS, image_urls=[self.URL],
            generate_fn=stub('НАЗВАНИЕ: Штрафы за отмену заказа\nКРАТКО: Сколько и с какого '
                             'числа\nСТАТЬЯ:\n<h1>Размер</h1><p>500 ₸ с 1 декабря.</p>'
                             '<p>[[КАРТИНКА-1]]</p>', seen))
        self.assertIn('Новость «Новый штраф с 1 декабря»', seen['user'])
        self.assertIn(news_article.CREATE_INSTRUCTION, seen['user'])
        self.assertIn('[[КАРТИНКА-1]]', seen['user'])
        self.assertEqual(result['title'], 'Штрафы за отмену заказа')
        self.assertIn(self.URL, result['content'])

    def test_news_title_when_the_model_gives_none(self):
        result = news_article.draft_create(
            title='  Новый   штраф ', body_html=NEWS,
            generate_fn=stub('<h1>Размер</h1><p>500 ₸ с 1 декабря.</p>'))
        self.assertEqual(result['title'], 'Новый штраф')

    def test_instruction_fits_the_ceiling(self):
        self.assertLessEqual(len(news_article.CREATE_INSTRUCTION), authoring.MAX_INSTRUCTION)


# ─────────────────────────────────────────────────────────────────────────────
# Двери
# ─────────────────────────────────────────────────────────────────────────────

class _Blob:
    def __init__(self, store, bucket, path):
        self.store, self.key = store, (bucket, path)

    def download_as_bytes(self):
        self.store['downloads'].append(self.key)
        return b'bytes-of-' + self.key[1].encode()


class _Bucket:
    def __init__(self, store, name):
        self.store, self.name = store, name

    def blob(self, path):
        return _Blob(self.store, self.name, path)


class _Client:
    def __init__(self, store):
        self.store = store

    def bucket(self, name):
        return _Bucket(self.store, name)


class RoutesTest(unittest.TestCase):
    CTX = {'user_id': 5, 'otp_role': 'sv', 'department_id': 3,
           'headed_department_ids': [], 'subjects': [], 'capabilities': {'can_create': True}}

    def _app(self, store, *, gcs=None):
        from flask import Blueprint, Flask
        from wiki import routes_news_article

        bp = Blueprint('wiki_news_article_test', __name__)
        ctx = dict(self.CTX)

        def wiki_route(rule, methods=('GET',), capability=None):
            store.setdefault('capabilities', {})[rule] = capability

            def decorator(handler):
                def view(**kwargs):
                    return handler(cursor=object(), ctx=ctx, **kwargs)
                bp.add_url_rule(rule, handler.__name__, view, methods=list(methods))
                return handler
            return decorator

        helpers = {'perimeter': lambda cursor, ctx: ([], {1, 2}, {1, 2})}
        routes_news_article.register(
            bp, wiki_route, db=None, log_ip=lambda: '127.0.0.1', edit_helpers=helpers,
            gcs=gcs if gcs is not None else {'client': lambda: _Client(store),
                                             'bucket_name': lambda: 'wiki-bucket'})
        app = Flask(__name__)
        app.register_blueprint(bp)
        return app, routes_news_article

    def _logged(self, store):
        return lambda cursor, **kwargs: store.setdefault('log', []).append(kwargs)

    def test_both_doors_need_can_create(self):
        store = {}
        self._app(store)
        self.assertEqual(store['capabilities'], {'/articles/from-news/targets': 'can_create',
                                                 '/articles/from-news/draft': 'can_create'})

    def test_targets_mark_editable_articles_and_suggest(self):
        store = {}
        app, module = self._app(store)
        candidates = [dict(row(1, 0.9, title='Штрафы')), dict(row(2, 0.8, title='Тарифы'))]
        articles = {1: {'id': 1}, 2: {'id': 2}}
        with mock.patch.object(module, 'effective_space', return_value=4), \
             mock.patch.object(module.wiki_perimeter, 'assistant_perimeter',
                               return_value={'article_ids': frozenset({1, 2})}) as scope, \
             mock.patch.object(module.ai_news_article, 'find_similar',
                               return_value=(candidates, False)), \
             mock.patch.object(module.wiki_articles, 'get_article',
                               side_effect=lambda cursor, article_id: articles[article_id]), \
             mock.patch.object(module.wiki_articles, 'effective_permissions',
                               side_effect=lambda cursor, ctx, article, *a: {
                                   'can_edit': article['id'] == 2}), \
             mock.patch.object(module.ai_similar, 'attach_sections',
                               side_effect=lambda cursor, items: items):
            response = app.test_client().post('/articles/from-news/targets', json={
                'title': 'Новый штраф', 'body': NEWS, 'space_id': 4})
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual([c['can_edit'] for c in data['candidates']], [False, True])
        self.assertEqual(data['suggested'], {'action': 'update', 'article_id': 2})
        self.assertEqual(data['space_id'], 4)
        self.assertEqual(scope.call_args.args[2], 4)

    def test_targets_refuse_an_empty_news(self):
        app, _module = self._app({})
        response = app.test_client().post('/articles/from-news/targets',
                                          json={'title': ' ', 'body': '<p></p>'})
        self.assertEqual(response.status_code, 400)

    def test_draft_needs_ai_support(self):
        app, _module = self._app({})
        response = app.test_client().post('/articles/from-news/draft', json={
            'mode': 'create', 'news_title': 'Штраф', 'news_body': NEWS, 'ai_support': False})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()['code'], 'WIKI_AI_DISABLED')

    def test_draft_refuses_an_unknown_mode(self):
        app, _module = self._app({})
        response = app.test_client().post('/articles/from-news/draft', json={
            'mode': 'publish', 'news_title': 'Штраф', 'news_body': NEWS})
        self.assertEqual(response.status_code, 400)

    def test_update_draft_is_logged_and_saves_nothing(self):
        store = {}
        app, module = self._app(store)
        answer = ('ИЗМЕНЕНИЯ:\n- штраф: 300 ₸ → 500 ₸\nСТАТЬЯ:\n'
                  '<h1>Штрафы</h1><p>За отмену заказа — 500 ₸.</p>'
                  '<h1>Как оспорить</h1><p>Напишите в поддержку.</p>')
        with mock.patch.object(module.ai_providers, 'generate_article', stub(answer)), \
             mock.patch.object(module, 'log_space', return_value=4), \
             mock.patch.object(module.queries, 'log_action', side_effect=self._logged(store)):
            response = app.test_client().post('/articles/from-news/draft', json={
                'mode': 'update', 'article_id': 11, 'title': 'Штрафы', 'content': ARTICLE,
                'news_id': 77, 'news_title': 'Новый штраф', 'news_body': NEWS})
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertIn('500 ₸', data['content'])
        self.assertEqual(data['changes'], ['штраф: 300 ₸ → 500 ₸'])
        [entry] = store['log']
        self.assertEqual(entry['action'], 'article.ai_news')
        self.assertEqual(entry['entity_id'], 11)
        self.assertEqual(entry['space_id'], 4)
        self.assertEqual(entry['details']['mode'], 'update')
        self.assertEqual(entry['details']['news_id'], 77)

    def test_update_of_an_empty_article_is_refused(self):
        app, _module = self._app({})
        response = app.test_client().post('/articles/from-news/draft', json={
            'mode': 'update', 'content': ' ', 'news_title': 'Штраф', 'news_body': NEWS})
        self.assertEqual(response.status_code, 400)

    def test_model_outage_is_503(self):
        from wiki.ai import providers
        app, module = self._app({})
        with mock.patch.object(module.ai_providers, 'generate_article',
                               side_effect=providers.ProviderError('лежит')):
            response = app.test_client().post('/articles/from-news/draft', json={
                'mode': 'update', 'content': ARTICLE, 'news_title': 'Штраф',
                'news_body': NEWS})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()['code'], 'WIKI_AI_UNAVAILABLE')

    def _create(self, store, *, author_id, boundary_free=False, gcs=None):
        app, module = self._app(store, gcs=gcs)
        stored = store.setdefault('stored', [])

        def store_file(cursor, gcs, *, data, filename, content_type, uploaded_by,
                       article_id=None):
            stored.append((data, content_type, uploaded_by, article_id))
            return 'f%d' % len(stored), '/api/wiki/file/0b7c2a8e-3f1d-4c55-9a51-2d3e4f5a6b7%d' % len(stored)

        photos = [{'id': 1, 'bucket': 'news-bucket', 'blob_path': 'a.webp',
                   'content_type': 'image/webp'},
                  {'id': 2, 'bucket': 'news-bucket', 'blob_path': 'b.webp',
                   'content_type': 'image/webp'}]
        answer = 'НАЗВАНИЕ: Штрафы\nСТАТЬЯ:\n<h1>Размер</h1><p>500 ₸.</p>'
        with mock.patch.object(module.ai_providers, 'generate_article', stub(answer)), \
             mock.patch.object(module, 'log_space', return_value=None), \
             mock.patch.object(module.queries, 'log_action', side_effect=self._logged(store)), \
             mock.patch.object(module.news_schema, 'photos_ready', return_value=True), \
             mock.patch.object(module.news_queries, 'get_post',
                               return_value={'id': 77, 'author_id': author_id}), \
             mock.patch.object(module.news_queries, 'is_wiki_admin',
                               return_value=boundary_free), \
             mock.patch.object(module.news_queries, 'post_photos', return_value=photos), \
             mock.patch.object(module.wiki_storage, 'store_file', side_effect=store_file):
            response = app.test_client().post('/articles/from-news/draft', json={
                'mode': 'create', 'news_id': 77, 'news_title': 'Новый штраф',
                'news_body': NEWS})
        return response

    def test_author_gets_the_photos_loose_in_the_wiki(self):
        store = {'downloads': []}
        response = self._create(store, author_id=5)
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data['photos'], 2)
        self.assertEqual(store['downloads'], [('news-bucket', 'a.webp'),
                                              ('news-bucket', 'b.webp')])
        # «Ничьи»: к статье их привяжет сохранение, как картинку из редактора.
        self.assertEqual({entry[3] for entry in store['stored']}, {None})
        self.assertIn('/api/wiki/file/', data['content'])
        self.assertEqual(data['title'], 'Штрафы')
        [entry] = store['log']
        self.assertEqual(entry['details']['mode'], 'create')
        self.assertIsNone(entry['entity_id'])

    def test_foreign_news_photos_are_not_copied(self):
        store = {'downloads': []}
        response = self._create(store, author_id=99)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()['photos'], 0)
        self.assertEqual(store['downloads'], [])

    def test_without_department_boundary_photos_are_copied(self):
        store = {'downloads': []}
        response = self._create(store, author_id=99, boundary_free=True)
        self.assertEqual(response.get_json()['photos'], 2)

    def test_without_wiki_bucket_photos_are_reported_skipped(self):
        store = {'downloads': []}
        response = self._create(store, author_id=5,
                                gcs={'client': lambda: _Client(store),
                                     'bucket_name': lambda: None})
        data = response.get_json()
        self.assertEqual(data['photos'], 0)
        self.assertTrue(any('Фото новости в статью не перенеслись' in w for w in data['warnings']), data['warnings'])


class WiringTest(unittest.TestCase):
    def test_registered_after_routes_news_with_edit_helpers(self):
        with open('wiki/routes.py', encoding='utf-8') as handle:
            code = handle.read()
        news = code.index('routes_news.register(')
        here = code.index('routes_news_article.register(bp, wiki_route, db, _ip, edit_helpers,')
        self.assertLess(code.index('edit_helpers = routes_edit.register('), here)
        self.assertLess(news, here)


if __name__ == '__main__':
    unittest.main()
