"""Правила «Тайного Санты». Чистая логика: ни базы, ни Flask, ни часов.

Здесь:
  * сезон игры по дате;
  * сроки отдела и стадия игры по ним (владелец 02.12.2026);
  * пожелание — чистка и проверка текста (зеркало — santaModel.js, тест сверяет);
  * подпись под условиями участия — штрихи пёрышком;
  * выбор подопечного — кого вытянет рандомайзер: без «1 дарит 2, а 2 — 1» и с
    «парень — девушка», пока так складывается (владелец 08.12.2026);
  * пол по карточке, а если там пусто — по ФИО (для «парень — девушка»);
  * пары, заданные руководителем до дня жеребьёвки (владелец 04.12.2026);
  * место в идущей жеребьёвке для вступившего после срока (владелец 07.12.2026).

Ход игры (02.12.2026). Глава отдела выставляет три даты: до какого дня
принимаются письма, с какого дня тянут подопечных и когда дарят подарки. До
срока приёма каждый, кто хочет играть, принимает условия (подписывает
соглашение) и пишет пожелание — один раз, потом оно не меняется. После срока
состав игры закрыт: тянут и попадают в хоровод только вступившие. Исключение —
кому супер-админ открыл вступление после срока (07.12.2026): он вступает, пока
для него есть место в жеребьёвке (room_for_newcomer).

Тянут всё равно по одному — кто когда пришёл в день жеребьёвки. У такой
жеребьёвки одна классическая ловушка: последний, кто тянет, может остаться с
единственным свободным именем — своим. Обходится она одним правилом на каждом
шаге (choose_receiver): выбор, после которого ждущим уже не разойтись по
свободным именам, откладываем, пока есть другой. При постоянном составе этого
хватает, чтобы цепочка всегда замкнулась при любом порядке прихода людей —
это проверяет симуляция в tests/test_secret_santa.py. А постоянный состав
теперь гарантирует срок приёма писем.
"""

import json
import math
import re
import unicodedata
from collections import Counter
from datetime import date, datetime, time, timedelta

# ─────────────────────────────────────────────────────────────────────────────
# Сезон
# ─────────────────────────────────────────────────────────────────────────────

# С какого месяца начинается следующий сезон. Январь — ещё прошлый: подарки
# дарят и в первые дни года, и человек должен видеть своего подопечного. С
# 1 февраля игра начинается заново — пустая, без отделов, пар и пожеланий.
SEASON_FIRST_MONTH = 2


def season_for(day):
    """Сезон — год того декабря, к которому относится игра."""
    return day.year if day.month >= SEASON_FIRST_MONTH else day.year - 1


def new_year_of(season):
    """Какой Новый год встречают в этом сезоне: сезон 2026 — Новый год 2027."""
    return int(season) + 1


# ─────────────────────────────────────────────────────────────────────────────
# Кто в игре
# ─────────────────────────────────────────────────────────────────────────────

# Статусы, с которыми человек играет. Уволенных нет по смыслу, «Б/С» — долгий
# отпуск без содержания: человека нет на работе, подарок ему не передать, и
# сам он никому его не принесёт. Больничный и ежегодный отпуск — короткие, на
# праздник человек вернётся. Псевдонимы unpaid_leave (= bs) и dismissal
# (= fired) не играют так же, как их основные значения.
PLAYING_STATUSES = ('working', 'sick_leave', 'annual_leave')

# Кто в игре отдела. Отдел играет целиком — каждый, у кого он в карточке, любой
# должности (02.12.2026). Кроме отделов из ROSTER_DEPARTMENT_CODES — там играет
# состав (владелец 07.12.2026: «в составе людей, так должны быть руководитель
# отдела, супервайзеры, и операторы данных супервайзеров»; стажёров — тоже, ответ
# на уточнение; затем — «убери вот этих лишних из сзов… оп и тез кц можешь не
# трогать»): руководитель (head_user_id в «Отделах», даже из другого отдела), СВ
# отдела (роль СВ и этот отдел в карточке) и операторы и стажёры, чей СВ — один из
# них (users.supervisor_id; его ставит группа оператора). Тренеры, админы и
# супер-админы такого отдела, операторы и стажёры без СВ в его игру не входят.
# Отдел — по коду в «Отделах», как ICORE_PHONE_HEAD_DEPARTMENT_CODES в bot_schedule2.py.
# Человек играет в одном отделе (queries.roster_sql).
ROSTER_DEPARTMENT_CODES = ('szov',)
SUPERVISOR_ROLES = ('sv', 'supervisor')
TEAM_ROLES = ('operator',)

# Стажёр (роль trainee) не играет ни в каком отделе — ни отдел целиком, ни состав СЗоВ, ни
# поимённо. Владелец 08.12.2026: «Стажеры попали во все разделы куда только могут попасть
# операторы. Надо исправлять. Они сейчас даже в тайном санте есть» — учётки стажёров с 04.12
# заводит «Воронка найма» на время обучения (hiring/accounts.py: до линии человек не
# сотрудник), и все они стояли в игре ОП. 07.12 стажёров в составе СЗоВ оставляли; у стажёров
# СВ нет, и в СЗоВ из-за этого никто не выпадает. Вышел на линию — учётка становится
# операторской и в игру входит обычным порядком.
NOT_PLAYING_ROLES = ('trainee',)

