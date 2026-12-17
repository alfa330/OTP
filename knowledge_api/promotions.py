# -*- coding: utf-8 -*-
"""Акции для партнёра: список одним вызовом, событие об изменении, фрагменты к вопросу.

Владелец 17.12.2026, вариант Б по разбору Syntony: «чтобы Syntony получала все акции
парка одним запросом». На вопрос «какие акции действуют» поиск по кускам статьи
отвечает плохо по природе — отдаёт похожие куски, а не все записи: в среднем пять
действующих из девяти. Справочник (wiki/promotions.py) отвечает целиком:

    GET /api/knowledge/promotions   действующие акции; park_id, city, audience,
                                    profile и date сужают список
    событие promotions.changed      тот же список целиком — вебхуком, в пределах
                                    минуты после правки и в полночь, когда акция
                                    началась или закончилась (catalog.sync)
    kind: promotion                 фрагмент поиска: вопрос про акции получает все
                                    записи парка, вопрос про одну — её

Чего не отдаётся. Архива нет, как и во всей ручке (владелец 16.12.2026): прошедших и
убранных акций в списке нет, дата раньше сегодняшней не принимается. Заметка
оператору (operator_notes) — внутренняя, наружу не уходит ни в одном из трёх видов.
"""

import re

from wiki import parks as wiki_parks
from wiki import promotions as wiki_promotions
from wiki import text as wiki_text
from wiki.ai import currency as ai_currency

from . import catalog, perimeter
from . import parks as park_match

FEED = 'knowledge.promotions'
EVENT_CHANGED = 'promotions.changed'
SOURCE_KIND = 'promotion'
TITLE = 'Акции'

# Коды из документа Syntony — к нашим: их примеры написаны с «new_driver».
ALIASES = {'new_driver': 'new', 'returning_driver': 'returning', 'churned': 'returning',
           'active_driver': 'active'}
AUDIENCE = tuple(code for code, _label in wiki_promotions.AUDIENCE)
PROFILES = tuple(code for code, _label in wiki_promotions.PROFILES)


# ── Чтение и отбор ───────────────────────────────────────────────────────────

def codes(value, known):
    """(коды, ошибка) из параметра запроса: «new,returning». Пусто — без отбора."""
    wanted = [ALIASES.get(part.strip().lower(), part.strip().lower())
              for part in str(value or '').split(',') if part.strip()]
    unknown = [part for part in wanted if part not in known]
    if unknown:
        return None, 'неизвестное значение «%s»; можно: %s' % (unknown[0][:40], ', '.join(known))
    return wanted, None


def load(cursor, *, space_ids):
    """Действующие и запланированные акции пространств ключа."""
    found = []
    for space_id in space_ids:
        found.extend(wiki_parks.list_promotions(cursor, space_id=space_id))
    return found


def runs_on(promo, day):
    """Действует ли акция в этот день. Срок — дни целиком, включая последний."""
    start, end = wiki_promotions.day(promo.get('starts_at')), wiki_promotions.day(promo.get('ends_at'))
    return (start is None or start <= day) and (end is None or day <= end)


def _city(value):
    return ' '.join(wiki_text.fold_kazakh(str(value or '').lower()).split())


def fits(promo, *, park_id=None, city=None, audience=(), profiles=()):
    """Подходит ли акция под отбор. Пустое поле записи — «для всех», а не «ни для кого».

    Акция «только эти парки», все парки которой убраны в архив, не подходит никому:
    пустой parks_included партнёр прочитал бы как «все парки»."""
    if not promo['park_ids'] or (park_id is not None and int(park_id) not in promo['park_ids']):
        return False
    if city and promo['cities']:
        wanted = str(city).strip()
        if wanted.isdigit():
            if int(wanted) not in promo['city_ids']:
                return False
        elif _city(wanted) not in {_city(name) for name in promo['cities']}:
            return False
    return all(not chosen or not promo[name] or set(chosen) & set(promo[name])
               for name, chosen in (('audience', audience), ('profiles', profiles)))


