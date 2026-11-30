"""Случайный аккаунт водителя — свой на каждый звонок.

Владелец, 30.11.2026: «после начала звонка сгенерироваться случайный аккаунт
водителя, по нему обучающийся будет оставлять обращение, заполнять тикеты и
т. д.». Раньше у каждого сценария был один и тот же водитель (Оспанов Мурат
с номером +7 700 555 02 18), и стажёр после второго звонка узнавал его по
голосу и номеру, не открывая CRM. Теперь сценарий задаёт ПРОБЛЕМУ (что
случилось и где это видно в карточке), а кто звонит — решает генератор:
ФИО, номер, ИИН, ВУ, позывной, парк, номера в CRM.

ПОЧЕМУ НА СЕРВЕРЕ, А НЕ В БРАУЗЕРЕ. Один и тот же водитель нужен в двух местах:
в учебной CRM (браузер, GET /cases/<ключ>?seed=…) и в голове ИИ-водителя
(системный промпт на каждой реплике). Браузер присылает только число seed, и
сервер собирает аккаунт из него сам — тем же кодом. Иначе пришлось бы держать
два генератора (JS и Python) одинаковыми, а прислать в промпт «данные водителя»
текстом значило бы дать браузеру писать в промпт.

ВЫМЫШЛЕНО ВСЁ. Телефоны — в учебном диапазоне 555 (как у остальных учебных
водителей, последние четыре цифры от 1000, чтобы не совпасть с ними), ВУ и
номера в CRM — случайные, ИИН — по правилам ИИН (дата рождения, пол,
контрольная цифра), но с произвольным порядковым номером. Репозиторий публичный.

Сюжет дела не трогается: суммы, заказы, ведомость, смены условий — как в
файле дела. Меняются только «кто это» — и меняются ВЕЗДЕ, где дело их
упоминает: карточка, журнал звонков, история обращений, смена номера телефона,
список исполнителей Диспетчерской.
"""
from __future__ import annotations

import copy
import random
import re

SEED_MAX = 2 ** 31 - 1

# Год, от которого считается возраст. Не «сегодня»: аккаунт обязан собираться
# из seed одинаково и при открытии дела, и через час — на последней реплике.
REF_YEAR = 2026

