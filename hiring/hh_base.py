# -*- coding: utf-8 -*-
"""Поиск по базе резюме hh.kz (владелец 25.11.2026). Чистая логика: ни базы, ни Flask.

Что просил владелец
-------------------
«Нужно добавить возможность поиска кандидатов по конкретной вакансии (для которой включен такой поиск) с помощью
ключевых слов с ИИ, а дальше чтобы ИИ могла по портрету сотрудника определять и давать скорбалл кандидату и сохранять
в нашу базу резюме, и добавить кнопку у нас для открытия контактов… взять в работу… с источником База HeadHunter».
«Так же надо предусмотреть обновление резюмешки в момент просмотра через наш сайт».

Как устроено
------------
    руководитель: вакансия hh → «Искать в базе», портрет сотрудника, ключевые слова (подбирает ИИ — hh_ai.py)
    портал ── задание «поиск» ──► мост на шлюзе: страница поиска hh (как рекрутер) ── найденное ──► портал
    портал: резюме в hiring_hh_resumes, балл ИИ по портрету (hh_ai.py), список «База hh» по баллу
    рекрутер открыл резюме ── задание «резюме» ──► мост перечитывает страницу резюме ──► свежее резюме
    «Взять в работу» ── рекрутер жмёт «Открыть контакты» на hh ──► мост читает ФИО и телефон ──► карточка

Контакты открывает человек (решение владельца 25.11.2026, «Щелчок рекрутера на hh»): кнопка «Открыть контакты» на
hh подписывает запрос настоящим щелчком мыши (заголовок X-Requested-GA, код подписи запутан), а программная подделка
подписи — обход защиты, за который hh блокирует аккаунт. Карточка — в «В работе» за тем, кто нажал «Взять в работу»
(владелец 25.11.2026: «В работе» за нажавшим).

Бережность к hh — та же, что у откликов: только GET тех же адресов, что открывает рекрутер; автопоиск — в рабочее
время раз в несколько часов и неглубоко; полное резюме мост открывает, когда его смотрит рекрутер, а сам — только у
сильных по краткой карточке кандидатов и не больше AUTO_FULL_PER_DAY в сутки (просмотр кандидат видит у себя на hh).
"""

import base64
import binascii
import math
import re
from datetime import timedelta

from . import hh, rules

# ─── Настройки поиска вакансии ────────────────────────────────────────────────

PORTRAIT_MAX = 3000
KEYWORDS_MAX = 10
KEYWORD_MAX = 60
# Регион поиска по умолчанию — Алматы (ссылка владельца: area=160), пока мост не назвал регион вакансии.
DEFAULT_AREA = 160

# Автопоиск — в рабочее время Алматы, раз в SEARCH_EVERY: новые резюме появляются в течение дня, ночью их всё
# равно никто не разбирает. Первый поиск — сразу после включения, за 30 дней (как ссылка владельца, search_period=30)
# и по релевантности; дальше — свежие («по дате обновления», за 3 дня), пока не дошли до уже виденных.
SEARCH_HOURS = (9, 19)
SEARCH_EVERY = timedelta(hours=3)
FIRST_PERIOD_DAYS = 30
NEXT_PERIOD_DAYS = 3
FIRST_PAGES = 5
NEXT_PAGES = 3
# «Искать сейчас» — не чаще раза в 10 минут на вакансию: hh видит поиск человека, а не очередь кнопок.
RUN_NOW_GAP = timedelta(minutes=10)
# Свежая выдача «по дате» почти строго упорядочена: страница, где все резюме старше прошлого поиска на сутки, — последняя.
ORDER_SLACK = timedelta(days=1)
PAGE_SIZE = 20

# Полное резюме: рекрутер открыл — мост перечитывает его, если прошлое чтение старше VIEW_FRESH. Сам мост открывает
# полное резюме только у сильных по краткой карточке кандидатов — чтобы балл ИИ учёл опыт, языки и «о себе».
VIEW_FRESH = timedelta(minutes=10)
AUTO_FULL_MIN_SCORE = 70
AUTO_FULL_PER_DAY = 30
# Имя на карточке (владелец 26.11.2026: «чтобы в карточках отображались имена кандидатов, а не вакансия»): hh показывает
# его только у резюме с контактами без списания или уже открытыми — новые приходят с именем прямо из поиска, а найденным
# раньше (мост до hh/1.4.2 имён не брал) мост дочитывает страницу резюме — тем же фоновым темпом, своим суточным пределом.
# Резюме, где hh имени так и не показал, повторно не читаются неделю.
AUTO_NAME_PER_DAY = 40
NAME_RETRY = timedelta(days=7)
BACKGROUND_REASONS = ('score', 'name')

# Задание ушло мосту, а результата нет (мост перезапустился, связь оборвалась) — через TASK_LEASE оно уходит снова; после
# TASK_ATTEMPTS попыток считается неудачным.
TASK_LEASE = timedelta(minutes=5)
TASK_ATTEMPTS = 3
TASK_KINDS = ('search', 'resume', 'count')
# Чем меньше, тем раньше мост берёт задание: контакты после «Взять в работу» и резюме, открытое рекрутером, — сразу;
# поиск — следом; полное резюме для балла и имя — когда больше нечего делать.
# backlog — счёт прежних откликов вакансии hh, закреплённой за «Нелинейной вакансией» (задание count, мост hh/1.10.0):
# человек ждёт число на экране, поэтому раньше автопоиска.
PRIORITY = {'contacts': 1, 'view': 2, 'manual': 3, 'backlog': 4, 'auto': 5, 'score': 7, 'name': 8}
# После «Взять в работу» мост проверяет, открыл ли рекрутер контакты на hh: сразу, потом через минуту, три и десять. Плюс
# проверка, когда рекрутер возвращается во вкладку iCORE. Дальше — только кнопкой «Проверить контакты».
CONTACTS_WATCH_SECONDS = (60, 180, 600)
CONTACTS_FIRST_CHECK = timedelta(seconds=20)
TAKING_STALE = timedelta(minutes=30)

STATUSES = ('new', 'taking', 'taken', 'rejected')
ACCESS = ('closed', 'free', 'opened')
ACCESS_LABELS = {
    'closed': 'Контакты закрыты: откроются на hh за 1 контакт',
    'free': 'Контакты доступны без списания: кандидат уже общался с компанией',
    'opened': 'Контакты уже открыты',
}
# Статус поиска работы на hh (job_search_status) — подписи как на сайте.
JOB_STATUS_LABELS = {
    'active_search': 'Активно ищет работу',
    'looking_for_offers': 'Рассматривает предложения',
    'has_job_offer': 'Предложили работу, решает',
    'accepted_job_offer': 'Вышел на новое место',
    'not_looking_for_job': 'Не ищет работу',
}
# Тип переписки кандидата с компанией на hh (initialTopicType).
TOPIC_LABELS = {'RESPONSE_BY_APPLICANT': 'откликался', 'INVITATION_BY_EMPLOYER': 'приглашали'}

_HASH = re.compile(r'^[0-9a-f]{16,64}$')
_DIGITS = re.compile(r'^\d{1,18}$')
_HOST = 'https://hh.kz'
# Слова языка запросов hh: отдельной «фразой» они ломали бы запрос (… OR OR …).
_OPERATORS = ('or', 'and', 'not', 'или', 'и', 'не')


class ProfileError(ValueError):
    """Настройка поиска с ошибкой — текст для человека."""


def _text(value, limit):
    text = ' '.join(str(value or '').split())
    return text[:limit] if text else None


def _digits(value):
    text = str(value if value is not None else '').strip()
    return text if _DIGITS.match(text) else None


def _small_int(value, limit):
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= limit else None


def is_hash(value):
    return bool(_HASH.match(str(value or '')))


def resume_url(resume_hash):
    """Резюме в кабинете работодателя на hh — здесь рекрутер жмёт «Открыть контакты»."""
    return '%s/resume/%s' % (_HOST, resume_hash) if is_hash(resume_hash) else None


