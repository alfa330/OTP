# -*- coding: utf-8 -*-
"""Чего партнёру не отдаём, даже если оператору статья открыта: пароли и списки людей.

Разбор журнала ключа Syntony 17.12.2026. Права ключа — права оператора СЗоВ, а в
статьях для оператора лежит и служебное: почты «для входа во все Google таблицы»
с паролями («Ссылки для операторов», «Почта операторов», «Рабочие сайты») ушли
партнёру в 537 ответах, таблицы победителей iPhone-марафона с ФИО, ID водителя и
личным промокодом — в 688. Водителям ИИ их не переслал, но и получать их партнёр
не должен: договор обещает «списки с личными данными в ответ не попадают».

Закрыть статью от ИИ может редактор (тумблер «Поддержка ИИ»), и эти пять закрыты.
Но итоги розыгрыша выходят новой статьёй каждую неделю, и один забытый тумблер
повторил бы утечку. Поэтому ручка проверяет текст сама:

    credentials   рядом со словом «пароль» стоит само его значение;
    people        в статье пять и больше разных людей — по ИИН или ID водителя.

Такая статья для ключа закрыта целиком — в поиске, в списке статей и текстом
(perimeter.scope), — а не одним куском: иначе партнёр видел бы её в списке, а
прочесть не мог. Один-два номера — это образец заполнения в инструкции: статья
нужна, а номера в ней закрываются (mask).

Чего правило НЕ трогает: «введите пароль к ЭЦП», «пароль не подходит» — слово без
значения; БИН компании, park_id в ссылке на кабинет и телефоны — не люди.
"""

import re

# Ссылки во внутреннюю сеть (старая вика, стенды) наружу не нужны и не откроются.
# Этим правилом чистятся и фрагменты поиска, и текст статьи целиком.
PRIVATE_URL = re.compile(
    r'\(?\bhttps?://(?:localhost|127\.|10\.|192\.168\.|172\.(?:1[6-9]|2\d|3[01])\.)[^\s)]*\)?')

CREDENTIALS = 'credentials'
PEOPLE = 'people'
# Сколько разных людей делает статью списком. В образцах заполнения их один-два,
# в таблицах победителей — сорок.
PEOPLE_LIST = 5
HIDDEN = '<скрыто>'

_IIN = r'(?<![\w+])\d{12}(?!\w)'
_DRIVER_ID = r'(?<!\w)[0-9a-f]{32}(?!\w)'
_PERSONAL = re.compile('%s|%s' % (_IIN, _DRIVER_ID))
# Двенадцать цифр после «БИН» — номер компании, 32 знака после «park_id» — парк.
_NOT_A_PERSON = re.compile(r'(?:бин|park_id|парка)\W{0,4}$', re.IGNORECASE)

# Значение пароля — печатные латинские знаки с цифрой вплотную к слову «пароль»:
# «Пароль a1b2c3», «паролей: 1) a1b2c3», «пароль: 123456». Русское слово следом
# («пароль к ЭЦП», «пароль от портала») значением не бывает.
_CREDENTIAL = re.compile(
    r'(?:парол\w*|password|passwd)(?:\s*[:=\-–—]\s*(?:\d\)\s*)?(?=[!-~]*\d)[!-~]{4,}'
    r'|\W{1,3}(?:\d\)\s*)?(?=[!-~]*\d)(?=[!-~]*[a-z])[!-~]{5,})', re.IGNORECASE)


def _people(text):
    """Совпадения личных номеров в тексте — без БИН и номеров парка."""
    value = str(text or '')
    return [found for found in _PERSONAL.finditer(value)
            if not _NOT_A_PERSON.search(value[max(0, found.start() - 16):found.start()])]


def reason(text):
    """Почему текст партнёру не отдаётся: credentials | people | None."""
    if _CREDENTIAL.search(str(text or '')):
        return CREDENTIALS
    if len({found.group(0) for found in _people(text)}) >= PEOPLE_LIST:
        return PEOPLE
    return None


def mask(text):
    """Текст с закрытыми личными номерами — для образцов заполнения."""
    value = str(text or '')
    for found in reversed(_people(value)):
        value = value[:found.start()] + HIDDEN + value[found.end():]
    return value


# Решение по статье меняется только с её текстом, а спрашивают о нём на каждый
# вопрос водителя. Помним его по дате правки: {id: (updated_at, закрыта)}. Память
# своя у каждого процесса — расхождение невозможно, дата правки приходит из базы.
_known = {}

_DATES_SQL = 'SELECT id, updated_at FROM wiki_articles WHERE id = ANY(%(ids)s)'
_TEXTS_SQL = "SELECT id, COALESCE(content_plain, '') FROM wiki_articles WHERE id = ANY(%(ids)s)"


def closed_articles(cursor, article_ids):
    """Статьи из списка, которые партнёру не отдаются, — множество id."""
    ids = sorted({int(value) for value in (article_ids or ())})
    if not ids:
        return set()
    cursor.execute(_DATES_SQL, {'ids': ids})
    dates = {int(row[0]): row[1] for row in cursor.fetchall()}
    fresh = [article_id for article_id, updated_at in dates.items()
             if article_id not in _known or _known[article_id][0] != updated_at]
    if fresh:
        cursor.execute(_TEXTS_SQL, {'ids': fresh})
        for article_id, text in cursor.fetchall():
            _known[int(article_id)] = (dates.get(int(article_id)), reason(text) is not None)
    return {article_id for article_id in dates if _known.get(article_id, (None, False))[1]}