# Кроме состава — люди, добавленные в игру отдела поимённо: (код отдела, id учётки).
# Владелец 08.12.2026: «для отдела сзов двух рекрутеров нужно добавить в тайную санту —
# Айсулу и Дамели»; на вопрос «кнопкой или только их» — «только этих двоих». Учётки — по
# id, как access.LEAD_USER_IDS. Добавленный играет в этом отделе, даже если отдел из
# его карточки тоже в игре (queries.roster_sql); убрать его можно, как любого, —
# «Убрать из игры».
ROSTER_EXTRA_MEMBERS = (('szov', 543), ('szov', 521))

# В хоровод попадают только вступившие: принявшие условия и написавшие
# пожелание до срока. Прежнее правило «имя выпадает, только если человек
# заходил на портал последние 60 дней» (против мёртвых дублей учёток) этим
# закрыто само: мёртвая учётка условия не подпишет.


def is_playing_status(status):
    return str(status or '').strip().lower() in PLAYING_STATUSES


# ─────────────────────────────────────────────────────────────────────────────
# Сроки отдела и стадия игры
# ─────────────────────────────────────────────────────────────────────────────

# Стадии игры отдела по срокам (все даты — дни по Алматы, включительно):
#   unscheduled  — дат ещё нет: письма принимаются, жеребьёвка закрыта;
#   registration — по день wish_deadline: принимают условия и пишут пожелания;
#   waiting      — после срока и до начала жеребьёвки: состав закрыт, вступившие ждут;
#   draw         — с начала жеребьёвки: вступившие тянут подопечных (и после дня
#                  подарков — кто опоздал, всё равно вытянет).
# Начало жеребьёвки и вручение подарков — день и точное время (владелец 08.12.2026:
# «дату и точное время нужно задавать, могут менять суперадмины»): draw_from +
# draw_time, gift_day + gift_time. Время не задано — с начала дня, как раньше.
PHASE_UNSCHEDULED = 'unscheduled'
PHASE_REGISTRATION = 'registration'
PHASE_WAITING = 'waiting'
PHASE_DRAW = 'draw'
SCHEDULE_FIELDS = ('wish_deadline', 'draw_from', 'gift_day')
TIME_FIELDS = ('draw_time', 'gift_time')
_SCHEDULE_LABELS = {
    'wish_deadline': 'последний день приёма писем',
    'draw_from': 'день жеребьёвки',
    'gift_day': 'день подарков',
}
_ISO_DAY = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_HHMM = re.compile(r'^([01]?\d|2[0-3]):([0-5]\d)$')


def season_last_day(season):
    """Последний день сезона — 31 января: с 1 февраля игра начинается заново."""
    return date(int(season) + 1, SEASON_FIRST_MONTH, 1) - timedelta(days=1)


def _moment(when):
    """Момент времени: день (date) — его начало, 00:00; datetime — как есть."""
    if isinstance(when, datetime):
        return when
    return datetime.combine(when, time.min)


def _day(when):
    return when.date() if isinstance(when, datetime) else when


def draw_start(schedule):
    """Когда открывается жеребьёвка: день и время (не задано — начало дня)."""
    return datetime.combine(schedule['draw_from'], schedule.get('draw_time') or time.min)


def gift_start(schedule):
    """Когда вручают подарки: день и время (не задано — начало дня)."""
    return datetime.combine(schedule['gift_day'], schedule.get('gift_time') or time.min)


def draw_open(schedule, when):
    """Открылась ли жеребьёвка к моменту when (datetime или начало дня date)."""
    return _moment(when) >= draw_start(schedule)


def phase_of(schedule, when):
    """Стадия игры отдела. schedule — словарь сроков или None; when — сейчас
    (datetime) или день (date — тогда его начало, 00:00)."""
    if not schedule:
        return PHASE_UNSCHEDULED
    # Жеребьёвка в последний день приёма писем (с точным временем, 08.12.2026) — письма
    # принимают до её начала, ожидания нет.
    if _day(when) <= schedule['wish_deadline'] and _moment(when) < draw_start(schedule):
        return PHASE_REGISTRATION
    if _moment(when) < draw_start(schedule):
        return PHASE_WAITING
    return PHASE_DRAW


def no_draw(schedule):
    """Игра отдела без жеребьёвки (владелец 09.12.2026, СЗоВ: «жеребьёвки нет, сотрудник
    будет видеть весь список участвующих и их пожелания»): имена не тянут, пар нет,
    вступившие видят друг друга с пожеланиями. Отметка — у сроков отдела в сезоне."""
    return bool(schedule and schedule.get('no_draw'))


def can_join(schedule, today):
    """Принимаются ли ещё письма: дат нет или срок не прошёл."""
    return phase_of(schedule, today) in (PHASE_UNSCHEDULED, PHASE_REGISTRATION)


# Когда ведущие задают и меняют пары (владелец 04.12.2026: «после установки сроков
# и сумму, до дня жеребьёвки»; 08.12.2026: «даже после жеребьёвки можно было
# поменять людей»): сроки и сумма уже назначены. До начала жеребьёвки — пары
# задают заранее; с её начала тем, кто ещё не тянул, имя по-прежнему задают
# заранее (выпадет, когда он потянет конверт), а у вытянувших меняют подопечного
# (service.change_pair).
PRESETS_NOT_YET = 'not_yet'
PRESETS_OPEN = 'open'
PRESETS_DRAW = 'draw'


def presets_window(schedule, when):
    """not_yet — нет сроков или суммы; open — жеребьёвка не началась, пары задают
    заранее; draw — жеребьёвка идёт: не вытянувшим задают заранее, вытянувшим меняют."""
    if not schedule or schedule.get('gift_limit') is None:
        return PRESETS_NOT_YET
    if _moment(when) >= draw_start(schedule):
        return PRESETS_DRAW
    return PRESETS_OPEN