def clean_keywords(raw):
    """Ключевые слова поиска: фраза — как кандидаты называют должность в резюме. Повторы и пустые выпадают; кавычки и
    скобки — синтаксис языка запросов hh — убираются, чтобы фраза не сломала запрос."""
    if isinstance(raw, str):
        raw = re.split(r'[\n,;]+', raw)
    out, seen = [], set()
    for item in raw if isinstance(raw, list) else []:
        text = _text(re.sub(r'["«»()\[\]{}!*]+', ' ', str(item or '')), KEYWORD_MAX)
        if not text:
            continue
        key = text.lower()
        if key in seen or key in _OPERATORS:
            continue
        seen.add(key)
        out.append(text)
    return out[:KEYWORDS_MAX]


def clean_profile(raw):
    """Правка руководителя: {enabled, portrait, keywords} → чистый словарь. Включить поиск без ключевых слов нельзя:
    hh нечего искать; без портрета — тоже: ИИ не по чему ставить балл."""
    raw = raw if isinstance(raw, dict) else {}
    portrait = hh._long_text(raw.get('portrait'), PORTRAIT_MAX)
    keywords = clean_keywords(raw.get('keywords'))
    enabled = raw.get('enabled') is True
    if enabled and not keywords:
        raise ProfileError('Добавьте хотя бы одно ключевое слово — по ним hh ищет резюме')
    if enabled and not portrait:
        raise ProfileError('Опишите портрет сотрудника — по нему ИИ ставит балл кандидату')
    return {'enabled': enabled, 'portrait': portrait, 'keywords': keywords}


def search_text(keywords):
    """Строка запроса hh: фразы через OR, многословные — в кавычках (поиск фразой, а не по отдельным словам)."""
    parts = []
    for keyword in clean_keywords(keywords):
        parts.append('"%s"' % keyword if ' ' in keyword or '-' in keyword else keyword)
    return ' OR '.join(parts)


def search_task(profile, now, *, manual=False, multi=False):
    """Задание мосту «поиск»: параметры страницы поиска hh и сколько страниц листать. Первый поиск вакансии (или после
    смены ключевых слов, региона, фильтров) — за 30 дней по релевантности, дальше — свежие резюме по дате обновления до
    уже виденных. Фильтры руководителя (владелец 02.12.2026: «поиск по фильтрам как в их поиске») — те же параметры, что
    у страницы поиска hh; multi — мост понимает несколько значений одного параметра (filter_params)."""
    first = profile.get('last_run_at') is None
    params = {
        'text': search_text(profile.get('keywords')),
        'area': str(profile.get('area_id') or DEFAULT_AREA),
        'search_period': str(FIRST_PERIOD_DAYS if first else NEXT_PERIOD_DAYS),
        'order_by': 'relevance' if first else 'publication_time',
        # Только в названии резюме — желаемой должности (проба 25.11.2026: по всему тексту резюме на «оператор колл-центра»
        # приходили аналитики и дизайнеры — фраза в описании опыта; по названию 400 из 400 — операторы).
        'pos': 'position', 'logic': 'normal', 'exp_period': 'all_time',
        'relocation': 'living_or_relocation', 'currency_code': 'KZT', 'ored_clusters': 'true',
    }
    params.update(filter_params(profile.get('filters'), multi=multi))
    stop_before = None
    if not first and profile.get('last_run_at'):
        stop_before = (profile['last_run_at'] - ORDER_SLACK).replace(tzinfo=rules.ALMATY).isoformat(timespec='seconds')
    return {'params': params, 'pages': FIRST_PAGES if first else NEXT_PAGES, 'stop_before': stop_before,
            'first': first, 'reason': 'manual' if manual else 'auto'}


def search_due(profile, now):
    """Пора ли автопоиску этой вакансии: включена, есть что искать, рабочее время и прошло SEARCH_EVERY. Первый поиск —
    сразу после включения, в любое время дня."""
    if not profile.get('enabled') or not profile.get('keywords'):
        return False
    last = profile.get('last_run_at')
    if last is None:
        return True
    start, end = SEARCH_HOURS
    if not start <= now.hour < end:
        return False
    return now - last >= SEARCH_EVERY


def run_now_allowed(profile, now):
    """«Искать сейчас»: не чаще RUN_NOW_GAP после прошлого поиска или прошлой просьбы."""
    moments = [moment for moment in (profile.get('last_run_at'), profile.get('requested_at')) if moment]
    return not moments or now - max(moments) >= RUN_NOW_GAP


# ─── Что приносит мост ─────────────────────────────────────────────────────────

def _salary(raw):
    raw = raw if isinstance(raw, dict) else {}
    amount = _small_int(raw.get('amount'), 10 ** 10)
    currency = _text(raw.get('currency'), 8)
    if not amount:
        return None
    return {'amount': amount, 'currency': currency, 'sign': hh.CURRENCY_SIGNS.get(currency or '', currency)}


def _jobs(raw, limit):
    out = []
    for item in (raw if isinstance(raw, list) else [])[:limit]:
        if not isinstance(item, dict):
            continue
        entry = {'company': _text(item.get('company'), 200), 'position': _text(item.get('position'), 200),
                 'start': _text(item.get('start'), 10), 'end': _text(item.get('end'), 10)}
        if entry['company'] or entry['position']:
            out.append(entry)
    return out


PHOTO_MAX_BYTES = 200 * 1024
_PHOTO_MAGIC = (('image/jpeg', b'\xff\xd8\xff'), ('image/png', b'\x89PNG\r\n\x1a\n'))


def clean_photo(raw):
    """Фото от моста ({type, data: base64}) → (тип, байты) или None. Тип — по самим байтам (JPEG, PNG, WebP), а не по
    слову моста: отдаётся браузеру как картинка, чужое содержимое под видом фото не пройдёт."""
    if not isinstance(raw, dict) or not isinstance(raw.get('data'), str):
        return None
    try:
        data = base64.b64decode(raw['data'], validate=True)
    except (ValueError, binascii.Error):
        return None
    if not 0 < len(data) <= PHOTO_MAX_BYTES:
        return None
    for content_type, magic in _PHOTO_MAGIC:
        if data.startswith(magic):
            return content_type, data
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp', data
    return None


def phone_suspect(phone):
    """Номер, собранный мостом hh/1.4.1–1.5.0 из урезанного показа hh («+7 776 622-» → «+7 776 7776622»): после кода
    оператора — «7» и снова тот же код. Настоящий номер так выглядит с вероятностью 1 к 10 000 — такой номер в карточке
    рекрутер заменяет номером с hh (владелец 26.11.2026: «в хед хантере указан один номер а в карточки передается другой»)."""
    digits = re.sub(r'\D', '', str(phone or ''))[-10:]
    return len(digits) == 10 and digits[3] == '7' and digits[4:7] == digits[0:3]


def clean_name(raw):
    """ФИО от моста ({last_name, first_name, middle_name}) → «Фамилия Имя Отчество» или None."""
    if not isinstance(raw, dict):
        return None
    name = ' '.join(part for part in (_text(raw.get(key), 80) for key in ('last_name', 'first_name', 'middle_name')) if part)
    return name[:200] or None


