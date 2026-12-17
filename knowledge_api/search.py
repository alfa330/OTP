# -*- coding: utf-8 -*-
"""Поиск по вопросу партнёра: материал помощника оператора — по одному парку.

Владелец 19.11.2026: ручка знаний для Syntony — «материал как у помощника в
роли оператора, то есть информацию и статьи, которые только для руководителей
и т. д., не передавать». Поэтому фрагменты собирает ТА ЖЕ сборка, что
/api/wiki/ai/search и /ask помощника (wiki/routes_ai.py: directory_rows и
classifier_rows; статьи — wiki/ai/retrieve.search_hybrid), в правах оператора
отдела ключа (perimeter.py), и с парком из запроса:

    registration  куда регистрировать водителя этого парка: город и диспетчерская;
    office        офис из справочника «Офисы» с адресом, телефонами и графиком;
    offices       сводка офисов по городам (вопрос про офисы без города);
    city          комиссии Яндекса в названном городе; cities — таблица по городам;
    park          карточка запрошенного парка: комиссия, офисы и номера, сайт,
                  действующие акции, описание — когда о парке спросили;
    classifier    «Классификатор авто» — какой тариф положен машине;
    promotion     акция парка — запись справочника (promotions.py): про акции
                  вообще спросили — все, про одну — она;
    article       фрагмент статьи из периметра оператора.

Акций отдельными фрагментами у помощника нет: у него они строками в карточке
парка. Партнёру запись — фрагмент, с полями сроков и id (просьба Syntony
15.12.2026, вариант Б владельца 17.12.2026), а карточка приходит без них.

Чего у помощника есть, а здесь нет, — и почему:
  * «Списки Байги»: в них ФИО, номер ВУ и доход водителей — наружу не отдаём;
  * сводка всех парков и карточки парков из слов вопроса: ручка отвечает за
    один парк, чужая комиссия или чужой номер в ответе — ошибка водителю;
  * история разговора: вызов — один вопрос.

Фрагменты статей проходят два сита. Парк (parks.py): строки про чужие парки
выпадают, общие и «все парки, кроме…» остаются. Свежесть — то же правило, что у
помощника (wiki/ai/currency.py), но помощник недействующее лишь помечает, а ручка
его не отдаёт вовсе (drop_outdated): владелец 16.12.2026 — «вытесним с данной
ручки архивные, так как это же не актуальные данные». Порог «есть ли ответ вообще»
(wiki/ai/answer.py: usable_chunks) — тот же, что у помощника: ни один кусок его не
прошёл — статей в ответе нет. Порядок, хвост и объём — ranking.py. Если статей не
осталось и справочники молчат — status no_data.
"""

import logging
import re
from concurrent.futures import ThreadPoolExecutor

from wiki import offices as wiki_offices
from wiki import park_cards as wiki_park_cards
from wiki import routes_ai as assistant
from wiki.ai import answer as ai_answer
from wiki.ai import currency as ai_currency
from wiki.ai import embed as ai_embed
from wiki.ai import retrieve as ai_retrieve

from . import parks as park_match
from . import catalog, perimeter, private, ranking
from . import promotions as park_promotions

DEFAULT_LIMIT = 8
MAX_LIMIT = 20
# Знаков текста в ответе. Предел общий: справочники (карточка парка, акции) входят в
# него, а статьям остаётся не меньше MIN_ARTICLE_CHARS — иначе список из десяти
# акций вытеснил бы инструкцию, о которой тоже спросили. Не влезают — сокращаются
# записи об акциях (promotions.shorten). Прежде в среднем уходило 7 700 знаков, и
# Syntony просила не больше шести тысяч (15.12.2026).
MAX_CHARS = 6000
MIN_CHARS = 1000
MIN_ARTICLE_CHARS = 2500
# Сколько кандидатов приносит каждая ветка поиска (лексика и вектор) — вдвое
# больше, чем у помощника: дальше идут сито парка и свежесть, и они отбрасывают
# много. В статье «Все акции» 17 кусков из 24 — архив, и по вопросу про акцию
# они занимали весь верх векторной выдачи. Вектор перебирается целиком при
# любом LIMIT, так что лишнего это не стоит.
CANDIDATES = 48
# Пул сливается БЕЗ потолка на статью: потолок ставится после сита и свежести.
# Иначе три места статьи «Все акции» занимали архивные куски чужих парков,
# сито их выбрасывало — и действующий кусок той же статьи уже не возвращался.
POOL = 4 * CANDIDATES

