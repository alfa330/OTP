# -*- coding: utf-8 -*-
"""Правка статьи вики → новость о том, ЧТО ИЗМЕНИЛОСЬ.

Просьба владельца 03.12.2026: «при редактировании статьи его можно разослать
как новость, после публикации статьи выходит окно новости, именно там должна
быть обновлённая информация, а не сама статья».

До этого черновик из правки собирался тем же путём, что из статьи
(article_draft.draft), — текстом статьи ЦЕЛИКОМ. Оператор получал окно на
сорок абзацев, из которых поменялась одна цифра, и искал её сам — ровно та
работа, ради которой новость и рассылают.

Что теперь уходит в новость о правке опубликованной статьи:

  * изменённый абзац, пункт списка или строка таблицы — целиком, новые слова
    выделены (<mark>), прежние зачёркнуты рядом (<s>): «Комиссия ~~3 %~~ 4 %».
    Оператору важно и что стало, и что было — прежнее он уже говорил водителям;
  * новый абзац, пункт или строка таблицы — выделены целиком: рядом с
    правками иначе не отличить новое от прежнего текста, который просто
    стоит рядом. Новый РАЗДЕЛ выделен заголовком, а текст под ним — нет:
    новый он весь, жёлтый на целом разделе был бы шумом;
  * убранный абзац — зачёркнутым: «больше не действует» — тоже новость;
  * над изменением — путь его раздела по заголовкам статьи («Алматы ›
    Комиссии»): без него «4 %» непонятно о чём;
  * строка таблицы — под шапкой своей таблицы (без имён граф «Алматы | 4 %»
    не читается), пункт нумерованного списка — со своим номером;
  * в карусель — только НОВЫЕ картинки статьи, тренажёр — только новый.

Сравнение идёт по ТЕКСТУ блоков: правка, тронувшая одно оформление (жирный,
цитата, плашка), информации не меняет и в новость не попадает. Сравниваются
тела, уже приведённые к разметке новости (article_draft.news_body), — у обеих
редакций один словарь тегов, и рамка плашки или класс не выглядят изменением.

Статья, переписанная почти целиком, — не правка, а новый текст: зачёркнутая
старая статья над новой читалась бы вдвое дольше самой статьи. Тогда
вызывающий шлёт статью целиком (признак rewritten).

Модуль чистый, как и article_draft: ни базы, ни flask, ни бакета.
"""

import difflib
import re
from html import escape, unescape

from bs4 import BeautifulSoup, NavigableString, Tag

from . import article_draft

# news/access.py: MAX_TITLE_LENGTH — длиннее сервер молча обрежет.
TITLE_MAX = 255
TITLE_PREFIX = 'Обновление: '

_HEADINGS = {'h1': 1, 'h2': 2, 'h3': 3}
_TEXT_BLOCKS = ('p', 'pre', 'blockquote')
_LISTS = ('ul', 'ol')

# Насколько блоки должны быть похожи, чтобы показать их ОДНИМ блоком с
# выделенными словами. Ниже порога это не правка абзаца, а «один убрали,
# другой написали»: пословная разметка нарисовала бы случайные совпадения
# предлогов вперемешку с зачёркнутым.
_PAIR_RATIO = 0.5
# Сколько блоков вперёд ищется пара. Окно держит сравнение линейным на
# статье, переписанной целиком («Все акции» — 90 КБ тела).
_LOOKAHEAD = 8
# Доля прежних блоков, которая должна дожить до новой редакции (как есть или
# правкой), чтобы новость была о ПРАВКЕ, а не о новом тексте.
_REWRITE_SURVIVAL = 0.25

_SPACES = re.compile(r'\s+')
_TAG = re.compile(r'<[^>]+>')
# Конец блока внутри блока (абзацы ячейки, пункты вложенного списка) и <br> —
# пробел: иначе «Итог:<br>4 %» сравнивался бы как «Итог:4 %».
_BREAKS = re.compile(r'<br\s*/?>|</(?:p|li|h[1-6]|td|th|tr|blockquote|pre|ul|ol|table)\s*>',
                     re.I)
