# -*- coding: utf-8 -*-
"""Нарезка статьи вики на куски для ИИ-помощника.

Резать приходится по HTML (полю content), а НЕ по content_plain: там каждый тег
заменён одним пробелом (wiki/sanitize.py:174), поэтому ни абзацев, ни заголовков
в нём нет — структурно резать нечего.

Границы кусков — h1/h2/h3. h4 в границы НЕ входит намеренно: в корпусе на
10.08.2026 их 260 при 144 h1, и 130 из них сидят в одной статье «Брендирование».
Слепой сплит по h1–h4 даёт 411 сегментов с медианой 165 символов — такие куски
бесполезны и модели, и человеку. Нарезка по h1–h3 со склейкой мелких секций даёт
около 180 кусков с медианой примерно 1 000 символов.

Мелкие секции склеиваются со следующими, а не выбрасываются: заголовок сам по
себе несёт смысл («Залог», «Ограничения»), и он остаётся строкой внутри куска.

Таблицы разворачиваются в строки «поле: значение» ДО снятия тегов (см.
wiki/ai/tables.py) и рвутся только по границе строки таблицы.

Подпись таблицы — абзац, целиком набранный жирным, прямо перед таблицей, —
тоже граница куска и звено пути заголовков, на ступень ниже последнего
настоящего заголовка. Разбор 15.12.2026: в «Все акции» таблица действующих
акций подписана не заголовком, а <p><strong>Актуальные акции 2026</strong></p>,
и её строки уезжали в кусок «Розыгрыши Такси.Про 2026» вместе с розыгрышем
велосипедов: «Быстрый старт» не находился даже прямым вопросом.
"""

import re

from bs4 import BeautifulSoup

from .tables import serialize_table

# Целевой и предельный размер куска в символах. Цель ~1 100: на замерах вопросов
# операторов кусок такого размера содержит законченную мысль и оставляет запас
# на 5-8 кусков в контексте при минутном лимите провайдера.
TARGET_CHARS = 1100
HARD_CAP_CHARS = 2000
MIN_CHARS = 200

_HEADING_LEVELS = {'h1': 1, 'h2': 2, 'h3': 3, 'h4': 4}
_BOUNDARY_LEVELS = (1, 2, 3)
_CONTAINERS = {'div', 'section', 'article', 'main', 'details', 'body', 'html'}
_SKIP = {'script', 'style', 'img', 'svg', 'figure', 'br', 'hr', 'input'}
_ACK_TRUE = re.compile(r'^(true|1)$', re.I)
# Подпись таблицы — короткая: длиннее это уже фраза, набранная жирным. Фраза
# кончается точкой, а подпись — нет («Актуальные акции 2026», «Тарифы:»).
_CAPTION_MAX_CHARS = 120
_SENTENCE_END = ('.', '!', '?', '…')
_BOLD = ('strong', 'b')


def _is_note(tag):
    """Блок-заметка редактора (data-wiki-block="note")."""
    return str(tag.get('data-wiki-block') or '') == 'note'


def _badge_level(stack):
    """Уровень заголовка-пометки: на полступени ниже последнего настоящего
    заголовка — его закроет только заголовок не глубже этого раздела."""
    real = [item[0] for item in stack if not item[2]]
    return (max(real) if real else 0) + 0.5


def _all_bold(tag):
    """Весь видимый текст абзаца — внутри <strong>/<b>."""
    seen = False
    for piece in tag.find_all(string=True):
        if not str(piece).strip():
            continue
        node = piece.parent
        while node is not None and node is not tag and node.name not in _BOLD:
            node = node.parent
        if node is None or node is tag:
            return False
        seen = True
    return seen


def _next_element(tag):
    """Следующий элемент-сосед; текст между ними — значит, не «прямо перед»."""
    sibling = tag.next_sibling
    while sibling is not None:
        if getattr(sibling, 'name', None):
            return sibling
        if str(sibling).strip():
            return None
        sibling = sibling.next_sibling
    return None