def item(promo, day):
    """Запись справочника → элемент списка. Поля — договор docs/SYNTONY_KNOWLEDGE_API.md."""
    mode, picked = promo['parks_mode'], promo['picked_park_ids']
    start, end = wiki_promotions.day(promo['starts_at']), wiki_promotions.day(promo['ends_at'])
    return {
        'id': int(promo['id']),
        'name': promo['title'],
        'status': 'active' if start is None or start <= day else 'planned',
        'valid_from': start.isoformat() if start else None,
        'valid_to': end.isoformat() if end else None,
        # Включённые — только действующие: номера архивного парка у партнёра нет.
        'parks_included': [value for value in promo['park_ids'] if value in picked]
                          if mode == wiki_promotions.ONLY else [],
        'parks_excluded': list(picked) if mode == wiki_promotions.EXCEPT else [],
        'cities': list(promo['cities']),
        'audience': list(promo['audience']),
        'profiles': list(promo['profiles']),
        'condition': promo['condition'],
        'reward_amount': promo['reward_amount'],
        'reward_text': promo['reward_text'],
        'how_to_join': promo['how_to_join'],
        'details': promo['description'],
        'combinable_group': promo['combinable_group'],
        'driver_text_ru': promo['driver_text_ru'],
        'driver_text_kk': promo['driver_text_kk'],
        'updated_at': catalog.iso(promo['updated_at']),
    }


def document(cursor, promos, *, day):
    """Список с версией: та же версия — тот же список (метка в ETag и в событии)."""
    items = [item(promo, ai_currency.today()) for promo in promos]
    return {'version': catalog.version_of(items), 'generated_at': catalog.generated_at(cursor),
            'date': day.isoformat(), 'count': len(items), 'promotions': items}


def build(cursor, *, key, portal_url=None):
    """Список ключа целиком, на сегодня, по всем паркам — тело события."""
    ctx = perimeter.service_context(cursor, otp_role=key['otp_role'],
                                    department_id=key['department_id'])
    day = ai_currency.today()
    promos = [promo for promo in load(cursor, space_ids=perimeter.spaces(cursor, ctx))
              if runs_on(promo, day) and fits(promo)]
    return document(cursor, promos, day=day)


def sync(cursor, key, *, portal_url):
    return catalog.sync(cursor, key, portal_url=portal_url, build_list=build, feed=FEED,
                        event=EVENT_CHANGED, entries='promotions')


def watch(db, *, portal_url):
    """Сторож списка акций — рядом со сторожем статей, каждую минуту."""
    return catalog.watch(db, portal_url=portal_url, build_list=build, feed=FEED,
                         event=EVENT_CHANGED, entries='promotions')


# ── Фрагменты к вопросу ──────────────────────────────────────────────────────

# Спросили про акции вообще — отвечают все записи парка. Свёртка букв приводит
# казахские слова к русским: «науқан» → «наукан», «сыйақы» → «сыйакы».
_ABOUT = re.compile(
    r'(?<!\w)(?:акци(?!он)\w*|бонус\w*|розыгрыш\w*|конкурс\w*|приз(?:а|ы|ов|ом|у|е|ам|ами)?'
    r'|подарк\w*|подарок|промо|наукан\w*|утыс\w*|сыйлык\w*|сыйакы\w*|жулде\w*)(?!\w)')
_WORD = re.compile(r'[a-zа-я0-9]+')
# Слова названий, которые сами по себе акцию не называют: их в вопросах полно и без
# неё («Hyundai Elantra» — машина водителя, «другая причина», «мото-курьер»). Акция
# узнаётся, когда таких прозвучало всё название: «быстрый старт», «неделя без
# комиссии». Любого другого слова названия довольно: «марафон», «байга», «алтын».
_EVERYDAY = ('быстрый', 'старт', 'приведи', 'друга', 'неделя', 'комиссии', 'тенге',
             'купон', 'мото', 'iphone', 'айфон', 'hyundai', 'elantra', 'электровелосипедов')
# А эти не считаются вовсе — есть почти в каждом названии и в каждом вопросе.
_COMMON = ('акция', 'бонус', 'розыгрыш', 'новый', 'водитель', 'курьер', 'парка', 'такси')


