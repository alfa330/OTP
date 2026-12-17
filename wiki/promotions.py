# -*- coding: utf-8 -*-
"""Справочник акций: словарь полей, проверка формы и текст записи. Без базы.

Владелец 17.12.2026 выбрал вариант Б по разбору Syntony: акции — отдельными
записями, чтобы партнёрский ИИ получал все акции парка одним запросом. До этого
они жили строками статьи «Все акции»: парки — словами («Все таксопарки, кроме
EkiDongelekи Tenge»), даты — как придётся («28.10 - ∞», «?»), архив рядом с
действующим. Таблицы под справочник стояли с самого начала (wiki/parks.py), но
полей в них не было, и записей — тоже.

SQL живёт в wiki/parks.py под стражей пространства (tests/test_wiki_directory_space.py),
роуты — в wiki/routes_parks.py, отдача партнёру — в knowledge_api/promotions.py.

Кому акция — двумя полями, а не одним: когда водитель пришёл (audience) и кто он
(profiles). «Новые водители и курьеры» и «Пешие и мото-курьеры» одним списком не
записать, не заведя по слову на каждое сочетание. Пусто — без ограничения.

Прошедшая акция в архив сама не переносится и этого не требует: состояние (state)
считается по датам, и закончившаяся перестаёт действовать в полночь, без правок.
"""

from datetime import date, datetime

AUDIENCE = (
    ('new', 'Новые'),
    ('returning', 'Отток'),
    ('active', 'Действующие'),
)
PROFILES = (
    ('driver', 'Водители'),
    ('courier_foot', 'Пешие курьеры'),
    ('courier_moto', 'Мото-курьеры'),
    ('courier_auto', 'Авто-курьеры'),
    ('cargo', 'Грузовые'),
)
ALL, ONLY, EXCEPT = 'all', 'only', 'except'
PARKS_MODES = (ALL, ONLY, EXCEPT)

RUNNING, PLANNED, FINISHED, ARCHIVED = 'running', 'planned', 'finished', 'archived'
STATES = (RUNNING, PLANNED, FINISHED, ARCHIVED)

TITLE_MAX = 255
GROUP_MAX = 64
REWARD_MAX = 1_000_000_000
# Короткие поля — одна фраза: длинный текст в «Условии» партнёрский ИИ перескажет
# целиком. Подробности — в «Важно» и в готовом тексте для водителя.
_TEXTS = {
    'condition': ('Условие', 500),
    'reward_text': ('Награда', 500),
    'how_to_join': ('Как подключиться', 500),
    'description': ('Важно', 2000),
    'driver_text_ru': ('Текст для водителя', 2000),
    'driver_text_kk': ('Текст на казахском', 2000),
    'operator_notes': ('Заметка оператору', 2000),
}
_LISTS = {'audience': dict(AUDIENCE), 'profiles': dict(PROFILES)}
_DATES = {'starts_at': ('Начало', '00:00:00'), 'ends_at': ('Окончание', '23:59:59')}


def vocabulary():
    """Подписи кодов — форме и списку: второго перечня во фронте не заводится."""
    return {'audience': [{'value': code, 'label': label} for code, label in AUDIENCE],
            'profiles': [{'value': code, 'label': label} for code, label in PROFILES]}


def _moment(value, clock):
    """Дата формы → момент базы: начало — с полуночи, окончание — по последнюю секунду.

    «По 30.12» включает весь день 30 декабря: дата без времени, записанная полуночью,
    закончила бы акцию накануне."""
    text = str(value or '').strip()
    if not text:
        return None
    if len(text) == 10:
        return '%s %s' % (date.fromisoformat(text).isoformat(), clock)
    return datetime.fromisoformat(text).replace(tzinfo=None).isoformat(sep=' ', timespec='seconds')