_PIECE = re.compile(r'(<[^>]*>)')
# Слово для пословного сравнения. Число с разрядами («3 000», «1 250 000») —
# ОДНО слово: иначе «3 000 → 5 000» показалось бы как «~~3~~ 5 000». Знаки
# препинания по краям слова — отдельные слова: «от ~~4,7~~ 4,8.», а не
# «от ~~4,7.~~ 4,8.» (запятая внутри числа «4,7» краем не считается).
_OPEN = '(«„“"\'['
_CLOSE = '.,;:!?…»“”"\')]'
_WORD = re.compile(r'\d{1,3}(?:[ \xa0 ]\d{3})+(?:[.,]\d+)?(?!\d)'
                   + r'|[%s]+(?=\S)' % re.escape(_OPEN)
                   + r'|\S+?(?=[%s]*(?:\s|$))' % re.escape(_CLOSE)
                   + r'|[%s]+' % re.escape(_CLOSE))
_COLSPAN = re.compile(r'^[1-9][0-9]?$')


def _plain(html):
    """Кусок разметки → строка текста: по ней блоки и сравниваются."""
    text = _BREAKS.sub(' ', html or '')
    text = _TAG.sub('', text)
    text = unescape(text).replace('\xa0', ' ')
    return _SPACES.sub(' ', text).strip()


def _norm_word(raw):
    return _SPACES.sub(' ', unescape(raw).replace('\xa0', ' ')).strip()


# ─────────────────────────────────────────────────────────────────────────────
# Разбор тела на блоки
# ─────────────────────────────────────────────────────────────────────────────

def _list_items(node, group):
    tag = node.name.lower()
    ordinal = 1
    if tag == 'ol':
        try:
            ordinal = int(node.get('start') or 1)
        except (TypeError, ValueError):
            ordinal = 1
    items = []
    for child in node.children:
        if not (isinstance(child, Tag) and child.name.lower() == 'li'):
            continue
        inner = child.decode_contents()
        items.append({'kind': 'item', 'tag': tag, 'group': group, 'ordinal': ordinal,
                      'html': inner, 'text': _plain(inner)})
        ordinal += 1
    return items


def _table_rows(node, group):
    """Строки таблицы. Шапка — первая строка целиком из <th>: её имена граф
    раздаются остальным строкам, чтобы изменённая строка встала под шапку."""
    rows, header = [], None
    for tr in node.find_all('tr'):
        cells = []
        for cell in tr.find_all(['td', 'th'], recursive=False):
            inner = cell.decode_contents()
            span = str(cell.get('colspan') or '').strip()
            cells.append({'tag': cell.name.lower(), 'html': inner, 'text': _plain(inner),
                          # rowspan не переносим: строка в новости стоит одна,
                          # и растянутая вниз ячейка повисла бы над пустотой.
                          'attrs': ' colspan="%s"' % span if _COLSPAN.match(span) else ''})
        if not cells:
            continue
        head = all(cell['tag'] == 'th' for cell in cells)
        text = (' | '.join(cell['text'] for cell in cells)
                if any(cell['text'] for cell in cells) else '')
        row = {'kind': 'row', 'group': group, 'cells': cells, 'head': head,
               'header': None, 'text': text}
        if head and header is None:
            header = row
        elif not head:
            row['header'] = header
        rows.append(row)
    return rows


def blocks(html):
    """Тело новости → блоки: заголовок, абзац, пункт списка, строка таблицы.

    Текст вне абзаца (плашка, с которой сняли рамку, оставила его на верхнем
    уровне) собирается в абзац до ближайшего блока."""
    soup = BeautifulSoup(html or '', 'html.parser')
    found, loose = [], []
    groups = {'list': 0, 'table': 0}

    def flush():
        if loose:
            inner = ''.join(loose)
            found.append({'kind': 'text', 'tag': 'p', 'html': inner, 'text': _plain(inner)})
            loose.clear()

    for node in soup.contents:
        if isinstance(node, Tag):
            name = node.name.lower()
            if name in _HEADINGS:
                flush()
                inner = node.decode_contents()
                found.append({'kind': 'heading', 'level': _HEADINGS[name],
                              'html': inner, 'text': _plain(inner)})
            elif name in _TEXT_BLOCKS:
                flush()
                inner = node.decode_contents()
                found.append({'kind': 'text', 'tag': name, 'html': inner,
                              'text': _plain(inner)})
            elif name in _LISTS:
                flush()
                groups['list'] += 1
                found.extend(_list_items(node, groups['list']))
            elif name == 'table':
                flush()
                groups['table'] += 1
                found.extend(_table_rows(node, groups['table']))
            elif name == 'hr':
                # Черта информации не несёт: её появление новостью не считается.
                flush()
            else:
                loose.append(str(node))
        elif type(node) is NavigableString:  # noqa: E721 — комментарии и прочее мимо
            loose.append(escape(str(node), quote=False))
    flush()
    return [block for block in found if block['text']]


