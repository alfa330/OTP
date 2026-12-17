# -*- coding: utf-8 -*-
"""Какие куски статей и в каком порядке отдать партнёру. Чистая логика, без базы.

До 17.12.2026 порядок был помощника вики: сперва всё, что нашёл вектор, потом то,
что нашли только слова, и так — ровно до восьми. Шкалы у веток разные, места
добивались посторонним: на «бонус за 20 поездок» приходил «Тариф «Межгород»»
(Syntony, 15.12.2026), а точное совпадение слов стояло последним или не влезало.

Теперь у куска одна оценка: близость к вопросу плюс небольшой вклад слов — доля
от лучшего словесного совпадения. Дальше хвост отрезается по отрыву от лучшего
куска, а не добирается до восьми.

Числа — не на глаз, и не по одному набору. Замер 17.12.2026 на рабочей базе: A — 72
вопроса с известным ответом (42 из материалов Syntony, 30 из журнала ключа), B и C —
по 60 случайных вопросов из журнала, куски размечены отдельной моделью. C — проверка:
выбирали по A и B. Старый порядок здесь — уже с новым фильтром парков (parks.py): сам
фильтр поднял A с 42 до 66.

                                A: ответ есть   B: нужных кусков   C: нужных   знаков
    старый порядок, 8 штук          66 из 72        64 из 92      74 из 116    4 550
    слова 0.05, хвост по отрыву     68 из 72        59 из 92      72 из 116    3 770
    слова 0.02, не меньше пяти      68 из 72        67 из 92      74 из 116    4 030

Вторая строка — первая версия, подобранная по одному A: на свежих вопросах она резала
нужное («способы пополнения» при сильном первом куске) и поднимала длинные скрипты
продаж, в которых слова вопроса просто встречаются чаще.

Не помогло и потому не сделано: слияние по местам (RRF), строка таблицы отдельным
куском, название статьи в каждом куске, своя модель-реранкер (порядок не лучше,
27 секунд на вопрос без видеокарты).

Порога «ниже этого ответа нет» здесь нет намеренно: любой порог, который отсеивает
половину вопросов без ответа, прячет верный ответ у каждого четвёртого вопроса.
"""

# Вклад слов в оценку. Мал намеренно: слова решают спор равных, а не порядок. Без них
# верный кусок A стоит заметно ниже (сумма 1/место 41,9 против 47,6).
WORDS_WEIGHT = 0.02
# Куски дальше этого отрыва от лучшего не отдаются. Пока их меньше LEAST, отрыв вдвое
# больше: при сильном первом куске он отрезал и вторую половину ответа.
TAIL_GAP = 0.076
LEAST = 5
# Порог вектора для кандидатов — ниже, чем у помощника (retrieve.DENSE_FLOOR): хвост
# здесь режет отрыв. Он же — близость куска, у которого вектор ещё не посчитан.
CANDIDATE_FLOOR = 0.60
# Не больше четырёх кусков одной статьи: длинная инструкция иначе вытесняет
# соседей. При трёх терялась «Комиссии за вывод» — четвёртый кусок «Транзакций».
PER_ARTICLE = 4


def _normal(text):
    return ' '.join(str(text or '').split()).lower()


def rate(rows):
    """Проставить relevance (0…1) и отсортировать: лучший первым.

    Без вектора вопроса (поиск по одним словам) оценка — доля словесного
    совпадения: близости нет ни у кого. Кусок, найденный по названию статьи или по
    имени с опиской, встаёт вровень с лучшим: человек назвал вещь прямо."""
    if not rows:
        return []
    top_words = max(float(row.get('score') or 0) for row in rows) or 1.0
    by_meaning = any(row.get('similarity') is not None for row in rows)
    for row in rows:
        words = float(row.get('score') or 0) / top_words
        if by_meaning:
            similarity = row.get('similarity')
            similarity = CANDIDATE_FLOOR if similarity is None else float(similarity)
            row['relevance'] = (similarity + WORDS_WEIGHT * words) / (1 + WORDS_WEIGHT)
        else:
            row['relevance'] = words
    best = max(row['relevance'] for row in rows)
    for row in rows:
        if row.get('title_hit') or row.get('fuzzy_hit'):
            row['relevance'] = best
    return sorted(rows, key=lambda row: -row['relevance'])


def select(rows, *, limit, max_chars, per_article=PER_ARTICLE, gap=TAIL_GAP, least=LEAST):
    """Отобрать из оценённых: (что отдать, {причина: сколько не отдано}).

    Причины: relevance — отстал от лучшего; duplicate — тот же текст уже взят;
    per_article — статья уже дала своё; limit и size — места или знаков больше нет.
    Лучший кусок отдаётся всегда, даже если он один длиннее предела знаков."""
    kept, seen, per, size = [], set(), {}, 0
    dropped = {'relevance': 0, 'duplicate': 0, 'per_article': 0, 'limit': 0, 'size': 0}
    best = rows[0]['relevance'] if rows else 0
    by_meaning = any(row.get('similarity') is not None for row in rows)
    for row in rows:
        text = str(row.get('text') or '')
        article_id = row.get('article_id')
        if by_meaning and row['relevance'] < best - gap * (1 if len(kept) >= least else 2):
            dropped['relevance'] += 1
        elif _normal(text) in seen:
            dropped['duplicate'] += 1
        elif per.get(article_id, 0) >= per_article:
            dropped['per_article'] += 1
        elif len(kept) >= limit:
            dropped['limit'] += 1
        elif kept and size + len(text) > max_chars:
            dropped['size'] += 1
        else:
            seen.add(_normal(text))
            per[article_id] = per.get(article_id, 0) + 1
            size += len(text)
            kept.append(row)
    return kept, {name: count for name, count in dropped.items() if count}
