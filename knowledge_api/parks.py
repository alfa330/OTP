# -*- coding: utf-8 -*-
"""Парк в тексте фрагмента: назван запрошенный, чужой или «все парки». Чистая логика.

Зачем. Акции, телефоны и адреса в вики лежат общими статьями построчно: «№: 3;
Парк: Jana Алматы; …», «Таксопарк: Стабильный; Номер WhatsApp: …», «Парк: Все
парки, кроме Eki Dongelek, Anytime, Ноль такси». Партнёрский ИИ отвечает за один
парк, и строка про чужой парк в его ответе — ошибка водителю. Отсюда четыре
вердикта на фрагмент (статья + заголовок + текст):

    named      запрошенный парк назван — отдаём, даже если рядом названы другие;
    general    парков не названо вовсе — общая информация, отдаём;
    all_parks  «все парки», «парки партнёры Такси Про», «кроме …», «недоступна
               для парков …» — отдаём как есть: владелец 29.10.2026 — «если
               уверенность низкая, отдавать чуть больше информации, ИИ сама
               догадается»;
    other      названы только чужие парки — не отдаём.

У кусков-таблиц («№: 7; Парк: Tenge Taxi; …») решают поля «Парк:» строк, а не
подпись раздела над ними: «ВСЕ ПАРКИ АРХИВ» — ярлык архива, и строки чужих
парков под ним остаются чужими (разбор 15.12.2026).

Общая инструкция с оговоркой про чужой парк остаётся общей. «Пополнение через
Kaspi» — для всех, а «5,5 % — пополнение Ноль такси» в ней одна строка; до
17.12.2026 из-за этой строки кусок считался чужим целиком и доходил только до
Ноль такси: за 10 дней другие парки спросили о пополнении 847 раз и не получили
инструкцию ни разу, о комиссии за вывод — 0 из 109. Поэтому парк со своими
условиями (OWN_TERMS), названный в теле куска, чужим его не делает; делает —
поле «Парк:», название статьи, путь заголовков и первая строка куска (нарезка
ставит туда заголовок). Любой другой парк в теле — по-прежнему чужой кусок:
«Вы работаете у нас в iTaxi» в скрипте розыгрыша сказано про iTaxi.

Как узнаём парк. Названия берутся из справочника парков пространства
(wiki_taxi_parks) и дополняются известными написаниями из статей
(EXTRA_ALIASES: «Такси 24», «2Донгелек», «Tenge Taxi», «Глобал»). Слова, которые в
обычной речи парком не являются («честный», «ноль», «центр», «халык» — он же банк),
засчитываются только рядом со словом «парк/таксопарк/такси» и не перед «банк».
Парки, которых в справочнике нет, но которые встречаются в акциях («Каспий»,
«Anytime»), для фильтра — чужие, пока о них не спросили: на «работает ли парк с
Anytime» отвечает именно статья про Anytime (classify(question=…)).

Похожее на парк, но не парк (NOT_PARKS): система «iTaxi Sapar», «CRM iTaxi»,
Instagram itaxi.kazakhstan, канал «Itaxi Вопрос/Ответы» — и казахское «жаңа»
(«новый»), которое после свёртки букв совпадало с парком «Жана».
"""

import re

from wiki import directory as wiki_directory
from wiki import text as wiki_text

NAMED = 'named'
GENERAL = 'general'
ALL_PARKS = 'all_parks'
OTHER = 'other'
KEEP = frozenset((NAMED, GENERAL, ALL_PARKS))