def _paths(items, renamed=None, styles=None):
    """Путь по заголовкам ПЕРЕД каждым блоком (и после последнего):
    [(уровень, текст, оформление)], оформление — 's', 'mark' или None.

    Для прежней редакции: renamed — {номер заголовка: новое имя}, и абзац,
    убранный из переименованного раздела, встаёт под НОВЫМ именем раздела, а
    не под вторым заголовком со старым. styles — {номер заголовка:
    оформление}: убранный заголовок в пути зачёркнут, новый — выделен, как
    и сами они."""
    paths, stack = [], []
    for index, block in enumerate(items):
        paths.append(tuple(stack))
        if block['kind'] == 'heading':
            stack = [head for head in stack if head[0] < block['level']]
            stack.append((block['level'], (renamed or {}).get(index, block['text']),
                          (styles or {}).get(index)))
    paths.append(tuple(stack))
    return paths


def _fresh(items, inserted):
    """Как показать новое: → ({номер нового заголовка: 'mark'}, номера новых
    блоков, которые идут БЕЗ выделения).

    Новое выделяется целиком — кроме раздела, который новый целиком
    (заголовок и всё под ним до следующего заголовка того же уровня или
    выше): у него выделен только заголовок, а текст и подзаголовки идут как
    есть. Раздел,
    куда новый заголовок врезался посреди прежнего текста, новым целиком не
    считается — новое под ним выделено, как в любом прежнем разделе."""
    whole = set()
    for index, block in enumerate(items):
        if block['kind'] != 'heading' or index not in inserted:
            continue
        end = next((later for later in range(index + 1, len(items))
                    if items[later]['kind'] == 'heading'
                    and items[later]['level'] <= block['level']), len(items))
        if all(inside in inserted for inside in range(index + 1, end)):
            whole.add(index)
    styles, quiet, stack = {}, set(), []
    for index, block in enumerate(items):
        if block['kind'] == 'heading':
            stack = [head for head in stack if items[head]['level'] < block['level']]
        if index in inserted:
            if stack and stack[-1] in whole:
                quiet.add(index)
            elif block['kind'] == 'heading':
                styles[index] = 'mark'
        if block['kind'] == 'heading':
            stack.append(index)
    return styles, quiet


# ─────────────────────────────────────────────────────────────────────────────
# Сравнение
# ─────────────────────────────────────────────────────────────────────────────

def _words(text):
    return [_norm_word(word) for word in _WORD.findall(text or '')]


def _similarity(old, new):
    """Похожесть двух блоков — пословно. Чужие виды не сравниваются вовсе:
    заголовок, ставший абзацем, — уже не правка заголовка."""
    if old['kind'] != new['kind']:
        return 0.0
    if old['kind'] == 'heading':
        ratio = difflib.SequenceMatcher(None, _words(old['text']), _words(new['text']),
                                        autojunk=False).ratio()
        # Заголовок короток, и пословная мера с ним груба: у «Старое имя» и
        # «Новое имя раздела» она 0,4. Заголовок того же уровня на месте
        # прежнего — переименованный раздел: «раздел убрали, раздел добавили»
        # разорвало бы его с абзацами, что под ним остались.
        return max(ratio, _PAIR_RATIO) if old['level'] == new['level'] else ratio
    if old['kind'] == 'row':
        # Строка таблицы — по графам: у строки на одиннадцать колонок правка
        # одной цифры — та же строка, а не новая.
        if len(old['cells']) != len(new['cells']):
            return 0.0
        same = sum(1 for was, now in zip(old['cells'], new['cells'])
                   if was['text'] == now['text'])
        return same / len(new['cells'])
    return difflib.SequenceMatcher(None, _words(old['text']), _words(new['text']),
                                   autojunk=False).ratio()


