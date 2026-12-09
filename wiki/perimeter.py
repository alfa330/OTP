# -*- coding: utf-8 -*-
"""Периметр ИИ-помощника вики: что помощнику разрешено читать за пользователя.

Отдельный модуль, а не ещё один флаг у visible_article_ids, ради одного
свойства: у помощника не должно быть способа посчитать периметр ШИРЕ личного.
Поэтому master_key здесь не параметр, а константа False — передать True снаружи
физически нельзя, и никакая правка вызывающего кода этого не изменит.

Второй смысл модуля — убрать раздвоение. Цепочку «субъекты → разделы → статьи»
до сих пор собирал локальный _perimeter внутри register() в routes_articles, то
есть достать её было нельзя, и помощнику пришлось бы написать вторую копию.
Именно на таком раздвоении сломалась исходная вика (см. шапку
tests/test_wiki_article_visibility.py). Теперь реализация одна на оба места.

Сверх библиотечного периметра ЧТЕНИЯ помощник обязан отбросить ещё три класса
статей. Право прочитать статью на экране и право отправить её текст во внешний
API — разные права, и второе строго уже:

  * не 'published' — черновик и архив не источник для ответа. У
    visible_article_ids параметра статуса нет вовсе, а can_see_drafts там
    выводится из can_publish и от master_key не зависит (wiki/articles.py:110),
    так что супервайзеру черновики видны — и в ответ помощника попадать они не
    должны;
  * strict_mode — чтение таких статей пишется в журнал поимённо. Ответ помощника
    журналом чтения не является, поэтому строгие статьи в индекс не берём вообще;
  * ai_opt_out — рубильник владельца «этот текст во внешний API не отправлять»,
    независимый от прав чтения (решение владельца 10.08.2026).

Про ai_opt_out на разделе выбрана СТРОГАЯ семантика: статья выпадает, если
помечен ХОТЯ БЫ ОДИН её раздел, а не все. Так рубильник ведёт себя предсказуемо
(«помечен — значит наружу не уходит»), и заодно не воспроизводится ловушка
all() по пустому множеству: у статьи без разделов all(...) истинно, и она молча
исчезла бы. На проде такая статья ровно одна и она содержательная —
«Классификатор авто» (id 36, 0 строк в wiki_article_sections), под неё сделаны
все существующие правила доступа.

Рубильник раздела действует и на ВСЁ, ЧТО ПОД НИМ (решение владельца
04.11.2026: «ограничитель в настройках папки», первым — «Старая вики»). До этого
он закрывал только статьи, лежащие прямо в помеченном разделе: в «Старой вики»
так оставалось бы открытым всё содержимое восьми подпапок, а сам рубильник
отвечал бы «закрыто». Наследование считается при каждом запросе, а не копией
флага в потомков: подраздел, заведённый или перенесённый под закрытый раздел
позже, закрыт сразу, а вынесенный наружу — сразу открыт.
"""

import hashlib

from . import articles as wiki_articles
from . import queries

# Разделы, закрытые от помощника: помеченные рубильником и всё, что под ними, на
# любой глубине. Статус раздела не спрашиваем намеренно: обещание «наружу не
# уходит» не должно зависеть от того, убрали ли папку в архив. UNION, а не
# UNION ALL: на битом дереве с петлёй обход остановится, а не уйдёт в
# бесконечность — та же защита, что в structure.section_would_cycle.
#
# Рекурсия живёт ВНУТРИ подзапроса, а не в WITH перед запросом: так фрагмент
# подставляется условием в любой из четырёх запросов ниже, не меняя их формы, а
# проверочные заглушки таблиц (tests/test_wiki_ai_perimeter.py) по-прежнему
# приклеиваются перед боевым текстом.
AI_CLOSED_SECTIONS_SQL = """
WITH RECURSIVE ai_closed AS (
    SELECT id FROM wiki_sections WHERE ai_opt_out
    UNION
    SELECT child.id
      FROM wiki_sections child
      JOIN ai_closed parent ON child.parent_section_id = parent.id
)
SELECT id FROM ai_closed
"""

# Статья закрыта от помощника, если ХОТЯ БЫ ОДИН её раздел в закрытом поддереве
# (строгая семантика — см. шапку модуля). Статья в запросе обязана называться
# `a`: так её зовут все потребители — периметр ниже, индекс (wiki/ai/index.py) и
# оба справочника оценщика звонков (call_qa/evaluation/wiki_lookup.py,
# wiki_refs.py). Одно определение на всех: раньше условие было переписано в
# каждом руками, и наследование пришлось бы вписать четыре раза.
AI_SECTION_GATE_SQL = """NOT EXISTS (
       SELECT 1
         FROM wiki_article_sections ai_s
        WHERE ai_s.article_id = a.id
          AND ai_s.section_id IN (""" + AI_CLOSED_SECTIONS_SQL + """))"""