# Другие написания парков по slug справочника. Латиница и кириллица, сокращения
# и формы, встречающиеся в статьях вики (сверено по проду 29.10.2026).
EXTRA_ALIASES = {
    'itaxi': ('itaxi', 'i taxi', 'ай такси', 'айтакси'),
    'itaxi-vip': ('itaxi vip', 'i taxi vip', 'ай такси вип', 'айтакси вип'),
    'taxi24': ('taxi24', 'taxi 24', 'такси24', 'такси 24'),
    'departament': ('департамент', 'departament', 'department'),
    'chestnyy-taksopark': ('честный', 'честный таксопарк', 'честные бонусы', 'chestny', 'chestnyy'),
    'global': ('global', 'глобал', 'global taxi', 'глобал такси'),
    'ipartner': ('ipartner', 'i partner', 'ай партнер', 'айпартнер'),
    'biznes-partner': ('бизнес партнер', 'business partner', 'вц бизнес', 'бизнес'),
    'halyk': ('халык', 'halyk', 'халик'),
    'qazaq': ('qazaq', 'казак'),
    'amanat': ('аманат', 'amanat'),
    'stabilnyy': ('стабильный', 'stabilny', 'stabilnyy'),
    'jana-taksi': ('jana', 'jana taxi', 'jana такси', 'жана такси', 'жана', 'джана'),
    '2dongelek': ('2dongelek', '2 dongelek', 'eki dongelek', 'екі дөңгелек', '2донгелек',
                  '2 донгелек', 'донгелек', 'еки донгелек', 'dongelek'),
    'tenge-taksi': ('тенге такси', 'tenge taxi', 'tenge', 'теңге такси'),
    'salam-taksi': ('salam', 'salam taxi', 'салам', 'салам такси'),
    'nol-taksi': ('ноль такси', 'нол такси', 'nol taxi', 'ноль'),
    'hokage-wolt': ('hokage', 'wolt', 'хокаге', 'вольт'),
    'centr-registraciy-regiony': ('центр регистраций', 'центр регистрации', 'центр рег', 'црр',
                                  'центр'),
}

# Названия, которые в обычной речи парком не являются: засчитываются только
# рядом со словом «парк/таксопарк/такси» и не перед «банк» («Халык банк»).
AMBIGUOUS = frozenset((
    'честный', 'ноль', 'нол', 'стабильный', 'департамент', 'department', 'бизнес',
    'центр', 'аманат', 'amanat', 'халык', 'halyk', 'халик', 'салам', 'salam', 'tenge',
    'жана', 'вольт', 'казак', 'партнер', 'регионы', 'regiony',
))

# Слова названий, которые сами по себе парком не бывают никогда: «тенге» — валюта
# в каждой второй акции, «такси» и «вип» — общие. Остаются только составные формы
# («тенге такси», «itaxi vip»).
NEVER_ALONE = frozenset(('тенге', 'такси', 'taxi', 'vip', 'вип', 'яна', 'про', 'pro'))

# Парки не из справочника, но встречающиеся в статьях: для фильтра — чужие.
FOREIGN_PARKS = {'каспий': 'Каспий', 'anytime': 'Anytime', 'энитайм': 'Anytime'}

# Парки со своими условиями — комиссией, графиком выплат, приложением. Общие
# инструкции называют их ради одной своей строки («Через Яндекс Про: 550 ₸ —
# Ноль такси»), и сама инструкция от этого чужой не становится. Список — по slug
# справочника: появится ещё один такой парк — добавить сюда.
OWN_TERMS = frozenset(('nol-taksi', '2dongelek'))

# Не парки: названия систем, аккаунтов и каналов, в которых стоит «iTaxi», и
# казахское «жаңа» — «новый» («Жаңа такси жүргізушісі» — новый водитель такси).
# Парк «Жаңа такси» узнаётся, только когда дальше стоит «парк» или конец текста.
# Заменяются пробелами той же длины: позиции в тексте обязаны совпадать (normalize).
NOT_PARKS = re.compile(
    r'i\s?taxi\s+sapar|crm\s+i\s?taxi|itaxi\.kazakhstan|i\s?taxi\s+вопрос'
    r'|(?:аккаунт|instagram|инстаграм)\w*\s+i\s?taxi'
    r'|жаңа(?!\s+такси\s*(?:парк|$))', re.IGNORECASE)

# «Все парки», «парки партнёры Такси Про», «кроме …», «аналогично офферу».
_ALL_PARKS = re.compile(
    r'(?<!\w)(?:все парки|всех парк\w*|всем паркам|во всех парках|все таксопарки'
    r'|всех таксопарк\w*|любо\w* парк\w*|парк\w* партн\w*|партн\w* такси про'
    r'|парк\w* аналогично|по всем паркам|igroup|айгруп|все наши парки)(?!\w)')
_CONTEXT = re.compile(r'(?<!\w)(?:парк\w*|таксопарк\w*|такси|taxi|park)(?!\w)')
_BANK = re.compile(r'(?<!\w)(?:банк\w*|bank\w*|homebank|kaspi\w*|каспи)(?!\w)')
_NON_WORD = re.compile(r'[^\w]')