def clean(data):
    """(поля, ошибка): разобрать присланное формой. В полях — только присланные ключи."""
    fields = {}
    if 'title' in data:
        title = ' '.join(str(data.get('title') or '').split())
        if not title:
            return None, 'Укажите название акции'
        if len(title) > TITLE_MAX:
            return None, 'Название длиннее %d знаков' % TITLE_MAX
        fields['title'] = title
    for name, (label, limit) in _TEXTS.items():
        if name in data:
            text = str(data.get(name) or '').strip()
            if len(text) > limit:
                return None, '«%s» длиннее %d знаков' % (label, limit)
            fields[name] = text or None
    if 'combinable_group' in data:
        group = ' '.join(str(data.get('combinable_group') or '').split())
        if len(group) > GROUP_MAX:
            return None, 'Группа длиннее %d знаков' % GROUP_MAX
        fields['combinable_group'] = group or None
    for name, known in _LISTS.items():
        if name in data:
            values = data.get(name) or []
            if not isinstance(values, (list, tuple)) or any(str(value) not in known for value in values):
                return None, 'Неизвестное значение в поле «Кому»'
            # Порядок — словаря, а не нажатий: одинаковый выбор хранится одинаково.
            fields[name] = [code for code in known if code in {str(value) for value in values}]
    if 'reward_amount' in data:
        raw = data.get('reward_amount')
        if raw in (None, ''):
            fields['reward_amount'] = None
        else:
            digits = str(raw).replace(' ', '').replace('\u00a0', '')
            if isinstance(raw, bool) or not digits.isdigit() or int(digits) > REWARD_MAX:
                return None, 'Сумма — целое число тенге'
            fields['reward_amount'] = int(digits)
    for name, (label, clock) in _DATES.items():
        if name in data:
            try:
                fields[name] = _moment(data.get(name), clock)
            except ValueError:
                return None, '«%s» — дата в виде ГГГГ-ММ-ДД' % label
    if 'parks_mode' in data:
        if data.get('parks_mode') not in PARKS_MODES:
            return None, 'Выберите парки: все, только эти или все, кроме этих'
        fields['parks_mode'] = data['parks_mode']
    if data.get('status') in ('active', 'archived'):
        fields['status'] = data['status']
    return fields, None


def issue(promo):
    """Чего не хватает записи целиком (после наложения правки) — фраза или None.

    Отдельно от clean: правка одного поля приходит без остальных, а «конец раньше
    начала» и «ни одного парка» видны только по записи в сборе."""
    if not promo.get('title'):
        return 'Укажите название акции'
    if promo.get('status') == ARCHIVED:
        return None                         # убрать в архив можно и недописанную
    if not promo.get('condition'):
        return 'Напишите, что сделать водителю, — поле «Условие»'
    if promo.get('reward_amount') is None and not promo.get('reward_text'):
        return 'Укажите награду: сумму или словами'
    if promo.get('parks_mode') in (ONLY, EXCEPT) and not promo.get('picked_park_ids'):
        return 'Выберите парки — или поставьте «Все»'
    start, end = day(promo.get('starts_at')), day(promo.get('ends_at'))
    if start and end and end < start:
        return 'Окончание раньше начала'
    return None


def day(value):
    """Дата момента из базы или формы: date | None."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or '').strip()
    return date.fromisoformat(text[:10]) if text else None


def money(amount):
    """5000 → «5 000 ₸»."""
    return '{:,}'.format(int(amount)).replace(',', ' ') + ' ₸'


def reward(promo):
    """Награда одной строкой: сумма и слова, если есть и то и другое."""
    parts = []
    if promo.get('reward_amount') is not None:
        parts.append(money(promo['reward_amount']))
    if promo.get('reward_text'):
        parts.append(str(promo['reward_text']).strip().rstrip('.'))
    return ' '.join(parts)                 # «5 000 ₸ тому, кто привёл друга»


def period(promo):
    """«с 01.08.2026», «с 26.11.2026 по 30.12.2026» или пусто."""
    start, end = day(promo.get('starts_at')), day(promo.get('ends_at'))
    said = []
    if start:
        said.append('с %s' % start.strftime('%d.%m.%Y'))
    if end:
        said.append('по %s' % end.strftime('%d.%m.%Y'))
    return ' '.join(said)


def whom(promo):
    """«новые; пешие курьеры, мото-курьеры» или пусто — акция для всех."""
    said = [', '.join(known[code].lower() for code in (promo.get(name) or ()) if code in known)
            for name, known in (('audience', _LISTS['audience']), ('profiles', _LISTS['profiles']))]
    return '; '.join(part for part in said if part)


def summary(promo):
    """Условие и награда одной фразой — для карточки парка у помощника и на его странице."""
    said = [str(promo.get('condition') or '').strip().rstrip('.'), reward(promo)]
    return ' — '.join(part for part in said if part)


def lines(promo, *, brief=False):
    """Запись по строке на факт, с подписью поля — фрагмент для ИИ.

    Подпись в каждой строке: модель цитирует строку, а число без подписи («5 000 ₸»)
    склеивается с соседней акцией. Заметки оператору здесь нет: текст уходит наружу.
    brief — без «Как подключиться» и «Важно», это вдвое короче: в списке из десяти
    акций хватает того, что, за что, кому и до какого числа."""
    said = ['Акция «%s».' % promo['title']]
    facts = [('Условие', promo.get('condition')),
             ('Награда', reward(promo)),
             ('Срок действия', period(promo)),
             ('Кому', whom(promo)),
             ('Города', ', '.join(promo.get('cities') or ()))]
    if not brief:
        facts += [('Как подключиться', promo.get('how_to_join')),
                  ('Важно', promo.get('description'))]
    for label, value in facts:
        text = ' '.join(str(value or '').split()).rstrip('.')
        if text:
            said.append('%s: %s.' % (label, text))
    return said