def format_day(day):
    return day.strftime('%d.%m.%Y') if day else ''


def format_time(value):
    """time → «15:00»; None — пусто."""
    return value.strftime('%H:%M') if value else ''


def format_moment(day, at=None):
    """«11.12.2026 в 15:00» или «11.12.2026», если время не задано."""
    text = format_day(day)
    return '%s в %s' % (text, format_time(at)) if text and at else text


def parse_time(value):
    """Время из «ЧЧ:ММ» (как шлёт поле времени) или None."""
    if isinstance(value, time):
        return value.replace(second=0, microsecond=0)
    match = _HHMM.match(value.strip()) if isinstance(value, str) else None
    if not match:
        return None
    return time(int(match.group(1)), int(match.group(2)))


class ScheduleError(ValueError):
    def __init__(self, message, code):
        super().__init__(message)
        self.message = message
        self.code = code


def parse_day(value):
    """Дата из 'ГГГГ-ММ-ДД' (как шлёт календарь) или None."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = value.strip() if isinstance(value, str) else ''
    if not _ISO_DAY.match(text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


# Сумма подарка (владелец 03.12.2026: «назначаешь жеребьёвку и нужно вписать
# сумму, после этого его изменить не получится»): целые тенге, вписывается
# вместе со сроками и с первого сохранения закреплена — не меняет никто.
GIFT_LIMIT_MIN = 100
GIFT_LIMIT_MAX = 10_000_000
_MONEY_NOISE = re.compile('[\\s\u00a0\u202f\u2009_₸]|тг\\.?$', re.IGNORECASE)


def parse_gift_limit(value):
    """Сумма из числа или строки («10 000», «10000 ₸») — целое число или None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str):
        text = _MONEY_NOISE.sub('', value.strip())
        if text.isdigit() and len(text) <= 12:
            return int(text)
    return None


def format_money(amount):
    """10000 → «10 000 ₸»: разряды неразрывными пробелами, как на экране."""
    return '{:,}'.format(int(amount)).replace(',', '\u00a0') + '\u00a0₸'


def _validate_gift_limit(raw_value, current_limit):
    """Сумма для записи. Уже закреплена — только она же (пусто — тоже она)."""
    given = None if raw_value in (None, '') else parse_gift_limit(raw_value)
    if current_limit is not None:
        if raw_value not in (None, '') and given != current_limit:
            raise ScheduleError('Сумму подарка не меняют: она закреплена при назначении сроков',
                                'SANTA_LIMIT_LOCKED')
        return current_limit
    if raw_value in (None, ''):
        raise ScheduleError('Впишите сумму подарка', 'SANTA_LIMIT_REQUIRED')
    if given is None:
        raise ScheduleError('Сумма подарка — целое число тенге', 'SANTA_LIMIT_INVALID')
    if not GIFT_LIMIT_MIN <= given <= GIFT_LIMIT_MAX:
        raise ScheduleError('Сумма подарка — от %s до %s' % (format_money(GIFT_LIMIT_MIN), format_money(GIFT_LIMIT_MAX)),
                            'SANTA_LIMIT_RANGE')
    return given


def _validate_times(raw, current, can_time):
    """Время начала жеребьёвки и вручения подарков. Задаёт его супер-админ
    (can_time): у остальных присланное время не берётся — остаётся то, что стоит."""
    times = {}
    for field in TIME_FIELDS:
        if can_time and field in raw:
            value = raw.get(field)
            if value in (None, ''):
                times[field] = None
                continue
            parsed = parse_time(value)
            if parsed is None:
                raise ScheduleError('Время — в виде ЧЧ:ММ, например 15:00', 'SANTA_TIME_INVALID')
            times[field] = parsed
        else:
            times[field] = (current or {}).get(field)
    return times