# Список исключений: «кроме …», «за исключением …», «Исключение 2Донгелек»,
# «Акция недоступна для парков Eki Dongelek и Tenge», «не действует для …».
# Парки, названные ПОСЛЕ такого слова и до конца предложения, — те, к кому
# фрагмент как раз НЕ относится; сам фрагмент — про все остальные парки.
#
# Разбор журнала ключа Syntony 15.12.2026: кусок сценария ОАК «Быстрый старт …
# Акция недоступна для парков Eki Dongelek и Tenge» сито читало наоборот —
# отдавало ровно Tenge и Eki Dongelek, а для iTaxi, Jana и прочих выбрасывало
# как «про чужие парки»: за вечер он дошёл до партнёра один раз из 537 вызовов,
# хотя про «Быстрый старт» спросили десять раз.
_EXCLUSION = re.compile(
    r'(?<!\w)(?:кроме|исключени\w*|исключая|недоступн\w*|не доступн\w*|не действу\w*'
    r'|не распространя\w*|не участву\w*)(?!\w)')
_CLAUSE_END = re.compile(r'[.;!?\n]')

# Строка таблицы с полем парка: «№: 7; Парк: Tenge Taxi; Город: …» — так
# wiki/ai/tables.py разворачивает таблицы. Кому относится такая строка, решает
# значение поля, а не слова вокруг: подпись раздела «ВСЕ ПАРКИ АРХИВ» над
# строками Tenge, Jana и Каспия — ярлык архива, а не «акция для всех парков».
# Разбор 15.12.2026: за вечер 162 архивных фрагмента ушли партнёру с park_match
# all_parks только из-за этой подписи. Метка поля остаётся в строке: без
# «Таксопарк:» рядом двусмысленное «Халык» парком не засчиталось бы.
# «Кто участвует: Tenge. Все города» — та же графа в таблице акций сценария ОАК.
_PARK_FIELD = re.compile(r'(?:^|;)[ \t]*((?:(?:таксо)?парки?|кто участвует)[ \t]*:[^;\n]*)',
                         re.IGNORECASE | re.MULTILINE)
# Сколько знаков вокруг двусмысленного слова ищем слово-контекст.
WINDOW = 40
MIN_ALIAS = 3


def _folded(text):
    """Нижний регистр и русские буквы вместо казахских, без «не парков» — той же длины."""
    value = NOT_PARKS.sub(lambda found: ' ' * len(found.group(0)), str(text or ''))
    return wiki_text.fold_kazakh(value.lower())


def normalize(text):
    """Регистр, казахские буквы и ё — к русским; знаки — в пробелы той же длины.

    Длина сохраняется намеренно: вердикт смотрит на окно знаков вокруг
    совпадения, и позиции обязаны совпадать с исходным текстом."""
    return _NON_WORD.sub(' ', _folded(text))


def _compile(alias):
    words = alias.split()
    return re.compile(r'(?<!\w)' + r'\s+'.join(re.escape(word) for word in words) + r'(?!\w)')


def _aliases_for(park):
    names = set()
    for words in wiki_directory.park_name_words(park.get('name')):
        names.add(' '.join(words))
        if len(words) == 1:
            names |= wiki_directory.park_word_forms(words[0])
    names |= set(EXTRA_ALIASES.get(str(park.get('slug') or ''), ()))
    names.add(normalize(park.get('name')))
    cleaned = set()
    for name in names:
        value = ' '.join(normalize(name).split())
        if len(value) >= MIN_ALIAS and value not in NEVER_ALONE:
            cleaned.add(value)
    return cleaned


def _in_context(text, start, end):
    """Двусмысленное слово — парк, если рядом «парк/такси» и за ним не «банк»."""
    if _BANK.search(text[end:end + 16]):
        return False
    before = text[max(0, start - WINDOW):start]
    after = text[end:end + WINDOW]
    return bool(_CONTEXT.search(before) or _CONTEXT.search(after))


def _excluded_spans(text):
    """Участки текста после слова-исключения до конца предложения.

    Координаты — те же, что у normalize(): обе строки собраны из одной свёртки
    регистра и казахских букв, а normalize меняет знак на пробел той же длины.
    Конец предложения ищется здесь, до замены знаков пробелами."""
    folded = _folded(text)
    spans = []
    for cue in _EXCLUSION.finditer(folded):
        end = _CLAUSE_END.search(folded, cue.end())
        spans.append((cue.end(), end.start() if end else len(folded)))
    return spans


