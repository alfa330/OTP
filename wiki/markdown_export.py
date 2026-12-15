# -*- coding: utf-8 -*-
"""Статья вики текстом Markdown — целиком, как её видит читатель.

ЗАЧЕМ. ИИ партнёра (Syntony, 15.12.2026) отвечает водителю по инструкции, а
поиск ручки знаний отдаёт куски статей вперемешку со справочниками: собрать из
них статью нельзя. Здесь тело статьи (HTML редактора) переводится в Markdown для
GET /api/knowledge/articles/{id} (knowledge_api/catalog.py: read_article).

ПРАВИЛО ОДНО: видимое читателю не пропадает молча, и ничего не дописывается.
Отсюда решения, которых обычный перевод HTML → Markdown не принимает:

  * Галочки и крестики (data-variant списка) — знаком «✓» и «✕» в начале
    пункта, как в выгрузке Word. Значок рисует CSS, в тексте его нет, и без него
    пункт из списка «так не говорим» читался бы как указание.
  * Картинка — «[Изображение: подпись]», ролик — «[Видео, 1:23]», кнопка
    тренажёра — «[Кнопка «…»]». Адресов нет намеренно: файл вики открывается
    только под учёткой портала, подписанный адрес живёт три часа, а текст
    партнёр хранит у себя — ссылки в нём были бы битыми.
  * Плашка, раскрывающийся блок и таблица из одной клетки (так рисуют рамку) —
    цитатой «>»: видно, где рамка началась и где кончилась. Заголовок внутри
    рамки, карточки и пункта — жирной строкой, а не разделом статьи.
  * Карточки и показатели — списком; у показателя число и подпись — одной строкой.
  * Таблица без шапки получает пустую шапку (без неё Markdown таблиц не знает), а
    не первую строку данных вместо неё: «Алматы | 3 %» не должно стать названиями
    колонок. Клетка, объединённая по строкам, повторяется в каждой строке.
  * Знаки разметки в самом тексте экранируются, только когда Markdown принял бы
    их за разметку. «[имя водителя]», «+7 …», «_» в почте читают и люди, и
    модель — лишняя «\\» перед ними уехала бы водителю.

Жирный впритык к слову («<b>Тариф:</b>10 %») или к соседнему выделению Markdown
не распознаёт — там остаётся текст без выделения: «**» посреди фразы хуже
потерянного жирного.

Модуль чистый: ни базы, ни Flask. Какие адреса наружу не отдавать и как
выглядит ссылка на статью, решает вызывающий.
"""

import itertools
import re
import unicodedata
from collections import namedtuple

from bs4 import BeautifulSoup, NavigableString
from bs4.element import PreformattedString

from . import links as wiki_links
from .docx_export import duration_words

CHECK, CROSS = '✓', '✕'          # те же знаки, что в выгрузке Word
BREAK = '  \n'                   # перенос строки внутри абзаца

# Кусок строки: текст, выделения и адрес ссылки. ready — уже готовая разметка
# (пометка картинки): её не экранируют и пробелы в ней не схлопывают.
Run = namedtuple('Run', 'text marks href ready')
Block = namedtuple('Block', 'kind text')

_HEADINGS = {'h1': 1, 'h2': 2, 'h3': 3, 'h4': 4, 'h5': 5, 'h6': 6}
_BLOCK_TAGS = frozenset(_HEADINGS) | {
    'p', 'div', 'ul', 'ol', 'li', 'blockquote', 'pre', 'hr', 'details', 'summary', 'figure',
    'figcaption', 'table', 'thead', 'tbody', 'tfoot', 'tr', 'td', 'th', 'caption', 'section',
    'article', 'main'}
_SKIPPED = frozenset({'script', 'style', 'template', 'colgroup', 'col'})
_MARKS = {'strong': 'bold', 'b': 'bold', 'em': 'italic', 'i': 'italic', 's': 'strike',
          'strike': 'strike', 'del': 'strike', 'code': 'code', 'sup': 'sup', 'sub': 'sub'}
# От внешнего выделения к внутреннему; знак — чем обернуть.
_NESTING = ('href', 'strike', 'bold', 'italic', 'sup', 'sub', 'code')
_SIGNS = {'strike': '~~', 'bold': '**', 'italic': '*'}