# Сколько ждать вектор вопроса. Дольше — ищем словами и говорим об этом (degraded):
# партнёр обрывает вызов через 15 с, и за 16–17.12.2026 так пропало 50 ответов из 4 102 —
# ждали Google. Потоки — ради этого срока; заодно, пока вектор считается, читаются права.
VECTOR_SECONDS = 4.0
_VECTORS = ThreadPoolExecutor(max_workers=8, thread_name_prefix='knowledge-vector')

# Номер ветки поиска → слово в ответе партнёру (wiki/ai/retrieve.py, directory.py).
FOUND_BY = {0: 'words', 1: 'meaning', 2: 'typo', 3: 'title', 4: 'directory'}

# Справочные строки, собранные ЗА запрошенный парк: регистрация отвечает за его
# диспетчерскую, карточка — его (wiki/registration.py, wiki/park_cards.py).
PARK_OWN_KINDS = frozenset(('registration', 'park'))


def clean_text(text):
    """Без внутренних ссылок, личных номеров в образцах и лишних пробелов; переводы
    строк остаются."""
    value = private.mask(private.PRIVATE_URL.sub('', str(text or '')))
    lines = [' '.join(line.split()) for line in value.splitlines()]
    return '\n'.join(line for line in lines if line).strip()


def load_parks(cursor, space_ids):
    """Парки пространств ключа — для /parks и для распознавания в тексте."""
    ids = sorted({int(value) for value in space_ids}) or [-1]
    cursor.execute(
        """
        SELECT id, slug, name, city, status, space_id
          FROM wiki_taxi_parks
         WHERE space_id = ANY(%s)
         ORDER BY status, position, id
        """,
        (ids,),
    )
    return [{'id': int(row[0]), 'slug': row[1], 'name': row[2], 'city': row[3],
             'status': row[4], 'space_id': int(row[5]) if row[5] is not None else None}
            for row in cursor.fetchall()]


def resolve_park(cursor, *, spaces, park_id=None, park=None):
    """Парк по id либо по slug/названию (без учёта регистра) — только в
    пространствах ключа. None — не найден или ключу не открыт.

    Граница пространства стоит в самом запросе, как у всех чтений справочника
    вне вики (tests/test_wiki_directory_space.py): парк чужой вики для ключа не
    существует, а не «найден, но закрыт»."""
    ids = sorted({int(value) for value in spaces}) or [-1]
    if park_id is not None:
        cursor.execute(
            """
            SELECT id, slug, name, city, status, space_id
              FROM wiki_taxi_parks
             WHERE id = %(id)s AND space_id = ANY(%(spaces)s)
            """,
            {'id': int(park_id), 'spaces': ids},
        )
    else:
        value = ' '.join(str(park or '').split())
        if not value:
            return None
        cursor.execute(
            """
            SELECT id, slug, name, city, status, space_id
              FROM wiki_taxi_parks
             WHERE space_id = ANY(%(spaces)s)
               AND (lower(slug) = lower(%(value)s) OR lower(name) = lower(%(value)s))
             ORDER BY (status = 'active') DESC, id
             LIMIT 1
            """,
            {'value': value, 'spaces': ids},
        )
    row = cursor.fetchone()
    if not row:
        return None
    return {'id': int(row[0]), 'slug': row[1], 'name': row[2], 'city': row[3],
            'status': row[4], 'space_id': int(row[5]) if row[5] is not None else None}