class ParkMatcher:
    """Парки пространства + их написания. Один на запрос, строится за миллисекунды."""

    def __init__(self, parks):
        self.names = {}
        self._patterns = []
        self._own_terms = set()
        self._texts = {}
        for park in parks:
            park_id = int(park['id'])
            self.names[park_id] = park.get('name')
            if park.get('slug') in OWN_TERMS:
                self._own_terms.add(park_id)
            for alias in _aliases_for(park):
                self._patterns.append((park_id, alias.split(), _compile(alias), alias in AMBIGUOUS))
        for index, (alias, name) in enumerate(sorted(FOREIGN_PARKS.items()), start=1):
            self.names[-index] = name
            self._patterns.append((-index, alias.split(), _compile(alias), False))

    def _read(self, text):
        """(нормализованный текст, его парки). Вердикт смотрит на один текст трижды, а
        разбирается он один раз."""
        text = str(text or '')
        if text not in self._texts:
            norm = normalize(text)
            self._texts[text] = (norm, self._hits(norm))
        return self._texts[text]

    def _hits(self, norm):
        """[(начало, конец, id парка)] в нормализованном тексте, без перекрытий.

        Сначала — есть ли слова написания в тексте вообще: регулярных выражений почти
        полторы сотни, и без этой проверки сито занимало полсекунды на вопрос."""
        hits = []
        for park_id, words, regex, ambiguous in self._patterns:
            if not all(word in norm for word in words):
                continue
            for match in regex.finditer(norm):
                if ambiguous and not _in_context(norm, match.start(), match.end()):
                    continue
                hits.append((match.start(), match.end(), park_id))
        # «iTaxi VIP» подходит и под «iTaxi»: остаётся более длинное совпадение.
        hits.sort(key=lambda hit: (-(hit[1] - hit[0]), hit[0]))
        taken = []
        for start, end, park_id in hits:
            if any(start < t_end and end > t_start for t_start, t_end, _id in taken):
                continue
            taken.append((start, end, park_id))
        return taken

    def mentions(self, text):
        """{id парка: название} — кто назван в тексте. Чужие из FOREIGN_PARKS — с id < 0."""
        return {park_id: self.names.get(park_id) for _start, _end, park_id in self._read(text)[1]}

    def _scope(self, text):
        """Кому относится текст, в котором запрошенный парк не назван.

        all_parks — «все парки …» или список исключений («кроме …», «недоступна
        для парков …»): текст про все парки, кроме названных; other — названы
        чужие парки и только они; general — парков не названо."""
        norm, hits = self._read(text)
        if _ALL_PARKS.search(norm):
            return ALL_PARKS
        if not hits:
            return GENERAL
        spans = _excluded_spans(text)
        if any(low <= start and end <= high
               for start, end, _id in hits for low, high in spans):
            return ALL_PARKS
        return OTHER

    def classify(self, park_id, text, *, title=None, heading=None, question=None):
        """Вердикт фрагмента для запрошенного парка: named | all_parks | general | other.

        text — тело куска; title и heading — название статьи и путь заголовков;
        question — вопрос водителя: парк не из справочника (Anytime), о котором
        прямо спросили, чужим не считается.

        Запрошенный парк назван где угодно — named. Иначе у кусков-таблиц решают
        поля «Парк:» строк (одна строка про все парки или без парка — фрагмент
        отдаётся; все строки про чужие парки — нет). У остальных чужим кусок
        делает подпись — название, путь заголовков, первая строка — и любой
        чужой парк в теле, кроме парков со своими условиями (OWN_TERMS)."""
        body = str(text or '')
        label = ' '.join(str(part) for part in (title, heading, body.split('\n', 1)[0]) if part)
        whole = ' '.join(str(part) for part in (title, heading, text) if part)
        if int(park_id) in self.mentions(whole):
            return NAMED
        fields = [match.group(1) for match in _PARK_FIELD.finditer(body)]
        if fields:
            verdicts = {self._scope(field) for field in fields}
            if ALL_PARKS in verdicts:
                return ALL_PARKS
            if GENERAL in verdicts:
                return GENERAL
            return OTHER
        verdict = self._scope(whole)
        if verdict != OTHER:
            return verdict
        asked = {pid for pid in self.mentions(question) if pid < 0} if question else set()
        if set(self.mentions(label)) - asked:
            return OTHER
        return GENERAL if set(self.mentions(whole)) <= self._own_terms | asked else OTHER

    def others_in(self, park_id, text):
        """Названия других парков справочника в тексте — для пометки «в вопросе другой
        парк»: ответ за него не даётся."""
        return sorted(name for pid, name in self.mentions(text).items()
                      if pid > 0 and pid != int(park_id) and name)

    def strangers_in(self, text):
        """Названия парков не из справочника (Anytime) — о них ответ даётся, если спросили."""
        return sorted({name for pid, name in self.mentions(text).items() if pid < 0})
