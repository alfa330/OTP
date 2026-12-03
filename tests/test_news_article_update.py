# -*- coding: utf-8 -*-
"""«Разослать новостью» после ПРАВКИ статьи — новость о том, что изменилось.

Просьба владельца 03.12.2026: «при редактировании статьи его можно разослать
как новость, после публикации статьи выходит окно новости, именно там должна
быть обновленная информация, а не сама статья».

Три слоя, как у соседнего test_news_timers_and_articles.py:
  * правило — чистой функцией news/article_update.py;
  * дверь /articles/<id>/news-draft — на Flask с подменёнными базой и бакетом;
  * проводка редактора и витрины — чтением исходников.
"""

import os
import re
import unittest
from unittest import mock

from news import article_update
from wiki import edit as wiki_edit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding='utf-8') as handle:
        return handle.read()


def _jsx_code_only(source):
    return re.sub(r'/\*[\s\S]*?\*/', '', source)


def _draft(before, after, title='Тарифы Алматы'):
    return article_update.changes_draft({'title': title, 'content': before},
                                        {'title': title, 'content': after})


FILE_OLD = '/api/wiki/file/0a1b2c3d-1111-2222-3333-444455556666'
FILE_NEW = '/api/wiki/file/0a1b2c3d-1111-2222-3333-444455557777'

BEFORE = (
    '<h1>Тарифы Алматы</h1>'
    '<p>Вводный абзац про тарифы.</p>'
    '<h2>Комиссии</h2>'
    '<p>Комиссия парка <strong>3%</strong> за каждый заказ.</p>'
    '<p>Бонус 3 000 ₸ за 20 смен в неделю.</p>'
    '<ol><li><p>Первый шаг</p></li><li><p>Второй шаг</p></li><li><p>Третий шаг</p></li></ol>'
    '<h2>Ставки</h2>'
    '<table><tbody><tr><th><p>Город</p></th><th>Ставка</th><th>Мин.</th></tr>'
    '<tr><td><p>Алматы</p></td><td rowspan="2">3%</td><td>100</td></tr>'
    '<tr><td><p>Астана</p></td><td>2%</td><td>90</td></tr></tbody></table>'
    '<h2>Старая акция</h2><p>Акция до 1 декабря.</p>'
    '<p>Конец.</p>'
    '<p><img src="' + FILE_OLD + '"></p>'
)

AFTER = (
    '<h1>Тарифы Алматы</h1>'
    '<p>Вводный абзац про тарифы.</p>'
    '<h2>Комиссии</h2>'
    '<p>Комиссия парка <strong>4%</strong> за каждый заказ.</p>'
    '<p>Бонус 5 000 ₸ за 20 смен в неделю.</p>'
    '<p>Новое правило: штраф за отмену 500 ₸.</p>'
    '<ol><li><p>Первый шаг</p></li><li><p>Второй шаг изменён</p></li><li><p>Третий шаг</p></li></ol>'
    '<h2>Ставки</h2>'
    '<table><tbody><tr><th><p>Город</p></th><th>Ставка</th><th>Мин.</th></tr>'
    '<tr><td><p>Алматы</p></td><td rowspan="2">4%</td><td>100</td></tr>'
    '<tr><td><p>Астана</p></td><td>2%</td><td>90</td></tr>'
    '<tr><td><p>Шымкент</p></td><td>3%</td><td>80</td></tr></tbody></table>'
    '<p>Конец.</p>'
    '<p><img src="' + FILE_OLD + '"></p><p><img src="' + FILE_NEW + '"></p>'
)