def clean_found(raw):
    """Резюме из выдачи поиска (краткая карточка) → поля для базы или None (нет хеша — не резюме). Контактов в выдаче
    портал не берёт; имя — только если hh его показал (контакты без списания или уже открыты)."""
    if not isinstance(raw, dict):
        return None
    resume_hash = str(raw.get('hash') or '').strip().lower()
    if not is_hash(resume_hash):
        return None
    topic = raw.get('topic') if isinstance(raw.get('topic'), dict) else None
    if topic:
        topic = {'vacancy_id': _digits(topic.get('vacancy_id')), 'topic_id': _digits(topic.get('topic_id')),
                 'type': _text(topic.get('type'), 40), 'at': hh.parse_moment(topic.get('at'))}
        topic['at'] = topic['at'].isoformat(timespec='minutes') if topic['at'] else None
        if not topic['topic_id']:
            topic = None
    access = raw.get('access') if raw.get('access') in ACCESS else None
    job_status = raw.get('job_status') if raw.get('job_status') in JOB_STATUS_LABELS else None
    snippet = {
        'title': _text(raw.get('title'), 300),
        'age': _small_int(raw.get('age'), 120),
        'gender': hh._label('gender', raw.get('gender')),
        'area': _text(raw.get('area'), 120),
        'salary': _salary(raw.get('salary')),
        'experience_months': _small_int(raw.get('experience_months'), 1200),
        'experience': _jobs(raw.get('experience'), 8),
        'skills': [text for text in (_text(item, 100) for item in (raw.get('skills') or [])[:40]
                                     if isinstance(item, (str, int))) if text],
        'job_status': job_status,
        'online': raw.get('online') is True,
    }
    resume_id = _digits(raw.get('resume_id'))
    return {'hash': resume_hash, 'resume_id': int(resume_id) if resume_id else None, 'snippet': snippet,
            'hh_updated_at': hh.parse_moment(raw.get('updated_at')),
            'last_activity_at': hh.parse_moment(raw.get('last_activity_at')),
            'access': access, 'topic': topic, 'full_name': clean_name(raw.get('name'))}


def clean_contacts(raw):
    """ФИО, телефон и почта со страницы резюме, где контакты уже открыты. Телефон — казахстанский, к виду +7…;
    другого нет — карточку не завести (ключ дубля — телефон), и это видно рекрутеру."""
    if not isinstance(raw, dict):
        return None
    full_name = clean_name(raw) or ''
    phones = raw.get('phones') if isinstance(raw.get('phones'), list) else [raw.get('phone')]
    phone = next((normalized for normalized in (rules.normalize_phone(item) for item in phones[:5] if item) if normalized),
                 None)
    email = _text(raw.get('email'), 120)
    if not (full_name or phone or email):
        return None
    return {'full_name': full_name[:200], 'phone': phone, 'email': email,
            'phone_raw': _text(next((item for item in phones[:5] if item), None), 40)}


# ─── Что видит рекрутер ────────────────────────────────────────────────────────

def experience_text(months):
    """«3 года 2 мес.» из числа месяцев."""
    span = hh._span(None, months)
    if not span:
        return None
    years, rest = span['years'], span['months']
    parts = []
    if years:
        parts.append('%d %s' % (years, _plural(years, 'год', 'года', 'лет')))
    if rest:
        parts.append('%d мес.' % rest)
    return ' '.join(parts)


def _plural(number, one, few, many):
    number = abs(int(number)) % 100
    if 11 <= number <= 19:
        return many
    number %= 10
    if number == 1:
        return one
    if 2 <= number <= 4:
        return few
    return many


def candidate_text(snippet, resume=None, *, personal=True, jobs_max=8, description_max=400, skills_max=25):
    """Резюме кандидата словами — для ИИ: краткая карточка из поиска, полное резюме, если мост его уже открыл. Имён и
    контактов здесь нет и быть не может. personal=False — только профессиональное, для дообучения по оценкам рекрутеров
    (задача IC-5: «учитывая только профессиональные требования»): без возраста, пола и «о себе», где бывает и то, и
    другое, — правилу не по делу не из чего взяться."""
    snippet = snippet or {}
    resume = resume or {}
    lines = []
    title = resume.get('title') or snippet.get('title')
    if title:
        lines.append('Желаемая должность: %s' % title)
    facts = []
    age = (resume.get('age') or snippet.get('age')) if personal else None
    if age:
        facts.append('%s лет' % age)
    gender = (resume.get('gender') or snippet.get('gender')) if personal else None
    if gender:
        facts.append(gender)
    area = resume.get('area') or snippet.get('area')
    if area:
        facts.append(area)
    salary = resume.get('salary') or snippet.get('salary')
    if salary and salary.get('amount'):
        facts.append('ожидает %s %s' % ('{:,}'.format(salary['amount']).replace(',', ' '), salary.get('sign') or ''))
    if facts:
        lines.append('О кандидате: ' + ', '.join(fact.strip() for fact in facts))
    total = None
    if resume.get('experience_total'):
        span = resume['experience_total']
        total = experience_text(span['years'] * 12 + span['months'])
    elif snippet.get('experience_months') is not None:
        total = experience_text(snippet['experience_months']) or 'нет'
    if total:
        lines.append('Общий стаж: %s' % total)
    jobs = resume.get('experience') or snippet.get('experience') or []
    if jobs:
        lines.append('Опыт работы:')
        for job in jobs[:jobs_max]:
            period = '%s — %s' % (job.get('start') or '?', job.get('end') or 'сейчас')
            line = '- %s, %s (%s)' % (job.get('position') or 'должность не указана', job.get('company') or 'компания не указана',
                                      period)
            if job.get('description'):
                line += ': ' + ' '.join(str(job['description']).split())[:description_max]
            lines.append(line)
    for key, label in (('employment', 'Занятость'), ('schedule', 'График'), ('formats', 'Формат работы')):
        if resume.get(key):
            lines.append('%s: %s' % (label, ', '.join(resume[key])))
    if resume.get('education_level'):
        lines.append('Образование: %s' % resume['education_level'])
    if resume.get('languages'):
        lines.append('Языки: %s' % ', '.join('%s%s' % (item['title'], ' (%s)' % item['level'] if item.get('level') else '')
                                            for item in resume['languages']))
    skills = resume.get('key_skills') or snippet.get('skills') or []
    if skills:
        lines.append('Навыки: %s' % ', '.join(skills[:skills_max]))
    if personal and resume.get('about'):
        lines.append('О себе: %s' % ' '.join(str(resume['about']).split())[:700])
    if snippet.get('job_status'):
        lines.append('Статус на hh: %s' % JOB_STATUS_LABELS[snippet['job_status']])
    if not resume:
        lines.append('(это краткая карточка из поиска: полного резюме — описаний опыта, языков, «о себе» — ещё нет)')
    return '\n'.join(lines)


def clean_score(raw):
    """Ответ ИИ по одному кандидату → {score, verdict, pros, cons} или None."""
    if not isinstance(raw, dict):
        return None
    try:
        score = int(round(float(raw.get('score'))))
    except (TypeError, ValueError, OverflowError):
        return None
    if not 0 <= score <= 100:
        return None
    def points(value):
        return [text for text in (_text(item, 120) for item in (value if isinstance(value, list) else [])[:10]) if text][:3]

    return {'score': score, 'verdict': _text(raw.get('verdict'), 200), 'pros': points(raw.get('pros')),
            'cons': points(raw.get('cons'))}


def snippet_resume(snippet):
    """Краткая карточка из поиска в виде резюме карточки (его умеет показать вкладка «Резюме»), пока полного нет."""
    snippet = snippet or {}
    months = snippet.get('experience_months')
    return {
        'title': snippet.get('title'), 'salary': snippet.get('salary'), 'age': snippet.get('age'),
        'gender': snippet.get('gender'), 'area': snippet.get('area'), 'metro': None, 'citizenship': [], 'relocation': None,
        'business_trips': None, 'travel_time': None, 'employment': [], 'schedule': [], 'formats': [],
        'experience_total': hh._span(None, months) if months else None,
        'experience': [{'company': job.get('company'), 'area': None, 'position': job.get('position'),
                        'start': job.get('start'), 'end': job.get('end'), 'span': None, 'description': None}
                       for job in snippet.get('experience') or []],
        'education_level': None, 'education': [], 'courses': [], 'languages': [],
        'key_skills': list(snippet.get('skills') or []), 'about': None, 'driver_license': [], 'has_vehicle': None,
        'medical_book': None,
    }