def _is_table_caption(tag):
    """Абзац — подпись таблицы: целиком жирный, короткий, без точки, и сразу за
    ним таблица (или обёртка, первым элементом которой стоит таблица)."""
    text = _clean(tag.get_text(' ', strip=True))
    if not text or len(text) > _CAPTION_MAX_CHARS or text.endswith(_SENTENCE_END):
        return False
    if not _all_bold(tag):
        return False
    following = _next_element(tag)
    if following is None:
        return False
    if following.name == 'table':
        return True
    first = following.find(True, recursive=False) if following.name == 'div' else None
    return first is not None and first.name == 'table'


def _is_ack_required(tag):
    value = tag.get('data-required-for-ack')
    if value is None:
        return False
    if value is True:                       # булев атрибут без значения
        return True
    return bool(_ACK_TRUE.match(str(value).strip()))


def _clean(text):
    return ' '.join(str(text or '').split())


# Схемы, у которых адрес имеет смысл вне интерфейса портала. Относительные
# ссылки (/api/wiki/file/...) сюда НЕ входят: ответ помощника открывается с
# домена GitHub Pages, и такой адрес там указывал бы в никуда.
_USEFUL_SCHEME = ('http://', 'https://', 'mailto:', 'tel:')


def _inline_links(soup):
    """Вписать адрес ссылки в текст: «ярлык (адрес)».

    Без этого адрес до помощника не доходит ВООБЩЕ: куски строятся из текста, а
    get_text() выбрасывает href. В корпусе 210 ссылок в 21 статье, и все они для
    помощника выглядели как обычные слова — отсюда «прямой ссылки в статьях нет»
    на вопрос, ответ на который в статье есть.

    Адрес дописывается только когда он полезен получателю: пустые и «#» ссылки
    пропускаются (в статье про акции такая ровно одна, и она именно «#»), как и
    внутренние относительные адреса.
    """
    for anchor in soup.find_all('a'):
        href = str(anchor.get('href') or '').strip()
        if not href.lower().startswith(_USEFUL_SCHEME):
            continue
        label = ' '.join(anchor.get_text(' ', strip=True).split())
        # У mailto/tel ярлык обычно и есть сам адрес — сравниваем без схемы,
        # иначе выходит «help@itaxi.kz (mailto:help@itaxi.kz)».
        bare = href.split(':', 1)[1] if href.lower().startswith(('mailto:', 'tel:')) else href
        if href in label or bare in label:
            continue
        anchor.string = f'{label} ({href})' if label else href


def parse_blocks(html):
    """HTML → плоская последовательность блоков в порядке документа.

    Блок — словарь: kind ('heading' | 'caption' | 'text'), level (для
    заголовков), text, ack (лежит ли блок внутри обязательного к ознакомлению).
    caption — подпись таблицы (_is_table_caption); уровень ей назначает нарезка
    по текущему пути заголовков.
    Отдельный проход, чтобы нарезку можно было проверить без разбора HTML.
    """
    soup = BeautifulSoup(str(html or ''), 'html.parser')
    _inline_links(soup)
    blocks = []

    def walk(node, ack, note=False):
        for child in node.children:
            name = getattr(child, 'name', None)
            if name is None:                        # текстовый узел
                text = _clean(child)
                if text:
                    blocks.append({'kind': 'text', 'level': 0,
                                   'text': text, 'ack': ack})
                continue
            if name in _SKIP:
                continue

            child_ack = ack or _is_ack_required(child)

            if name in _HEADING_LEVELS:
                text = _clean(child.get_text(' ', strip=True))
                if text:
                    blocks.append({'kind': 'heading',
                                   'level': _HEADING_LEVELS[name],
                                   'text': text, 'ack': child_ack, 'note': note})
                continue

            if name == 'table':
                for line in serialize_table(child):
                    blocks.append({'kind': 'text', 'level': 0,
                                   'text': line, 'ack': child_ack})
                continue

            if name == 'summary':
                # Заголовок раскрывашки: в путь заголовков попадает, но границей
                # куска не служит — иначе 35 раскрывашек нарубили бы огрызков.
                text = _clean(child.get_text(' ', strip=True))
                if text:
                    blocks.append({'kind': 'heading', 'level': 4,
                                   'text': text, 'ack': child_ack})
                continue

            if name == 'details' and child.find('summary') is None:
                # Разметка редактора держит заголовок раскрывашки в data-title и
                # не всегда рисует <summary>. Без этой ветки такой блок попадал
                # бы в индекс без своего названия.
                title = _clean(child.get('data-title'))
                if title:
                    blocks.append({'kind': 'heading', 'level': 4,
                                   'text': title, 'ack': child_ack})
                walk(child, child_ack, note)
                continue

            if name in _CONTAINERS:
                walk(child, child_ack, note or _is_note(child))
                continue

            if name == 'p' and _is_table_caption(child):
                blocks.append({'kind': 'caption', 'level': 0,
                               'text': _clean(child.get_text(' ', strip=True)),
                               'ack': child_ack})
                continue

            text = _clean(child.get_text(' ', strip=True))
            if text:
                blocks.append({'kind': 'text', 'level': 0,
                               'text': text, 'ack': child_ack})

    walk(soup, False)
    return blocks