def _align(before, i1, i2, after, j1, j2):
    """Заменённый кусок: какие блоки — правка прежних, какие новые и убранные.

    Пары ищутся по порядку (правка не переставляет абзацы), убранное идёт
    ПЕРЕД новым в каждом промежутке — как читается сама правка."""
    pairs, start = [], i1
    for j in range(j1, j2):
        best, best_ratio = None, 0.0
        for q in range(start, min(i2, start + _LOOKAHEAD)):
            ratio = _similarity(before[q], after[j])
            if ratio > best_ratio:
                best, best_ratio = q, ratio
        if best is not None and best_ratio >= _PAIR_RATIO:
            pairs.append((best, j))
            start = best + 1
    changes, old_at, new_at = [], i1, j1
    for q, j in pairs + [(i2, j2)]:
        gone = [('del', x, None) for x in range(old_at, q)]
        came = [('ins', None, y) for y in range(new_at, j)]
        # Кусок, который открывает НОВЫЙ раздел, идёт после куска, который
        # продолжает текущий: строка, дописанная в таблицу, — под таблицей, а
        # не после убранного следом раздела.
        if gone and came and (before[old_at]['kind'] == 'heading'
                              and after[new_at]['kind'] != 'heading'):
            gone, came = came, gone
        changes.extend(gone + came)
        if q < i2:
            changes.append(('chg', q, j))
        old_at, new_at = q + 1, j + 1
    return changes


def compare(before_html, after_html):
    """Изменения между двумя телами новости: [(op, номер в старом, в новом)]."""
    before, after = blocks(before_html), blocks(after_html)
    matcher = difflib.SequenceMatcher(None, [b['text'] for b in before],
                                      [b['text'] for b in after], autojunk=False)
    changes, kept = [], 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == 'equal':
            kept += i2 - i1
        elif tag == 'delete':
            changes.extend(('del', i, None) for i in range(i1, i2))
        elif tag == 'insert':
            changes.extend(('ins', None, j) for j in range(j1, j2))
        else:
            changes.extend(_align(before, i1, i2, after, j1, j2))
    kept += sum(1 for op, _old, _new in changes if op == 'chg')
    return before, after, changes, kept


# ─────────────────────────────────────────────────────────────────────────────
# Разметка изменений
# ─────────────────────────────────────────────────────────────────────────────

def _tokens(inner):
    """Разметка блока → теги, пробелы и слова. Теги не трогаются: выделение
    их не пересекает, и разметка остаётся правильной при любой правке."""
    tokens = []
    for piece in _PIECE.split(inner or ''):
        if not piece:
            continue
        if piece.startswith('<'):
            tokens.append(('tag', piece))
            continue
        at = 0
        for found in _WORD.finditer(piece):
            if found.start() > at:
                tokens.append(('space', piece[at:found.start()]))
            tokens.append(('word', found.group(0)))
            at = found.end()
        if at < len(piece):
            tokens.append(('space', piece[at:]))
    return tokens


def _spaced_words(inner):
    """Слова блока и что стояло перед каждым: ' ' или ''. Конец абзаца в
    ячейке и <br> — тоже пробел."""
    words, gap = [], ''
    for kind, raw in _tokens(inner):
        if kind == 'space' or (kind == 'tag' and _BREAKS.match(raw)):
            gap = ' '
        elif kind == 'word':
            words.append((_norm_word(raw), gap))
            gap = ''
    return words


def mark(old_inner, new_inner):
    """Новый текст блока с выделенными новыми словами и зачёркнутыми прежними.

    Прежнее слово встаёт ПЕРЕД тем, что его заменило: «~~3 %~~ 4 %» читается
    как «было — стало». Зачёркнутое берётся текстом, без оформления: его
    больше нет в статье, и жирный у него ничего не скажет."""
    old_words = _spaced_words(old_inner)
    tokens = _tokens(new_inner)
    new_words = [_norm_word(raw) for kind, raw in tokens if kind == 'word']
    matcher = difflib.SequenceMatcher(None, [word for word, _gap in old_words], new_words,
                                      autojunk=False)
    added, cut = [False] * len(new_words), {}
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ('replace', 'insert'):
            for j in range(j1, j2):
                added[j] = True
        if tag in ('replace', 'delete'):
            cut.setdefault(j1, []).extend(old_words[i1:i2])

    def struck(words):
        # Слова — с теми пробелами, что стояли между ними: «до 1 декабря,
        # первые», а не «до 1 декабря , первые».
        text = ''.join((gap if at else '') + word for at, (word, gap) in enumerate(words))
        return '<s>%s</s>' % escape(text, quote=False)

    if not new_words:
        return struck(old_words) if old_words else ''

    out, marking, space, index = [], False, '', 0

    def close():
        nonlocal marking
        if marking:
            out.append('</mark>')
            marking = False

    for kind, raw in tokens:
        if kind == 'space':
            space += raw
            continue
        if kind == 'tag':
            close()
            out.append(space)
            space = ''
            out.append(raw)
            continue
        gone = cut.pop(index, None)
        if gone:
            close()
            out.append(space)
            space = ''
            out.append(struck(gone) + ' ')
        if added[index] and not marking:
            out.append(space)
            space = ''
            out.append('<mark>')
            marking = True
        elif not added[index]:
            close()
        out.append(space)
        space = ''
        out.append(raw)
        index += 1
        if index == len(new_words) and cut.get(index):
            # Убранное в конце блока — сразу за последним словом, внутри того
            # же оформления, а не за закрывающими тегами.
            close()
            out.append(' ' + struck(cut.pop(index)))
    close()
    out.append(space)
    return ''.join(out)