def validate_schedule(raw, *, today, season, current=None, locked=False, now=None, can_time=False):
    """Три даты главы и сумма подарка — или ScheduleError с текстом для человека.

    Время начала жеребьёвки и вручения подарков (draw_time, gift_time; 08.12.2026)
    задаёт только супер-админ (can_time); не задано — с начала дня. Новый или
    изменённый момент со временем не может быть раньше now.

    current — даты, которые уже стоят (None — ставятся впервые); locked —
    в отделе уже вытянули хоть одно имя: тогда срок приёма и день жеребьёвки
    не двигаются (состав и порядок уже сложились), меняется только день
    подарков. Новая или изменённая дата не может быть в прошлом; неизменённая —
    может (срок приёма прошёл — его не надо «переставлять», чтобы поменять
    день подарков). Сумма обязательна, пока её нет, и после записи не меняется
    (сроки, поставленные до появления суммы, при следующем сохранении её
    требуют).
    """
    raw = raw if isinstance(raw, dict) else {}
    days = {}
    for field in SCHEDULE_FIELDS:
        day = parse_day(raw.get(field))
        if day is None:
            raise ScheduleError('Укажите %s' % _SCHEDULE_LABELS[field], 'SANTA_DATES_REQUIRED')
        days[field] = day
    if days['draw_from'] < days['wish_deadline']:
        raise ScheduleError('Жеребьёвка начинается на следующий день после приёма писем или позже',
                            'SANTA_DATES_ORDER')
    if days['gift_day'] < days['draw_from']:
        raise ScheduleError('День подарков — не раньше дня жеребьёвки', 'SANTA_DATES_ORDER')
    last = season_last_day(season)
    if days['gift_day'] > last:
        raise ScheduleError('День подарков — не позже %s: потом начинается новый сезон игры' % format_day(last),
                            'SANTA_DATES_SEASON')
    days.update(_validate_times(raw, current, can_time))
    # В последний день приёма писем жеребьёвка — только с точным временем (владелец
    # 08.12.2026: «не могу поставить срок жеребьёвки 8 декабря 16:30»): письма принимают
    # до него. Без времени — со следующего дня, как было.
    if days['draw_from'] == days['wish_deadline'] and days['draw_time'] is None:
        raise ScheduleError('Жеребьёвка начинается на следующий день после приёма писем или позже; в сам последний '
                            'день — только с точным временем (его задаёт супер-админ)', 'SANTA_DATES_ORDER')
    if gift_start(days) < draw_start(days):
        raise ScheduleError('Подарки вручают не раньше начала жеребьёвки', 'SANTA_DATES_ORDER')
    changed = [f for f in SCHEDULE_FIELDS + TIME_FIELDS if (current or {}).get(f) != days[f]]
    if locked and any(f in ('wish_deadline', 'draw_from', 'draw_time') for f in changed):
        raise ScheduleError('Жеребьёвка в отделе уже идёт: срок приёма писем и начало жеребьёвки не меняются — '
                            'только день и время подарков', 'SANTA_DATES_LOCKED')
    for field in changed:
        if field in SCHEDULE_FIELDS and days[field] < today:
            raise ScheduleError('%s не может быть в прошлом' % _SCHEDULE_LABELS[field].capitalize(),
                                'SANTA_DATES_PAST')
    if now is not None:
        for day_field, time_field, start, label in (('draw_from', 'draw_time', draw_start, 'Начало жеребьёвки'),
                                                    ('gift_day', 'gift_time', gift_start, 'Вручение подарков')):
            moved = day_field in changed or time_field in changed
            if moved and days[time_field] is not None and start(days) < now:
                raise ScheduleError('%s не может быть в прошлом — время уже прошло' % label, 'SANTA_DATES_PAST')
    days['gift_limit'] = _validate_gift_limit(raw.get('gift_limit'), (current or {}).get('gift_limit'))
    return days


# ─────────────────────────────────────────────────────────────────────────────
# Пожелание
# ─────────────────────────────────────────────────────────────────────────────

WISH_MAX_LENGTH = 600

# Управляющее, кроме перевода строки, — в пробел: C0 (и табуляция), DEL, C1.
_CONTROL = re.compile('[\u0000-\u0009\u000b-\u001f\u007f-\u009f]')
# Невидимое — прочь: нулевые пробелы и соединители, метки направления текста
# (ими переворачивают строку на экране), невидимые операторы, BOM. Пробелом
# их не заменить: слово с нулевым пробелом внутри — по-прежнему одно слово.
_INVISIBLE = re.compile('[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]')
# Одиночные суррогаты приходят из JSON как есть и роняют запись в UTF-8.
_SURROGATE = re.compile('[\ud800-\udfff]')
_SPACES = re.compile('[ \u00a0\u2000-\u200a\u202f\u205f\u3000]+')
_MANY_BREAKS = re.compile('\n{3,}')


class WishError(ValueError):
    def __init__(self, message, code):
        super().__init__(message)
        self.message = message
        self.code = code


def clean_wish(value):
    """Текст пожелания, каким он ляжет в базу: без невидимого, без пробелов по
    краям строк, не больше одной пустой строки подряд."""
    text = unicodedata.normalize('NFC', str(value or ''))
    text = text.replace('\r\n', '\n').replace('\r', '\n').replace('\u2028', '\n').replace('\u2029', '\n')
    text = _SURROGATE.sub('', text)
    text = _INVISIBLE.sub('', text)
    text = _CONTROL.sub(' ', text)
    lines = [_SPACES.sub(' ', line).strip() for line in text.split('\n')]
    text = _MANY_BREAKS.sub('\n\n', '\n'.join(lines))
    return text.strip()


def validate_wish(value):
    """Чистый текст пожелания или WishError с текстом для человека.

    Не строка (число, список из чужого клиента) — то же, что пусто: превращать
    её в текст «['…']» и записывать как пожелание нельзя."""
    text = clean_wish(value) if isinstance(value, str) else ''
    if not text:
        raise WishError('Напишите, что хотели бы получить', 'SANTA_WISH_EMPTY')
    if len(text) > WISH_MAX_LENGTH:
        raise WishError('Пожелание длиннее %d знаков — сократите его' % WISH_MAX_LENGTH,
                        'SANTA_WISH_TOO_LONG')
    return text


# ─────────────────────────────────────────────────────────────────────────────
# Подпись под условиями участия
# ─────────────────────────────────────────────────────────────────────────────

# Подпись пёрышком — штрихи [[x, y], …] в поле SIGNATURE_WIDTH × SIGNATURE_HEIGHT
# (клиент приводит к нему любое поле на экране). Хранится компактным JSON — им
# же экран рисует её обратно. Пределы — против мусора: живая подпись — это
# десяток штрихов и сотни точек.
SIGNATURE_WIDTH = 1000
SIGNATURE_HEIGHT = 300
SIGNATURE_MAX_STROKES = 120
SIGNATURE_MAX_POINTS = 4000
# Короче — это щелчок или точка, а не роспись.
SIGNATURE_MIN_LENGTH = 80


