# -*- coding: utf-8 -*-
"""Новость → статья вики (просьба владельца 03.12.2026).

«В вики при публикации новости должна быть подсказка, что можно опубликовать
данную информацию в виде статьи, но перед этим ИИ должен по статьям проверить,
есть ли такая статья, похожая по смыслу, — и два варианта: обновить
существующую или опубликовать новую статью».

Здесь — подбор похожих статей и черновик новой. Правка существующей статьи по
новости — revise.update_from_news: у неё та же механика блоков, что у
обновления документом. Двери — wiki/routes_news_article.py, экран после
«Опубликовать» — src/components/wiki/NewsToArticle.jsx. Черновик дописывается
в обычном редакторе статьи, и сохраняет его человек: ни новая статья, ни правка
сами не публикуются.

ПОХОЖИЕ — ПО СМЫСЛУ, А НЕ ПО ДУБЛЮ. Проверка «такая статья уже есть?» из
редактора (migration.duplicate_probe) ищет ту же статью второй раз, и её
пороги (0,82–0,90) пропустили бы главное: новость о новом штрафе — не дубль
статьи «Штрафы», а её поправка. Вопрос здесь другой — «в какую статью это
ложится», — и отвечает на него поиск помощника по кускам статей
(retrieve.search_hybrid). Он же называет раздел статьи, где нашлось совпадение.

ПОРОГ — answer.STRICT_FLOOR, тот же, по которому помощник считает кусок статьи
отвечающим на вопрос. Ниже него статья «про соседнее», и предлагать обновить
её — шум, а не помощь. Близость статьи — лучшая из близостей её кусков, а не
первого куска выдачи: слияние ставит вперёд кусок, найденный по слову, а у
такого куска близости нет вовсе, хотя соседний кусок той же статьи близок по
смыслу.

БЕЗ ВЕКТОРА (сервис эмбеддингов недоступен) смысл не измерить. Тогда
показываются находки по словам, по умолчанию предлагается новая статья, а экран
прямо говорит, что сравнения по смыслу не было: проверка, которую человек
считает сделанной, не должна молча пропадать.
"""

import html

from . import authoring
from . import embed as ai_embed
from . import knowledge as ai_knowledge
from . import retrieve as ai_retrieve
from .answer import STRICT_FLOOR
from ..sanitize import sanitize_html

# Сколько статей предлагать обновить. Экран после публикации — подсказка, а не
# поиск: больше трёх строк человек уже не сравнивает, а пролистывает.
SHOWN_LIMIT = 3
# Запрос к поиску — заголовок и текст новости. Длиннее вектор не становится
# точнее, а лексическая ветка тонет в словах объявления.
QUERY_LIMIT = 1500
# Кусков на статью и всего: близость статьи считается по лучшему из них.
_PER_ARTICLE = 3
_ROWS = 24

# Указание сборке новой статьи (authoring.compose). Формулировки — те же, что
# у правки по новости (revise.NEWS_PROMPT): объявление и справка пишутся
# по-разному, и статья из новости не должна читаться как новость.
CREATE_INSTRUCTION = (
    'Документ — новость, которую уже получили сотрудники. Собери из неё '
    'справочную статью вики: название — по сути сведений, а не заголовок '
    'объявления; один-два раздела с заголовками. Пиши как справку, а не как '
    'объявление: без обращений («Уважаемые коллеги»), подписей, «напоминаем», '
    '«просим ознакомиться» и восклицаний. Дату, с которой новое правило '
    'действует, если новость её называет, сохрани рядом с правилом. Сведения '
    'переноси дословно, ничего не добавляй от себя. Картинки новости поставь '
    'туда, где они по смыслу поясняют текст.'
)


def _one_line(text):
    return ' '.join(str(text or '').split())


def news_query(title, body_html):
    """Строка поиска: заголовок и текст новости, одной строкой и под потолок."""
    return _one_line('%s %s' % (title or '', ai_knowledge.news_text(body_html)))[:QUERY_LIMIT]