_DATA_URI = re.compile(r'src\s*=\s*"data:[^"]*"', re.I)
_SPACES = re.compile(r'\s+')
_INVISIBLE = re.compile('[\u200b\u2060\ufeff\u00ad]')
_URL = re.compile(r'https?://[^\s<>]+')
_IMAGE_FILE = re.compile(r'^(?:[a-z]:\\|file:|https?:)|\.(?:png|jpe?g|webp|gif|heic|bmp)$', re.I)
_STYLE = re.compile(r'([a-z-]+)\s*:\s*([^;]+)', re.I)
# То, что в тексте строки Markdown принял бы за разметку в любом месте.
_ESCAPES = (
    (re.compile(r'\\(?=[!-/:-@\[-`{-~]|$)'), r'\\\\'),
    (re.compile(r'`'), r'\\`'),
    (re.compile(r'<(?=[A-Za-z/!?])'), r'\\<'),
    (re.compile(r'&(?=#?\w+;)'), r'\\&'),
    (re.compile(r'\](?=\()'), r'\\]'),
)
# …и только в начале строки: заголовок, цитата, пункт списка со знаком «+» или
# «*» (сноска, номер «+ 7…»), ограждение кода, определение ссылки «[имя]: …».
# «- …» и «1. …» остаются: такой абзац и написан пунктом.
_LINE_START = re.compile(r'^(?=#{1,6}(?:\s|$)|>|[+*]\s|~{3}|\[[^\[\]]+\]:)')
_UNDERLINE = re.compile(r'^(?=(?:=+|-+)$)')


def article_markdown(article, *, article_url=None, private_url=None):
    """Статья (summary, content) → текст Markdown.

    Названия в тексте нет: оно — отдельное поле. Аннотация стоит первым
    абзацем, как на странице статьи; повторяющую сам текст не дублируем.

    article_url(slug) — адрес статьи вики для внутренних ссылок; без него от
    ссылки остаётся подпись. private_url — регулярка адресов, которые наружу не
    отдаются (внутренняя сеть): пропадает адрес, подпись остаётся.
    """
    content = _DATA_URI.sub('src=""', str(article.get('content') or ''))
    soup = BeautifulSoup(content, 'html.parser')
    writer = _Writer(article_url=article_url, private_url=private_url)
    blocks = writer.blocks(soup.children)
    summary = str(article.get('summary') or '')
    if _letters(summary) and _letters(summary) not in _letters(soup.get_text(' ')):
        blocks.insert(0, Block('text', writer.plain(summary)))
    return _join(block for block in blocks if block.text)


def _letters(text):
    return ' '.join(re.findall(r'\w+', str(text).lower()))


def _join(blocks):
    return '\n\n'.join(block.text for block in blocks)


def _prefixed(text, first, rest):
    """Приставка к первой строке и к остальным; пустые строки остаются пустыми."""
    lines = text.split('\n')
    return '\n'.join([first + lines[0]] + [(rest + line).rstrip() if not line else rest + line
                                           for line in lines[1:]])