class AgreementError(ValueError):
    def __init__(self, message, code):
        super().__init__(message)
        self.message = message
        self.code = code


def _coordinate(value, limit):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    number = int(round(value))
    return number if 0 <= number <= limit else None


def validate_signature(value):
    """Подпись в виде компактного JSON или AgreementError."""
    if not isinstance(value, list) or not value:
        raise AgreementError('Подпишите условия пёрышком', 'SANTA_SIGNATURE_REQUIRED')
    if len(value) > SIGNATURE_MAX_STROKES:
        raise AgreementError('Подпись слишком сложная — сотрите и распишитесь проще', 'SANTA_SIGNATURE_TOO_LONG')
    strokes, total, length = [], 0, 0.0
    for stroke in value:
        if not isinstance(stroke, list) or not stroke:
            raise AgreementError('Подпись не разобрана — распишитесь ещё раз', 'SANTA_SIGNATURE_INVALID')
        points = []
        for point in stroke:
            if not isinstance(point, list) or len(point) != 2:
                raise AgreementError('Подпись не разобрана — распишитесь ещё раз', 'SANTA_SIGNATURE_INVALID')
            x = _coordinate(point[0], SIGNATURE_WIDTH)
            y = _coordinate(point[1], SIGNATURE_HEIGHT)
            if x is None or y is None:
                raise AgreementError('Подпись не разобрана — распишитесь ещё раз', 'SANTA_SIGNATURE_INVALID')
            if points:
                length += math.hypot(x - points[-1][0], y - points[-1][1])
            points.append([x, y])
        total += len(points)
        if total > SIGNATURE_MAX_POINTS:
            raise AgreementError('Подпись слишком сложная — сотрите и распишитесь проще', 'SANTA_SIGNATURE_TOO_LONG')
        strokes.append(points)
    if length < SIGNATURE_MIN_LENGTH:
        raise AgreementError('Распишитесь пёрышком — пока это точка, а не подпись', 'SANTA_SIGNATURE_REQUIRED')
    return json.dumps(strokes, separators=(',', ':'))


# ─────────────────────────────────────────────────────────────────────────────
# Выбор подопечного
# ─────────────────────────────────────────────────────────────────────────────

def person_key(name):
    """Кто это по имени: регистр, «ё» и лишние пробелы не различают людей.

    Нужен ровно для одного: учётка не должна вытянуть учётку с тем же ФИО —
    это почти всегда тот же человек со второй учёткой, и он подарил бы подарок
    сам себе. Тёзки в одном отделе из-за этого не вытянут друг друга — плата
    ничтожная, остальных имён им хватает.
    """
    text = unicodedata.normalize('NFKC', str(name or '')).casefold().replace('ё', 'е')
    return ' '.join(text.split())


def allowed_receivers(*, giver_id, giver_key, candidates, received):
    """Чьё имя может выпасть giver_id: свободные, не он сам и не его тёзка
    (вторая учётка того же человека). Порядок — по id: выбор воспроизводим
    при том же источнике случайности."""
    return [uid for uid in sorted(candidates)
            if uid not in received and uid != giver_id and candidates[uid] != giver_key]


# ─────────────────────────────────────────────────────────────────────────────
# Пол — для «парень — девушка» (владелец 08.12.2026)
# ─────────────────────────────────────────────────────────────────────────────

MALE = 'male'
FEMALE = 'female'

# Пол берётся из карточки (users.gender), а если там пусто — по ФИО. В портале ФИО
# пишут «Фамилия Имя Отчество». Надёжнее всего отчество — русское (-вич/-вна) и
# казахское (-ұлы/-қызы, слитно или отдельным словом), затем фамилия (-ов/-ова,
# -ев/-ева, -ин/-ина, -ский/-ская), в последнюю очередь имя: на -а/-я — обычно
# женское (кроме Ильи, Никиты и подобных). Не узнали — без предпочтения: человек
# тянет и выпадает, как раньше.
_PATRONYMIC_WORDS = {'улы': MALE, 'ұлы': MALE, 'уулу': MALE, 'оглы': MALE, 'оғлы': MALE,
                     'кызы': FEMALE, 'қызы': FEMALE, 'гызы': FEMALE}
_PATRONYMIC_ENDINGS = ((('вна', 'чна', 'шна', 'кызы', 'қызы', 'гызы'), FEMALE),
                       (('вич', 'ич', 'улы', 'ұлы', 'уулу', 'оглы', 'оғлы'), MALE))
_SURNAME_ENDINGS = ((('ова', 'ева', 'ёва', 'ина', 'ына', 'ская', 'цкая'), FEMALE),
                    (('ов', 'ев', 'ёв', 'ин', 'ын', 'ский', 'цкий'), MALE))
_MALE_NAMES_ON_A = {'илья', 'никита', 'кузьма', 'фома', 'лука', 'савва', 'данила', 'гаврила', 'муса', 'мұса',
                    'иса', 'жума', 'хамза', 'мустафа', 'миша', 'гриша', 'паша', 'вова', 'дима', 'коля'}
_LETTERS = re.compile(r'[^a-zа-яёәғқңөұүһі\-]+')


def _ending(word, table):
    for endings, gender in table:
        if any(word.endswith(ending) and len(word) > len(ending) + 1 for ending in endings):
            return gender
    return None


