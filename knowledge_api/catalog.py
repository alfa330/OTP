# -*- coding: utf-8 -*-
"""Список статей для партнёра, событие о том, что список изменился, и текст статьи.

Запрос Syntony 09.12.2026: «для проверки чатов ИИ нужен список статей базы
знаний — по нему операторы будут выбирать тему чата и ссылку на инструкцию»;
забирать его они предложили раз в сутки. Владелец в тот же день: раз в сутки —
неправильно, данные должны быть свежими без таких запросов. Отсюда два выхода к
ОДНОМУ списку:

    GET /api/knowledge/articles   весь список; версия — в ETag, повтор с
                                  If-None-Match при той же версии — 304 без тела
    событие articles.changed      тот же список целиком, вебхуком
                                  (partner_keys.webhooks), в пределах минуты
                                  после изменения

Партнёр подписывается один раз и дальше ничего не спрашивает: первое событие
после подписки несёт весь список, каждое следующее — тоже весь, плюс перечень
того, что добавилось, поменялось и пропало. Целиком, а не разницей: доставка
«как минимум один раз» и без порядка, и разницу, пришедшую дважды или не в свой
черёд, пришлось бы склеивать; весь список с generated_at просто заменяет
прежний, если он новее.

Что в списке и почему:

* Статьи — те же, по которым ищет POST /search (perimeter.scope): права
  оператора отдела ключа, без черновиков, строгих статей и статей с рубильником
  ai_opt_out. Второго периметра не заводится.

* Статей с паролями и списками людей нет, даже если оператору они открыты
  (private.py): вычитает их сам периметр ключа, поэтому нет их и в поиске.

* Архива в ручке нет ни в одной двери (владелец 16.12.2026: «вытесним с данной
  ручки архивные, так как это же не актуальные данные»; «проверить всю ручку,
  чтобы в ней не было архивных»). В списке — только опубликованные статьи без
  пометки архива: снятая с публикации («В архиве», «Устарела») и архивная по
  тумблеру или ярлыку в названии (wiki/ai/currency.historical_label) из списка
  пропадает — у партнёра она приходит в changes.removed, как статья, которую
  убрали из разделов оператора. Поля status и historical остались в договоре:
  status всегда published, historical — false.

* Разделы — места статьи в дереве вики из тех, что открыты оператору: верхний
  раздел, раздел статьи и путь между ними. Разделы этой вики — ветки отделов и
  должностей («Общий отдел / Общий сотрудник»): кому статья адресована, а не о
  чём она. Места в чужих ветках (руководителям, другим отделам) не показываются.

* parks — всегда null. Статьи вики к паркам не привязаны (справочник парков
  автономный, wiki/parks.py): всё, что отличается по паркам, — строки внутри
  общих статей, их отбирает поиск по park_id. Угадывать парк по названию нельзя:
  «Работа с разделом Обращения в iTaxi Sapar» — инструкция для всех парков
  (iTaxi Sapar — система), а название говорит «iTaxi». Поле есть, чтобы привязка,
  если её заведут, пришла без смены договора.

* version — отпечаток содержимого без времени сборки: один и тот же список даёт
  одну версию в любом процессе; ею живут и ETag, и решение сторожа «слать ли».

Текст статьи (запрос Syntony 15.12.2026: «инструкцию по подписанию агент должен
дать целиком», а поиск отдаёт куски вперемешку со справочниками):

    GET /api/knowledge/articles/{id}   элемент списка с теми же полями + text —
                                       вся статья в Markdown (wiki/markdown_export.py)

Открыта ровно та статья, что стоит в списке: опубликованная, из того же
периметра, что у поиска, и не архивная. Архивные разделы внутри статьи
(«Акции СМЗ > ВСЕ ПАРКИ АРХИВ» в «Все акции») из текста вырезаются
(wiki/ai/chunker.drop_sections) — те же, чьи куски не отдаёт поиск. Партнёр
хранит текст у себя и забирает снова, когда статья изменилась: правка текста
меняет updated_at, а значит, и список, — id приходит в changes.updated события
articles.changed.
"""