def narrow_offices(rows, offices, park):
    """Офисы справочника — через сито парка (решения владельца 29.10.2026).

    Офис, привязанный к запрошенному парку или ко всем паркам, — named; офис без
    единой привязки — общий (general), отдаём; офис, привязанный только к чужим
    паркам, — чужой, не отдаём. Партнёрская точка (брендирование и т. п.) — не
    офис таксопарка, и партнёру это говорится прямо: office.kind = partner.
    Регистрация и карточка собраны за запрошенный парк — named; прочие
    справочные строки — general.
    """
    by_id = {int(office['id']): office for office in offices}
    kept = []
    for row in rows:
        if row.get('source_kind') != 'office':
            row.setdefault('park_match', park_match.NAMED
                           if row.get('source_kind') in PARK_OWN_KINDS else park_match.GENERAL)
            kept.append(row)
            continue
        office = by_id.get(int(row['ref_id'])) if row.get('ref_id') is not None else None
        if office is None:
            row['park_match'] = park_match.GENERAL
            kept.append(row)
            continue
        links = {int(item['park_id']) for item in office.get('parks') or []
                 if item.get('park_id') is not None}
        if office.get('all_parks') or int(park['id']) in links:
            row['park_match'] = park_match.NAMED
        elif links:
            continue
        else:
            row['park_match'] = park_match.GENERAL
        row['office'] = {
            'id': int(office['id']),
            'kind': 'partner' if office.get('kind') == 'partner' else 'park',
            'partner_label': office.get('partner_label') or None,
        }
        kept.append(row)
    return kept


def office_sieve(cursor, space_id, park):
    """Сито офисов для сборки помощника (routes_ai.directory_rows(narrow=…)).

    Справочник офисов читается, только если среди строк есть офис. Не
    прочитался — офисы не отдаются вовсе: чей офис, тогда не проверить, а
    чужой адрес в ответе водителю хуже, чем никакого (остальные строки
    остаются)."""
    def narrow(rows):
        if not any(row.get('source_kind') == 'office' for row in rows):
            return narrow_offices(rows, [], park)
        cursor.execute('SAVEPOINT knowledge_offices')
        try:
            offices = wiki_offices.list_offices(cursor, day=wiki_offices.office_today(),
                                                space_id=space_id)
        except Exception:                                # noqa: BLE001
            cursor.execute('ROLLBACK TO SAVEPOINT knowledge_offices')
            logging.exception('knowledge_api: справочник офисов не прочитан — офисы не отданы')
            return narrow_offices([row for row in rows if row.get('source_kind') != 'office'],
                                  [], park)
        cursor.execute('RELEASE SAVEPOINT knowledge_offices')
        return narrow_offices(rows, offices, park)
    return narrow


def fragment(rank, row, on_date=None):
    """Строка выборки → фрагмент ответа партнёру. Поля — контракт документа.

    outdated / outdated_note — пометка свежести помощника (currency.chunk_currency):
    outdated — фрагмент целиком не действует (архив или все сроки прошли);
    outdated_note — та же строка, что видит модель помощника. Истекла только
    часть сроков — outdated нет, а пометка просит сверить даты по строкам:
    иначе ИИ партнёра выбросил бы и живые строки таблицы акций."""
    chunk_id = row.get('chunk_id')
    found_by = [FOUND_BY.get(code, str(code)) for code in (row.get('found_by') or [])]
    state = ai_currency.chunk_currency(row, on_date)
    item = {
        'rank': rank,
        'kind': row.get('source_kind') or 'article',
        'article_id': row.get('article_id'),
        'title': row.get('title'),
        'heading': clean_text(row.get('heading_path')) or None,
        'text': clean_text(row.get('text')),
        'chunk_id': int(chunk_id) if isinstance(chunk_id, int) and chunk_id > 0 else None,
        'score': _rounded(row.get('score')),
        'similarity': _rounded(row.get('similarity')),
        'relevance': _rounded(row.get('relevance')),
        'found_by': found_by,
        'park_match': row.get('park_match') or park_match.GENERAL,
        'outdated': bool(state['stale'] and not state.get('partial')),
        'outdated_note': state['note'] or None,
        'updated_at': catalog.iso(row.get('updated_at')),
    }
    if row.get('record_id') is not None:
        item['record_id'] = int(row['record_id'])
        item['brief'] = bool(row.get('brief'))
        for name in ('valid_from', 'valid_to'):
            item[name] = row[name].isoformat() if row.get(name) else None
    if row.get('office'):
        office = dict(row['office'])
        if office.get('kind') == 'partner':
            office['note'] = 'Партнёрская точка, не офис таксопарка'
        item['office'] = office
    return item