# Какой ПОМЕЧЕННЫЙ раздел закрывает статью — именем. Для метки в выдаче поиска и в
# каталоге (владелец 04.11.2026: «Да, меткой «Старая вики»»): после публикации
# статьи старой вики встали в поиске рядом с живыми, и два «Номера телефонов»
# стали неотличимы. Обход тот же, что у AI_CLOSED_SECTIONS_SQL, только несёт имя
# помеченного раздела: подпапка «Старой вики» называется «actions», и метка с её
# именем ничего бы не объяснила. Пары (раздел, имя) конечны — UNION остановится
# и на петле.
_AI_CLOSED_NAMES_SQL = """
WITH RECURSIVE ai_closed AS (
    SELECT id, name AS closed_by FROM wiki_sections WHERE ai_opt_out
    UNION
    SELECT child.id, parent.closed_by
      FROM wiki_sections child
      JOIN ai_closed parent ON child.parent_section_id = parent.id
)
SELECT s.article_id, min(c.closed_by)
  FROM wiki_article_sections s
  JOIN ai_closed c ON c.id = s.section_id
 WHERE s.article_id = ANY(%(ids)s)
 GROUP BY s.article_id
"""

# Статьи из личного периметра, которые вообще допустимы как источник для ИИ.
# Отдельным запросом, а не условиями внутри _VISIBLE_ARTICLES_SQL: тот запрос —
# единственный источник правды о ЧТЕНИИ, и дописывать в него условия помощника
# значило бы менять смысл чтения ради приставной функции.
_AI_ELIGIBLE_SQL = """
SELECT a.id
  FROM wiki_articles a
 WHERE a.id = ANY(%(candidates)s)
   AND a.status = 'published'
   AND NOT a.strict_mode
   AND NOT a.ai_opt_out
   AND """ + AI_SECTION_GATE_SQL + """
"""


# Снятые с публикации статьи, которые помощник знал бы, будь они опубликованы:
# «В архиве» и «Устарела» (archived, expired) с той же калиткой, что у пригодных,
# кроме условия статуса. Только однажды выпущенные (published_at): черновик,
# убранный в архив, читателю не открывался ни разу, и его названия наружу не
# отдаём — партнёру он ничего не говорит, а «тест» и дубли в списке — шум.
_AI_WITHDRAWN_SQL = """
SELECT a.id
  FROM wiki_articles a
 WHERE a.id = ANY(%(candidates)s)
   AND a.status IN ('archived', 'expired')
   AND a.published_at IS NOT NULL
   AND NOT a.strict_mode
   AND NOT a.ai_opt_out
   AND """ + AI_SECTION_GATE_SQL + """
"""


def read_perimeter(cursor, ctx, *, master_key=True, space_id=None):
    """Субъекты, разрешённые разделы и видимые статьи — за один проход.

    Ровно то, что раньше было локальным _perimeter в routes_articles: вынесено,
    чтобы витрина чтения и помощник считали периметр одной реализацией.

    master_key=False — личный периметр без мастер-ключа администратора вики
    (см. шапку wiki/articles.py).

    space_id СУЖАЕТ периметр до одного пространства — того, что выбрано
    переключателем в шапке. Сужать обязательно ЗДЕСЬ, до расчёта статей, а не
    отфильтровывать разделы во фронте: статья чужого пространства иначе
    доезжает до витрины и попадает в «Без раздела» и «Популярные» — её раздел
    отфильтрован, а сама она нет. Ровно это и случилось на первом прогоне.

    Границу пространства сужение НЕ заменяет: allowed_section_ids уже отсёк
    чужие пространства, и space_id выбирает из СВОИХ. Попросить чужое через
    параметр нельзя — его разделов в периметре просто нет.
    """
    # Субъекты уже посчитаны декоратором wiki_route и лежат в контексте:
    # выводить их второй раз из тех же полей значило бы завести второй
    # источник истины — ровно на таком раздвоении сломалась исходная вика
    # (см. шапку модуля).
    subjects = ctx['subjects']
    sections = queries.allowed_section_ids(cursor, ctx, subjects,
                                           master_key=master_key)
    visible = wiki_articles.visible_article_ids(cursor, ctx, subjects, sections,
                                               master_key=master_key)
    if space_id:
        # Сужать нужно ОБА множества, и статьи — по своим разделам, а не по
        # уже суженному списку: статью видно ещё и по авторству, гостевой
        # ссылке и личному правилу, мимо разделов. Сузишь только разделы —
        # и собственная статья автора из соседней вики останется на витрине.
        sections = queries.sections_of_space(cursor, sections, space_id)
        visible = queries.articles_of_space(cursor, visible, space_id)
    return subjects, sections, visible