# Что остаётся содержимым и без текста: картинка или таблица в разделе.
_MEDIA = ('img', 'video', 'iframe', 'svg', 'table', 'figure')


def _has_content(node):
    """Есть ли что показать: текст, картинка или таблица. Пустой абзац — нет."""
    if getattr(node, 'name', None) is None:
        return bool(str(node).strip())
    return bool(node.get_text(strip=True)) or node.name in _MEDIA or node.find(_MEDIA) is not None


def drop_sections(html, dropped):
    """HTML без разделов, путь заголовков которых dropped(путь) признаёт лишним.

    Нужна ручке знаний: текст статьи для партнёра отдаётся без архивных
    разделов («Акции СМЗ > ВСЕ ПАРКИ АРХИВ» в «Все акции»), ровно тех, чьи куски
    не отдаёт поиск. Поэтому путь ведётся ТАК ЖЕ, как в parse_blocks и
    chunk_article: h1–h4, заголовок раскрывашки (summary, data-title) и подпись
    таблицы — на ступень ниже последнего настоящего заголовка. Заголовок внутри
    обёртки (h4 в блоке-заметке) действует и после неё — по порядку документа, а
    заголовок-пометка (в заметке, и dropped его признаёт) — до конца своего
    раздела, как badge у chunk_article: «СТАРАЯ ИНФОРМАЦИЯ» в начале «8. Бонусные
    программы» уносит и подразделы 8.1 и 8.2, а не одну себя.

    Удаляется лист, стоящий под лишним путём, и сам заголовок, который делает
    путь лишним; затем обёртки, оставшиеся без текста и без картинок и таблиц, и
    заголовки, под которыми после удаления ничего не осталось (только те, чьё
    содержимое удалено, — пустой заголовок автора не трогается).

    Возвращает (html, сколько узлов удалено)."""
    soup = BeautifulSoup(str(html or ''), 'html.parser')
    stack = []                  # [(level, text, caption, node)]
    doomed, order, emptied = [], [], set()

    def is_dropped():
        return bool(stack) and bool(dropped(' > '.join(item[1] for item in stack)))

    def doom(node):
        doomed.append(node)
        emptied.update(id(item[3]) for item in stack if item[3] is not None)

    def leaf(node):
        if is_dropped():
            doom(node)
        elif _has_content(node):
            order.append(('content', 0, node))

    def heading(node, level, text, caption=False, badge=False):
        nonlocal stack
        if caption:
            stack = [item for item in stack if not item[2]]
            level = (max(item[0] for item in stack) if stack else 0) + 1
        else:
            if badge:
                level = _badge_level(stack)
            stack = [item for item in stack if item[0] < level and not item[2]]
        stack.append((level, text, caption, node))
        if node is None:            # data-title раскрывашки: узла заголовка нет
            return
        if is_dropped():
            doom(node)
        else:
            order.append(('heading', level, node))

    def walk(node, note=False):
        for child in list(node.children):
            name = getattr(child, 'name', None)
            if name is None:
                if str(child).strip():
                    leaf(child)
                continue
            if name in ('script', 'style'):
                continue
            if name in _HEADING_LEVELS or name == 'summary':
                text = _clean(child.get_text(' ', strip=True))
                if text:
                    heading(child, _HEADING_LEVELS.get(name, 4), text,
                            badge=note and name in _HEADING_LEVELS and bool(dropped(text)))
                continue
            if name == 'details' and child.find('summary') is None:
                title = _clean(child.get('data-title'))
                if title:
                    heading(None, 4, title)
                walk(child, note)
                continue
            if name in _CONTAINERS:
                walk(child, note or _is_note(child))
                continue
            if name == 'p' and _is_table_caption(child):
                heading(child, 0, _clean(child.get_text(' ', strip=True)), caption=True)
                continue
            leaf(child)

    walk(soup)
    for node in doomed:
        node.extract()
    # Обёртки (заметка, раскрывашка), от которых ничего не осталось.
    for tag in reversed(soup.find_all(sorted(_CONTAINERS - {'body', 'html'}))):
        if not tag.get_text(strip=True) and tag.find(_MEDIA) is None:
            tag.decompose()
    # Заголовки, под которыми после удаления пусто: следом — заголовок не ниже
    # его уровня или конец статьи.
    alive = [item for item in order if item[2].parent is not None]
    for index, (kind, level, node) in enumerate(alive):
        if kind != 'heading' or id(node) not in emptied:
            continue
        following = next((item for item in alive[index + 1:]
                          if item[0] == 'content' or item[1] <= level), None)
        if following is None or following[0] == 'heading':
            node.extract()
    return str(soup), len(doomed)