def _mark_all(inner):
    """Новый блок, выделенный целиком. Каждый кусок текста между тегами — в
    своём <mark> (выделение тегов не пересекает), и пробел у тега остаётся
    внутри выделения: полоса идёт сплошной, а не рвётся у каждого жирного
    слова. Пробелы по краям блока — снаружи."""
    pieces = [piece for piece in _PIECE.split(inner or '') if piece]
    texts = [at for at, piece in enumerate(pieces)
             if not piece.startswith('<') and piece.strip()]
    if not texts:
        return inner or ''
    first, last, out = texts[0], texts[-1], []
    for at, piece in enumerate(pieces):
        if piece.startswith('<') or not piece.strip():
            out.append(piece)
            continue
        head = piece[:len(piece) - len(piece.lstrip())] if at == first else ''
        tail = piece[len(piece.rstrip()):] if at == last else ''
        out.append('%s<mark>%s</mark>%s' % (head, piece[len(head):len(piece) - len(tail)], tail))
    return ''.join(out)


class _Writer:
    """Сборка тела новости: заголовок-путь над изменением, пункты — в свои
    списки, строки — в таблицу под свою шапку."""

    def __init__(self, title):
        self.parts = []
        self.context = None
        self.container = None  # ('ul'|'ol', следующий номер) | ('table', шапка)
        self.title = _plain(title).casefold()

    def _path(self, path):
        # Заголовок, повторяющий название статьи, пути не добавляет: название
        # уже стоит в заголовке новости.
        return tuple((text, style) for _level, text, style in path
                     if text and text.casefold() != self.title)

    @staticmethod
    def _label(context):
        return [('<{0}>%s</{0}>'.format(style) if style else '%s') % escape(text, quote=False)
                for text, style in context]

    def close(self):
        if not self.container:
            return
        self.parts.append('</%s>' % ('tbody></table' if self.container[0] == 'table'
                                     else self.container[0]))
        self.container = None

    def heading(self, parents, inner, own, style):
        """Изменённый, новый или убранный заголовок — сам себе путь."""
        self.close()
        self.parts.append('<h3>%s</h3>' % ' › '.join(
            self._label(self._path(parents)) + [inner]))
        self.context = self._path(parents + ((0, own, style),))

    def place(self, path):
        context = self._path(path)
        if context == self.context:
            return
        self.close()
        if context:
            self.parts.append('<h3>%s</h3>' % ' › '.join(self._label(context)))
        self.context = context

    def text(self, tag, inner):
        self.close()
        self.parts.append('<%s>%s</%s>' % (tag, inner, tag))

    def item(self, tag, ordinal, inner):
        open_list = self.container
        if not (open_list and open_list[0] == tag
                and (tag == 'ul' or open_list[1] == ordinal)):
            self.close()
            start = ' start="%d"' % ordinal if tag == 'ol' and ordinal != 1 else ''
            self.parts.append('<%s%s>' % (tag, start))
        self.container = (tag, ordinal + 1)
        self.parts.append('<li>%s</li>' % inner)

    def row(self, block, html):
        """Строка — в таблицу под шапку своей таблицы. Изменённая или новая
        шапка сама открывает таблицу: строки под ней встают следом."""
        if block['head']:
            self.close()
            self.parts.append('<table><tbody>')
            self.container = ('table', block['text'])
        else:
            header = block['header']
            key = header['text'] if header else None
            if not (self.container and self.container[0] == 'table'
                    and self.container[1] == key):
                self.close()
                self.parts.append('<table><tbody>')
                if header:
                    self.parts.append(_row_html(header['cells'],
                                                [cell['html'] for cell in header['cells']]))
                self.container = ('table', key)
        self.parts.append(html)

    def html(self):
        self.close()
        return ''.join(self.parts)


def _row_html(cells, inners):
    return '<tr>%s</tr>' % ''.join(
        '<%s%s>%s</%s>' % (cell['tag'], cell['attrs'], inner, cell['tag'])
        for cell, inner in zip(cells, inners))