def card_entries(rows):
    """Резюме из базы hh у карточки — в том же виде, что резюме откликов (вкладка «Резюме» карточки)."""
    out = []
    for row in rows or []:
        data = row.get('score_data') or {}
        out.append({'topic_id': 'base:%s' % row['resume_hash'], 'vacancy_id': str(row.get('hh_vacancy_id') or ''),
                    'vacancy_name': row.get('vacancy_name'), 'responded_at': row.get('status_at'),
                    'resume_url': resume_url(row['resume_hash']), 'letter': None,
                    'resume': row.get('resume') or snippet_resume(row.get('snippet')), 'source': 'base',
                    'score': row.get('score'), 'verdict': data.get('verdict')})
    return out


def _bridge_at_least(version, wanted):
    match = re.match(r'^hh/(\d+)\.(\d+)', str(version or ''))
    return bool(match) and (int(match.group(1)), int(match.group(2))) >= wanted


def bridge_ready(version):
    """Мост умеет задания поиска по базе — с hh/1.4.0 (до него задания некому забирать)."""
    return _bridge_at_least(version, (1, 4))


def bridge_multi(version):
    """Мост передаёт hh несколько значений одного параметра поиска (Тип занятости 2, Общий опыт 3…) — с hh/1.7.0. Мост
    до него приводил каждое значение к строке: список ушёл бы на hh как «['FULL', 'PART_TIME']» и сломал поиск."""
    return _bridge_at_least(version, (1, 7))


def contacts_next_check(taken_at, now):
    """Когда мосту в следующий раз смотреть, открыл ли рекрутер контакты на hh: по CONTACTS_WATCH_SECONDS от «Взять в
    работу»; все проверки прошли — None (дальше кнопкой)."""
    for seconds in CONTACTS_WATCH_SECONDS:
        moment = taken_at + timedelta(seconds=seconds)
        if moment > now:
            return moment
    return None


# ─── Оценка рекрутера и дообучение балла (задача IC-5, 01.12.2026) ─────────────
#
# Постановка: «Добавить возможность оценки каждого отобранного резюме: Подходит; Не подходит — с обязательным полем для
# указания причины отклонения. Сохранять оценки и комментарии рекрутеров по каждой вакансии. На основании обратной связи
# автоматически корректировать критерии отбора… учитывая только профессиональные требования. Вести статистику по каждой
# вакансии… Цель: довести долю подходящих резюме среди оценённых рекрутером до 95% и выше без существенного сокращения
# кол-ва релевантных кандидатов». Владелец 01.12.2026: «бот все ещё иногда может давать высокий балл не подходящим».
#
#   рекрутер: «Подходит» / «Не подходит» + причина  ──►  оценка в строке резюме (вакансия, резюме)
#   «Взять в работу» — тоже «Подходит»: по резюме кандидат годится, раз его берут
#   сторож раз в 5 минут: набралось отметок ──► ИИ сравнивает решения рекрутеров со своими баллами и пишет уточнения к
#   портрету (только профессиональные) ──► балл новых резюме — с уточнениями, верх списка «Новые» оценивается заново
#
# Отбор бота — резюме с баллом от SELECTED_MIN (зелёный балл, «от 70» на плитке; с него мост сам дочитывает полное
# резюме): по ним считается релевантность — доля подошедших среди оценённых. Резюме ниже порога, которые рекрутер
# отметил «Подходит», — то, что бот недооценил (цель — не сократить число подходящих).

SELECTED_MIN = AUTO_FULL_MIN_SCORE
RELEVANCE_TARGET = 95
RATINGS = ('fit', 'unfit')
# Откуда оценка: like — «Подходит», reject — «Не подходит» с причиной, take — «Взять в работу», quick — «Не подходит» без
# причины из вкладки, открытой до IC-5, legacy — решения до IC-5 (взяли в работу / «Не подходит» без причин).
RATING_SOURCES = ('like', 'reject', 'take', 'quick', 'legacy')
# Причины «Не подходит» по умолчанию — общие для всех вакансий («Настройки → Причины»). У вакансии — ещё свои (владелец
# 03.12.2026: «Почему в причине не подходит нельзя указать каждой вакансии свои?»), и о личном (возраст) — можно: «это
# важная часть». Бот на причинах о личном не учится (задача IC-5: «только профессиональные требования») — reason_personal.
FEEDBACK_REASONS = (
    ('no_experience', 'Нет нужного опыта'),
    ('other_field', 'Опыт не по профилю'),
    ('skills', 'Не хватает навыков'),
    ('salary', 'Ожидания по зарплате выше'),
    ('schedule', 'Не тот график или формат'),
    ('location', 'Не тот город или район'),
    ('job_hopping', 'Частая смена работы'),
    ('overqualified', 'Квалификация выше вакансии'),
    ('thin_resume', 'Пустое или неполное резюме'),
    ('not_looking', 'Не ищет работу'),
    ('other', 'Другое'),
)
FEEDBACK_REASON_LABELS = dict(FEEDBACK_REASONS)
OTHER_REASON = 'other'
COMMENT_MAX = 500
COMMENT_MIN = 5

# Дообучение: первое — когда отметок набралось LEARN_MIN, следующее — когда с прошлого пришло LEARN_EVERY новых и прошло
# LEARN_GAP (за день рекрутеры отмечают по полторы сотни — уточнения обновляются несколько раз в день, а не на каждый
# щелчок). После обновления заново оценивается верх «Новых»: до RESCORE_TOP неоценённых рекрутером с баллом от
# RESCORE_MIN — там ошибки бота стоят дороже всего; новые резюме и так получают балл уже с уточнениями.
LEARN_MIN = 15
LEARN_EVERY = 20
LEARN_GAP = timedelta(hours=2)
LEARN_STALE = timedelta(minutes=15)
LEARN_EXAMPLES = 40
LEARN_RECENT = 400
RESCORE_MIN = 50
RESCORE_TOP = 60
LESSONS_MAX = 10
LESSON_MAX = 220
LESSON_KINDS = ('unfit', 'fit')
# Правило о личном (задача IC-5: «только профессиональные требования») не проходит, даже если ИИ его предложил; отказ
# только по личной причине бот в обучение не берёт (learning_rows).
_PERSONAL = re.compile(
    r'возраст|моложе|старше|\bмолод|пожил|пенсионер|женщин|мужчин|девушк|\bпарн[иеяю]|\bпол(?:а|у|ом)?\b|гендер'
    r'|национальност|этническ'
    r'|расов|религи|вероисповед|семейн\w*\s+положени|замужем|женат|беремен|декрет|внешн\w*\s+вид|внешност|привлекательн'
    r'|инвалидн|состояни\w*\s+здоровь|\bфото\b', re.IGNORECASE)
# Верхний предел стажа у признака «не подходит» («стаж больше 4 лет — не подходит») — скрытый возраст: тоже не проходит.
# Нижний предел («опыт от года») и «подходит» с годами — о деле, их не трогаем.
_EXPERIENCE_CAP = re.compile(r'(?:стаж|опыт)\w*\D{0,40}?(?:более|больше|свыше)\s+\d+\s*(?:лет|года|год)\b'
                             r'|(?:стаж|опыт)\w*\D{0,40}?\d+\s*(?:лет|года|год)\s+и\s+(?:более|больше|выше)', re.IGNORECASE)


class FeedbackError(ValueError):
    """Оценка с ошибкой — текст для человека."""


def default_catalog():
    """Причины по умолчанию — те, что справочник получает при первом старте: [{code, label, requires_comment, active}].
    Настоящий список ведёт руководитель («Настройки → Причины», queries.hh_reason_catalog)."""
    return [{'code': code, 'label': label, 'requires_comment': code == OTHER_REASON, 'active': True}
            for code, label in FEEDBACK_REASONS]


def catalog_labels(catalog=None):
    """{код: название} — и у выключенных причин: старые оценки с ними подписываются как раньше."""
    return {item['code']: item['label'] for item in (catalog if catalog is not None else default_catalog())}