# ── Парки Алматы ─────────────────────────────────────────────────────────────
# Парк называется по-разному в трёх местах CRM, и стажёр обязан узнать его
# везде: в форме обращения — парк CRM («Jana такси»), в списке «Учетные записи
# водителей» — парк Диспетчерской («Jana Taxi Алматы», снимок владельца
# 30.11.2026), в «Обращениях в Яндекс» — «Jana (Алматы)». Город у всех —
# Алматы: казахскоязычный водитель сценария из Алматы, и заказы дел — там же.
# «say» — как название парка звучит вслух: латиницу синтез речи читает как
# попало (то же правило, что у фактов в персонажах сценариев).
PARKS = (
    {'crm': 'Jana такси', 'fleet': 'Jana Taxi Алматы', 'ya': 'Jana (Алматы)', 'initials': 'JT',
     'say': 'Жана такси'},
    {'crm': 'iTaxi', 'fleet': 'iTaxi Алматы', 'ya': 'iTaxi (Алматы)', 'initials': 'IT', 'say': 'Ай-такси'},
    {'crm': 'Global', 'fleet': 'Global Алматы', 'ya': 'Global (Алматы)', 'initials': 'GL', 'say': 'Глобал'},
    {'crm': 'Qazaq', 'fleet': 'Qazaq Алматы', 'ya': 'Qazaq (Алматы)', 'initials': 'QZ', 'say': 'Казак'},
    {'crm': 'Честный', 'fleet': 'Честный Алматы', 'ya': 'Честный (Алматы)', 'initials': 'ЧС',
     'say': 'Честный'},
    {'crm': 'Халык', 'fleet': 'Халык Алматы', 'ya': 'Халык (Алматы)', 'initials': 'ХЛ', 'say': 'Халык'},
    {'crm': 'Такси 24', 'fleet': 'Такси 24 Алматы', 'ya': 'Такси 24 (Алматы)', 'initials': 'T24',
     'say': 'Такси двадцать четыре'},
    {'crm': 'Стабильный', 'fleet': 'Стабильный Алматы', 'ya': 'Стабильный (Алматы)', 'initials': 'СТ',
     'say': 'Стабильный'},
    {'crm': 'Бизнес Партнер', 'fleet': 'Бизнес Партнёр Алматы', 'ya': 'Бизнес Партнер (Алматы)',
     'initials': 'БП', 'say': 'Бизнес Партнёр'},
)
# Машины дел — как их называют вслух.
CAR_SAY = {'Hyundai Accent': 'Хёндай Акцент', 'Kia Rio': 'Киа Рио', 'Chevrolet Nexia': 'Шевроле Нексия'}
# Буквы госномера вслух — как их называют водители.
# Весь латинский алфавит, а не только буквы случайных номеров (PLATE_LETTERS):
# у тестового профиля госномер «TES», и без «S» здесь водитель на проверке
# 30.11.2026 сказал в трубку «тэ е S» — латинской буквой посреди русской фразы.
PLATE_SAY = {'A': 'а', 'B': 'бэ', 'C': 'си', 'D': 'дэ', 'E': 'е', 'F': 'эф', 'G': 'джи', 'H': 'аш',
             'I': 'ай', 'J': 'джей', 'K': 'ка', 'L': 'эль', 'M': 'эм', 'N': 'эн', 'O': 'о', 'P': 'пэ',
             'Q': 'кью', 'R': 'эр', 'S': 'эс', 'T': 'тэ', 'U': 'ю', 'V': 'ви', 'W': 'дабл-ю',
             'X': 'икс', 'Y': 'игрек', 'Z': 'зэт'}
CITY = 'Алматы'

# ── Имена ────────────────────────────────────────────────────────────────────
# Только мужские: голоса водителей подобраны мужские (scenarios.MALE_VOICES).
# Три манеры записи, как в живой CRM: казахские имена русской записью
# («Асхат», «Маратович» или «Маратулы»), русские и корейские фамилии, и
# казахской записью для казахскоязычного водителя («Ерғали Мұратұлы»).
# Фамилий учебных водителей курса (Нурланов, Сериков, Ким…) здесь нет: поиск
# по ФИО в CRM у оператора закрыт, но однофамилец в соседней строке списка
# путал бы зря.
KZ_FIRST = ('Асхат', 'Нурлан', 'Ержан', 'Бауыржан', 'Серик', 'Марат', 'Айдос', 'Ерболат', 'Дастан',
            'Нуржан', 'Арман', 'Талгат', 'Жандос', 'Мейрам', 'Канат', 'Олжас', 'Рустем', 'Азамат',
            'Галым', 'Ильяс', 'Адиль', 'Еркебулан', 'Медет', 'Алмас', 'Берик', 'Габит', 'Даурен',
            'Жасулан', 'Кайрат', 'Максат', 'Нуркен', 'Самат', 'Улан', 'Ербол', 'Мухтар', 'Бахыт')
KZ_LAST = ('Ахметов', 'Абдрахманов', 'Бекмуханов', 'Касымов', 'Тулегенов', 'Сагындыков', 'Утебаев',
           'Есенов', 'Мухамеджанов', 'Байжанов', 'Смагулов', 'Калиев', 'Искаков', 'Жаксылыков',
           'Ермеков', 'Турсынов', 'Садыков', 'Кенжебаев', 'Рахимов', 'Сулейменов', 'Амиров',
           'Бекболатов', 'Досмагамбетов', 'Нургалиев', 'Ергалиев', 'Каримов', 'Мусин', 'Ибраев',
           'Аубакиров', 'Габдуллин', 'Даулетов', 'Есимов', 'Жанибеков', 'Махамбетов', 'Шарипов')