def gender_from_name(name):
    """'male' / 'female' по ФИО или None — не понять (корейские фамилии, «-енко»,
    имена на согласную вроде Айгерим или Нуржан)."""
    words = [w for w in _LETTERS.sub(' ', unicodedata.normalize('NFKC', str(name or '')).lower()).split() if w]
    if not words:
        return None
    for word in words[2:]:
        gender = _PATRONYMIC_WORDS.get(word) or _ending(word, _PATRONYMIC_ENDINGS)
        if gender:
            return gender
    gender = _ending(words[0], _SURNAME_ENDINGS) if len(words) > 1 else None
    if gender:
        return gender
    first = words[1] if len(words) > 1 else words[0]
    if first.endswith(('а', 'я')) and first not in _MALE_NAMES_ON_A:
        return FEMALE
    return None


def gender_of(card_gender, name):
    """Пол участника: из карточки, а если там пусто — по ФИО (gender_from_name)."""
    value = str(card_gender or '').strip().lower()
    if value in (MALE, FEMALE):
        return value
    return gender_from_name(name)


def prefer_other_gender(giver_id, choices, genders):
    """«Парень — девушка» (владелец 08.12.2026: «рандомно будут падать участники, но
    по типу парень девушка… а если уже пар прям не остаётся — просто как обычно
    рандомом»): из choices — те, кто другого пола, чем тянущий; таких нет или пол
    тянущего не знаем — все choices."""
    mine = (genders or {}).get(giver_id)
    if mine not in (MALE, FEMALE):
        return choices
    other = [uid for uid in choices if (genders or {}).get(uid) in (MALE, FEMALE) and genders[uid] != mine]
    return other or choices


# ─────────────────────────────────────────────────────────────────────────────
# Без «1 дарит 2, а 2 — 1» (владелец 08.12.2026)
# ─────────────────────────────────────────────────────────────────────────────

# «Нельзя делать замкнутый круг, то есть участник 1 дарит участнику 2 и наоборот».
# Вытянутые пары (и заданные заранее) складываются в цепочки «кто → кому»: у
# начала цепочки ещё нет Санты, конец ещё не тянул; кто ни с кем не связан —
# цепочка из одного. Тянущий — всегда конец своей цепочки, а имя ему может выпасть
# только из начал. Выпало начало другой цепочки — цепочки срастаются; начало своей —
# цепочка замыкается в круг. Круг из двух — это и есть «1 дарит 2, а 2 — 1»; из
# одного — подарок самому себе. Круг короче трёх замыкать нельзя, и выбор не должен
# оставить цепочки, которые иначе не замкнуть: три и больше цепочек всегда
# сходятся в один большой круг, две — если это не два одиночки, одна — если в ней
# хотя бы трое.
MIN_CIRCLE = 3


def open_chains(candidates, edges):
    """Незамкнутые цепочки: [(начало, конец, сколько человек)]. edges — {дарит: получает}
    между вступившими: вытянутые пары и заданные заранее."""
    receivers = set(edges.values())
    chains = []
    for start in sorted(candidates):
        if start in receivers:
            continue
        node, length, seen = start, 1, {start}
        while node in edges and edges[node] not in seen:
            node = edges[node]
            seen.add(node)
            length += 1
        chains.append((start, node, length))
    return chains


def chains_close(chains):
    """Можно ли замкнуть цепочки в круги не короче MIN_CIRCLE."""
    if len(chains) >= 3 or not chains:
        return True
    if len(chains) == 2:
        return chains[0][2] + chains[1][2] >= MIN_CIRCLE
    return chains[0][2] >= MIN_CIRCLE


def keeps_circles_long(giver_id, receiver_id, candidates, edges):
    """Выбор giver → receiver не замыкает круг короче трёх (не «1 дарит 2, а 2 — 1») и
    оставляет цепочки, которые ещё можно замкнуть так же."""
    trial = dict(edges)
    trial[giver_id] = receiver_id
    node, length, seen = receiver_id, 1, {receiver_id}
    while node != giver_id and node in trial and trial[node] not in seen:
        node = trial[node]
        seen.add(node)
        length += 1
    if node == giver_id and length < MIN_CIRCLE:
        return False
    return chains_close(open_chains(candidates, trial))


# Сколько пар «парень — девушка» ещё может сложиться: при немногих незамкнутых
# цепочках — точным перебором (с правилом «круг не короче трёх» и без второй
# учётки того же человека), при многих — подсчётом: концов-парней со стартами-
# девушками и наоборот (там простора хватает, и подсчёт совпадает с перебором).
EXACT_CHAINS = 7


def _known_gender(genders, uid):
    value = (genders or {}).get(uid)
    return value if value in (MALE, FEMALE) else None


def _is_cross(genders, giver_id, receiver_id):
    a, b = _known_gender(genders, giver_id), _known_gender(genders, receiver_id)
    return a is not None and b is not None and a != b


def max_cross(chains, candidates, genders):
    """Наибольшее число пар «парень — девушка» среди ещё не вытянутых, если замкнуть
    цепочки chains в круги не короче трёх; None — замкнуть нельзя совсем."""
    if not chains:
        return 0
    if len(chains) > EXACT_CHAINS:
        ends = Counter(_known_gender(genders, end) for _start, end, _len in chains)
        starts = Counter(_known_gender(genders, start) for start, _end, _len in chains)
        return min(ends[MALE], starts[FEMALE]) + min(ends[FEMALE], starts[MALE])
    n = len(chains)
    target = [None] * n
    taken = [False] * n
    best = [-1]

    def closes(i, j):
        """Сколько человек в круге, если цепочка i продолжится цепочкой j (0 — круг не замкнулся)."""
        total, k = chains[i][2], j
        while k is not None and k != i:
            total += chains[k][2]
            k = target[k]
        return total if k == i else 0

    def search(i, score):
        if score + (n - i) <= best[0]:
            return
        if i == n:
            best[0] = score
            return
        end = chains[i][1]
        for j in range(n):
            start = chains[j][0]
            if taken[j] or candidates.get(end) == candidates.get(start):
                continue
            circle = closes(i, j)
            if circle and circle < MIN_CIRCLE:
                continue
            target[i], taken[j] = j, True
            search(i + 1, score + _is_cross(genders, end, start))
            target[i], taken[j] = None, False

    search(0, 0)
    return best[0] if best[0] >= 0 else None