def clean_feedback(raw, catalog=None):
    """Оценка рекрутера {rating, reasons, comment} → {rating, reasons, comment}. «Не подходит» — с причиной: хотя бы
    одна из справочника (catalog — queries.hh_reason_catalog) или своими словами; причина с пометкой «своими словами»
    (requires_comment — «Другое» и те, что так отметил руководитель) — только со словами. Пустой rating — снять оценку."""
    raw = raw if isinstance(raw, dict) else {}
    rating = raw.get('rating')
    if rating in (None, ''):
        return {'rating': None, 'reasons': [], 'comment': None}
    if rating not in RATINGS:
        raise FeedbackError('Оценка бывает «Подходит» или «Не подходит»')
    comment = hh._long_text(raw.get('comment'), COMMENT_MAX)
    if rating == 'fit':
        return {'rating': 'fit', 'reasons': [], 'comment': comment}
    catalog = catalog if catalog is not None else default_catalog()
    picked = {code for code in (raw.get('reasons') if isinstance(raw.get('reasons'), list) else []) if isinstance(code, str)}
    # Порядок — как в справочнике (не как нажимали): подписи читаются одинаково везде. Неизвестный код пропадает.
    chosen = [item for item in catalog if item['code'] in picked]
    reasons = [item['code'] for item in chosen]
    worded = bool(comment) and len(comment) >= COMMENT_MIN
    wordy = next((item for item in chosen if item.get('requires_comment')), None)
    if wordy and not worded:
        raise FeedbackError('«%s» — напишите причину своими словами' % wordy['label'])
    if not reasons and not worded:
        raise FeedbackError('Укажите, почему кандидат не подходит: бот учтёт это в следующих оценках')
    return {'rating': 'unfit', 'reasons': reasons, 'comment': comment}


REASON_LABEL_MAX = 80
OWN_REASONS_MAX = 40


class ReasonError(ValueError):
    """Причина с ошибкой — текст для человека."""


def reason_personal(label):
    """Причина о личном — возраст, пол, внешность… (владелец 03.12.2026: «нельзя задать свои про возраст но это важная
    часть»). Ставить её можно, видна она в «Статистике», но бот на ней не учится: задача IC-5 — «учитывая только
    профессиональные требования»; возраст и пол в поиске задают фильтры hh."""
    return bool(_PERSONAL.search(str(label or '')))


def clean_reason_label(raw):
    """Название своей причины вакансии: без лишних пробелов, 2–80 знаков. → название или ReasonError."""
    label = ' '.join(str(raw or '').split()) if isinstance(raw, str) else ''
    if len(label) < 2:
        raise ReasonError('Напишите причину — хотя бы пару слов')
    if len(label) > REASON_LABEL_MAX:
        raise ReasonError('Причина длиннее %d знаков — короче, суть' % REASON_LABEL_MAX)
    return label


def own_reasons(raw):
    """Свои причины вакансии из базы → [{code, label, active}] (битые записи пропускаются)."""
    out, seen = [], set()
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        code, label = item.get('code'), item.get('label')
        if not isinstance(code, str) or not re.fullmatch(r'v\d{1,6}', code) or code in seen:
            continue
        if not isinstance(label, str) or not label.strip():
            continue
        seen.add(code)
        out.append({'code': code, 'label': label.strip()[:REASON_LABEL_MAX], 'active': item.get('active') is not False})
    return out


def next_own_code(own):
    """Код новой своей причины: v1, v2… — не повторяется, даже если прежнюю убрали (ею подписаны старые оценки)."""
    numbers = [int(item['code'][1:]) for item in own or [] if re.fullmatch(r'v\d{1,6}', str(item.get('code') or ''))]
    return 'v%d' % (max(numbers) + 1 if numbers else 1)


def vacancy_catalog(common, own=None, hidden=None):
    """Причины «Не подходит» одной вакансии: сначала свои (own: [{code, label, active}]), потом общие из «Настройки →
    Причины» (common — queries.hh_reason_catalog), «Другое» — последним. hidden — коды общих, скрытых у этой вакансии.
    → [{code, label, requires_comment, active, personal, own, hidden}]: выключенные и скрытые тоже здесь — ими подписаны
    старые оценки и их можно снять, но в окне выбора их нет."""
    hidden = set(hidden or [])
    mine = [{'code': item['code'], 'label': item['label'], 'requires_comment': False, 'active': item['active'],
             'personal': reason_personal(item['label']), 'own': True, 'hidden': False} for item in own_reasons(own)]
    shared = [{'code': item['code'], 'label': item['label'], 'requires_comment': bool(item.get('requires_comment')),
               'active': item.get('active') is not False, 'personal': reason_personal(item['label']), 'own': False,
               'hidden': item['code'] in hidden} for item in common if item.get('code')]
    other = [item for item in shared if item['code'] == OTHER_REASON]
    return mine + [item for item in shared if item['code'] != OTHER_REASON] + other


def personal_only(row, personal_codes):
    """Отказ объясняют только личные причины (и свои слова, если они тоже о личном): о профессиональном он боту ничего не
    скажет, а научить может как раз личному («стаж больше 4 лет» — скрытый возраст)."""
    if row.get('rating') != 'unfit':
        return False
    reasons = list(row.get('rating_reasons') or [])
    comment = ' '.join(str(row.get('rating_comment') or '').split())
    if any(code not in personal_codes for code in reasons):
        return False
    if comment and not _PERSONAL.search(comment):
        return False
    return bool(reasons or comment)


def learning_rows(rows, personal_codes):
    """Оценки для дообучения — без личного (задача IC-5): отказы только по личным причинам не берутся, у остальных личные
    причины снимаются — ИИ видит только профессиональные."""
    personal_codes = set(personal_codes or ())
    out = []
    for row in rows or []:
        if personal_only(row, personal_codes):
            continue
        reasons = row.get('rating_reasons') or []
        if personal_codes & set(reasons):
            row = dict(row, rating_reasons=[code for code in reasons if code not in personal_codes])
        out.append(row)
    return out


def rating_words(row, labels=None):
    """Оценка рекрутера словами — для ИИ: «не подходит: Опыт не по профилю; «работал только на складе»». labels — {код:
    название} из справочника (переименованная причина звучит по-новому)."""
    labels = labels if labels is not None else FEEDBACK_REASON_LABELS
    if row.get('rating') == 'fit':
        text = 'подходит' + (' (взят в работу)' if row.get('rating_source') == 'take' else '')
    else:
        names = [labels[code] for code in row.get('rating_reasons') or [] if code in labels]
        text = 'не подходит' + (': ' + ', '.join(names) if names else '')
        if not names and not row.get('rating_comment'):
            text += ' (причина не указана)'
    if row.get('rating_comment'):
        text += '; рекрутер: «%s»' % ' '.join(str(row['rating_comment']).split())[:300]
    return text


def _explained(row):
    return bool(row.get('rating_reasons') or row.get('rating_comment'))


def _rating_score(row):
    score = row.get('rating_score')
    return score if isinstance(score, int) else -1


def pick_examples(rows, limit=LEARN_EXAMPLES):
    """Отметки для дообучения, rows — свежие сверху. Ошибки бота: высокий балл, а «не подходит» (с причиной — первыми),
    и низкий, а «подходит»; для сравнения — верные отборы и отказы с причиной ниже порога. Каждой группе — своя доля;
    недобор одной группы добирается из остальных по кругу — по одной: иначе при отказах без причин (до IC-5) ИИ видел бы
    почти одни «не подходит» и сравнивать было бы не с чем. Порядок в ответе — ошибки, затем сравнение."""
    rows = [row for row in rows or [] if row.get('rating') in RATINGS]
    false_pos = sorted((row for row in rows if row['rating'] == 'unfit' and _rating_score(row) >= SELECTED_MIN),
                       key=lambda row: (not _explained(row), -_rating_score(row)))
    false_neg = sorted((row for row in rows if row['rating'] == 'fit' and 0 <= _rating_score(row) < SELECTED_MIN),
                       key=_rating_score)
    true_pos = [row for row in rows if row['rating'] == 'fit' and _rating_score(row) >= SELECTED_MIN]
    true_neg = [row for row in rows if row['rating'] == 'unfit' and _rating_score(row) < SELECTED_MIN and _explained(row)]
    groups = [false_pos, false_neg, true_pos, true_neg]
    taken = [min(len(group), share) for group, share in zip(groups, (14, 6, 10, 10))]
    while sum(taken) < limit:
        grew = False
        for index in (0, 2, 1, 3):          # по кругу: ошибка, верный отбор, недооценённый, отказ с причиной
            if sum(taken) < limit and taken[index] < len(groups[index]):
                taken[index] += 1
                grew = True
        if not grew:
            break
    return [row for group, count in zip(groups, taken) for row in group[:count]]