class _Writer:
    """Обход тела статьи. frame — внутри рамки (плашка, карточка, пункт, клетка):
    заголовок там жирная строка. cell — внутри клетки таблицы: там всё в одну
    строку, и блочной разметки Markdown не понимает."""

    def __init__(self, *, article_url=None, private_url=None):
        self.article_url = article_url
        self.private_url = private_url
        self.around = None          # знаки и выделения всей клетки, пока разбирается она

    # ── Блоки ───────────────────────────────────────────────────────────────
    def blocks(self, nodes, *, frame=False, cell=False):
        out, inline = [], []

        def flush():
            text = self.paragraph(inline, cell=cell)
            if text:
                out.append(Block('text', text))
            inline.clear()

        for node in list(nodes):
            if isinstance(node, NavigableString):
                inline.append(node)
            elif node.name in _SKIPPED:
                continue
            elif node.name in ('img', 'video'):
                flush()
                out.append(Block('text', self.media(node)))
            elif node.name == 'a' or (node.name not in _BLOCK_TAGS
                                      and node.find(list(_BLOCK_TAGS)) is None):
                inline.append(node)
            else:
                flush()
                out.extend(self.block(node, frame=frame, cell=cell,
                                      after=out[-1].kind if out else None))
        flush()
        return out

    def block(self, node, *, frame, cell, after=None):
        name = node.name
        if name in _HEADINGS:
            return self.heading(node, frame=frame or cell)
        if name in ('ul', 'ol'):
            return self.list_block(node, cell=cell, after=after)
        if name == 'table':
            return self.table_block(node, frame=frame, cell=cell)
        if name == 'blockquote':
            return self.quote(self.blocks(node.children, frame=True, cell=cell), cell)
        if name == 'pre':
            return self.code_block(node, cell)
        if name == 'hr':
            return [] if cell else [Block('rule', '---')]
        if name == 'details' or node.has_attr('data-wiki-collapsible'):
            return self.collapsible(node, cell)
        if node.has_attr('data-wiki-trainer'):
            return [Block('text', self.trainer(node))]
        kind = str(node.get('data-wiki-block') or '')
        if kind == 'note':
            return self.quote(self.blocks(node.children, frame=True, cell=cell), cell)
        if kind in ('cards', 'stats'):
            return self.grid(node, cell)
        return self.blocks(node.children, frame=frame, cell=cell)

    def paragraph(self, nodes, *, cell=False):
        lines = self.lines(nodes)
        around = _signs(itertools.chain(*lines)) if self.around is None else self.around
        lines = [self.render(runs, around=around) for runs in lines]
        if not cell:
            lines = [_LINE_START.sub(r'\\', line) for line in lines]
            lines = lines[:1] + [_UNDERLINE.sub(r'\\', line) for line in lines[1:]]
        # Две <br> подряд — пустая строка на странице: здесь это новый абзац.
        groups = [BREAK.join(group) for filled, group in itertools.groupby(lines, key=bool) if filled]
        return '\n\n'.join(groups)

    def plain(self, text):
        """Текст без разметки (аннотация) — абзацем, со своими переносами строк."""
        return BREAK.join(_LINE_START.sub(r'\\', line) for line in (
            self.render([self.run(part)]) for part in str(text).splitlines()) if line)

    def heading(self, node, *, frame):
        text = self.title(node, loud=frame)
        if not text:
            return []
        if frame:
            return [Block('text', '**%s**' % text)]
        return [Block('heading', '%s %s' % ('#' * _HEADINGS[node.name], text))]

    def title(self, node, *, loud):
        """Заголовок — одной строкой. Он выделен сам: жирный внутри — лишние «**»."""
        return ' '.join(filter(None, (self.render(runs, loud=loud, plain=True)
                                      for runs in self.lines(node.children))))

    def quote(self, blocks, cell):
        if cell or not blocks:
            return blocks
        return [Block('quote', _prefixed(_join(blocks), '> ', '> '))]

    def code_block(self, node, cell):
        text = node.get_text().replace('\r\n', '\n').strip('\n')
        if not text.strip():
            return []
        if cell:
            return [Block('text', self.plain(text))]
        fence = _fence(text, 3)
        return [Block('code', '%s\n%s\n%s' % (fence, text, fence))]

    def collapsible(self, node, cell):
        """Раскрывающийся блок: заголовок из <summary> или data-title и содержимое."""
        summary = node.find('summary', recursive=False)
        title = self.title(summary, loud=True) if summary is not None else ''
        title = title or self.render([self.run(node.get('data-title') or '')], loud=True, plain=True)
        body = self.blocks((child for child in node.children if child is not summary),
                           frame=True, cell=cell)
        head = [Block('text', '**%s**' % title)] if title else []
        return self.quote(head + body, cell)

    def trainer(self, node):
        return '[Кнопка «%s»]' % (_caption(node.get('data-label') or node.get_text(' ')) or 'Открыть тренажёр')

    def media(self, node):
        """Картинка или ролик — пометкой на своём месте, без адреса (см. шапку)."""
        if node.name == 'video':
            length = duration_words(node.get('data-duration'))
            return '[Видео, %s]' % length if length else '[Видео]'
        alt = str(node.get('alt') or '').strip()
        # Имя файла вместо подписи ставит программа, из которой картинку вставили.
        alt = '' if _IMAGE_FILE.search(alt) else _caption(alt)
        return '[Изображение: %s]' % alt if alt else '[Изображение]'

    # ── Списки, карточки, показатели ────────────────────────────────────────
    def list_block(self, node, *, cell, after=None):
        ordered = node.name == 'ol'
        sign = '' if ordered else {'checks': CHECK, 'crosses': CROSS}.get(node.get('data-variant'), '')
        items = []
        for child in _content(node):
            blocks = self.blocks(child.children if child.name == 'li' else [child], frame=True, cell=cell)
            if child.name != 'li' and items:
                items[-1].extend(blocks)          # список прямо в списке: часть прежнего пункта
            else:
                items.append(blocks)
        return self.list_items(items, ordered=ordered, start=_number(node, 'start') if ordered else 1,
                               sign=sign, after=after)

    def list_items(self, items, *, ordered=False, start=1, sign='', after=None):
        # Второй нумерованный список сразу за первым Markdown продолжил бы
        # счётом первого; другой знак после номера начинает новый список.
        point = ')' if after == 'ol.' else '.'
        out = []
        for number, blocks in enumerate(items, start=start):
            if not blocks:
                continue
            if sign:
                inner = blocks[0]
                blocks = ([Block('text', '%s %s' % (sign, inner.text))] + blocks[1:]
                          if inner.kind == 'text' else [Block('text', sign)] + blocks)
            marker = '%d%s ' % (number, point) if ordered else '- '
            # Пункт «текст и вложенный список» — вплотную, без пустых строк.
            tight = all(block.kind in ('ul', 'ol.', 'ol)') for block in blocks[1:])
            text = ('\n' if tight else '\n\n').join(block.text for block in blocks)
            out.append((tight, _prefixed(text, marker, ' ' * len(marker))))
        if not out:
            return []
        glue = '\n' if all(tight for tight, _text in out) else '\n\n'
        return [Block('ol' + point if ordered else 'ul', glue.join(text for _tight, text in out))]

    def grid(self, node, cell):
        """Сетка карточек или показателей — списком; пронумерованная — с номерами."""
        out, cards = [], []

        def flush():
            out.extend(self.list_items(cards, ordered=str(node.get('data-numbered') or '') == 'true'))
            cards.clear()

        for child in _content(node):
            kind = None if isinstance(child, NavigableString) else child.get('data-wiki-block')
            if kind in ('card', 'stat'):
                blocks = self.blocks(child.children, frame=True, cell=cell)
                if kind == 'stat' and len(blocks) == 2 and all(block.kind == 'text' for block in blocks):
                    blocks = [Block('text', ' — '.join(block.text for block in blocks))]
                cards.append(blocks)
                continue
            flush()
            out.extend(self.blocks([child], frame=True, cell=cell))
        flush()
        return out

    # ── Таблицы ─────────────────────────────────────────────────────────────
    def table_block(self, node, *, frame, cell):
        caption = node.find('caption', recursive=False)
        out = self.blocks(caption.children, cell=cell) if caption is not None else []
        rows = [row for part in [node] + node.find_all(('thead', 'tbody', 'tfoot'), recursive=False)
                for row in part.find_all('tr', recursive=False)]
        cells = [row.find_all(('td', 'th'), recursive=False) for row in rows]
        if cell:
            # Таблица в клетке: Markdown такого не умеет — строки идут строками.
            lines = (' — '.join(filter(None, map(self.cell, row))) for row in cells)
            return out + [Block('text', line) for line in lines if line]
        if sum(len(row) for row in cells) == 1:
            inner = self.blocks(next(row[0] for row in cells if row).children, frame=True)
            return out + (inner if frame else self.quote(inner, cell))
        grid, width = _grid(cells)
        headed = _is_header(cells)
        lines = []
        for row in range(len(cells)):
            line = []
            for column in range(width):
                origin = grid.get((row, column))
                # Строка-заголовок во всю ширину таблицы — текстом в первой клетке.
                shown = origin and (column == origin.column or origin.columns < width)
                line.append(self.cell(origin.tag, header=headed and row == 0) if shown else '')
            lines.append(line)
        header = lines.pop(0) if headed else [''] * width
        lines = [line for line in lines if any(line)]
        if not any(header) and not lines:
            return out
        table = [header, ['---'] * width] + lines
        return out + [Block('table', '\n'.join(
            '| %s |' % ' | '.join(text.replace('|', '\\|') for text in line) for line in table))]

    def cell(self, node, *, header=False):
        """Клетка — одной строкой: внутренние абзацы и пункты — через <br>."""
        outer = self.around
        self.around = _signs(itertools.chain(*self.lines(node.children)), loud=node.find(list(_HEADINGS)))
        lines = []
        for block in self.blocks(node.children, frame=True, cell=True):
            lines.extend(line.strip() for line in block.text.split('\n') if line.strip())
        self.around = outer
        if header:
            lines = [re.sub(r'^\*\*(.+)\*\*$', r'\1', line) if line.count('**') == 2 else line
                     for line in lines]
        return '<br>'.join(lines)

    # ── Строки и выделения ──────────────────────────────────────────────────
    def run(self, text, marks=frozenset(), href=''):
        text = str(text)
        if self.private_url is not None:
            text = self.private_url.sub('', text)
        return Run(text, marks, href, False)

    def lines(self, nodes):
        """Строчное содержимое → строки (по <br>), строка — список кусков."""
        out = [[]]

        def walk(children, marks, href):
            for node in children:
                if isinstance(node, NavigableString):
                    if not isinstance(node, PreformattedString):       # комментарии и прочее служебное
                        out[-1].append(self.run(node, marks, href))
                elif node.name == 'br':
                    out.append([])
                elif node.name in ('img', 'video'):
                    out[-1].append(Run(self.media(node), frozenset(), href, True))
                elif node.name not in _SKIPPED:
                    walk(node.children, marks | _marks_of(node),
                         self.href(node) if node.name == 'a' else href)

        walk(list(nodes), frozenset(), '')
        return out

    def href(self, node):
        """Адрес ссылки для читателя снаружи; '' — остаётся одна подпись."""
        value = re.sub(r'[\t\r\n]', '', str(node.get('href') or '')).strip().replace(' ', '%20')
        slug = wiki_links.slug_from_href(value)
        if slug:
            return (self.article_url(slug) if self.article_url else '') or ''
        if not value.lower().startswith(('http://', 'https://', 'mailto:', 'tel:')):
            return ''
        if self.private_url is not None and self.private_url.search(value):
            return ''
        return value.replace('(', '%28').replace(')', '%29').replace('<', '%3C').replace('>', '%3E')

    def render(self, runs, *, loud=False, plain=False, around=None):
        """Куски строки → Markdown. loud — строку целиком обернут в «**»; plain —
        жирный и курсив внутри не нужны (заголовок); around — какие знаки
        экранировать, если решает не одна строка, а весь абзац или клетка."""
        if plain:
            runs = [run._replace(marks=run.marks - {'bold', 'italic'}) for run in runs]
        runs = _squeeze(runs)
        around = self.around if around is None else around
        return _spans(runs, _NESTING, _signs(runs, loud=loud) if around is None else around)