def eligible_article_ids(cursor, candidates):
    """Из уже посчитанного периметра оставить пригодные для ИИ.

    Отдельная функция, чтобы её можно было проверить на синтетических данных
    без всей цепочки прав (tests/test_wiki_ai_perimeter.py).
    """
    candidates = sorted(int(x) for x in candidates)
    if not candidates:
        return frozenset()
    cursor.execute(_AI_ELIGIBLE_SQL, {'candidates': candidates})
    return frozenset(row[0] for row in cursor.fetchall())


def ai_closed_names(cursor, article_ids):
    """{id статьи: имя раздела, закрывшего её от помощника} — только закрытые.

    Одним запросом на всю выдачу, а не по строке; пустая выдача до базы не
    доходит — как у eligible_article_ids. Статьи, которые человек видеть не
    вправе, сюда не приходят: на вход идёт уже отфильтрованная выдача.
    """
    ids = sorted({int(x) for x in (article_ids or ())})
    if not ids:
        return {}
    cursor.execute(_AI_CLOSED_NAMES_SQL, {'ids': ids})
    return {int(row[0]): row[1] for row in cursor.fetchall()}


def perimeter_hash(article_ids):
    """Устойчивый отпечаток периметра — для журнала и ответа «почему видит».

    Не кеш-ключ: кеша периметра нет намеренно, весь расчёт — около 1 мс
    серверного времени, а TTL отложил бы отзыв гостевого доступа до перезапуска.
    """
    payload = ','.join(str(x) for x in sorted(article_ids))
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def assistant_perimeter(cursor, ctx, space_id=None):
    """Периметр ИИ-помощника. Мастер-ключ недоступен по построению.

    Возвращает словарь: article_ids (frozenset), section_ids (frozenset),
    hash (str) и read_count — сколько статей человек вправе прочитать глазами.
    Разница read_count и len(article_ids) — это и есть цена рубильника и
    строгого режима, её показываем в /ai/status, чтобы «помощник знает меньше,
    чем я вижу» не выглядело поломкой.

    space_id сужает знание помощника до ОДНОГО пространства — того, что выбрано
    переключателем в шапке. Граница отдела и без него не пускает в чужую вику,
    но у того, кому выдано два пространства, ответ иначе собирался бы из обоих:
    человек спрашивает, находясь в «Тез», и получает абзац из «Таксопарков» —
    вперемешку и без признака, что источник из другой базы знаний.
    """
    _subjects, sections, visible = read_perimeter(cursor, ctx, master_key=False,
                                                  space_id=space_id)
    eligible = eligible_article_ids(cursor, visible)
    return {
        'article_ids': eligible,
        'section_ids': frozenset(sections),
        'read_count': len(visible),
        'hash': perimeter_hash(eligible),
    }


def withdrawn_article_ids(cursor, ctx, space_id=None):
    """Статьи, которые помощник знал бы, будь они опубликованы, а они сняты.

    Для списка статей партнёра (knowledge_api/catalog.py): по нему выбирают тему
    чата и ссылку на инструкцию, и статья, ушедшая в архив, обязана остаться в
    списке с этим статусом, а не пропасть молча — тогда «убрали в архив» не
    отличить от «закрыли доступ». Видимость — тот же запрос, что у чтения, без
    условия статуса (articles.visible_article_ids(any_status=True)); мастер-ключа
    нет, как у assistant_perimeter, и сужение до пространства — то же.
    """
    subjects = ctx['subjects']
    sections = queries.allowed_section_ids(cursor, ctx, subjects, master_key=False)
    visible = wiki_articles.visible_article_ids(cursor, ctx, subjects, sections,
                                               master_key=False, any_status=True)
    if space_id:
        visible = queries.articles_of_space(cursor, visible, space_id)
    candidates = sorted(int(x) for x in visible)
    if not candidates:
        return frozenset()
    cursor.execute(_AI_WITHDRAWN_SQL, {'candidates': candidates})
    return frozenset(row[0] for row in cursor.fetchall())