def example_text(number, row, labels=None):
    """Одна отметка для ИИ дообучения: балл бота, решение рекрутера (причины — названиями из справочника) и резюме без
    личного."""
    score = row.get('rating_score')
    basis = 'по полному резюме' if row.get('rating_basis') == 'full' else 'по краткой карточке'
    head = 'Отметка %d · балл ИИ %s → %s' % (number, ('%s (%s)' % (score, basis)) if score is not None else 'не ставился',
                                             rating_words(row, labels))
    body = candidate_text(row.get('snippet'), row.get('resume'), personal=False, jobs_max=4, description_max=160,
                          skills_max=12)
    return head + '\n' + body


def _lesson_key(text):
    return ' '.join(re.sub(r'[^\w\s]', ' ', str(text or '').lower()).split())


def clean_lessons(raw, blocked=()):
    """Уточнения от ИИ → [{kind, text, support}]: признак неподходящего (unfit) или подходящего (fit) кандидата. Правило о
    личном, повтор и уточнение, которое руководитель уже убирал (blocked), не проходят; не больше LESSONS_MAX."""
    blocked_keys = {_lesson_key(item.get('text') if isinstance(item, dict) else item) for item in blocked or ()}
    out, seen = [], set()
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or item.get('kind') not in LESSON_KINDS:
            continue
        text = _text(item.get('text'), LESSON_MAX)
        if not text or len(text) < 8 or _PERSONAL.search(text):
            continue
        if item['kind'] == 'unfit' and _EXPERIENCE_CAP.search(text):
            continue
        key = _lesson_key(text)
        if not key or key in seen or key in blocked_keys:
            continue
        seen.add(key)
        support = item.get('support')
        support = support if isinstance(support, int) and not isinstance(support, bool) and 0 <= support <= 10000 else 0
        out.append({'kind': item['kind'], 'text': text, 'support': support})
    return out[:LESSONS_MAX]


def without_lesson(lessons, text):
    """Уточнения без названного (руководитель его убрал) → (оставшиеся, убранное или None)."""
    key = _lesson_key(text)
    kept, removed = [], None
    for item in lessons or []:
        if removed is None and _lesson_key(item.get('text')) == key:
            removed = item
        else:
            kept.append(item)
    return kept, removed


def lessons_block(lessons):
    """Уточнения в запрос балла: отдельным блоком после портрета; нет уточнений — пустая строка."""
    unfit = [item['text'] for item in lessons or [] if isinstance(item, dict) and item.get('kind') == 'unfit']
    fit = [item['text'] for item in lessons or [] if isinstance(item, dict) and item.get('kind') == 'fit']
    if not unfit and not fit:
        return ''
    lines = ['Уточнения рекрутеров к портрету — выучены по их отметкам «подходит / не подходит» кандидатов этой вакансии. '
             'Они точнее общих соображений: кандидат с признаком из «Не подходят» получает не больше 60, даже если в '
             'остальном похож на портрет.']
    if unfit:
        lines.append('Не подходят:')
        lines.extend('- %s' % text for text in unfit)
    if fit:
        lines.append('Подходят:')
        lines.extend('- %s' % text for text in fit)
    return '\n'.join(lines)


def learn_due(rated_total, rated_new, lessons_at, failed_at, now):
    """Пора ли уточнять критерии вакансии: отметок набралось (первый раз — LEARN_MIN), с прошлого раза пришло
    LEARN_EVERY новых и прошло LEARN_GAP; после неудачи ИИ — тоже не раньше LEARN_GAP."""
    if rated_total < LEARN_MIN:
        return False
    if failed_at is not None and now - failed_at < LEARN_GAP:
        return False
    if lessons_at is None:
        return True
    return now - lessons_at >= LEARN_GAP and rated_new >= LEARN_EVERY


def relevance(fit, rated):
    """Релевантность отбора: подошли ÷ оценено, в процентах с одним знаком; оценок нет — None."""
    return round(100.0 * fit / rated, 1) if rated else None


def stats_series(days, since, today):
    """Строки по дням поиска → ряд без пропусков (пустой день — нули) с первого дня, когда что-то нашлось (пустые дни
    начала периода графику ничего не говорят): по дням, если ряд до 45 дней, иначе по неделям (с понедельника). day —
    первый день корзины."""
    by_day = {row['day']: row for row in days or []}
    keys = ('found', 'selected', 'rated', 'fit', 'low_rated', 'low_fit')
    start = max(since, min(by_day)) if since and by_day else (since or (min(by_day) if by_day else today))
    if start > today:
        start = today
    weekly = (today - start).days > 45
    if weekly:
        start = start - timedelta(days=start.weekday())
    out = []
    moment = start
    while moment <= today:
        span = 7 if weekly else 1
        bucket = {'day': moment, 'days': span}
        for key in keys:
            bucket[key] = sum((by_day.get(moment + timedelta(days=shift)) or {}).get(key) or 0 for shift in range(span))
        bucket['relevance'] = relevance(bucket['fit'], bucket['rated'])
        out.append(bucket)
        moment += timedelta(days=span)
    return out, ('week' if weekly else 'day')


# ─── Фильтры поиска как на hh и отсев «Новых» (владелец 02.12.2026) ─────────────
#
# «В воронке найма в базе hh надо добавить возможность поиска по фильтрам как в их поиске поскольку бот сейчас не очень
# справляется с обязанностью поиска… Он все ещё выдает возраст выше чем указывали менеджеры… нужно сделать так что бы он
# смотрел на подходящих и не подходящих и сам выводил закономерность и отсекал заведомо не подходящие карточки что бы
# рекрутерам не приходилось постоянно вручную чистить» (снимок его поиска на hh: «Алматы · Активно ищет работу · Тип
# занятости 2 · На месте работодателя · Общий опыт 3 · До 500 000 ₸ · От 16 до 26 лет · Указан пол»).
#
#   рекрутер или руководитель: фильтры вакансии — те же, что в поиске резюме hh (коды и подписи — со страницы поиска
#   hh, searchClusters) ──► мост ищет на hh уже с ними ──► «Новые» вакансии — карточки, которые hh вернул на поиск с
#   ними, и балл ИИ — только им (владелец 02.12.2026, уточнения: «Фильтровать могут рекрутеры и мне нужно что бы
#   фильтровались не карточки у нас а фильтр применялся к hh и они могли воспользоваться их поиском прямо у нас»; «для
#   вакансии можно было выставить конкретные фильтры из head hunter а ии давала скоринг уже по карточкам которые вышли
#   с этого фильтра») — своими проверками наших карточек фильтры не прячут
#   бот: по оценкам рекрутеров — порог балла, ниже которого среди прошедших фильтры почти никто не подошёл ──► ниже
#   порога — из «Новых» в «Отсеяно» с причиной; рекрутер может вернуть кандидата в список
#
# Возраст и пол — только фильтром поиска, как на hh: дообучение бота их по-прежнему не видит (задача IC-5: «учитывая
# только профессиональные требования»). Зато отказ, который объясняет фильтр (возраст вне диапазона), бот больше не
# принимает за профессиональную закономерность: примеры дообучения и расчёт порога — только из резюме, прошедших
# фильтры (screen_reason). На проде 02.12.2026: из оценённых старше 30 лет не подошёл ни один из 381, а внутри возраста
# 16–26 из 19 оценённых с баллом ниже 50 подошли 5 — общий порог по всем оценкам выкинул бы хороших.