# ── Помощники строки ────────────────────────────────────────────────────────

def _content(node):
    """Дети узла без пробелов между тегами и без комментариев."""
    return [child for child in node.children if not isinstance(child, PreformattedString)
            and (not isinstance(child, NavigableString) or child.strip())]


def _caption(text):
    text = _SPACES.sub(' ', str(text)).strip()
    return _escape(text, {sign for sign in '*_~' if _pairs(text, sign)})


def _marks_of(node):
    """Выделения тега: своё имя и то же самое, заданное стилем (вставка из Word)."""
    marks = {_MARKS[node.name]} if node.name in _MARKS else set()
    for prop, value in _STYLE.findall(str(node.get('style') or '')):
        prop, value = prop.lower(), value.strip().lower()
        if prop == 'font-weight' and value in ('bold', 'bolder', '600', '700', '800', '900'):
            marks.add('bold')
        elif prop == 'font-style' and value == 'italic':
            marks.add('italic')
        elif prop == 'text-decoration' and 'line-through' in value:
            marks.add('strike')
    return marks


def _signs(runs, loud=False):
    """Знаки, которые в этом тексте приняли бы за выделение, — их экранировать.
    Пара складывается и через перенос строки, поэтому смотрят абзац целиком."""
    runs = list(runs)
    literal = _URL.sub('x', ''.join('\ufffc' if run.ready or 'code' in run.marks else run.text
                                    for run in runs))
    marks = frozenset(itertools.chain(*(run.marks for run in runs)))
    signs = {sign for sign in '*_~' if _pairs(_SPACES.sub(' ', literal), sign)}
    if loud or marks & {'bold', 'italic', 'strike'}:
        signs.add('*')
    if 'strike' in marks:
        signs.add('~')
    return signs