def best_for_gender(giver_id, choices, candidates, edges, genders):
    """«Парень — девушка» (владелец 08.12.2026): сначала тянущему — другого пола
    (prefer_other_gender), а из таких — те, после кого «парень — девушка» сможет
    сложиться у наибольшего числа ещё не вытянутых: иначе в конце жеребьёвки парень
    мог бы остаться без девушки, хотя её можно было ему оставить."""
    preferred = prefer_other_gender(giver_id, choices, genders)
    if len(preferred) < 2 or not any(_known_gender(genders, uid) for uid in candidates):
        return preferred
    scored = []
    for uid in preferred:
        trial = dict(edges)
        trial[giver_id] = uid
        best = max_cross(open_chains(candidates, trial), candidates, genders)
        if best is not None:
            scored.append((best, uid))
    if not scored:
        return preferred
    top = max(best for best, _uid in scored)
    return [uid for best, uid in scored if best == top]


def choose_receiver(*, giver_id, giver_key, candidates, givers_left, received, rng, edges=None, genders=None):
    """Кого вытянет giver_id, или None — вытянуть некого.

    giver_key   — ключ ФИО тянущего (person_key);
    candidates  — {user_id: ключ ФИО} всех, чьё имя может выпасть: вступившие
                  в игру сотрудники отдела (приняли условия и написали пожелание);
    givers_left — {user_id: ключ ФИО} тех, кто ещё не тянул и может прийти
                  тянуть (тянущий здесь может быть, он отбрасывается);
    received    — множество user_id, у кого Санта уже есть;
    rng         — источник случайности с методом choice (в бою —
                  secrets.SystemRandom, в тестах — random.Random с зерном);
    edges       — {дарит: получает}: вытянутые пары и заданные заранее (для
                  правила «без 1 ↔ 2»; None — правило не проверяется);
    genders     — {user_id: 'male' | 'female' | None} (для «парень — девушка»).

    Правило против тупика: выбор плох, если после него тем, кто ещё не тянул,
    уже не разойтись по свободным именам — кто-то придёт и вытянуть сможет
    только себя (или свою вторую учётку). Плохие выборы откладываются, пока
    есть хорошие. Если хороших нет (в отдел пришли позже, чем всех разобрали),
    выбираем из всех: тупик тогда не наш выбор, а состав отдела.

    «Разойтись» — условие Холла для двудольного графа «ждущие → свободные»,
    где ребро есть между разными ФИО. Раз соседство зависит только от ФИО,
    условие сводится к счётчикам: ждущих N, свободных F, и для каждого ФИО k
    ждущих с ним g(k) плюс свободных с ним r(k) не больше F (иначе группе
    k не хватит чужих имён). Если расстановка есть до выбора, то есть и
    выбор, после которого она останется, — поэтому при постоянном составе
    цепочка замыкается при любом порядке прихода.

    Среди выборов против тупика (владелец 08.12.2026): сначала те, что не дают «1
    дарит 2, а 2 — 1» (keeps_circles_long), из них — другого пола, чем тянущий, и
    так, чтобы «парень — девушка» сложилось у наибольшего числа остальных
    (best_for_gender). Нет таких — правило уступает: лучше взаимная пара или пара
    одного пола, чем человек без подопечного («если уже пар прям не остаётся — просто
    как обычно рандомом»).
    """
    allowed = allowed_receivers(giver_id=giver_id, giver_key=giver_key,
                                candidates=candidates, received=received)
    if not allowed:
        return None

    waiting = Counter(key for uid, key in givers_left.items() if uid != giver_id)
    free = Counter(candidates[uid] for uid in candidates if uid not in received)
    left_total = sum(free.values()) - 1
    too_many_waiting = sum(waiting.values()) > left_total
    # Нагрузка группы ФИО: ждущие с ним плюс свободные с ним. Выбор снимает
    # единицу только со своей группы — достаточно двух самых нагруженных.
    load = sorted(((waiting[key] + free[key], key) for key in set(waiting) | set(free)), reverse=True)

    def leaves_dead_end(choice):
        if too_many_waiting:
            return True
        chosen = candidates[choice]
        for value, key in load[:2]:
            if value - (1 if key == chosen else 0) > left_total:
                return True
        return False

    pool = [uid for uid in allowed if not leaves_dead_end(uid)] or allowed
    if edges is None:
        return rng.choice(prefer_other_gender(giver_id, pool, genders))
    pool = [uid for uid in pool if keeps_circles_long(giver_id, uid, candidates, edges)] or pool
    return rng.choice(best_for_gender(giver_id, pool, candidates, edges, genders))


# ─────────────────────────────────────────────────────────────────────────────
# Пары, заданные руководителем (владелец 04.12.2026)
# ─────────────────────────────────────────────────────────────────────────────