import hashlib
import json
import logging
from datetime import datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

from partner_keys import scopes as partner_scopes
from partner_keys import webhooks as partner_webhooks
from wiki import markdown_export as wiki_markdown
from wiki.ai import chunker as ai_chunker
from wiki.ai import currency as ai_currency

from . import perimeter, private

log = logging.getLogger(__name__)

FEED = 'knowledge.articles'
EVENT_CHANGED = 'articles.changed'
# Что получает подписка без списка events. Событие акций (promotions.changed,
# knowledge_api/promotions.py) сюда не входит намеренно: приёмники, подписанные до
# его появления, ждут в теле список статей и приняли бы чужое тело за пустой.
DEFAULT_EVENTS = (EVENT_CHANGED,)
PUBLISHED = 'published'
WITHDRAWN = ('archived', 'expired')
ALMATY = ZoneInfo('Asia/Almaty')
_NOW = "(CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')"
# Замок сверки одного ключа: сторож (worker) и подписка (api) не шлют одно
# изменение дважды. Второе число — id ключа.
_LOCK = 'knowledge-catalog'
# Предел глубины пути раздела: на битом дереве с петлёй обход остановится.
_MAX_DEPTH = 32

_ARTICLES_SQL = """
SELECT a.id, a.slug, a.title, a.status, a.historical, a.updated_at
  FROM wiki_articles a
 WHERE a.id = ANY(%(ids)s)
 ORDER BY a.id
"""

# Одна статья с текстом. Дата правки и тело — одним запросом: прочитай их порознь,
# и правка между запросами отдала бы старый текст с новой датой, а по ней партнёр
# решает, забирать ли статью снова. Статус — ещё раз здесь: статью могли снять с
# публикации между расчётом периметра и этой строкой.
_ARTICLE_SQL = """
SELECT a.id, a.slug, a.title, a.status, a.historical, a.updated_at, a.summary, a.content
  FROM wiki_articles a
 WHERE a.id = %(id)s
   AND a.status = 'published'
"""

# Места статей в разделах, открытых ключу, и путь каждого раздела от верхнего.
_PLACES_SQL = """
WITH RECURSIVE placed AS (
    SELECT x.article_id, x.section_id
      FROM wiki_article_sections x
     WHERE x.article_id = ANY(%(articles)s)
       AND x.section_id = ANY(%(sections)s)
),
chain AS (
    SELECT s.id AS start_id, s.parent_section_id, s.name, 0 AS depth
      FROM wiki_sections s
     WHERE s.id IN (SELECT section_id FROM placed)
    UNION ALL
    SELECT c.start_id, p.parent_section_id, p.name, c.depth + 1
      FROM chain c
      JOIN wiki_sections p ON p.id = c.parent_section_id
     WHERE c.depth < %(depth)s
)
SELECT placed.article_id, placed.section_id,
       (SELECT array_agg(c.name ORDER BY c.depth DESC)
          FROM chain c WHERE c.start_id = placed.section_id) AS path
  FROM placed
"""


# ── Сборка списка ─────────────────────────────────────────────────────────────

def article_url(portal_url, slug):
    """Ссылка на статью в портале — та же, что у «Скопировать ссылку» в вики."""
    base = str(portal_url or '').strip().rstrip('/')
    if not base or not slug:
        return None
    return '%s/?view=wiki&article=%s' % (base, quote(str(slug), safe=''))


def iso(value):
    """Время базы (местное Алматы без пояса) → ISO 8601 с +05:00, до секунды."""
    if value is None:
        return None
    if isinstance(value, datetime):
        moment = value.replace(tzinfo=ALMATY) if value.tzinfo is None else value.astimezone(ALMATY)
        return moment.replace(microsecond=0).isoformat()
    return str(value)