def _squeeze(runs):
    """Пробелы — как их схлопывает браузер; соседние куски одного вида — вместе.
    Вложенные выделения — одним, внешним: «~~**» и «***» разборщики читают
    по-разному, а смысла второе не добавляет."""
    out = []
    spaced = True
    for run in runs:
        if 'strike' in run.marks:
            run = run._replace(marks=run.marks - {'bold', 'italic'})
        elif 'bold' in run.marks:
            run = run._replace(marks=run.marks - {'italic'})
        if not run.ready:
            text = _SPACES.sub(' ', _INVISIBLE.sub('', run.text))
            run = run._replace(text=text.lstrip(' ') if spaced else text)
        if not run.text:
            continue
        spaced = run.text.endswith(' ')
        if out and out[-1][1:] == run[1:]:
            out[-1] = run._replace(text=out[-1].text + run.text)
        else:
            out.append(run)
    while out and not out[-1].ready:
        last = out.pop()
        if last.text.rstrip(' '):
            out.append(last._replace(text=last.text.rstrip(' ')))
            break
    return out


def _spans(runs, nesting, escaped, before=' ', after=' '):
    """Куски с одинаковыми выделениями — одной обёрткой, от внешней к внутренней.
    before и after — что стоит рядом: от этого зависит, закроется ли выделение."""
    if not nesting:
        return ''.join(run.text if run.ready else _escape(run.text, escaped) for run in runs)
    mark, rest = nesting[0], nesting[1:]
    groups = [(value, list(group)) for value, group in itertools.groupby(
        runs, key=lambda run: run.href if mark == 'href' else mark in run.marks)]
    out = ''
    for index, (value, group) in enumerate(groups):
        left = (before + out)[-2:]
        right = groups[index + 1][1][0].text[0] if index + 1 < len(groups) else after
        if not value:
            out += _spans(group, rest, escaped, left, right)
            continue
        # Пробел по краям выделения — наружу: «**Важно. **» Markdown не закроет.
        text = ''.join(run.text for run in group)
        head = ' ' if text[0] == ' ' else ''
        tail = ' ' if text[-1] == ' ' and len(text) > 1 else ''
        group = _squeeze(group)
        if not group:
            out += head
            continue
        piece = _wrapped(mark, value, group, rest, escaped, head or left, tail or right)
        if mark == 'href' and not head and piece.startswith('[') and out.endswith('!'):
            out = out[:-1] + '\\!'              # «Важно![тут](…)» — это была бы картинка
        out += head + piece + tail
    return out


