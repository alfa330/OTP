# -*- coding: utf-8 -*-
"""«Новость → статья» (просьба владельца 03.12.2026): двери экрана, который
открывается в форме новости сразу после публикации. Решения модели и порога —
wiki/ai/news_article.py.

  POST /articles/from-news/targets — похожие по смыслу статьи и что предложить;
  POST /articles/from-news/draft   — черновик: правка выбранной статьи или новая.

Адреса — под /articles, а не /news…: это двери СТАТЕЙ, и им положено стоять
за воротами вики (тумблер отдела, QR-подтверждение). Адрес на /news внутри
блюпринта вики страж tests/test_news.py принял бы за выдачу новостей, которая
обязана доходить и до тех, у кого вики нет.

ДВЕ ДВЕРИ, А НЕ ОДНА, по той же причине, что у «Вопросов операторов» (шапка
wiki/routes_questions.py): поиск дешёвый и нужен сразу, а черновик — вызов
модели на полминуты, и заказывается он, только когда человек выбрал, что
делать.

НИЧЕГО НЕ ЗАПИСЫВАЕТСЯ, КРОМЕ ФАЙЛОВ. Черновик уходит в редактор статьи, и
сохраняет его человек — той же кнопкой и с теми же проверками, что любую
правку. Правка идёт по тексту ИЗ РЕДАКТОРА, а не из базы, как у обновления
документом (/articles/ai/update): ИИ правит ровно то, что человек видит.

ФОТО НОВОСТИ — ТОЛЬКО В НОВУЮ СТАТЬЮ. В новой статье им найдётся место, а в
готовой справке фото объявления (обычно заставка) встало бы разделом «не
размещённое» в конце, и убирать его пришлось бы руками после каждой правки.
Копируются кадры в хранилище вики «ничьими» — к статье их привяжет сохранение
(edit.link_content_files), как картинку, вставленную в редактор. Брать кадры
вправе тот, кто вправе править саму новость (news/routes.py: _may_edit) —
автор или человек без границы отдела: id новости приходит из браузера, и
чужое объявление по нему читаться не должно.

Курсор держится, пока работает модель, — тот же осознанный размен, что у
импорта документов (шапка wiki/routes_import.py).
"""

import logging

from flask import jsonify, request

from news import access as news_access
from news import queries as news_queries
from news import schema as news_schema

from . import articles as wiki_articles
from . import perimeter as wiki_perimeter
from . import queries
from . import storage as wiki_storage
from .ai import knowledge as ai_knowledge
from .ai import news_article as ai_news_article
from .ai import providers as ai_providers
from .ai import revise as ai_revise
from .ai import similar as ai_similar
from .routes_ai import effective_space
from .routes_structure import _int_or_none, log_space
from .sanitize import sanitize_html

_TRUE = ('1', 'true', 'yes', 'on', 'да')
# Потолок текста новости. Объявления — абзацы, а не главы; всё длиннее — либо
# ошибка, либо попытка прогнать через модель то, что новостью не было.
MAX_NEWS_BODY = 60000
_PHOTO_NAME = 'news-photo'