class ChangesDraftTests(unittest.TestCase):
    """Что попадает в новость о правке и как это выглядит."""

    def setUp(self):
        self.draft = _draft(BEFORE, AFTER)
        self.body = self.draft['body']

    def test_title_says_it_is_an_update(self):
        self.assertEqual(self.draft['title'], 'Обновление: Тарифы Алматы')
        long = article_update.changes_draft({'content': ''}, {'title': 'Я' * 400,
                                                              'content': '<p>x</p>'})
        self.assertLessEqual(len(long['title']), article_update.TITLE_MAX)
        self.assertTrue(long['title'].endswith('…'))

    def test_changed_words_were_and_now_side_by_side(self):
        # Было — зачёркнуто, стало — выделено, прямо в абзаце и в его оформлении.
        self.assertIn('Комиссия парка <strong><s>3%</s> <mark>4%</mark></strong> за каждый заказ.',
                      self.body)
        # Число с разрядами — одно слово: не «~~3~~ 5 000».
        self.assertIn('Бонус <s>3 000</s> <mark>5 000</mark> ₸', self.body)

    def test_unchanged_text_stays_out(self):
        for kept in ('Вводный абзац', 'Конец.', 'Астана', 'Первый шаг', 'Третий шаг'):
            self.assertNotIn(kept, self.body)

    def test_new_paragraph_is_highlighted_whole_and_removed_is_struck(self):
        # Рядом с правками новый абзац без выделения читался бы прежним
        # текстом, который просто стоит рядом (снимок стенда 03.12).
        self.assertIn('<p><mark>Новое правило: штраф за отмену 500 ₸.</mark></p>', self.body)
        self.assertIn('<p><s>Акция до 1 декабря.</s></p>', self.body)
        self.assertIn('<h3><s>Старая акция</s></h3>', self.body)

    def test_change_stands_under_its_section(self):
        # Путь раздела — над изменением; заголовок, повторяющий название
        # статьи, в путь не идёт: оно уже в заголовке новости.
        self.assertTrue(self.body.startswith('<h3>Комиссии</h3>'), self.body)
        self.assertEqual(self.body.count('<h3>Комиссии</h3>'), 1)
        self.assertNotIn('Тарифы Алматы', self.body)

    def test_numbered_item_keeps_its_number(self):
        self.assertIn('<ol start="2"><li><p>Второй шаг <mark>изменён</mark></p></li></ol>',
                      self.body)

    def test_table_rows_come_under_the_header_only_changed_and_new(self):
        table = self.body[self.body.index('<table>'):self.body.index('</table>')]
        self.assertIn('<th><p>Город</p></th><th>Ставка</th><th>Мин.</th>', table)
        self.assertIn('<td><s>3%</s> <mark>4%</mark></td>', table)
        self.assertIn('<td><p><mark>Шымкент</mark></p></td><td><mark>3%</mark></td>'
                      '<td><mark>80</mark></td>', table)
        self.assertNotIn('Астана', table)
        # Растянутая вниз ячейка в выдержке повисла бы над пустотой.
        self.assertNotIn('rowspan', table)
        # Новая строка таблицы — под таблицей, а не после убранного раздела.
        self.assertLess(self.body.index('Шымкент'), self.body.index('Старая акция'))

    def test_only_new_pictures_go_to_the_carousel(self):
        self.assertEqual(self.draft['images'], [FILE_NEW])
        self.assertNotIn('<img', self.body)

    def test_markup_stays_inside_the_news_vocabulary(self):
        draft = _draft('<p>Старый текст про условия</p>',
                       '<p>Старый текст про новые условия<script>alert(1)</script></p>'
                       '<div data-wiki-block="note" style="color:red">Плашка</div>')
        for gone in ('<script', 'alert', 'data-wiki', 'style=', '<div'):
            self.assertNotIn(gone, draft['body'])
        self.assertIn('<mark>новые</mark>', draft['body'])
        self.assertIn('Плашка', draft['body'])

    def test_marks_never_cross_tags(self):
        draft = _draft('<p>Звоните <strong>до 18:00</strong> по будням и праздникам '
                       'кроме воскресенья</p>',
                       '<p>Звоните <strong>до 20:00</strong> по будням и праздникам '
                       'кроме субботы</p>')
        body = draft['body']
        self.assertEqual(body, '<p>Звоните <strong>до <s>18:00</s> <mark>20:00</mark></strong> '
                               'по будням и праздникам кроме <s>воскресенья</s> '
                               '<mark>субботы</mark></p>')
        # Каждый открытый <mark> закрыт до ближайшего тега.
        for inside in re.findall(r'<mark>(.*?)</mark>', body):
            self.assertNotIn('<', inside)

    def test_paragraph_rewritten_beyond_recognition_is_removed_and_new(self):
        """Ниже порога похожести пословная разметка нарисовала бы мешанину из
        зачёркнутого и выделенного — тогда прежний абзац зачёркнут целиком, а
        новый выделен целиком."""
        draft = _draft('<p>Звоните <strong>до 18:00</strong> по будням</p>',
                       '<p>Звоните <strong>до 20:00 ежедневно</strong> и в выходные</p>')
        self.assertEqual(draft['body'], '<p><s>Звоните до 18:00 по будням</s></p>'
                                        '<p><mark>Звоните </mark><strong><mark>до 20:00 '
                                        'ежедневно</mark></strong><mark> и в выходные</mark></p>')

    def test_new_block_highlight_is_solid_and_stays_inside_tags(self):
        """Выделение нового абзаца идёт сплошной полосой: пробел у жирного
        слова — внутри выделения, а не дырой между двумя жёлтыми кусками."""
        draft = _draft('<p>Раз</p>', '<p>Раз</p><p>Штраф за <strong>отмену</strong> '
                                     'заказа — 500 ₸.</p>')
        self.assertEqual(draft['body'], '<p><mark>Штраф за </mark><strong><mark>отмену'
                                        '</mark></strong><mark> заказа — 500 ₸.</mark></p>')
        nested = _draft('<p>Раз</p>', '<p>Раз</p><ul><li><p>Пункт</p><ul><li><p>Вложенный'
                                      '</p></li></ul></li></ul>')['body']
        self.assertEqual(nested, '<ul><li><p><mark>Пункт</mark></p><ul><li><p><mark>Вложенный'
                                 '</mark></p></li></ul></li></ul>')

    def test_new_section_is_highlighted_by_its_heading_only(self):
        """Раздел, новый целиком, выделен заголовком: жёлтый на всём его тексте
        был бы шумом, новизну уже сказал заголовок. Подраздел нового раздела
        тоже идёт без выделения — его родитель в пути выделен."""
        draft = _draft('<h2>Тарифы</h2><p>Комиссия 3%</p>',
                       '<h2>Тарифы</h2><p>Комиссия 3%</p><h2>Зимняя акция</h2>'
                       '<p>До 31 января скидка.</p><h3>Условия</h3><p>Только новым.</p>')
        self.assertEqual(draft['body'], '<h3><mark>Зимняя акция</mark></h3>'
                                        '<p>До 31 января скидка.</p>'
                                        '<h3><mark>Зимняя акция</mark> › Условия</h3>'
                                        '<p>Только новым.</p>')
        # Новый подраздел в прежнем разделе — так же: выделен его заголовок.
        sub = _draft('<h2>Тарифы</h2><p>Комиссия 3%</p>',
                     '<h2>Тарифы</h2><p>Комиссия 3%</p><h3>Ночь</h3><p>Ночной тариф 600.</p>')
        self.assertEqual(sub['body'], '<h3>Тарифы › <mark>Ночь</mark></h3>'
                                      '<p>Ночной тариф 600.</p>')

    def test_heading_cut_into_old_text_is_not_a_new_section(self):
        """Новый заголовок посреди прежнего текста: раздел под ним не новый
        целиком, и новый абзац в нём выделен, как в любом прежнем."""
        draft = _draft('<h2>Тарифы</h2><p>Комиссия 3%</p><p>Бонус 100</p>',
                       '<h2>Тарифы</h2><p>Комиссия 3%</p><h2>Бонусы</h2><p>Бонус 100</p>'
                       '<p>Новый бонус 200</p>')
        self.assertEqual(draft['body'], '<h3><mark>Бонусы</mark></h3>'
                                        '<p><mark>Новый бонус 200</mark></p>')

    def test_punctuation_stays_out_of_the_redline(self):
        # Точка за числом — не часть числа: «от ~~4,7~~ 4,8.», а не «~~4,7.~~ 4,8.».
        draft = _draft('<p>Рейтинг — от 4,7.</p>', '<p>Рейтинг — от 4,8.</p>')
        self.assertEqual(draft['body'], '<p>Рейтинг — от <s>4,7</s> <mark>4,8</mark>.</p>')
        # Зачёркнутое — с прежними пробелами: без « ,» перед запятой.
        cut = _draft('<p>Акция действует до 1 декабря, первые две недели, без комиссии.</p>',
                     '<p>Акция действует без комиссии.</p>')
        self.assertEqual(cut['body'], '<p>Акция действует <s>до 1 декабря, первые две '
                                      'недели,</s> без комиссии.</p>')

    def test_formatting_only_is_not_news(self):
        draft = _draft('<p>Комиссия 3% за заказ</p><hr>',
                       '<blockquote><p>Комиссия <strong>3%</strong> за заказ</p></blockquote>')
        self.assertFalse(draft['changed'])
        self.assertEqual(draft['body'], '')

    def test_rewritten_article_is_not_an_edit(self):
        draft = _draft('<p>Один</p><p>Два</p><p>Три</p><p>Четыре</p>',
                       '<p>Совсем другой текст</p><p>Ещё другой</p><p>И третий</p>')
        self.assertTrue(draft['rewritten'])
        # Пустая заготовка, ставшая статьёй, — тоже новый текст.
        self.assertTrue(_draft('', '<p>Новый текст</p>')['rewritten'])
        # Дописанная в конец глава — правка: всё прежнее на месте.
        grown = _draft('<p>Раз</p>', '<p>Раз</p>' + ''.join(
            '<p>Новый абзац %d</p>' % number for number in range(20)))
        self.assertFalse(grown['rewritten'])
        self.assertNotIn('Раз', grown['body'])
        self.assertEqual(grown['stats'], {'added': 20, 'changed': 0, 'removed': 0})

    def test_renamed_section_is_one_heading(self):
        draft = _draft('<h2>Старое имя</h2><p>Абзац остаётся на месте</p><p>Абзац уходит</p>',
                       '<h2>Новое имя раздела</h2><p>Абзац остаётся на месте</p>')
        self.assertEqual(draft['body'], '<h3><s>Старое</s> <mark>Новое</mark> имя '
                                        '<mark>раздела</mark></h3><p><s>Абзац уходит</s></p>')

    def test_removed_subsection_shows_struck_in_the_path(self):
        draft = _draft('<h2>Тарифы</h2><p>Общие слова</p><h3>Ночь</h3><p>Ночной тариф 500 за км</p>',
                       '<h2>Тарифы</h2><p>Общие слова</p><p>Ночной тариф 600 за км</p>')
        self.assertIn('<h3>Тарифы › <s>Ночь</s></h3>', draft['body'])
        self.assertIn('<p>Ночной тариф <s>500</s> <mark>600</mark> за км</p>', draft['body'])

    def test_new_trainer_only(self):
        trainer = '<div data-wiki-trainer="%s"><span>Открыть</span></div>'
        kept = _draft('<p>x</p>' + trainer % 'order-app', '<p>x y</p>' + trainer % 'order-app')
        self.assertIsNone(kept['trainer_key'])
        added = _draft('<p>x</p>' + trainer % 'order-app',
                       '<p>x</p>' + trainer % 'order-app' + trainer % 'photo-check')
        self.assertEqual(added['trainer_key'], 'photo-check')
        self.assertTrue(added['changed'])

    def test_new_video_is_a_line_and_its_cover(self):
        draft = _draft('<p>Текст</p>', '<p>Текст</p><video src="/api/wiki/file/v1" '
                                       'poster="%s" data-duration="83"></video>' % FILE_NEW)
        self.assertEqual(draft['body'],
                         '<p><mark>▶ Ролик · 1:23 — смотрите в статье вики</mark></p>')
        self.assertEqual(draft['images'], [FILE_NEW])

    def test_big_article_is_fast(self):
        import time
        section = ''.join('<p>Абзац %d с текстом про условия акции и тарифы.</p>' % p
                          for p in range(20))
        big = ''.join('<h2>Раздел %d</h2>%s' % (s, section) for s in range(60))
        edited = big.replace('Абзац 3 с текстом', 'Абзац 3 с другим текстом', 1)
        started = time.monotonic()
        draft = _draft(big, edited)
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertEqual(draft['stats'], {'added': 0, 'changed': 1, 'removed': 0})
        self.assertTrue(draft['body'].startswith('<h3>Раздел 0</h3>'))