def _write(writer, op, old, new, paths, at_old, at_new, quiet):
    """Одно изменение — в тело новости. quiet — новые блоки, которые идут без
    выделения (текст раздела, который новый целиком: см. _fresh)."""
    block = old if op == 'del' else new
    path = paths[0][at_old] if op == 'del' else paths[1][at_new]
    loud = op == 'ins' and at_new not in quiet

    def inner(was, now):
        """Разметка блока или ячейки: убранное зачёркнуто, правка — по словам,
        новое выделено целиком (или идёт как есть)."""
        if op == 'del':
            return '<s>%s</s>' % escape(was['text'], quote=False) if was['text'] else ''
        if op == 'chg':
            return now['html'] if was['text'] == now['text'] else mark(was['html'], now['html'])
        return _mark_all(now['html']) if loud else now['html']

    if block['kind'] == 'heading':
        # Родители заголовка — только старшие: соседний раздел того же уровня
        # в путь не входит.
        parents = tuple(head for head in path if head[0] < block['level'])
        writer.heading(parents, inner(old, new), block['text'],
                       's' if op == 'del' else 'mark' if loud else None)
        return
    writer.place(path)
    if block['kind'] == 'text':
        writer.text('p' if op == 'del' else block['tag'], inner(old, new))
    elif block['kind'] == 'item':
        writer.item(block['tag'], block['ordinal'], inner(old, new))
    else:
        cells = zip(old['cells'] if old else new['cells'], new['cells'] if new else old['cells'])
        writer.row(block, _row_html(block['cells'], [inner(was, now) for was, now in cells]))


# ─────────────────────────────────────────────────────────────────────────────
# Черновик новости
# ─────────────────────────────────────────────────────────────────────────────

def news_title(title):
    title = _SPACES.sub(' ', str(title or '')).strip()
    full = TITLE_PREFIX + title
    if len(full) <= TITLE_MAX:
        return full
    return full[:TITLE_MAX - 1].rstrip() + '…'


def changes_draft(before_article, after_article):
    """Черновик новости о правке: что изменилось между двумя редакциями.

    before_article — прежняя редакция (строка wiki_article_versions), after —
    статья сейчас (wiki.articles.get_article): у обеих нужны title и content.

    changed=False — правка не тронула ни текста, ни картинок, ни тренажёров:
    рассылать нечего. rewritten=True — от прежнего текста почти ничего не
    осталось, и новостью идёт статья целиком (решает вызывающий)."""
    before_content = (before_article or {}).get('content') or ''
    after_content = (after_article or {}).get('content') or ''
    title = str((after_article or {}).get('title') or '').strip()
    old, new, changes, kept = compare(article_draft.news_body(before_content),
                                      article_draft.news_body(after_content))

    known = set(article_draft.image_sources(before_content))
    images = [src for src in article_draft.image_sources(after_content) if src not in known]
    had = set(article_draft.trainer_keys(before_content))
    trainers = [key for key in article_draft.trainer_keys(after_content) if key not in had]

    writer = _Writer(title)
    renamed = {at_old: new[at_new]['text'] for op, at_old, at_new in changes
               if op == 'chg' and old[at_old]['kind'] == 'heading'}
    removed = {at_old: 's' for op, at_old, _at_new in changes
               if op == 'del' and old[at_old]['kind'] == 'heading'}
    styles, quiet = _fresh(new, {at_new for op, _at_old, at_new in changes if op == 'ins'})
    paths = (_paths(old, renamed, removed), _paths(new, styles=styles))
    stats = {'added': 0, 'changed': 0, 'removed': 0}
    for op, at_old, at_new in changes:
        stats[{'ins': 'added', 'chg': 'changed', 'del': 'removed'}[op]] += 1
        _write(writer, op, old[at_old] if at_old is not None else None,
               new[at_new] if at_new is not None else None,
               paths, at_old, at_new, quiet)
    body = article_draft.clean(writer.html()) if changes else ''

    return {
        'title': news_title(title),
        'body': body,
        'images': images,
        'trainer_key': trainers[0] if trainers else None,
        'changed': bool(body or images or trainers),
        # Прежнего текста не было вовсе или от него почти ничего не дожило —
        # это новый текст, а не правка (пустая заготовка, ставшая статьёй).
        'rewritten': bool(new) and (not old or kept < _REWRITE_SURVIVAL * len(old)),
        'stats': stats,
    }