def place(section_id, path):
    """Место статьи: верхний раздел, раздел статьи (если он вложенный) и путь."""
    names = [str(name) for name in (path or ()) if name]
    return {
        'id': int(section_id),
        'section': names[0] if names else None,
        'subsection': names[-1] if len(names) > 1 else None,
        'path': names,
    }


def item(row, places, portal_url):
    """Строка статьи → элемент списка. Поля — договор docs/SYNTONY_KNOWLEDGE_API.md."""
    status = row['status']
    return {
        'id': int(row['id']),
        'title': row['title'],
        'sections': sorted(places, key=lambda entry: (entry['path'], entry['id'])),
        'url': article_url(portal_url, row['slug']) if status == PUBLISHED else None,
        'updated_at': iso(row['updated_at']),
        'status': status,
        'historical': bool(row.get('historical'))
                      or bool(ai_currency.historical_label(row['title'])),
        'parks': None,
    }


def current(row):
    """Статья в ручке: опубликована и не архивная (тумблер или ярлык в названии)."""
    return (row['status'] == PUBLISHED and not row.get('historical')
            and not ai_currency.historical_label(row['title']))


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def version_of(articles):
    """Отпечаток списка: тот же список — та же версия, в любом процессе."""
    return hashlib.sha256(_canonical(articles).encode('utf-8')).hexdigest()[:32]


_BASE_VERSION_SQL = """
SELECT md5(concat_ws('|',
       (SELECT concat(count(*), '/', max(indexed_at)) FROM wiki_ai_article_index),
       (SELECT concat(count(*), '/', max(updated_at)) FROM wiki_taxi_parks WHERE space_id = %(space)s),
       (SELECT concat(count(*), '/', max(updated_at)) FROM wiki_offices WHERE space_id = %(space)s),
       (SELECT concat(count(*), '/', max(updated_at)) FROM wiki_promotions WHERE space_id = %(space)s)))
"""


def base_version(cursor, space_id):
    """Отпечаток всей базы знаний (kb_version поиска): другой — значит, между двумя
    ответами её правили. Только число строк и дата правки: содержимое справочников
    ручка берёт у помощника, своего чтения офисов у неё нет."""
    cursor.execute(_BASE_VERSION_SQL, {'space': int(space_id)})
    row = cursor.fetchone()
    return str(row[0])[:16] if row and row[0] else None


def digests(articles):
    """{id статьи (строкой): отпечаток её элемента} — что партнёр получил."""
    return {str(entry['id']): hashlib.sha256(_canonical(entry).encode('utf-8')).hexdigest()[:16]
            for entry in articles}


def _load(cursor, ids):
    if not ids:
        return []
    cursor.execute(_ARTICLES_SQL, {'ids': sorted(ids)})
    keys = ('id', 'slug', 'title', 'status', 'historical', 'updated_at')
    return [dict(zip(keys, row)) for row in cursor.fetchall()]


def _places(cursor, article_ids, section_ids):
    """{id статьи: [место, …]} — только разделы, открытые ключу."""
    if not article_ids or not section_ids:
        return {}
    cursor.execute(_PLACES_SQL, {'articles': sorted(article_ids), 'sections': sorted(section_ids),
                                 'depth': _MAX_DEPTH})
    result = {}
    for article_id, section_id, path in cursor.fetchall():
        result.setdefault(int(article_id), []).append(place(section_id, path))
    return result


def generated_at(cursor):
    """Момент сборки по часам базы — одним на все процессы. clock_timestamp, а не
    начало транзакции: сверка ждёт замок ключа, и позже собранный список не
    должен оказаться «старше» собранного раньше."""
    cursor.execute('SELECT clock_timestamp()')
    row = cursor.fetchone()
    moment = row[0] if row else None
    if not isinstance(moment, datetime):
        moment = datetime.now(ALMATY)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=ALMATY)
    return moment.astimezone(ALMATY).isoformat(timespec='milliseconds')