# ─────────────────────────────────────────────────────────────────────────────
# Дверь /articles/<id>/news-draft
# ─────────────────────────────────────────────────────────────────────────────

class _Blob:
    def __init__(self, path):
        self.path = path

    def download_as_bytes(self):
        return ('bytes-of-' + self.path).encode()


class _Client:
    def bucket(self, _name):
        return self

    def blob(self, path):
        return _Blob(path)


class ChangesDoorTests(unittest.TestCase):
    ARTICLE = 10

    def _call(self, *, since=None, version=None, can_edit=True, after=AFTER):
        from flask import Blueprint, Flask

        from wiki import routes_news

        store = {'inserted': [], 'versions': []}
        article = {'id': self.ARTICLE, 'title': 'Тарифы Алматы', 'content': after,
                   'status': 'published'}
        bp = Blueprint('wiki_news_update_test', __name__)

        def wiki_route(rule, methods=('GET',)):
            def decorator(handler):
                def view(**kwargs):
                    return handler(cursor=object(), ctx={'user_id': 5}, **kwargs)
                bp.add_url_rule(rule, handler.__name__, view, methods=list(methods))
                return handler
            return decorator

        routes_news.register(bp, wiki_route, db=None, log_ip=lambda: None,
                             gcs={'client': _Client,
                                  'news_bucket_name': lambda: 'news-bucket'})
        app = Flask(__name__)
        app.register_blueprint(bp)

        def get_version(cursor, article_id, version_id):
            store['versions'].append((article_id, version_id))
            return version

        def insert(cursor, *, prepared, bucket, blob_path, uploaded_by):
            store['inserted'].append(prepared['data'])
            return {'id': 'p%d' % len(store['inserted'])}

        patches = [
            mock.patch.object(routes_news.wiki_perimeter, 'read_perimeter',
                              return_value=({'s'}, {1}, {self.ARTICLE})),
            mock.patch.object(routes_news.wiki_articles, 'get_article', return_value=article),
            mock.patch.object(routes_news.wiki_articles, 'effective_permissions',
                              return_value={'can_read': True, 'can_edit': can_edit}),
            mock.patch.object(routes_news.wiki_articles, 'files_for_display',
                              side_effect=lambda cursor, ids: [
                                  {'id': i, 'article_id': self.ARTICLE, 'bucket': 'w',
                                   'blob_path': i, 'content_type': 'image/webp'}
                                  for i in ids]),
            mock.patch.object(routes_news.wiki_edit, 'get_version', side_effect=get_version),
            mock.patch.object(routes_news.news_schema, 'schema_is_ready', return_value=True),
            mock.patch.object(routes_news.news_schema, 'photos_ready', return_value=True),
            mock.patch.object(routes_news.news_queries, 'load_viewer_context',
                              return_value={'otp_role': 'sv'}),
            mock.patch.object(routes_news.news_queries, 'is_wiki_admin', return_value=False),
            mock.patch.object(routes_news.news_queries, 'count_loose_photos', return_value=0),
            mock.patch.object(routes_news.news_queries, 'insert_loose_photo', side_effect=insert),
            mock.patch.object(routes_news.news_photos, 'prepare',
                              side_effect=lambda data, **k: {'data': data}),
            mock.patch.object(routes_news.news_photos, 'upload',
                              side_effect=lambda gcs, prepared: ('news-bucket', 'x.webp')),
            mock.patch.object(routes_news.news_photos, 'sign_urls',
                              side_effect=lambda gcs, rows: rows),
        ]
        for patch in patches:
            patch.start()
        try:
            client = app.test_client()
            url = '/articles/%d/news-draft' % self.ARTICLE
            response = (client.post(url, json={'since_version': since}) if since is not None
                        else client.post(url))
        finally:
            for patch in patches:
                patch.stop()
        return response, store

    PUBLISHED = {'id': 77, 'title': 'Тарифы Алматы', 'content': BEFORE, 'status': 'published'}

    def test_edit_of_a_published_article_sends_only_the_changes(self):
        response, store = self._call(since=77, version=self.PUBLISHED)
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data['mode'], 'changes')
        self.assertIsNone(data['reason'])
        self.assertEqual(data['title'], 'Обновление: Тарифы Алматы')
        self.assertIn('<mark>4%</mark>', data['body'])
        self.assertNotIn('Вводный абзац', data['body'])
        # Сравнивали с ТОЙ редакцией, что прислал редактор, и в ЭТОЙ статье.
        self.assertEqual(store['versions'], [(self.ARTICLE, 77)])
        # В карусель переехала только новая картинка.
        self.assertEqual(len(data['photos']), 1)
        self.assertEqual(store['inserted'],
                         [('bytes-of-' + FILE_NEW.rsplit('/', 1)[1]).encode()])
        self.assertEqual(data['skipped_photos'], 0)

    def test_without_since_version_the_article_goes_whole(self):
        response, store = self._call()
        data = response.get_json()
        self.assertEqual((data['mode'], data['reason']), ('article', None))
        self.assertIn('Вводный абзац', data['body'])
        self.assertEqual(store['versions'], [])
        self.assertEqual(len(store['inserted']), 2)

    def test_reader_without_edit_right_gets_no_old_revision(self):
        """Прошлые редакции хранят убранное: тому, кто статью только читает
        (гость в их числе), сравнение не положено — как и «История»."""
        response, store = self._call(since=77, version=self.PUBLISHED, can_edit=False)
        data = response.get_json()
        self.assertEqual((data['mode'], data['reason']), ('article', 'no_baseline'))
        self.assertEqual(store['versions'], [])
        self.assertNotIn('<s>', data['body'])

    def test_first_publication_goes_whole(self):
        draft = dict(self.PUBLISHED, status='draft')
        data = self._call(since=77, version=draft)[0].get_json()
        self.assertEqual((data['mode'], data['reason']), ('article', 'first_publication'))

    def test_unknown_revision_goes_whole(self):
        data = self._call(since=77, version=None)[0].get_json()
        self.assertEqual((data['mode'], data['reason']), ('article', 'no_baseline'))

    def test_nothing_changed_goes_whole_and_says_so(self):
        same = dict(self.PUBLISHED, content=AFTER)
        data = self._call(since=77, version=same)[0].get_json()
        self.assertEqual((data['mode'], data['reason']), ('article', 'unchanged'))
        self.assertEqual(data['title'], 'Тарифы Алматы')

    def test_rewritten_goes_whole_and_says_so(self):
        old = dict(self.PUBLISHED, content='<p>Один</p><p>Два</p><p>Три</p><p>Четыре</p>')
        data = self._call(since=77, version=old,
                          after='<p>Совсем другой текст</p><p>Ещё другой</p>')[0].get_json()
        self.assertEqual((data['mode'], data['reason']), ('article', 'rewritten'))

    def test_garbage_since_version_is_ignored(self):
        for raw in ('abc', -3, 0, None, [1]):
            data = self._call(since=raw if raw is not None else '', version=self.PUBLISHED)[0]
            self.assertEqual(data.status_code, 200, raw)
            self.assertEqual(data.get_json()['mode'], 'article', raw)