def _rounded(value):
    try:
        return round(float(value), 4) if value is not None else None
    except (TypeError, ValueError):
        return None


def journal_fragments(fragments):
    """Что отдали — для журнала: без текста, только ссылки на источники."""
    return [{'rank': item['rank'], 'kind': item['kind'], 'article_id': item.get('article_id'),
             'title': item.get('title'), 'heading': item.get('heading'),
             'chunk_id': item.get('chunk_id'), 'score': item.get('score'),
             'similarity': item.get('similarity'), 'relevance': item.get('relevance'),
             'record_id': item.get('record_id'), 'park_match': item.get('park_match')}
            for item in fragments]


def awaited_vector(pending):
    """(вектор вопроса, None) или (None, причина) — тогда ищем словами."""
    try:
        return pending.result(timeout=VECTOR_SECONDS), None
    except Exception as error:                           # noqa: BLE001
        if not pending.done():
            reason = 'не посчитан за %g с' % VECTOR_SECONDS
        else:
            reason = str(error).splitlines()[0][:200] if str(error) else type(error).__name__
        logging.warning('knowledge_api: вектор вопроса не посчитан, ищем словами: %s', reason)
        return None, reason


def _empty(status, park=None):
    return {'status': status, 'park': park_public(park) if park else None, 'fragments': [],
            'notes': [], 'degraded': False, 'vector_error': None, 'branches': {},
            'perimeter': None, 'today': None, 'filtered': {}, 'kb_version': None}


def _count(rows, kinds):
    return sum(1 for row in rows if row.get('source_kind') in kinds)


def _size(rows):
    return sum(len(str(row.get('text') or '')) for row in rows)


def outdated(row, on_date=None):
    """Фрагмент целиком не действует — то же, что поле outdated партнёру."""
    state = ai_currency.chunk_currency(row, on_date)
    return bool(state['stale'] and not state.get('partial'))


def drop_outdated(rows, on_date=None):
    """Куски статей без недействующих: (оставшиеся, сколько выброшено).

    Разбор 15.12.2026: на «бонус 5000 тенге за 20 поездок» верх выдачи занимали
    куски «ВСЕ ПАРКИ АРХИВ» — архивные строки похожи на вопрос сильнее, чем
    действующая таблица, и вытесняли её. Владелец 16.12.2026: «вытесним с данной
    ручки архивные, так как это же не актуальные данные» — без исключения и для
    вопроса «а была ли акция …»: водителю такой ответ даёт оператор.

    Выбрасывается то же, что раньше уходило с outdated: true, — архив (тумблер
    или ярлык в названии и пути заголовков) и кусок, где прошли ВСЕ сроки. Кусок,
    где истекла только часть сроков, остаётся: в нём есть живые строки, а
    пометка outdated_note просит сверить даты (см. fragment)."""
    kept = [row for row in rows if not outdated(row, on_date)]
    return kept, len(rows) - len(kept)


# Строка описания парка с прошедшим сроком: park_cards._dated ставит в её начало
# «(срок истёк дд.мм.гггг)». Помощник видит её с этой пометкой, ручка не отдаёт.
_EXPIRED_LINE = re.compile(r'^\(срок истёк \d{2}\.\d{2}\.\d{4}\) ')


def drop_expired_lines(row):
    """Карточка парка без строк с прошедшим сроком; прочие строки — как есть."""
    if row.get('source_kind') != 'park':
        return row
    lines = [line for line in str(row.get('text') or '').split('\n')
             if not _EXPIRED_LINE.match(line)]
    return dict(row, text='\n'.join(lines))