def _split_long(line):
    """Строка длиннее предела — режем по границам слов, а не по символам."""
    words = line.split(' ')
    out, current = [], ''
    for word in words:
        if current and len(current) + 1 + len(word) > HARD_CAP_CHARS:
            out.append(current)
            current = word
        else:
            current = f'{current} {word}'.strip()
    if current:
        out.append(current)
    return out


def _dedupe(lines):
    """Убрать повторы подряд идущих одинаковых строк.

    Разметка раскрывашек держит название и в data-title, и внутри блока, поэтому
    заголовок приходит дважды. Для модели повтор не несёт ничего, а токены в
    контексте — самый дефицитный ресурс (лимит провайдера минутный).
    """
    out = []
    for line in lines:
        if not out or _clean(out[-1]).lower() != _clean(line).lower():
            out.append(line)
    return out


def _emit(lines, path, ack, chunks):
    """Накопленные строки → один или несколько кусков."""
    pieces, current, size = [], [], 0
    for line in _dedupe(lines):
        for part in ([line] if len(line) <= HARD_CAP_CHARS else _split_long(line)):
            if current and size + len(part) + 1 > HARD_CAP_CHARS:
                pieces.append(current)
                current, size = [], 0
            current.append(part)
            size += len(part) + 1
            if size >= TARGET_CHARS:
                pieces.append(current)
                current, size = [], 0
    if current:
        pieces.append(current)

    for piece in pieces:
        text = '\n'.join(piece).strip()
        if text:
            chunks.append({'heading_path': path, 'text': text,
                           'requires_ack': ack})