class SnapshotIdTests(unittest.TestCase):
    """PATCH статьи отдаёт снимок, записанный этим сохранением."""

    def test_latest_version_id_reads_the_newest_snapshot_of_the_article(self):
        cursor = mock.MagicMock()
        cursor.fetchone.return_value = (91,)
        self.assertEqual(wiki_edit.latest_version_id(cursor, 7), 91)
        sql, params = cursor.execute.call_args[0]
        self.assertIn('ORDER BY version_number DESC', sql)
        self.assertEqual(params, (7,))
        cursor.fetchone.return_value = None
        self.assertIsNone(wiki_edit.latest_version_id(cursor, 7))

    def test_patch_returns_the_snapshot_only_for_a_text_edit(self):
        code = _read('wiki', 'routes_edit.py')
        patch = code[code.index('def wiki_article_edit('):code.index('# ── Версии')]
        self.assertIn("wiki_edit.latest_version_id(cursor, article_id)\n"
                      "                      if 'content' in fields else None", patch)
        self.assertIn('"version_id": version_id', patch)
        # Снимок берётся ПОСЛЕ update_article: раньше его ещё нет.
        self.assertLess(patch.index('wiki_edit.update_article('),
                        patch.index('wiki_edit.latest_version_id('))


class ChangesFrontendTests(unittest.TestCase):

    def test_editor_asks_for_changes_only_for_an_already_published_article(self):
        code = _jsx_code_only(_read('src', 'components', 'wiki', 'WikiEditor.jsx'))
        self.assertIn('const sinceVersion = isPublished ? (r.data?.version_id || null) : null;',
                      code)
        self.assertIn('since_version: sinceVersion,', code)
        # Подсказка у переключателя говорит, что уйдёт: изменения или статья.
        self.assertIn('только с тем, ', code)

    def test_view_sends_the_revision_and_explains_a_whole_article(self):
        view = _read('src', 'components', 'wiki', 'WikiView.jsx')
        compose = view[view.index('const composeArticleNews = useCallback('):]
        compose = compose[:compose.index('}, [base, headers, showToast]);')]
        self.assertIn('since ? { since_version: since } : {}', compose)
        self.assertIn("data?.mode !== 'changes'", compose)
        for reason in ('unchanged:', 'rewritten:', 'no_baseline:'):
            self.assertIn(reason, view)

    def test_struck_text_is_muted_in_the_news_window(self):
        css = _read('src', 'components', 'news', 'news-modal.css')
        self.assertIn('.news-body s {', css)

    def test_info_toast_is_not_painted_as_an_error(self):
        # «Готовим новость об изменениях…» шёл красным со знаком «!», как сбой.
        toasts = _read('src', 'components', 'common', 'ToastContainer.jsx')
        self.assertIn("info: { box: 'bg-blue-600 border-blue-400', icon: 'fa-info-circle' },",
                      toasts)
        self.assertIn('const tone = TONES[toast.type] || TONES.error;', toasts)


if __name__ == '__main__':
    unittest.main()