def with_scores(cursor, found, query_vector):
    """Строки гибрида с обеими оценками у каждой: словесной и смысловой.

    Слияние веток оставляет куску только ту, чью строку взяло первой, а порядок
    здесь — по их сумме (ranking.rate)."""
    words = found.get('word_scores') or {}
    rows = [dict(row, score=words.get(row['chunk_id'], row.get('score'))) for row in found['rows']]
    missing = [row['chunk_id'] for row in rows if row.get('similarity') is None]
    if missing and query_vector:
        # Под савпоинтом: это уточнение порядка, и его сбой не должен отнимать ответ.
        cursor.execute('SAVEPOINT knowledge_similarity')
        try:
            near = ai_retrieve.similarities(cursor, chunk_ids=missing, query_vector=query_vector)
        except Exception:                                # noqa: BLE001
            cursor.execute('ROLLBACK TO SAVEPOINT knowledge_similarity')
            logging.exception('knowledge_api: близость найденного словами не досчитана')
            near = {}
        else:
            cursor.execute('RELEASE SAVEPOINT knowledge_similarity')
        for row in rows:
            if row.get('similarity') is None:
                row['similarity'] = near.get(row['chunk_id'])
    return rows


_DATES_SQL = 'SELECT id, updated_at FROM wiki_articles WHERE id = ANY(%(ids)s)'


def stamp_dates(cursor, rows):
    """Дата последней правки — фрагментам статей."""
    ids = sorted({int(row['article_id']) for row in rows if row.get('article_id')})
    if not ids:
        return
    cursor.execute(_DATES_SQL, {'ids': ids})
    dates = {int(row[0]): row[1] for row in cursor.fetchall()}
    for row in rows:
        if row.get('article_id') and row.get('updated_at') is None:
            row['updated_at'] = dates.get(int(row['article_id']))


def promotion_rows(cursor, question, *, space_id, park, day):
    """Акции парка к вопросу — или []. Под савпоинтом, как прочие справочники: их
    сбой не должен отнимать у водителя ответ по статьям."""
    cursor.execute('SAVEPOINT knowledge_promotions')
    try:
        promos = [promo for promo in park_promotions.load(cursor, space_ids=[space_id])
                  if park_promotions.runs_on(promo, day)
                  and park_promotions.fits(promo, park_id=park['id'])]
        rows = park_promotions.rows(promos, question)
    except Exception:                                    # noqa: BLE001
        cursor.execute('ROLLBACK TO SAVEPOINT knowledge_promotions')
        logging.exception('knowledge_api: справочник акций не прочитан — акции не отданы')
        return []
    cursor.execute('RELEASE SAVEPOINT knowledge_promotions')
    return rows