FILTER_GROUPS = (
    ('job_search_status', 'Статус поиска', (
        ('active_search', 'Активно ищет работу'), ('looking_for_offers', 'Рассматривает предложения'),
        ('has_job_offer', 'Предложили работу, решает'), ('accepted_job_offer', 'Вышел на новое место'),
        ('not_looking_for_job', 'Не ищет работу'), ('unknown', 'Без статуса поиска'))),
    ('employment_form', 'Тип занятости', (
        ('FULL', 'Постоянная работа'), ('PART_TIME', 'Подработка'), ('INTERNSHIP', 'Стажировка'),
        ('VOLUNTEER', 'Волонтёрство'))),
    ('work_format', 'Формат работы', (
        ('ON_SITE', 'На месте работодателя'), ('REMOTE', 'Удалённо'), ('HYBRID', 'Гибрид'),
        ('FIELD_WORK', 'Разъездная'), ('FLY_IN_FLY_OUT', 'Вахта'))),
    ('experience', 'Общий опыт', (
        ('noExperience', 'Нет опыта'), ('between1And3', 'От 1 года до 3 лет'), ('between3And6', 'От 3 до 6 лет'),
        ('moreThan6', 'Более 6 лет'))),
    ('education_level', 'Образование', (
        ('secondary', 'Среднее'), ('special_secondary', 'Среднее специальное'),
        ('unfinished_higher', 'Незаконченное высшее'), ('higher', 'Высшее'), ('bachelor', 'Бакалавр'), ('master', 'Магистр'), ('candidate', 'Кандидат наук'),
        ('doctor', 'Доктор наук'))),
)
FILTER_LABELS = {key: dict(options) for key, _title, options in FILTER_GROUPS}
GENDERS = (('male', 'Мужской'), ('female', 'Женский'))
# Пол в краткой карточке — словом (hh.RESUME_LABELS['gender']).
GENDER_WORDS = {'male': 'мужчина', 'female': 'женщина'}
AGE_LIMITS = (14, 99)
SALARY_LIMIT = 100000000
# Мост до hh/1.7 передаёт hh только эти параметры фильтров и только одним значением (bridge_multi); остальное за него
# отсеивает портал по краткой карточке, а тип занятости, формат работы и образование ждут нового моста.
SINGLE_PARAMS = ('job_search_status',)


class FilterError(ValueError):
    """Фильтр с ошибкой — текст для человека."""


def _whole(value, low, high, what):
    if value is None or value == '':
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, str):
        value = value.replace(' ', '').replace(' ', '')
        try:
            # Только цифры: «²» — isdigit, но int() его не берёт.
            value = int(value) if value.isdecimal() else None
        except ValueError:
            value = None
    if not isinstance(value, int) or isinstance(value, bool):
        raise FilterError('%s — целым числом' % what)
    if not low <= value <= high:
        raise FilterError('%s — от %s до %s' % (what, _money(low), _money(high)))
    return value


def _clean_range(raw, low, high, what):
    raw = raw if isinstance(raw, dict) else {}
    start, end = _whole(raw.get('from'), low, high, what), _whole(raw.get('to'), low, high, what)
    if start is not None and end is not None and start > end:
        raise FilterError('%s: «от» больше, чем «до»' % what)
    only = raw.get('only_with') is True
    if start is None and end is None and not only:
        return None
    return {'from': start, 'to': end, 'only_with': only}


def clean_filters(raw):
    """Фильтры вакансии от руководителя → чистый словарь ({} — без фильтров): группы — списки кодов hh в порядке hh
    (неизвестные выпадают), age и salary — {from, to, only_with} («не показывать резюме без указания…»), gender —
    {value: male|female|None, only_with}. Зарплата — в тенге."""
    raw = raw if isinstance(raw, dict) else {}
    out = {}
    for key, _title, options in FILTER_GROUPS:
        picked = [item for item in raw.get(key) if isinstance(item, str)] if isinstance(raw.get(key), list) else []
        values = [code for code, _label in options if code in picked]
        if values:
            out[key] = values
    age = _clean_range(raw.get('age'), AGE_LIMITS[0], AGE_LIMITS[1], 'Возраст')
    if age:
        out['age'] = age
    salary = _clean_range(raw.get('salary'), 1, SALARY_LIMIT, 'Зарплата')
    if salary:
        out['salary'] = salary
    gender = raw.get('gender') if isinstance(raw.get('gender'), dict) else {}
    value = gender.get('value') if isinstance(gender.get('value'), str) and gender.get('value') in GENDER_WORDS else None
    if value or gender.get('only_with') is True:
        out['gender'] = {'value': value, 'only_with': gender.get('only_with') is True}
    return out


def filter_params(filters, *, multi=True):
    """Фильтры → параметры страницы поиска hh (/search/resume): группы — списком кодов, возраст и зарплата —
    age_from/age_to, salary_from/salary_to, пол — gender, «только с указанным…» — label=only_with_*. multi=False — мост
    до hh/1.7: ему только одиночные значения тех параметров, что он знает (SINGLE_PARAMS, возраст, зарплата, пол)."""
    filters = filters or {}
    params, labels = {}, []
    for key, _title, _options in FILTER_GROUPS:
        values = list(filters.get(key) or [])
        if not values:
            continue
        if multi:
            params[key] = values
        elif key in SINGLE_PARAMS and len(values) == 1:
            params[key] = values[0]
    for key, label in (('age', 'only_with_age'), ('salary', 'only_with_salary')):
        rule = filters.get(key) or {}
        if rule.get('from') is not None:
            params['%s_from' % key] = str(rule['from'])
        if rule.get('to') is not None:
            params['%s_to' % key] = str(rule['to'])
        if rule.get('only_with'):
            labels.append(label)
    gender = filters.get('gender') or {}
    if gender.get('value'):
        params['gender'] = gender['value']
    if gender.get('only_with'):
        labels.append('only_with_gender')
    if labels and multi:
        params['label'] = labels
    return params


def _money(amount):
    return '{:,}'.format(int(amount)).replace(',', ' ')


def _years_after(number):
    """«лет» или «года» после «от»/«до»: от 21 года, до 26 лет."""
    return 'года' if number % 10 == 1 and number % 100 != 11 else 'лет'


def age_words(rule):
    """«от 16 до 26 лет», «от 18 лет», «до 26 лет»."""
    start, end = (rule or {}).get('from'), (rule or {}).get('to')
    if start is not None and end is not None:
        return 'от %d до %d %s' % (start, end, _years_after(end))
    if start is not None:
        return 'от %d %s' % (start, _years_after(start))
    if end is not None:
        return 'до %d %s' % (end, _years_after(end))
    return ''


def salary_words(rule):
    """«до 500 000 ₸», «от 200 000 ₸», «от 200 000 до 500 000 ₸»."""
    start, end = (rule or {}).get('from'), (rule or {}).get('to')
    if start is not None and end is not None:
        return 'от %s до %s ₸' % (_money(start), _money(end))
    if start is not None:
        return 'от %s ₸' % _money(start)
    if end is not None:
        return 'до %s ₸' % _money(end)
    return ''


def experience_codes(months):
    """Месяцы общего стажа → коды «Общего опыта» hh, к которым резюме может относиться. Как hh округляет стаж, портал не
    знает: меньше года — и «Нет опыта», и «От 1 года до 3 лет», ровно 3 и 6 лет — обе соседние группы. Отсеять лишнего
    хуже, чем пропустить: пропущенное отберёт hh, когда ищет с фильтром."""
    if months <= 0:
        return {'noExperience'}
    codes = set()
    if months < 12:
        codes |= {'noExperience', 'between1And3'}
    if 12 <= months <= 36:
        codes.add('between1And3')
    if 36 <= months <= 72:
        codes.add('between3And6')
    if months >= 72:
        codes.add('moreThan6')
    return codes