def _wrapped(mark, value, group, rest, escaped, left, right):
    literal = ''.join(run.text for run in group)
    if mark == 'code':
        fence = _fence(literal, 1)
        pad = ' ' if literal[0] == '`' or literal[-1] == '`' else ''
        return fence + pad + literal + pad + fence
    if mark == 'href':
        if _is_address(literal, value):
            return value if value.lower().startswith('http') else literal
        inner = _spans(group, rest, escaped, '[', ']')
        if len(re.findall(r'(?<!\\)\[', inner)) != len(re.findall(r'(?<!\\)\]', inner)):
            inner = re.sub(r'(?<!\\)([\[\]])', r'\\\1', inner)
        return '[%s](%s)' % (inner, value)
    inner = _spans(group, rest, escaped)
    if mark in ('sup', 'sub'):
        return '<%s>%s</%s>' % (mark, inner, mark)
    touches = left[-1] in '*~' and left[:-1] != '\\'     # впритык к соседнему выделению
    opens = not _is_punct(inner[0]) or _separates(left[-1])
    closes = not _is_punct(inner[-1]) or _separates(right)
    if touches or not (opens and closes):
        return _spans(group, rest, escaped, left, right)
    return _SIGNS[mark] + inner + _SIGNS[mark]


def _is_address(literal, href):
    """Подпись ссылки — сам её адрес: почта, номер, адрес сайта. Тогда хватает одного."""
    scheme, _colon, rest = href.partition(':')
    if scheme.lower() == 'tel':
        return bool(re.sub(r'\D', '', rest)) and re.sub(r'\D', '', literal) == re.sub(r'\D', '', rest)
    address = rest if scheme.lower() == 'mailto' else href
    return literal.rstrip('/').lower() == address.rstrip('/').lower()