def register(bp, wiki_route, db, log_ip, edit_helpers, gcs):
    """edit_helpers — проверки статьи из routes_edit.register, а не их копия;
    gcs — словарь хранилища вики (у кадров новости свой бакет в самой строке)."""
    perimeter = edit_helpers['perimeter']

    def _news(data):
        title = ' '.join(str(data.get('news_title') or data.get('title') or '').split())[:255]
        body = sanitize_html(str(data.get('news_body') or data.get('body') or '')[:MAX_NEWS_BODY])
        return title, body

    def _may_take_photos(cursor, ctx, post):
        """Правило правки новости (news/routes.py: _may_edit): автор или без границы."""
        if post.get('author_id') == ctx['user_id']:
            return True
        return news_access.publish_departments(
            ctx.get('otp_role'),
            headed_department_ids=ctx.get('headed_department_ids') or (),
            department_id=ctx.get('department_id'),
            is_wiki_admin=news_queries.is_wiki_admin(cursor, ctx['user_id'])) is None

    def _copy_photos(cursor, ctx, news_id):
        """Кадры новости → «ничьи» файлы вики. (адреса, не перенесено)."""
        if not news_id or not news_schema.photos_ready(cursor):
            return [], 0
        post = news_queries.get_post(cursor, news_id)
        if not post or not _may_take_photos(cursor, ctx, post):
            return [], 0
        rows = news_queries.post_photos(cursor, news_id)
        if not rows:
            return [], 0
        if not (callable(gcs.get('client')) and callable(gcs.get('bucket_name'))
                and gcs['bucket_name']()):
            return [], len(rows)
        try:
            client = gcs['client']()
        except Exception:                               # noqa: BLE001
            logging.warning('Новость → статья: клиент хранилища недоступен', exc_info=True)
            return [], len(rows)
        urls, skipped = [], 0
        for row in rows:
            try:
                data = client.bucket(row['bucket']).blob(row['blob_path']).download_as_bytes()
                _file_id, url = wiki_storage.store_file(
                    cursor, gcs, data=data, filename=_PHOTO_NAME,
                    content_type=row.get('content_type') or 'image/webp',
                    uploaded_by=ctx['user_id'])
            except Exception:                           # noqa: BLE001
                # Кадр, который не скачался, — пропущенный, а не причина
                # отказать во всей статье: текст важнее заставки.
                logging.warning('Новость → статья: кадр %s не перенесён', row.get('id'),
                                exc_info=True)
                url = None
            if url:
                urls.append(url)
            else:
                skipped += 1
        return urls, skipped

    def _ai_unavailable(error):
        return jsonify({'error': 'ИИ недоступен', 'detail': str(error)[:300],
                        'code': 'WIKI_AI_UNAVAILABLE'}), 503

    @wiki_route('/articles/from-news/targets', methods=('POST',), capability='can_create')
    def wiki_news_article_targets(cursor, ctx):
        """Похожие статьи. POST, а не GET: текст новости уходит во внешний сервис
        векторов, и браузер не должен повторять запрос сам."""
        data = request.get_json(silent=True) or {}
        title, body = _news(data)
        if not title and not ai_knowledge.news_text(body):
            return jsonify({'error': 'Новость пуста'}), 400
        # Пространство — то, где написана новость: статью из новости «Теза» в
        # «Таксопарки» не предлагают, даже если открыты оба.
        space_id = effective_space(cursor, ctx, _int_or_none(data.get('space_id')))
        scope = wiki_perimeter.assistant_perimeter(cursor, ctx, space_id)
        candidates, degraded = ai_news_article.find_similar(
            cursor, article_ids=scope['article_ids'], title=title, body_html=body)

        subjects, sections, _visible = perimeter(cursor, ctx)
        for candidate in candidates:
            article = wiki_articles.get_article(cursor, article_id=candidate['article_id'])
            permissions = (wiki_articles.effective_permissions(
                cursor, ctx, article, subjects, sections, queries.section_rules_for_user)
                if article else {})
            # Правка опубликованной статьи сохраняется правом правки; выпуск
            # здесь не нужен — статья уже выпущена (routes_edit: PATCH).
            candidate['can_edit'] = bool(permissions.get('can_edit'))
        ai_similar.attach_sections(cursor, candidates)
        return jsonify({
            'candidates': candidates,
            'suggested': ai_news_article.suggest(candidates),
            'degraded': degraded,
            'space_id': space_id,
        })

    @wiki_route('/articles/from-news/draft', methods=('POST',), capability='can_create')
    def wiki_news_article_draft(cursor, ctx):
        """Черновик статьи из новости. Ничего, кроме фото, не записывается."""
        data = request.get_json(silent=True) or {}
        if str(data.get('ai_support', True)).strip().lower() not in _TRUE:
            return jsonify({'error': 'Включите «Поддержка ИИ», чтобы перенести новость',
                            'code': 'WIKI_AI_DISABLED'}), 400
        news_title, news_body = _news(data)
        if not news_title and not ai_knowledge.news_text(news_body):
            return jsonify({'error': 'Новость пуста'}), 400
        mode = data.get('mode')
        news_id = _int_or_none(data.get('news_id'))

        if mode == 'update':
            current = str(data.get('content') or '')
            if not current.strip():
                return jsonify({'error': 'Нечего обновлять: статья пуста'}), 400
            try:
                result = ai_revise.update_from_news(
                    current_title=str(data.get('title') or ''), current_html=current,
                    news_title=news_title, news_html=news_body,
                    generate_fn=ai_providers.generate_article)
            except ai_providers.ProviderError as error:
                return _ai_unavailable(error)
            article_id = _int_or_none(data.get('article_id'))
            details = {'changes': len(result['changes']),
                       'questions': len(result['questions'])}
            payload = {'content': result['content'], 'changes': result['changes'],
                       'questions': result['questions'], 'warnings': result['warnings']}
        elif mode == 'create':
            urls, skipped = _copy_photos(cursor, ctx, news_id)
            try:
                result = ai_news_article.draft_create(
                    title=news_title, body_html=news_body, image_urls=urls,
                    generate_fn=ai_providers.generate_article)
            except ai_providers.ProviderError as error:
                return _ai_unavailable(error)
            warnings = list(result.get('warnings') or ())
            if skipped:
                warnings.append(
                    ('Перенесены не все фото новости: %d из %d' % (len(urls), skipped + len(urls))
                     if urls else 'Фото новости в статью не перенеслись')
                    + ' — нужные добавьте в редакторе')
            article_id = None
            details = {'photos': len(urls)}
            payload = {'title': result['title'], 'summary': result.get('summary') or '',
                       'content': result['content'], 'warnings': warnings,
                       'photos': len(urls)}
        else:
            return jsonify({'error': 'Неизвестное действие'}), 400

        meta = result.get('meta') or {}
        details.update({'mode': mode, 'news_id': news_id, 'news': news_title[:200],
                        'model': meta.get('model')})
        queries.log_action(
            cursor, actor_id=ctx['user_id'], action='article.ai_news',
            entity_type='article', entity_id=article_id, details=details,
            space_id=log_space(cursor, ctx), ip_address=log_ip())
        payload.update({'model': meta.get('model'), 'elapsed': meta.get('elapsed')})
        return jsonify(payload)