def chunk_article(html, fallback_text=None, *, badge=None):
    """Статью — в список кусков: heading_path, text, requires_ack.

    badge(текст) — признак заголовка-пометки: заголовок ВНУТРИ блока-заметки,
    для которого badge истинен, держится в пути до конца своего раздела, вместе
    с подразделами, а не до следующего заголовка. Индекс передаёт сюда ярлык
    архива (currency.historical_label). Разбор 16.12.2026: в статье про Anytime
    раздел «8. Бонусные программы» открывает заметка «СТАРАЯ ИНФОРМАЦИЯ» (h4), а
    старые суммы лежат ниже, в «8.1» и «8.2» (h2), — h2 закрывал h4, и куски
    подразделов шли без пометки. Пометки «Важно», «Внимание» и прочие заметки с
    заголовком (около сотни в корпусе) этим не затронуты.

    chunk_idx не проставляется здесь: он нумеруется при записи в базу, чтобы
    нарезка оставалась чистой функцией и её можно было гонять в тестах.

    fallback_text — content_plain статьи. Нужен для статей-инструментов, у которых
    тело пустое, а текст для поиска засеян отдельно: «Классификатор авто» (id 36)
    имеет content длиной 0 и content_plain на 205 символов, и без этой ветки
    выпадала бы из индекса целиком. Она же единственная статья на проде, под
    которую заведены правила доступа, — потеря была бы незаметной и обидной.
    """
    blocks = parse_blocks(html)
    if not blocks and _clean(fallback_text):
        blocks = [{'kind': 'text', 'level': 0,
                   'text': _clean(fallback_text), 'ack': False}]
    chunks = []
    stack = []                  # [(level, text, caption)] — текущий путь заголовков
    lines, size, ack = [], 0, False
    path = None                 # None = содержимое куска ещё не началось

    def path_now():
        return ' > '.join(text for _level, text, _caption in stack)

    for block in blocks:
        if block['kind'] == 'heading':
            level = block['level']
            if badge and block.get('note') and badge(block['text']):
                level = _badge_level(stack)
            # Границей служат только h1-h3, и только если накоплено достаточно:
            # иначе секция из одного заголовка уехала бы отдельным куском.
            if level in _BOUNDARY_LEVELS and size >= MIN_CHARS:
                _emit(lines, path or path_now(), ack, chunks)
                lines, size, ack, path = [], 0, False, None
            # Подпись называет только свою таблицу: следующий заголовок её закрывает.
            stack = [item for item in stack if item[0] < level and not item[2]]
            stack.append((level, block['text'], False))
            lines.append(block['text'])
            size += len(block['text']) + 1
            continue

        if block['kind'] == 'caption':
            # Подпись таблицы режет кусок, как заголовок, и встаёт в путь на
            # ступень ниже последнего НАСТОЯЩЕГО заголовка, сменяя прежнюю
            # подпись. Ниже, а не на место заголовка: подпись «Тарифы» в разделе
            # «Аренда > Алматы» не должна стирать раздел, а подпись в архиве —
            # пометку «ВСЕ ПАРКИ АРХИВ» (h4), по которой currency узнаёт архив.
            if size >= MIN_CHARS:
                _emit(lines, path or path_now(), ack, chunks)
                lines, size, ack, path = [], 0, False, None
            stack = [item for item in stack if not item[2]]
            level = (max(item[0] for item in stack) if stack else 0) + 1
            stack.append((level, block['text'], True))
            lines.append(block['text'])
            size += len(block['text']) + 1
            continue

        # Путь фиксируется по первому СОДЕРЖАТЕЛЬНОМУ блоку, а не по первой
        # строке буфера: буфер начинается с самого заголовка, и если брать путь
        # там, вложенные h2/h3 в него не попадут — кусок под «Аренда > Условия >
        # Залог» получил бы путь «Аренда» и потерял свой единственный контекст.
        if path is None:
            path = path_now()
        lines.append(block['text'])
        size += len(block['text']) + 1
        ack = ack or block['ack']
        if size >= HARD_CAP_CHARS:
            _emit(lines, path, ack, chunks)
            lines, size, ack, path = [], 0, False, None

    _emit(lines, path or path_now(), ack, chunks)
    return chunks