def find_similar(cursor, *, article_ids, title, body_html):
    """Статьи, похожие на новость. (кандидаты, сравнения_по_смыслу_не_было)."""
    query = news_query(title, body_html)
    if not query:
        return [], False
    try:
        vector = ai_embed.embed_query(query)
    except Exception:                                   # noqa: BLE001
        vector = None                                   # деградация до лексики
    found = ai_retrieve.search_hybrid(cursor, article_ids=article_ids, query=query,
                                      query_vector=vector, limit=_ROWS,
                                      per_article=_PER_ARTICLE)
    degraded = bool(found['degraded'])
    return pick_similar(found['rows'], degraded=degraded), degraded


def pick_similar(rows, *, degraded, limit=SHOWN_LIMIT):
    """Куски выдачи → статьи, по строке на статью.

    С вектором — только статьи, у которых хоть один кусок не ниже STRICT_FLOOR,
    ближайшие первыми; раздел статьи — того куска, что ближе всех. Без вектора
    — первые по выдаче: смысл не измерен, и порядок задаёт лексика.
    """
    articles, order = {}, []
    for row in rows or ():
        article_id = row.get('article_id')
        if article_id is None:
            continue
        entry = articles.get(article_id)
        if entry is None:
            entry = articles[article_id] = {
                'article_id': article_id,
                'title': row.get('title') or '',
                'slug': row.get('slug') or '',
                'heading_path': row.get('heading_path') or '',
                'similarity': None,
            }
            order.append(article_id)
        similarity = row.get('similarity')
        if similarity is not None and (entry['similarity'] is None
                                       or float(similarity) > entry['similarity']):
            entry['similarity'] = float(similarity)
            entry['heading_path'] = row.get('heading_path') or entry['heading_path']

    items = [articles[article_id] for article_id in order]
    if degraded:
        return items[:limit]
    close = [item for item in items
             if item['similarity'] is not None and item['similarity'] >= STRICT_FLOOR]
    # sorted устойчив: при равной близости остаётся порядок выдачи.
    return sorted(close, key=lambda item: -item['similarity'])[:limit]


def suggest(candidates):
    """Что выбрать по умолчанию: обновить уверенно похожую статью или завести новую.

    Правило — knowledge.suggest_target, то же, что у «Вопросов операторов»:
    обновлять предлагается только статья, которую человек вправе править и
    которая близка не ниже порога. Раздела для новой статьи здесь не
    предлагается — его выбирают в редакторе, как у любой новой статьи.
    """
    choice = ai_knowledge.suggest_target(candidates)
    if choice['action'] == 'update':
        return choice
    return {'action': 'create'}


def source_html(body_html, image_urls=()):
    """Текст новости и её фото — одним документом для сборки статьи.

    Фото идут после текста отдельными абзацами: в новости они живут каруселью
    над текстом, и место в статье им выбирает модель (маркеры картинок
    authoring.protect_tables), а не сохранённый порядок.
    """
    images = ''.join('<p><img src="%s" alt=""></p>' % html.escape(str(url), quote=True)
                     for url in image_urls or () if url)
    return sanitize_html(str(body_html or '') + images)


def draft_create(*, title, body_html, generate_fn, image_urls=()):
    """Новая статья из новости: {title, summary, content, warnings, meta}.

    Заголовок новости — в имени «файла», а не в тексте документа: всё, что в
    документе, сборка считает материалом и переносит в тело (замер у
    knowledge.create_instruction), а заголовок объявления в теле справки — ровно
    то, от чего указание просит уйти. Название, которое модель не дала, —
    заголовок новости: пустое поле названия хуже неидеального.
    """
    name = _one_line(title)
    document = source_html(body_html, image_urls)
    result = authoring.compose(
        filename='Новость «%s»' % name[:200] if name else 'Новость', kind='новость',
        source_html=document,
        source_text='\n'.join(filter(None, [name, ai_knowledge.news_text(body_html)])),
        generate_fn=generate_fn, instruction=CREATE_INSTRUCTION)
    if not _one_line(result.get('title')):
        result['title'] = name[:255]
    return result