def build(cursor, *, key, portal_url):
    """Список статей ключа: {'version', 'generated_at', 'count', 'articles'}."""
    ctx = perimeter.service_context(cursor, otp_role=key['otp_role'],
                                    department_id=key['department_id'])
    published, sections = set(), set()
    for space_id in perimeter.spaces(cursor, ctx):
        scope = perimeter.scope(cursor, ctx, space_id)
        published |= {int(value) for value in scope['article_ids']}
        sections |= {int(value) for value in scope['section_ids']}
    rows = _load(cursor, published)
    # Статус — из той же выборки, что название: статья, которую убрали в архив
    # или в черновики между расчётом периметра и этой строкой, уже не приходит.
    rows = [row for row in rows if current(row)]
    places = _places(cursor, [row['id'] for row in rows], sections)
    articles = [item(row, places.get(int(row['id']), []), portal_url) for row in rows]
    return {
        'version': version_of(articles),
        'generated_at': generated_at(cursor),
        'count': len(articles),
        'articles': articles,
    }


def read_article(cursor, article_id, *, key, portal_url):
    """Статья целиком: элемент списка и text в Markdown. None — статьи нет или
    оператору она не открыта (в том числе снята с публикации)."""
    ctx = perimeter.service_context(cursor, otp_role=key['otp_role'],
                                    department_id=key['department_id'])
    published, sections = set(), set()
    for space_id in perimeter.spaces(cursor, ctx):
        scope = perimeter.scope(cursor, ctx, space_id)
        published |= {int(value) for value in scope['article_ids']}
        sections |= {int(value) for value in scope['section_ids']}
    if article_id not in published:
        return None
    cursor.execute(_ARTICLE_SQL, {'id': article_id})
    found = cursor.fetchone()
    if not found:
        return None
    row = dict(zip(('id', 'slug', 'title', 'status', 'historical', 'updated_at', 'summary', 'content'), found))
    if not current(row):
        return None
    row['content'], _dropped = ai_chunker.drop_sections(row['content'], ai_currency.historical_label)
    places = _places(cursor, [article_id], sections).get(article_id, [])
    text = wiki_markdown.article_markdown(
        row, article_url=lambda slug: article_url(portal_url, slug), private_url=private.PRIVATE_URL)
    return dict(item(row, places, portal_url), text=private.mask(text))


# ── Что партнёр уже получил и событие об изменении ───────────────────────────

def changes(known, current):
    """Что добавилось, поменялось и пропало: id статей по возрастанию.

    known — отпечатки последнего отправленного списка или None, если партнёр
    ещё ничего не получал: тогда весь список — «добавилось»."""
    if known is None:
        return {'added': sorted(int(value) for value in current), 'updated': [], 'removed': []}
    return {
        'added': sorted(int(value) for value in current if value not in known),
        'updated': sorted(int(value) for value in current
                          if value in known and known[value] != current[value]),
        'removed': sorted(int(value) for value in known if value not in current),
    }


def forget(cursor, key_id, feed=FEED):
    """Забыть, что ключ получал: следующая сверка пришлёт весь список.

    Зовётся при подписке (PUT /webhook) — у нового или переписанного приёмника
    прежнего списка нет."""
    cursor.execute('DELETE FROM partner_feed_state WHERE key_id = %s AND feed = %s',
                   (int(key_id), feed))