# Отчество — от имени отца: «Марат» → «Маратович» / «Маратулы».
KZ_FATHERS = ('Марат', 'Ерлан', 'Нурлан', 'Серик', 'Канат', 'Болат', 'Кайрат', 'Бауржан', 'Талгат',
              'Есен', 'Жумабек', 'Ермек', 'Амантай', 'Сагат', 'Мурат', 'Кенес', 'Даулет', 'Женис')
RU_FIRST = ('Сергей', 'Андрей', 'Дмитрий', 'Александр', 'Евгений', 'Алексей', 'Николай', 'Владимир',
            'Игорь', 'Павел', 'Роман', 'Денис', 'Максим', 'Олег', 'Артём', 'Вадим', 'Константин')
RU_LAST = ('Ковалёв', 'Иванов', 'Петренко', 'Шевченко', 'Попов', 'Кузнецов', 'Соколов', 'Морозов',
           'Волков', 'Лебедев', 'Новиков', 'Фёдоров', 'Михайлов', 'Белов', 'Ткаченко', 'Бондаренко',
           'Пак', 'Цой', 'Тен', 'Хан', 'Югай', 'Шин')
RU_PATRONYMIC = ('Петрович', 'Сергеевич', 'Александрович', 'Викторович', 'Николаевич', 'Андреевич',
                 'Владимирович', 'Игоревич', 'Олегович', 'Юрьевич', 'Геннадьевич', 'Валерьевич')
KK_FIRST = ('Ерғали', 'Нұрлан', 'Жанболат', 'Серікбай', 'Төлеген', 'Бағдат', 'Қуаныш', 'Әділбек',
            'Ғалымжан', 'Мұхтар', 'Сәкен', 'Еркін', 'Болат', 'Қайрат', 'Жеңіс', 'Дәулет', 'Бақыт',
            'Ерболат', 'Мұрат', 'Нұржан')
KK_LAST = ('Сағынтай', 'Жұмабай', 'Төлегенов', 'Әбдірахманов', 'Құлмағамбетов', 'Ысқақов',
           'Бейсенбай', 'Тұрсынбай', 'Нұрмағамбетов', 'Сәрсенбаев', 'Қасымов', 'Әлімжанов',
           'Бекмұхамбетов', 'Ермекбай', 'Оразбаев', 'Әуелбеков')
KK_FATHERS = ('Мұрат', 'Серік', 'Бағдат', 'Қанат', 'Болат', 'Қайрат', 'Ерлан', 'Нұрлан', 'Жұмабек',
              'Төлеген', 'Әбіл', 'Сапар', 'Ермек', 'Темір')

# Возраст — под персонажа: «работаешь второй год», «пять лет», «тебе за
# пятьдесят». Ключ — сценарий, значение — годы от и до.
AGES = {'cancel_calm': (24, 44), 'payout_angry': (30, 49), 'vague_kk': (51, 62)}
DEFAULT_AGES = (25, 55)

# Мобильные коды Казахстана.
PHONE_CODES = ('700', '701', '702', '705', '707', '708', '747', '771', '775', '776', '777', '778')
# Буквы госномера: латиница, как на номерах Казахстана.
PLATE_LETTERS = 'ABCDEFHKMNOPTXYZ'
LICENSE_SERIES = ('AN', 'AB', 'AC', 'AE', 'AH', 'AK', 'AM')


# ── Тестовый профиль (владелец, 30.11.2026) ─────────────────────────────────
# «С помощью выдуманных данных сделай профиль водителя мне для тестов»: один и
# тот же водитель при каждом звонке, с известным номером — по нему владелец
# проверяет учётку и на стенде, и на проде. seed = TEST_SEED; случайные звонки
# этот seed не получают (браузер берёт seed от 2). Всё выдумано, как у
# случайных: номер — учебного диапазона 555, ИИН — по правилам, но не
# существующего человека.
TEST_SEED = 1
TEST_PROFILE = {
    'last': 'Ахметов',
    'first': 'Данияр',
    'middle': 'Ерланович',
    'phone': '77775551234',
    'phone_prev': '77775554321',
    'birth': '12.05.1972',
    'license': 'AN512340',
    'contractor_id': '7e5a1c3b9d2f4e60a8b1c2d3e4f50617',
    'crm_id': 5501234,
    'driver_no': 1201234,
    'park': 'Jana такси',
    'plate_letters': 'TES',
    'synced_minutes_ago': 35,
}