# «После установки сроков и суммы, до дня жеребьёвки у руководителя была
# возможность выбирать, кто кому должен попадаться… выбранные сотрудники типа
# случайно будут попадаться друг другу… а пустые поля уже реально будут по
# случайности». Глава задаёт дарящему подопечного; в день жеребьёвки дарящий
# тянет конверт как обычно, и в нём оказывается заданное имя. Кому ничего не
# задано, тянут по-настоящему случайно — из имён, которых глава никому не задал.
#
# Заданная пара не должна заводить жеребьёвку в тупик. Пример: вступили А, Б и В,
# глава задал А → Б и Б → А — тогда В остаётся тянуть одно своё имя. Поэтому
# пара работает, только пока остальные могут разойтись по оставшимся именам
# (то же условие Холла, что в choose_receiver). Пары проверяются в порядке
# задания: если после поздней пары разойтись уже нельзя (например, после неё
# вступил ещё человек), уступает она — её дарящий тянет случайно.


def completion_gap(waiting, free):
    """Разойдутся ли ждущие по свободным именам.

    waiting, free — Counter ключей ФИО: кто ещё будет тянуть случайно и чьи имена
    для них свободны. None — разойдутся; '' — имён меньше, чем ждущих; иначе —
    ключ ФИО группы, которой не хватит чужих имён (обычно это один человек,
    которому осталось бы вытянуть только себя).
    """
    total = sum(free.values())
    if sum(waiting.values()) > total:
        return ''
    for key in sorted(set(waiting) | set(free)):
        if waiting[key] and waiting[key] + free[key] > total:
            return key
    return None


def preset_gap(fixed, *, candidates, givers_left, received):
    """completion_gap для тех, кто тянет случайно, если заданные пары — fixed
    ({дарящий: подопечный}): их дарящие не ждут, их подопечные не свободны."""
    reserved = set(fixed.values())
    waiting = Counter(key for uid, key in givers_left.items() if uid not in fixed)
    free = Counter(key for uid, key in candidates.items() if uid not in received and uid not in reserved)
    return completion_gap(waiting, free)


def effective_presets(presets, *, candidates, givers_left, received):
    """Какие из заданных главой пар сработают сейчас: {дарящий: подопечный}.

    presets     — [(дарящий, подопечный)] в порядке задания, раньше заданные первыми;
    candidates, givers_left, received — как у choose_receiver (service.draw_inputs).

    Пара работает, пока оба вступили и в игре, дарящий ещё не тянул, подопечного
    ещё никто не вытянул и тянущим случайно с ней остаётся куда разойтись. При
    постоянном составе ответ от жеребьёвки к жеребьёвке не меняется: заданные
    дарящие получают своих, а случайные выборы правило против тупика ведёт так,
    что разойтись по-прежнему можно.
    """
    fixed = {}
    for giver, receiver in presets:
        if giver in fixed or receiver in fixed.values():
            continue
        if giver not in givers_left or receiver not in candidates or receiver in received:
            continue
        if giver == receiver or givers_left[giver] == candidates[receiver]:
            continue
        trial = dict(fixed)
        trial[giver] = receiver
        if preset_gap(trial, candidates=candidates, givers_left=givers_left, received=received) is None:
            fixed = trial
    return fixed


def room_for_newcomer(user_id, *, user_key, candidates, givers_left, received, presets=()):
    """Сложится ли идущая жеребьёвка, если user_id вступит сейчас (владелец
    07.12.2026: открыть вступление тому, кто не успел к сроку).

    Новичок встаёт в неё как все: его имя свободно, сам он ещё не тянул. Это
    складывается, пока кто-то из коллег ещё не тянул: тот вытянет новичка, а
    новичок — чьё-то свободное имя (правило против тупика дальше ведёт всех так,
    что разойтись можно). Все уже вытянули — новичку достанется только своё имя,
    а чужие пары не переписываем: они уже открыты.
    """
    candidates = {**candidates, user_id: user_key}
    givers_left = {**givers_left, user_id: user_key}
    fixed = effective_presets(presets, candidates=candidates, givers_left=givers_left, received=received)
    return preset_gap(fixed, candidates=candidates, givers_left=givers_left, received=received) is None


def draw_for(giver_id, *, giver_key, candidates, givers_left, received, presets, rng, settled=None, genders=None):
    """Кого вытянет giver_id с учётом заданных главой пар, или None — некого.

    Задана рабочая пара — её подопечный, без случайности: заданное заранее
    остаётся как есть (владелец 08.12.2026: «установленные сотрудники админами
    заранее остаются так же»). Иначе — случайно, как choose_receiver, но мимо имён,
    заданных другим, и с правилом против тупика только среди тех, кому ничего не
    задано; заданные пары считаются уже вытянутыми — второй из пары не вытянет
    первого. settled — {дарит: получает} уже вытянутых пар; без него правило «без
    1 ↔ 2» не проверяется.
    """
    fixed = effective_presets(presets, candidates=candidates, givers_left=givers_left, received=received)
    if giver_id in fixed:
        return fixed[giver_id]
    edges = None
    if settled is not None:
        edges = {g: r for g, r in settled.items() if g in candidates and r in candidates}
        edges.update(fixed)
    return choose_receiver(
        giver_id=giver_id, giver_key=giver_key, candidates=candidates,
        givers_left={uid: key for uid, key in givers_left.items() if uid not in fixed},
        received=set(received) | set(fixed.values()), rng=rng, edges=edges, genders=genders)