def _labels_text(key, codes):
    labels = FILTER_LABELS[key]
    return ', '.join(labels[code][0].lower() + labels[code][1:] for code in codes if code in labels)


def screen_reason(snippet, filters):
    """Почему резюме не проходит фильтры поиска — коротко («34 года, нужно от 16 до 26 лет») или None. Карточек это не
    прячет: так бот решает, чьи оценки учитывать в дообучении и в пороге отсева (отказ, который объясняет фильтр, — не
    профессиональная закономерность). Проверяется то, что есть в краткой карточке: возраст, пол, ожидаемая зарплата (в
    тенге), общий стаж, статус поиска работы. Чего в карточке нет, то не считается непрошедшим — разве что отмечено
    «только с указанным…». Тип занятости, формат работы и образование в краткой карточке не видны."""
    snippet = snippet if isinstance(snippet, dict) else {}
    filters = filters or {}
    rule, age = filters.get('age'), snippet.get('age')
    if rule:
        if not isinstance(age, int) or isinstance(age, bool):
            if rule.get('only_with'):
                return 'возраст не указан'
        elif ((rule.get('from') is not None and age < rule['from'])
              or (rule.get('to') is not None and age > rule['to'])):
            return '%d %s, нужно %s' % (age, _plural(age, 'год', 'года', 'лет'), age_words(rule))
    rule = filters.get('gender')
    gender = snippet.get('gender') if snippet.get('gender') in GENDER_WORDS.values() else None
    if rule:
        if gender is None:
            if rule.get('only_with'):
                return 'пол не указан'
        elif rule.get('value') and gender != GENDER_WORDS[rule['value']]:
            return '%s, нужен пол «%s»' % (gender, dict(GENDERS)[rule['value']].lower())
    rule = filters.get('salary')
    salary = snippet.get('salary') if isinstance(snippet.get('salary'), dict) else {}
    amount = salary.get('amount')
    amount = amount if isinstance(amount, int) and not isinstance(amount, bool) else None
    if rule:
        if not amount:
            if rule.get('only_with'):
                return 'зарплата не указана'
        elif (salary.get('currency') or 'KZT') == 'KZT' and (
                (rule.get('from') is not None and amount < rule['from'])
                or (rule.get('to') is not None and amount > rule['to'])):
            return 'ожидает %s ₸, нужно %s' % (_money(amount), salary_words(rule))
    wanted, months = filters.get('experience'), snippet.get('experience_months')
    if (wanted and isinstance(months, int) and not isinstance(months, bool)
            and not experience_codes(months) & set(wanted)):
        return '%s, нужно: %s' % ('без опыта' if months <= 0 else 'опыт %s' % experience_text(months),
                                  _labels_text('experience', wanted))
    wanted = filters.get('job_search_status')
    if wanted:
        status = snippet.get('job_status') if snippet.get('job_status') in JOB_STATUS_LABELS else 'unknown'
        if status not in wanted:
            return '«%s», нужно: %s' % (FILTER_LABELS['job_search_status'][status],
                                        _labels_text('job_search_status', wanted))
    return None


# Порог отсева по баллу (владелец 02.12.2026: «смотрел на подходящих и не подходящих и сам выводил закономерность и
# отсекал заведомо не подходящие»): бот смотрит оценки рекрутеров среди резюме, прошедших фильтры, и ищет балл, ниже
# которого кандидаты почти никогда не подходили. Порог — наибольший из FLOOR_STEPS, ниже которого оценено не меньше
# FLOOR_MIN_BELOW резюме, верхняя граница доли подошедших среди них (95 %, интервал Уилсона) не выше FLOOR_MAX_FIT и
# отсечено было бы не больше FLOOR_MAX_LOST всех подошедших («без существенного сокращения кол-ва релевантных
# кандидатов», IC-5). Не выше 50: «сомнительных» 50–69 смотрит человек. Данных мало или низкий балл ещё не надёжен —
# порога нет, бот сам не отсеивает. Меньше 35 оценок ниже порога не хватит и без единого подошедшего: граница при 34 —
# 10,2 %. Прод 02.12.2026, возраст 16–26 или не указан: ниже 30 оценено 37, подошли 0 (граница 9,4 %) — порог 30; ниже
# 35 — 49 и 1 (граница 10,7 %) — уже нет.
FLOOR_STEPS = (20, 25, 30, 35, 40, 45, 50)
FLOOR_MIN_BELOW = 35
FLOOR_MAX_FIT = 0.10
FLOOR_MAX_LOST = 0.03
FLOOR_PROBE = 30
SCREEN_KINDS = ('floor',)


def fit_share_upper(fit, total, z=1.96):
    """Верхняя граница доли подошедших (95 %, интервал Уилсона): «из 37 оценённых не подошёл никто» — ещё не «не
    подойдёт никто»; граница честно говорит «не больше 9 %». Оценок нет — 1."""
    if total <= 0:
        return 1.0
    share = float(fit) / total
    z2 = z * z
    centre = share + z2 / (2.0 * total)
    margin = z * math.sqrt(share * (1 - share) / total + z2 / (4.0 * total * total))
    return (centre + margin) / (1 + z2 / total)


def screen_floor(rows):
    """Порог отсева из оценок рекрутеров: rows — оценённые резюме вакансии, прошедшие фильтры ({rating,
    rating_score}). → {floor (None — порога нет), below, fit — сколько оценено ниже порога и сколько из них подошли, rated, fit_total,
    probe: {step, below, fit} — то же ниже FLOOR_PROBE, чтобы было видно, чего не хватает}."""
    pairs = [(row['rating_score'], row['rating'] == 'fit') for row in rows or []
             if row.get('rating') in RATINGS and isinstance(row.get('rating_score'), int)
             and not isinstance(row.get('rating_score'), bool)]
    fit_total = sum(1 for _score, fit in pairs if fit)
    out = {'floor': None, 'below': 0, 'fit': 0, 'rated': len(pairs), 'fit_total': fit_total}
    for step in FLOOR_STEPS:
        below = [fit for score, fit in pairs if score < step]
        hits = sum(1 for fit in below if fit)
        if (len(below) >= FLOOR_MIN_BELOW and fit_share_upper(hits, len(below)) <= FLOOR_MAX_FIT
                and hits <= FLOOR_MAX_LOST * fit_total):
            out.update(floor=step, below=len(below), fit=hits)
    probe = [fit for score, fit in pairs if score < FLOOR_PROBE]
    out['probe'] = {'step': FLOOR_PROBE, 'below': len(probe), 'fit': sum(1 for fit in probe if fit)}
    return out


def screen_state(row, floor):
    """Отсев строки «Новых» → (вид, причина): ('floor', «балл 12 — ниже порога 30») — балл ниже порога, который бот
    вывел из оценок рекрутеров; (None, None) — остаётся в «Новых». Фильтры поиска наших карточек не прячут (владелец
    02.12.2026: «нужно что бы фильтровались не карточки у нас а фильтр применялся к hh») — они уходят в поиск на hh. Кого
    уже берут, кого оценил рекрутер и кого он вернул в список (screen_keep), бот не трогает: решение человека важнее."""
    if row.get('status') != 'new' or row.get('rating') or row.get('screen_keep'):
        return None, None
    score = row.get('score')
    if floor and isinstance(score, int) and not isinstance(score, bool) and score < floor:
        return 'floor', 'балл %d — ниже порога %d' % (score, floor)
    return None, None


def floor_meta(calibration):
    """Сведения о пороге для «Статистики»: на чём он выведен. Меняются с каждой оценкой рекрутера — потому их запись
    тычка живого канала не шлёт (schema.BASE_LIVE_NOTIFY), шлёт только смена самого порога."""
    keys = ('floor', 'below', 'fit', 'rated', 'fit_total', 'probe')
    return {key: (calibration or {}).get(key) for key in keys}