def _test_iin() -> str:
    """ИИН тестового профиля: дата рождения, мужчина XX века, порядковый 1234."""
    day, month, year = TEST_PROFILE['birth'].split('.')
    first11 = f'{year[2:]}{month}{day}3' + '1234'
    check = iin_check_digit(first11)
    if check is None:  # такой номер не выдаётся — берём соседний порядковый
        first11 = f'{year[2:]}{month}{day}3' + '1235'
        check = iin_check_digit(first11)
    return f'{first11}{check}'


def parse_seed(value) -> int | None:
    """seed из запроса: целое 1…2³¹−1, иначе None. Строка из цифр — тоже."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and value.strip().isdigit() and len(value.strip()) <= 10:
        number = int(value.strip())
    else:
        return None
    return number if 1 <= number <= SEED_MAX else None


# ── Формат и числа ───────────────────────────────────────────────────────────

def phone_pretty(digits: str) -> str:
    """77015554712 → «+7 701 555 47 12» — как телефон в карточке."""
    d = re.sub(r'\D', '', digits or '')
    if len(d) != 11:
        return digits or ''
    return f'+{d[0]} {d[1:4]} {d[4:7]} {d[7:9]} {d[9:11]}'


def iin_check_digit(first11: str) -> int | None:
    """Контрольная цифра ИИН: веса 1…11, при остатке 10 — веса 3…11,1,2;
    снова 10 — такой номер не выдаётся (None)."""
    digits = [int(ch) for ch in first11]
    total = sum(d * w for d, w in zip(digits, range(1, 12))) % 11
    if total == 10:
        weights = (3, 4, 5, 6, 7, 8, 9, 10, 11, 1, 2)
        total = sum(d * w for d, w in zip(digits, weights)) % 11
        if total == 10:
            return None
    return total


def iin_is_valid(iin: str) -> bool:
    return bool(re.fullmatch(r'\d{12}', iin or '')) and iin_check_digit(iin[:11]) == int(iin[11])


RU_ONES = ('ноль', 'один', 'два', 'три', 'четыре', 'пять', 'шесть', 'семь', 'восемь', 'девять')
RU_TEENS = ('десять', 'одиннадцать', 'двенадцать', 'тринадцать', 'четырнадцать', 'пятнадцать',
            'шестнадцать', 'семнадцать', 'восемнадцать', 'девятнадцать')
RU_TENS = ('', '', 'двадцать', 'тридцать', 'сорок', 'пятьдесят', 'шестьдесят', 'семьдесят',
           'восемьдесят', 'девяносто')
RU_HUNDREDS = ('', 'сто', 'двести', 'триста', 'четыреста', 'пятьсот', 'шестьсот', 'семьсот',
               'восемьсот', 'девятьсот')
KK_ONES = ('нөл', 'бір', 'екі', 'үш', 'төрт', 'бес', 'алты', 'жеті', 'сегіз', 'тоғыз')
KK_TENS = ('', 'он', 'жиырма', 'отыз', 'қырық', 'елу', 'алпыс', 'жетпіс', 'сексен', 'тоқсан')


def number_words(n: int, lang: str = 'ru') -> str:
    """0…999 словами — так, как число диктуют вслух."""
    if not 0 <= n <= 999:
        raise ValueError(n)
    if lang == 'kk':
        if n == 0:
            return KK_ONES[0]
        hundreds, rest = divmod(n, 100)
        tens, ones = divmod(rest, 10)
        parts = []
        if hundreds:
            parts += ([KK_ONES[hundreds]] if hundreds > 1 else []) + ['жүз']
        if tens:
            parts.append(KK_TENS[tens])
        if ones:
            parts.append(KK_ONES[ones])
        return ' '.join(parts)
    if n == 0:
        return RU_ONES[0]
    hundreds, rest = divmod(n, 100)
    parts = [RU_HUNDREDS[hundreds]] if hundreds else []
    if 10 <= rest <= 19:
        parts.append(RU_TEENS[rest - 10])
    else:
        tens, ones = divmod(rest, 10)
        if tens:
            parts.append(RU_TENS[tens])
        if ones:
            parts.append(RU_ONES[ones])
    return ' '.join(parts)


def say_group(group: str, lang: str = 'ru') -> str:
    """Группа цифр вслух: «47» → «сорок семь», «05» → «ноль пять»."""
    zero = KK_ONES[0] if lang == 'kk' else RU_ONES[0]
    words = []
    rest = group
    while len(rest) > 1 and rest[0] == '0':
        words.append(zero)
        rest = rest[1:]
    words.append(number_words(int(rest), lang))
    return ' '.join(words)


def dictate_phone(digits: str, lang: str = 'ru') -> str:
    """Номер так, как его диктуют в трубку: «восемь, семьсот один, пятьсот
    пятьдесят пять, сорок семь, двенадцать» — с восьмёрки, группами."""
    d = re.sub(r'\D', '', digits or '')
    if len(d) != 11:
        return digits or ''
    eight = 'сегіз' if lang == 'kk' else 'восемь'
    return ', '.join([eight] + [say_group(g, lang) for g in (d[1:4], d[4:7], d[7:9], d[9:11])])


def dictate_digits(text: str, lang: str = 'ru') -> str:
    """ИИН и номер ВУ — по одной цифре, как читают с документа."""
    ones = KK_ONES if lang == 'kk' else RU_ONES
    out = []
    for ch in text:
        if ch.isdigit():
            out.append(ones[int(ch)])
        elif ch.strip():
            out.append(ch)
    return ' '.join(out)


# ── Аккаунт ──────────────────────────────────────────────────────────────────

def _base_plate(case: dict | None) -> str:
    return str(((case or {}).get('car') or {}).get('plate') or '')


def _name(rng: random.Random, lang: str) -> tuple[str, str, str]:
    if lang == 'kk':
        return (rng.choice(KK_LAST), rng.choice(KK_FIRST), f'{rng.choice(KK_FATHERS)}ұлы')
    if rng.random() < 0.3:
        return rng.choice(RU_LAST), rng.choice(RU_FIRST), rng.choice(RU_PATRONYMIC)
    father = rng.choice(KZ_FATHERS)
    # Отчество у казахов в CRM записано по-разному: «Маратович» у старших,
    # «Маратулы» — по новым документам.
    middle = f'{father}улы' if rng.random() < 0.45 else f'{father}ович'
    return rng.choice(KZ_LAST), rng.choice(KZ_FIRST), middle


def _phone(rng: random.Random, avoid: set) -> str:
    while True:
        number = f'7{rng.choice(PHONE_CODES)}555{rng.randint(1000, 9999)}'
        if number not in avoid:
            return number


def _iin(rng: random.Random, ages: tuple[int, int]) -> tuple[str, str]:
    """ИИН мужчины и дата рождения ДД.ММ.ГГГГ."""
    while True:
        year = REF_YEAR - rng.randint(*ages)
        month = rng.randint(1, 12)
        day = rng.randint(1, 28)
        # 7-я цифра — век и пол: 3 — мужчина XX века, 5 — XXI.
        century = '3' if year < 2000 else '5'
        first11 = f'{year % 100:02d}{month:02d}{day:02d}{century}{rng.randint(1, 9999):04d}'
        check = iin_check_digit(first11)
        if check is not None:
            return f'{first11}{check}', f'{day:02d}.{month:02d}.{year}'


def _plate(rng: random.Random, base: str) -> str:
    """Цифры госномера — из дела (персонаж может их помнить: «начинается на
    восемь четыре семь»), буквы — случайные, регион Алматы — 02."""
    match = re.match(r'^\s*(\d{3})\b', base or '')
    digits = match.group(1) if match else f'{rng.randint(100, 999)}'
    letters = ''.join(rng.choice(PLATE_LETTERS) for _ in range(3))
    return f'{digits} {letters} 02'


def test_account(base_case: dict | None = None) -> dict:
    """Тестовый профиль владельца — тот же человек при любом сценарии."""
    profile = TEST_PROFILE
    had_prev = any(change.get('field') == 'Телефон' for change in (base_case or {}).get('changes') or [])
    park = next(item for item in PARKS if item['crm'] == profile['park'])
    match = re.match(r'^\s*(\d{3})\b', _base_plate(base_case))
    digits = match.group(1) if match else '512'
    return {
        'seed': TEST_SEED,
        'test': True,
        'last': profile['last'],
        'first': profile['first'],
        'middle': profile['middle'],
        'full_name': f"{profile['last']} {profile['first']} {profile['middle']}",
        'phone': profile['phone'],
        'phone_pretty': phone_pretty(profile['phone']),
        'phone_prev': profile['phone_prev'] if had_prev else None,
        'phone_prev_pretty': phone_pretty(profile['phone_prev']) if had_prev else None,
        'iin': _test_iin(),
        'birth': profile['birth'],
        'license': profile['license'],
        'contractor_id': profile['contractor_id'],
        'crm_id': profile['crm_id'],
        'driver_no': profile['driver_no'],
        'callsign': profile['first'],
        'park': dict(park, city=CITY),
        'plate': f"{digits} {profile['plate_letters']} 02",
        'synced_minutes_ago': profile['synced_minutes_ago'],
    }


def make_account(key: str, seed: int, lang: str = 'ru', base_case: dict | None = None) -> dict:
    """Аккаунт водителя из seed — одинаковый при каждом вызове с тем же seed.

    base_case — public часть дела сценария: из неё берутся цифры госномера и
    то, был ли у водителя прежний номер телефона (смена номера в истории
    изменений — сюжет «не пришла выплата»). seed = TEST_SEED — тестовый
    профиль владельца."""
    if seed == TEST_SEED:
        return test_account(base_case)
    rng = random.Random(f'{key}:{seed}')
    last, first, middle = _name(rng, lang)
    # Номера тестового профиля случайным не достаются: в CRM смены он есть
    # всегда, и поиск по номеру нашёл бы двоих.
    taken = {TEST_PROFILE['phone'], TEST_PROFILE['phone_prev']}
    phone = _phone(rng, taken)
    had_prev = any(change.get('field') == 'Телефон' for change in (base_case or {}).get('changes') or [])
    phone_prev = _phone(rng, taken | {phone}) if had_prev else None
    iin, birth = _iin(rng, AGES.get(key, DEFAULT_AGES))
    park = rng.choice(PARKS)
    return {
        'seed': seed,
        'last': last,
        'first': first,
        'middle': middle,
        'full_name': f'{last} {first} {middle}',
        'phone': phone,
        'phone_pretty': phone_pretty(phone),
        'phone_prev': phone_prev,
        'phone_prev_pretty': phone_pretty(phone_prev) if phone_prev else None,
        'iin': iin,
        'birth': birth,
        'license': f'{rng.choice(LICENSE_SERIES)}{rng.randint(100000, 999999)}',
        'contractor_id': f'{rng.getrandbits(128):032x}',
        # Номер учётной записи и водителя в CRM — семизначные, как в живой
        # (снимок владельца 30.11.2026): учётки — 55…, водители — 12….
        'crm_id': rng.randint(5_200_000, 5_699_999),
        'driver_no': rng.randint(1_100_000, 1_299_999),
        'callsign': first,
        'park': dict(park, city=CITY),
        'plate': _plate(rng, _base_plate(base_case)),
        # «Обновлено» в списке учётных записей: сколько минут назад карточка
        # сверялась с Диспетчерской.
        'synced_minutes_ago': rng.randint(40, 60 * 24 * 9),
    }


# ── Перенос аккаунта в дело ──────────────────────────────────────────────────

def _walk(value, fix):
    if isinstance(value, dict):
        return {k: _walk(v, fix) for k, v in value.items()}
    if isinstance(value, list):
        return [_walk(v, fix) for v in value]
    if isinstance(value, str):
        return fix(value)
    return value


def _phone_forms(digits: str | None) -> list[str]:
    """Все записи одного номера, что встречаются в делах: «77005550218»,
    «+7 700 555 02 18», «7005550218», «87005550218»."""
    d = re.sub(r'\D', '', digits or '')
    if len(d) != 11:
        return []
    return [phone_pretty(d), d, f'8{d[1:]}', d[1:]]


def personalize(case: dict, account: dict) -> dict:
    """Дело с этим аккаунтом вместо водителя из файла.

    Замена — по ТОЧНОМУ совпадению значения (ФИО по частям, позывной, номер,
    ID исполнителя, ВУ, госномер): одноимённого «Мурат» в чужом ФИО это не
    тронет. Номера телефонов и полные ФИО внутри длинных текстов (комментарии
    обращений) меняются и как подстроки — они длинные и однозначные."""
    out = copy.deepcopy(case)
    person = out.get('contractor') or {}
    exact: dict[str, str] = {}
    inner: list[tuple[str, str]] = []

    def pair(old, new, *, substring=False):
        if old and new and old != new:
            exact[old] = new
            if substring:
                inner.append((old, new))

    old_full = ' '.join(p for p in (person.get('last'), person.get('first'), person.get('middle')) if p)
    pair(old_full, account['full_name'], substring=True)
    pair(' '.join(p for p in (person.get('last'), person.get('first')) if p),
         f"{account['last']} {account['first']}", substring=True)
    pair(person.get('last'), account['last'])
    pair(person.get('first'), account['first'])
    pair(person.get('middle'), account['middle'])
    pair(person.get('callsign'), account['callsign'])
    pair(person.get('license'), account['license'], substring=True)
    pair(person.get('id'), account['contractor_id'], substring=True)
    pair(_base_plate(out), account['plate'], substring=True)
    for old, new in zip(_phone_forms(person.get('phone')), _phone_forms(account['phone'])):
        pair(old, new, substring=True)
    previous = next((c.get('from') for c in out.get('changes') or [] if c.get('field') == 'Телефон'), None)
    if previous and account.get('phone_prev'):
        for old, new in zip(_phone_forms(previous), _phone_forms(account['phone_prev'])):
            pair(old, new, substring=True)
    # Длинное — раньше: «+7 700 555 02 18» не должен меняться по частям.
    inner.sort(key=lambda item: -len(item[0]))

    def fix(text):
        if text in exact:
            return exact[text]
        for old, new in inner:
            if len(old) >= 8 and old in text:
                text = text.replace(old, new)
        return text

    out = _walk(out, fix)
    # Машины парка в деле записаны с «XXX» вместо букв — так госномер выдаёт
    # учебный файл. В CRM они видны в «Привязке автомобиля»: буквы — случайные,
    # свои у каждого аккаунта.
    plates = random.Random(f"cars:{account['seed']}")
    for row in out.get('cars') or []:
        if isinstance(row, list) and row and isinstance(row[0], str) and re.fullmatch(r'\d{3} XXX \d{2}', row[0]):
            row[0] = row[0].replace('XXX', ''.join(plates.choice(PLATE_LETTERS) for _ in range(3)))
    contractor = out.setdefault('contractor', {})
    contractor.update({
        'iin': account['iin'],
        'birth': account['birth'],
        'crm_id': account['crm_id'],
        'driver_no': account['driver_no'],
        'synced_minutes_ago': account['synced_minutes_ago'],
    })
    park = account['park']
    out['park'] = {**(out.get('park') or {}), 'name': park['crm'], 'city': park['city'],
                   'initials': park['initials'], 'fleet_name': park['fleet'], 'ya': park['ya']}
    out['seed'] = account['seed']
    return out


# ── Что знает о себе ИИ-водитель ─────────────────────────────────────────────

def say_plate(plate: str, lang: str = 'ru') -> str:
    """«847 TAP 02» → «восемьсот сорок семь, тэ а пэ, ноль два»."""
    match = re.fullmatch(r'(\d{3}) ([A-Z]{3}) (\d{2})', plate or '')
    if not match:
        return plate or ''
    digits, letters, region = match.groups()
    return ', '.join([say_group(digits, lang), ' '.join(PLATE_SAY.get(ch, ch) for ch in letters),
                      say_group(region, lang)])


def prompt_block(account: dict, lang: str = 'ru', car: dict | None = None) -> str:
    """Данные водителя для системного промпта. Говорить их — только на вопрос.

    Номер и ИИН записаны и цифрами, и словами: в трубке их ДИКТУЮТ, а синтез
    речи цифры читает как попало. Персонаж выше главнее: если он «не помнит»
    госномер, он его и не помнит."""
    car = car or {}
    car_line = ' '.join(str(car.get(k)) for k in ('brand', 'model') if car.get(k))
    if CAR_SAY.get(car_line):
        car_line = f'{car_line} (вслух — «{CAR_SAY[car_line]}»)'
    if car.get('color'):
        car_line += f", {str(car['color']).lower()}"
    if car.get('year'):
        car_line += f", {car['year']} года"
    lines = [
        '--- ТВОИ ДАННЫЕ (это ты; называешь только то, о чём спросили) ---',
        f"ФИО: {account['full_name']}. Позывной в парке — {account['callsign']}.",
        f"Звонишь со своего номера {account['phone_pretty']}; если попросят продиктовать — "
        f"«{dictate_phone(account['phone'], lang)}».",
    ]
    if account.get('phone_prev'):
        lines.append(
            f"До недавнего времени у тебя был другой номер — {account['phone_prev_pretty']} "
            f"(«{dictate_phone(account['phone_prev'], lang)}»). Сам о смене номера не вспоминаешь, "
            'пока оператор не спросит, менялось ли что-то в твоих данных.')
    lines += [
        f"Таксопарк: {account['park']['crm']}"
        + (f" (вслух — «{account['park']['say']}»)" if account['park']['say'] != account['park']['crm'] else '')
        + f", город {account['park']['city']}.",
        f"Дата рождения: {account['birth']}.",
        f"ИИН наизусть не помнишь. Попросят — скажи, что сейчас посмотришь в удостоверении, и "
        f"прочитай по цифрам: {account['iin']} («{dictate_digits(account['iin'], lang)}»).",
        f"Водительское удостоверение: {account['license']} — тоже читаешь с документа.",
    ]
    if car_line:
        lines.append(f"Машина: {car_line}, госномер {account['plate']} "
                     f"(вслух — «{say_plate(account['plate'], lang)}»).")
    lines.append('Если в описании персонажа сказано, что ты чего-то не помнишь, — не помнишь, '
                 'даже если это есть здесь. Чего здесь нет — не выдумывай: «не помню», «не знаю».')
    return '\n'.join(lines)


def review_block(account: dict) -> str:
    """Для наставника-разборщика: кто звонил на самом деле — по этому видно,
    верно ли стажёр идентифицировал водителя."""
    lines = [
        f"Звонил водитель: {account['full_name']}, номер {account['phone_pretty']}, "
        f"парк {account['park']['crm']} ({account['park']['city']}), ИИН {account['iin']}, "
        f"ВУ {account['license']}.",
    ]
    if account.get('phone_prev'):
        lines.append(f"Прежний номер водителя: {account['phone_prev_pretty']}.")
    return '\n'.join(lines)