def _normal(text):
    """Нижний регистр, русские буквы, числа одной записью: «5 000», «5к», «5 тыс» → 5000."""
    value = wiki_text.fold_kazakh(str(text or '').lower()).replace('\u00a0', ' ')
    value = re.sub(r'(?<=\d) (?=\d{3}(?!\d))', '', value)
    # «5000 тысяч» — так пишут сами водители, и это тоже пять тысяч.
    value = re.sub(r'(?<!\d)(\d{1,3}) ?(?:к|тыс\w*|мын)(?!\w)', lambda m: m.group(1) + '000', value)
    return value


def _words(text):
    """Слова от четырёх букв и числа от двух цифр."""
    return {word for word in _WORD.findall(_normal(text))
            if (len(word) > 1 if word.isdigit() else len(word) >= 4)}


def _same(one, other):
    """Одно слово в разных формах: расходятся только окончания («байга» — «байги»,
    «электровелосипедов» — «электровелосипед»), но не «электронный»."""
    if one.isdigit() or other.isdigit():
        return one == other
    shared = 0
    for a, b in zip(one, other):
        if a != b:
            break
        shared += 1
    ending = 3 if len(one) > 9 else 2
    return shared >= max(4, len(one) - ending) and len(other) - shared <= 4


def _said(word, asked):
    return any(_same(word, other) for other in asked)


def _is(word, known):
    return any(_same(entry, word) for entry in known)


def _closeness(promo, question):
    """(названа ли акция, насколько запись похожа на вопрос)."""
    asked = _words(question)
    # Уточнение в скобках («Быстрый старт (новички)») никто не произносит.
    title = [word for word in _words(re.sub(r'\([^)]*\)', ' ', promo['title']))
             if not _is(word, _COMMON)]
    strong = [word for word in title if not _is(word, _EVERYDAY)]
    heard = [word for word in title if _said(word, asked)]
    named = any(word in heard for word in strong) or (len(title) > 1 and len(heard) == len(title))
    body = {word for word in _words(' '.join(wiki_promotions.lines(promo))) if not _is(word, _COMMON)}
    return named, 2 * len(heard) + sum(_said(word, asked) for word in body)


def rows(promos, question):
    """Записи справочника к вопросу — строками выборки, ближайшая первой, или [].

    Про акции вообще — все. Иначе только те, чьё название прозвучало: «как
    участвовать в марафоне» — про марафон, а «как вывести деньги» — ни про одну.

    Строки «Парки» в тексте нет: запись уже отобрана за парк запроса, а перечень из
    двенадцати названий — треть её длины."""
    scored = [(promo, *_closeness(promo, question)) for promo in promos]
    if not _ABOUT.search(_normal(question)):
        scored = [entry for entry in scored if entry[1]]
    scored.sort(key=lambda entry: (-entry[2], entry[0]['id']))
    return [{
        'chunk_id': None,
        'article_id': None,
        'record_id': int(promo['id']),
        'title': TITLE,
        'heading_path': promo['title'],
        'text': '\n'.join(wiki_promotions.lines(promo)),
        'brief_text': '\n'.join(wiki_promotions.lines(promo, brief=True)),
        'similarity': None,
        'found_by': [4],
        'source_kind': SOURCE_KIND,
        'park_match': park_match.NAMED if promo['parks_mode'] == wiki_promotions.ONLY
                      else park_match.ALL_PARKS,
        'valid_from': wiki_promotions.day(promo['starts_at']),
        'valid_to': wiki_promotions.day(promo['ends_at']),
        'updated_at': promo['updated_at'],
    } for promo, _named, _score in scored]

def shorten(rows, room):
    """Уместить записи в room знаков, на месте: ближайшая к вопросу остаётся целиком,
    следующие — пока влезают, прочие становятся краткими (brief).

    Ни одна не выпадает, даже если места не хватило и кратким: неполный список на
    «какие акции действуют» — та самая ошибка, ради которой заведён справочник."""
    left = room - sum(len(row['brief_text']) for row in rows)
    for index, row in enumerate(rows):
        extra = len(row['text']) - len(row['brief_text'])
        if index == 0 or extra <= left:
            left -= extra
        else:
            row['text'], row['brief'] = row['brief_text'], True