def _escape(text, escaped):
    """Экранировать то, что Markdown принял бы за разметку. Адреса — как есть."""
    out, position = [], 0
    for url in itertools.chain(_URL.finditer(text), [None]):
        part = text[position:url.start() if url else len(text)]
        for pattern, replacement in _ESCAPES:
            part = pattern.sub(replacement, part)
        for sign in escaped:
            part = part.replace(sign, '\\' + sign)
        out.append(part)
        if url:
            out.append(url.group())
            position = url.end()
    return ''.join(out)


def _is_punct(char):
    return unicodedata.category(char)[0] in 'PS'


def _separates(char):
    """Пробел или знак препинания, который признают все разборщики: символы вроде
    «₸» и «~» и эмодзи одни считают знаком, другие — буквой."""
    return char == ' ' or unicodedata.category(char)[0] == 'P'


def _pairs(text, sign):
    """Сложатся ли знаки sign в пару, то есть в выделение (правило CommonMark:
    открывает знак перед словом, закрывает — после; «_» внутри слова — не знак)."""
    opened = False
    for found in re.finditer('%s+' % re.escape(sign), text):
        before = text[found.start() - 1] if found.start() else ' '
        after = text[found.end()] if found.end() < len(text) else ' '
        left = after != ' ' and (not _is_punct(after) or before == ' ' or _is_punct(before))
        right = before != ' ' and (not _is_punct(before) or after == ' ' or _is_punct(after))
        if sign == '_':
            left, right = left and (not right or _is_punct(before)), right and (not left or _is_punct(after))
        if right and opened:
            return True
        opened = opened or left
    return False


def _fence(text, least):
    """Ограждение кода длиннее любой череды «`» внутри него."""
    return '`' * max([least] + [len(run) + 1 for run in re.findall('`+', text)])


# ── Помощники таблицы и списка ──────────────────────────────────────────────

Origin = namedtuple('Origin', 'tag column columns')


def _number(node, name, default=1):
    value = str(node.get(name) or '').strip()
    return int(value) if value.isdecimal() else default


def _grid(cells):
    """Клетки с объединениями → {(строка, колонка): исходная клетка} и ширина."""
    grid = {}
    for row, tags in enumerate(cells):
        column = 0
        for tag in tags:
            while (row, column) in grid:
                column += 1
            columns = max(1, _number(tag, 'colspan'))
            rows = min(max(1, _number(tag, 'rowspan')), len(cells) - row)
            for down in range(rows):
                for right in range(columns):
                    grid[(row + down, column + right)] = Origin(tag, column, columns)
            column += columns
    return grid, max((column for _row, column in grid), default=-1) + 1


def _is_header(cells):
    """Первая строка — шапка: она из <th> целиком, в <thead> или в ней <th> больше,
    чем во второй (у шапки слева <th> стоит в каждой строке — это не шапка)."""
    first = cells[0] if cells else []
    if not first:
        return False
    headers = [sum(tag.name == 'th' for tag in row) for row in cells[:2]]
    return (headers[0] == len(first) or first[0].find_parent('thead') is not None
            or (len(headers) > 1 and headers[0] > headers[1]))