def run(cursor, *, key, question, park_id=None, park=None, limit=DEFAULT_LIMIT, embed=None,
        on_date=None, max_chars=MAX_CHARS):
    """Ответ на вопрос партнёра.

    status: ok | no_data | park_not_found (нет в пространствах ключа) |
    park_unavailable (есть, но в архиве). Парк ищется ПОСЛЕ того, как известны
    пространства ключа: границу держит сам запрос (resolve_park).

    on_date — «сегодня» для пометок свежести; параметр ради тестов."""
    limit = max(1, min(int(limit or DEFAULT_LIMIT), MAX_LIMIT))
    day = on_date or ai_currency.today()
    ctx = perimeter.service_context(cursor, otp_role=key['otp_role'],
                                    department_id=key['department_id'])
    space_ids = perimeter.spaces(cursor, ctx)
    found_park = resolve_park(cursor, spaces=space_ids, park_id=park_id, park=park)
    if found_park is None:
        return _empty('park_not_found')
    park = found_park
    if park.get('status') != 'active':
        return _empty('park_unavailable', park)
    space_id = park['space_id']
    pending = _VECTORS.submit(embed or ai_embed.embed_query, question)
    scope = perimeter.scope(cursor, ctx, space_id)
    article_ids = scope['article_ids']
    query_vector, vector_error = awaited_vector(pending)

    # Порядок важен: сито парка и свежесть — до оценки и отбора, иначе места и
    # отрыв от лучшего считались бы по кускам, которые потом выпадут.
    found = ai_retrieve.search_hybrid(
        cursor, article_ids=article_ids, query=question, query_vector=query_vector,
        limit=POOL, per_article=POOL, candidates=CANDIDATES,
        min_similarity=ranking.CANDIDATE_FLOOR)

    matcher = park_match.ParkMatcher(load_parks(cursor, [space_id]))
    kept = []
    dropped = 0
    for row in with_scores(cursor, found, query_vector):
        verdict = matcher.classify(park['id'], row.get('text'), title=row.get('title'),
                                   heading=row.get('heading_path'), question=question)
        if verdict not in park_match.KEEP:
            dropped += 1
            continue
        row['park_match'] = verdict
        kept.append(row)
    current, dropped_outdated = drop_outdated(kept, day)
    if not ai_answer.usable_chunks(current):
        current = []

    # Справочники — сборкой помощника, в том же порядке: регистрация, офисы и
    # города, карточка парка. Парк из запроса известен заранее.
    directory = [drop_expired_lines(row) for row in assistant.directory_rows(
        cursor, ctx, question, space_id, park={'id': park['id'], 'name': park['name']},
        narrow=office_sieve(cursor, space_id, park), promotions=False)]
    # Карточка «Парков» встаёт ПОСЛЕ сита офисов и метки от него не получает:
    # она, как и регистрация, собрана за запрошенный парк.
    for row in directory:
        row.setdefault('park_match', park_match.NAMED if row.get('source_kind') in PARK_OWN_KINDS
                       else park_match.GENERAL)
    cars = assistant.classifier_rows(cursor, question, article_ids)
    for row in cars:
        row.setdefault('park_match', park_match.GENERAL)

    # Акции — первыми: спросили про них, и запись обязана стоять на виду, а не за
    # карточкой парка и офисами.
    promos = promotion_rows(cursor, question, space_id=space_id, park=park, day=day)
    if promos and wiki_park_cards.analyze(question)['park_facts'] == {'promo'}:
        # Спросили только об акциях: записи уже ответили, а карточка парка заняла бы
        # полторы тысячи знаков описанием.
        directory = [row for row in directory if row.get('source_kind') != 'park']
    floor = min(MIN_ARTICLE_CHARS, int(max_chars))
    park_promotions.shorten(promos, int(max_chars) - floor - _size(directory + cars))
    directory = promos + directory
    articles, tail = ranking.select(
        ranking.rate(current), limit=limit,
        max_chars=max(int(max_chars) - _size(directory + cars), floor))

    rows = directory + cars + articles
    stamp_dates(cursor, rows)
    fragments = [fragment(position, row, day) for position, row in enumerate(rows, start=1)]
    notes = []
    others = matcher.others_in(park['id'], question)
    if others:
        notes.append('В вопросе назван другой таксопарк (%s); ответ ограничен парком «%s».'
                     % (', '.join(others), park['name']))
    strangers = matcher.strangers_in(question)
    if strangers:
        notes.append('%s — отдельный таксопарк не из вашего списка: фрагменты о нём отданы, '
                     'потому что о нём спросили.' % ', '.join(strangers))
    filtered = {'other_park': dropped, 'outdated': dropped_outdated, **tail}
    return {
        'status': 'ok' if fragments else 'no_data',
        'park': park_public(park),
        'fragments': fragments,
        'notes': notes,
        'degraded': found['degraded'],
        'vector_error': vector_error,
        'branches': dict(found['branches'], directory=len(directory),
                         registration=_count(directory, ('registration',)),
                         park=_count(directory, ('park',)), promotion=len(promos),
                         classifier=len(cars), dropped_other_park=dropped,
                         dropped_outdated=dropped_outdated),
        # Сколько кандидатов не отдано и почему — чтобы спорный ответ разбирали по
        # числам, а не догадками (просьба Syntony 15.12.2026).
        'filtered': {name: count for name, count in filtered.items() if count},
        'kb_version': catalog.base_version(cursor, space_id),
        'perimeter': {'articles': len(article_ids), 'hash': scope['hash'], 'space_id': space_id},
        'today': day.isoformat(),
    }


def park_public(park):
    return {'id': park['id'], 'slug': park.get('slug'), 'name': park.get('name')}