def sync(cursor, key, *, portal_url, build_list=None, feed=FEED, event=EVENT_CHANGED,
         entries='articles'):
    """Сверить список ключа с последним отправленным; изменился — событие.

    feed, event, entries — какой список: статьи (по умолчанию) или акции
    (knowledge_api/promotions.py): имя в partner_feed_state, событие и ключ
    документа, под которым лежат строки.

    Возвращает число доставок, поставленных в очередь (0 — список прежний или
    слать некому). Под замком ключа: сторож (каждую минуту) и подписка
    (PUT /webhook) одно изменение дважды не отправят. Отправленное запоминается
    только когда доставка поставлена: без подписки «партнёр получил» неправда."""
    key_id = int(key['id'])
    cursor.execute('SELECT pg_advisory_xact_lock(hashtext(%s), %s)', (_LOCK, key_id))
    cursor.execute('SELECT version, items FROM partner_feed_state WHERE key_id = %s AND feed = %s',
                   (key_id, feed))
    row = cursor.fetchone()
    known_version = row[0] if row else None
    known = dict(row[1] or {}) if row and row[0] else None
    document = (build_list or build)(cursor, key=key, portal_url=portal_url)
    current = digests(document[entries])
    if known_version == document['version']:
        cursor.execute('UPDATE partner_feed_state SET checked_at = ' + _NOW
                       + ' WHERE key_id = %s AND feed = %s', (key_id, feed))
        return 0
    payload = dict(document, changes=changes(known, current))
    queued = partner_webhooks.publish_with_cursor(cursor, partner_scopes.KNOWLEDGE, event,
                                                  payload, key_id=key_id)
    if not queued:
        return 0
    cursor.execute(
        """
        INSERT INTO partner_feed_state (key_id, feed, version, items, checked_at, changed_at)
        VALUES (%(key)s, %(feed)s, %(version)s, %(items)s, """ + _NOW + ', ' + _NOW + """)
        ON CONFLICT (key_id, feed) DO UPDATE
           SET version = EXCLUDED.version, items = EXCLUDED.items,
               checked_at = EXCLUDED.checked_at, changed_at = EXCLUDED.changed_at
        """,
        {'key': key_id, 'feed': feed, 'version': document['version'],
         'items': json.dumps(current)},
    )
    log.info('knowledge_api: %s ключа %s изменился (%s) — событие в очереди',
             feed, key.get('mark') or key_id, payload['changes'])
    return queued


_SUBSCRIBED_SQL = """
SELECT k.id, k.name, k.key_mark, k.otp_role, k.department_id
  FROM partner_webhooks w
  JOIN partner_keys k ON k.id = w.key_id
 WHERE w.scope = %(scope)s
   AND w.enabled
   AND k.revoked_at IS NULL
   AND %(scope)s = ANY(k.scopes)
   AND ((%(default)s AND cardinality(w.events) = 0) OR %(event)s = ANY(w.events))
 ORDER BY k.id
"""


def subscribed_keys(cursor, event=EVENT_CHANGED):
    """Ключи с включённой подпиской на событие — кому сверять список. Подписка без
    списка событий — это DEFAULT_EVENTS, а не «всё, что появится»."""
    cursor.execute(_SUBSCRIBED_SQL, {'scope': partner_scopes.KNOWLEDGE, 'event': event,
                                     'default': event in DEFAULT_EVENTS})
    return [{'id': int(row[0]), 'name': row[1], 'mark': row[2], 'otp_role': row[3],
             'department_id': row[4]} for row in cursor.fetchall()]


def watch(db, *, portal_url, build_list=None, feed=FEED, event=EVENT_CHANGED,
          entries='articles'):
    """Сторож (каждую минуту, планировщик роли worker): подписанным ключам —
    событие, если их список изменился. Каждый ключ — своей транзакцией: сбой
    одного не держит остальных. Возвращает число поставленных доставок."""
    with db._get_cursor() as cursor:
        keys = subscribed_keys(cursor, event)
    queued = 0
    for key in keys:
        try:
            with db._get_cursor() as cursor:
                queued += sync(cursor, key, portal_url=portal_url, build_list=build_list,
                               feed=feed, event=event, entries=entries)
        except Exception:                                # noqa: BLE001
            log.exception('knowledge_api: %s ключа %s не сверен', feed, key.get('mark'))
    if queued:
        partner_webhooks.wake()
    return queued
