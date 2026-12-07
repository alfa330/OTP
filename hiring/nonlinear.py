# -*- coding: utf-8 -*-
"""«Нелинейные вакансии» — вкладка «Воронки найма» (владелец 07.12.2026). Чистая логика: ни базы, ни Flask.

Подбор на нелинейные должности — специалисты и руководители, по одному-двум, а не потоком, как операторы. Вакансия —
строкой, с описанием, портретом и требованиями; внутри — резюме кандидатов и их путь, над ними — статистика из отчёта
рекрутера «Recruitment report.xlsx» (владелец прислал его 07.12.2026: 31 колонка, вакансия строкой). Выгрузка в Excel —
те же 31 колонка в том же порядке (EXPORT_COLUMNS), чтобы отчёт дальше вёлся как раньше.

Вакансия (колонки файла → поля)
--------------------------------
    Наименование компании, Город, Департамент, Категория, Наименование вакансии, Тип вакансии (новая, замена,
    перевод), Кол-во вакансий, Статус (в работе, закрыта, отложена), ФИО линейного руководителя, ФИО заменяемого,
    причина ухода сотрудника, Утверждена ген. директором, Дата открытия вакансии, Ответственный за вакансию, Плановое
    кол-во дней — вносит рекрутер; «ФИО заменяемого», «причина ухода» и дата ухода — только у замены.
    Считаются сами: «Кол-во дней в работе» (открыта → закрыта или сегодня), «% выполнения установленных сроков» (как в
    файле: плановые дни ÷ дни в работе), «Кол-во дней отсутствия сотрудника» (ушёл → вышел новый или сегодня), «Месяц
    закрытия», «ФИО принятого на работу» и «Источник закрытия вакансии» (кто принял предложение), «Испыт срок»,
    «Итог по испыт сроку», «Дата выхода факт» (у вышедших).

Кандидат (резюме) и его путь — колонки S…X файла
------------------------------------------------
    new          Резюме получено             «кол-во полученных резюме»
    phone        Телефонное интервью         кнопка «Был телефонный разговор» — «Кол-во телеф. собеседований»
    hr           Собеседование с HR          «Прошёл собеседование с HR» — «Кол-во канд-тов, прошедших собес-ние с HR»
    recommended  Рекомендован руководителю   «Рекомендовать руководителю» — «Рекомендованы рук-лю»
    offer        Предложение о работе        «Сделали предложение» — «Предложение о работе»; дальше ответ: принял /
                                             отказался (отказ кандидата)
    hired        Вышел на работу             «Вышел на работу» с датой — «Выход на работу», «Дата выхода факт»
    После выхода — испытательный срок: до какого дня и итог (на рассмотрении / прошёл / не прошёл).
    Отказ — на любом шаге: кто отказал (мы / кандидат) и почему; шаг, на котором он случился, остаётся. «Сколько дошло
    до шага» считается по отметкам времени шагов: отказ после собеседования не убирает кандидата из прошедших его, а
    «Шаг назад» (ошибся кнопкой) отметку снимает.

Решения владельца (07.12.2026, вопросами):
    * отклики вакансии hh, пришедшие до закрепления, переносятся со дня открытия вакансии — «И прежние, со дня открытия»
      (мост hh/1.10.0 дочитывает их по просьбе портала, см. backfill в hh_agent_push);
    * вакансия закрывается только кнопкой «Закрыть» — «Только кнопкой «Закрыть»»;
    * доступ к вкладке открывает HRD или суперадмин — «К этому разделу вообще открывает доступ HRD или Суперадмин»
      (access.can_nonlinear / can_grant_nonlinear);
    * источники резюме — свой список, не справочник массового найма — «Свой список» (SOURCES).
"""

import calendar
import re
from datetime import date, datetime, time

# ─── Вакансия ────────────────────────────────────────────────────────────────

IN_WORK, PAUSED, CLOSED = 'in_work', 'paused', 'closed'
STATUSES = (IN_WORK, PAUSED, CLOSED)
STATUS_LABELS = {IN_WORK: 'В работе', PAUSED: 'Отложена', CLOSED: 'Закрыта'}
# Как в файле: «Статус (в работе, закрыта, отложена)».
STATUS_EXPORT = {IN_WORK: 'в работе', PAUSED: 'отложена', CLOSED: 'закрыта'}
# Кнопки статуса: что можно из какого. Закрыть — «Только кнопкой «Закрыть»» (владелец 07.12.2026).
STATUS_ACTIONS = {
    'pause': ((IN_WORK,), PAUSED),
    'resume': ((PAUSED,), IN_WORK),
    'close': ((IN_WORK, PAUSED), CLOSED),
    'reopen': ((CLOSED,), IN_WORK),
}

KIND_NEW, KIND_REPLACEMENT, KIND_TRANSFER = 'new', 'replacement', 'transfer'
KINDS = ((KIND_NEW, 'Новая'), (KIND_REPLACEMENT, 'Замена'), (KIND_TRANSFER, 'Перевод'))
KIND_LABELS = dict(KINDS)

CATEGORIES = (('specialist', 'Специалист'), ('middle', 'Менеджер среднего звена'), ('top', 'Топ-менеджмент'))
CATEGORY_LABELS = dict(CATEGORIES)

LEAVE_REASONS = (
    ('own', 'По собственному желанию'),
    ('employer', 'По инициативе работодателя'),
    ('transfer', 'Перевод на другую должность'),
    ('maternity', 'Декретный отпуск'),
    ('contract_end', 'Окончание договора'),
    ('other', 'Другое'),
)
LEAVE_REASON_LABELS = dict(LEAVE_REASONS)

# «Плановое кол-во дней» по умолчанию — SLA нелинейного персонала (hr_process.rules.DEFAULT_SLA_DAYS): в «Заявках»
# HR правит его в справочнике, новая вакансия берёт оттуда (nl_queries.default_plan_days).
DEFAULT_PLAN_DAYS = 30
MAX_PLAN_DAYS = 365
MAX_HEADCOUNT = 50
# Испытательный срок по умолчанию — три месяца (ТК РК, ст. 36: не больше трёх месяцев, у руководителей — шести).
DEFAULT_PROBATION_MONTHS = 3
MAX_PROBATION_MONTHS = 6

TEXT_LIMITS = {'title': 200, 'city': 120, 'company_name': 200, 'replaced_name': 200, 'leave_note': 300,
               'description': 8000, 'portrait': 8000, 'requirements': 8000, 'close_comment': 1000}

# ─── Кандидат ────────────────────────────────────────────────────────────────

NEW, PHONE, HR, RECOMMENDED, OFFER, HIRED = 'new', 'phone', 'hr', 'recommended', 'offer', 'hired'
STAGES = (
    (NEW, 'Резюме получено'),
    (PHONE, 'Телефонное интервью'),
    (HR, 'Собеседование с HR'),
    (RECOMMENDED, 'Рекомендован руководителю'),
    (OFFER, 'Предложение о работе'),
    (HIRED, 'Вышел на работу'),
)
STAGE_CODES = tuple(code for code, _label in STAGES)
STAGE_LABELS = dict(STAGES)
# Отметка, по которой кандидат «дошёл до шага» — и счётчик статистики (колонки S…X файла).
STAGE_MARKS = {PHONE: 'phone_at', HR: 'hr_at', RECOMMENDED: 'recommended_at', OFFER: 'offer_at', HIRED: 'start_date'}
# Кнопка следующего шага — словами владельца («Был телефонный разговор», «Прошли собеседование»).
ADVANCE_LABELS = {
    NEW: 'Был телефонный разговор',
    PHONE: 'Прошёл собеседование с HR',
    HR: 'Рекомендовать руководителю',
    RECOMMENDED: 'Сделали предложение',
    OFFER: 'Вышел на работу',
}

OFFER_ACCEPTED, OFFER_DECLINED = 'accepted', 'declined'
OFFER_ANSWERS = (OFFER_ACCEPTED, OFFER_DECLINED)

SIDE_OURS, SIDE_CANDIDATE = 'ours', 'candidate'
REJECT_SIDES = ((SIDE_OURS, 'Мы отказали'), (SIDE_CANDIDATE, 'Кандидат отказался'))
REJECT_SIDE_LABELS = dict(REJECT_SIDES)
REJECT_REASONS = {
    SIDE_OURS: (
        ('experience', 'Не подходит по опыту'),
        ('interview', 'Не прошёл собеседование'),
        ('manager', 'Не подошёл руководителю'),
        ('salary', 'Высокие ожидания по зарплате'),
        ('other', 'Другое'),
    ),
    SIDE_CANDIDATE: (
        ('other_offer', 'Выбрал другое предложение'),
        ('salary', 'Не устроила зарплата'),
        ('declined_offer', 'Отказался от предложения'),
        ('no_show', 'Не вышел на работу'),
        ('silent', 'Не выходит на связь'),
        ('changed_mind', 'Передумал'),
        ('other', 'Другое'),
    ),
}
REASON_OTHER = 'other'

PROBATION_PASSED, PROBATION_FAILED = 'passed', 'failed'
PROBATION_RESULTS = ((PROBATION_PASSED, 'Прошёл'), (PROBATION_FAILED, 'Не прошёл'))
PROBATION_LABELS = dict(PROBATION_RESULTS)
# Как в файле: «Итог по испыт сроку» — «на рассмотрении», пока итога нет.
PROBATION_EXPORT = {PROBATION_PASSED: 'прошёл', PROBATION_FAILED: 'не прошёл', None: 'на рассмотрении'}

# Источники резюме — свой список (владелец 07.12.2026: «Свой список»): с источниками массового найма не смешивается.
# hh — и сам мост (отклики закреплённой вакансии hh), и ручное добавление резюме с hh.
SOURCE_HH = 'hh'
SOURCES = (
    (SOURCE_HH, 'hh.kz'),
    ('linkedin', 'LinkedIn'),
    ('referral', 'Рекомендация'),
    ('internal', 'Внутренний кандидат'),
    ('telegram', 'Telegram'),
    ('site', 'Сайт компании'),
    ('agency', 'Кадровое агентство'),
    (REASON_OTHER, 'Другое'),
)
SOURCE_LABELS = dict(SOURCES)

CANDIDATE_LIMITS = {'full_name': 200, 'phone': 40, 'email': 200, 'city': 120, 'source_note': 120,
                    'comment': 4000, 'reject_note': 1000}
URL_LIMIT = 2000
# Файл резюме: документы и сканы. Тип — по расширению имени: браузер шлёт что угодно, а отдаём мы его по расширению.
FILE_MAX_BYTES = 15 * 1024 * 1024
FILE_TYPES = {
    'pdf': 'application/pdf',
    'doc': 'application/msword',
    'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'rtf': 'application/rtf',
    'odt': 'application/vnd.oasis.opendocument.text',
    'txt': 'text/plain',
    'jpg': 'image/jpeg',
    'jpeg': 'image/jpeg',
    'png': 'image/png',
}

MONTHS = ('январь', 'февраль', 'март', 'апрель', 'май', 'июнь', 'июль', 'август', 'сентябрь', 'октябрь', 'ноябрь',
          'декабрь')

# Ссылки iCORE (владелец 07.12.2026: «У каждой вакансии и у каждого резюме должна быть ссылка»): раздел открывается
# сразу на вакансии или на резюме. Имена — свои: метки «card», «hh_resume», «hr_request» заняты.
VACANCY_PARAM = 'nl_vacancy'
RESUME_PARAM = 'nl_resume'
HH_VACANCY_URL = 'https://hh.kz/vacancy/%s'


class NlError(Exception):
    """Отказ по делу: текст человеку, код для экрана, поля с ошибкой (их подсвечивает форма)."""

    def __init__(self, message, code='HIRING_NL_INVALID', status=400, fields=None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status
        self.fields = fields or {}


# ─── Разбор значений ─────────────────────────────────────────────────────────

def clean_text(value, limit, *, label, required=False, field=None):
    text = '' if value is None else str(value).strip()
    if required and not text:
        raise NlError('Заполните «%s»' % label, 'HIRING_NL_REQUIRED', fields={field: 'Заполните'} if field else None)
    if len(text) > limit:
        raise NlError('«%s» длиннее %d знаков' % (label, limit), fields={field: 'Слишком длинно'} if field else None)
    return text or None


def clean_long_text(value, limit, *, label):
    """Описание, портрет, требования: абзацы сохраняются, лишние пустые строки — нет."""
    if value is None:
        return None
    text = '\n'.join(line.rstrip() for line in str(value).replace('\r\n', '\n').replace('\r', '\n').split('\n')).strip()
    text = re.sub(r'\n{3,}', '\n\n', text)
    if len(text) > limit:
        raise NlError('«%s» длиннее %d знаков' % (label, limit))
    return text or None


def clean_int(value, *, label, minimum, maximum, required=False, field=None):
    if value in (None, '', 'null'):
        if required:
            raise NlError('Заполните «%s»' % label, 'HIRING_NL_REQUIRED', fields={field: 'Заполните'} if field else None)
        return None
    if isinstance(value, bool):
        raise NlError('«%s»: нужно число' % label, fields={field: 'Нужно число'} if field else None)
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise NlError('«%s»: нужно целое число' % label, fields={field: 'Нужно целое число'} if field else None) from None
    if number < minimum or number > maximum:
        raise NlError('«%s»: от %d до %d' % (label, minimum, maximum),
                      fields={field: 'От %d до %d' % (minimum, maximum)} if field else None)
    return number


def clean_date(value, *, label, required=False, field=None):
    if value in (None, '', 'null'):
        if required:
            raise NlError('Укажите дату: %s' % label, 'HIRING_NL_REQUIRED', fields={field: 'Укажите дату'} if field else None)
        return None
    if isinstance(value, datetime):
        day = value.date()
    elif isinstance(value, date):
        day = value
    else:
        text = str(value).strip()[:10]
        day = None
        for pattern in ('%Y-%m-%d', '%d.%m.%Y'):
            try:
                day = datetime.strptime(text, pattern).date()
                break
            except ValueError:
                continue
        if day is None:
            raise NlError('Не разобрать дату: %s' % label, fields={field: 'Не разобрать дату'} if field else None)
    if day.year < 2000 or day.year > 2100:
        raise NlError('Неверная дата: %s' % label, fields={field: 'Неверная дата'} if field else None)
    return day


def clean_choice(value, allowed, *, label, field=None, required=False):
    if value in (None, ''):
        if required:
            raise NlError('Выберите: %s' % label, 'HIRING_NL_REQUIRED', fields={field: 'Выберите'} if field else None)
        return None
    text = str(value).strip()
    if text not in allowed:
        raise NlError('«%s»: неизвестное значение' % label, fields={field: 'Неизвестное значение'} if field else None)
    return text


def clean_optional_bool(value):
    """Да / нет / не выбрано: «не выбрано» — не то же, что «нет»."""
    if value is None or value == '':
        return None
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ('1', 'true', 'yes', 'да', 'on')


def clean_url(value, *, label='Ссылка', field=None):
    """Ссылка — только http(s): её открывают щелчком, и javascript: или file: на экран не попадут."""
    text = '' if value is None else str(value).strip()
    if not text:
        return None
    if not re.match(r'^https?://', text, re.I):
        if re.match(r'^[\w.-]+\.[a-z]{2,}(/|$)', text, re.I):
            text = 'https://' + text
        else:
            raise NlError('%s должна начинаться с https://' % label, fields={field: 'Нужна ссылка https://…'} if field else None)
    if len(text) > URL_LIMIT or re.search(r'\s', text):
        raise NlError('%s не похожа на ссылку' % label, fields={field: 'Не похоже на ссылку'} if field else None)
    return text


def phone_key(value):
    """Последние десять цифр телефона — ключ повтора кандидата внутри вакансии; меньше семи цифр — не телефон."""
    digits = re.sub(r'\D', '', str(value or ''))
    if len(digits) < 7:
        return None
    return digits[-10:]


def clean_email(value):
    text = clean_text(value, CANDIDATE_LIMITS['email'], label='Почта', field='email')
    if text and not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', text):
        raise NlError('Почта указана неверно', fields={'email': 'Неверная почта'})
    return text.lower() if text else None


# ─── Вакансия: форма ─────────────────────────────────────────────────────────

def clean_vacancy(data, *, partial=False):
    """Поля вакансии из формы. partial — правка: только присланные ключи. Связь с вакансией hh разбирает сервис
    (ей нужен список вакансий моста)."""
    data = data if isinstance(data, dict) else {}
    result = {}

    def take(key):
        return not partial or key in data

    if take('title'):
        result['title'] = clean_text(data.get('title'), TEXT_LIMITS['title'], label='Наименование вакансии',
                                     required=True, field='title')
    if take('company_id'):
        result['company_id'] = clean_int(data.get('company_id'), label='Компания', minimum=1, maximum=2 ** 31 - 1)
    if take('city'):
        result['city'] = clean_text(data.get('city'), TEXT_LIMITS['city'], label='Город', field='city')
    if take('department_id'):
        result['department_id'] = clean_int(data.get('department_id'), label='Департамент', minimum=1, maximum=2 ** 31 - 1)
    if take('category'):
        result['category'] = clean_choice(data.get('category'), CATEGORY_LABELS, label='Категория', field='category')
    if take('kind'):
        result['kind'] = clean_choice(data.get('kind'), KIND_LABELS, label='Тип вакансии', field='kind',
                                      required=not partial) or KIND_NEW
    if take('headcount'):
        result['headcount'] = clean_int(data.get('headcount'), label='Кол-во вакансий', minimum=1,
                                        maximum=MAX_HEADCOUNT, required=True, field='headcount')
    if take('manager_id'):
        result['manager_id'] = clean_int(data.get('manager_id'), label='Линейный руководитель', minimum=1, maximum=2 ** 31 - 1)
    if take('recruiter_id'):
        result['recruiter_id'] = clean_int(data.get('recruiter_id'), label='Ответственный', minimum=1, maximum=2 ** 31 - 1)
    if take('replaced_user_id'):
        result['replaced_user_id'] = clean_int(data.get('replaced_user_id'), label='Заменяемый', minimum=1,
                                               maximum=2 ** 31 - 1)
    if take('replaced_name'):
        result['replaced_name'] = clean_text(data.get('replaced_name'), TEXT_LIMITS['replaced_name'],
                                             label='ФИО заменяемого', field='replaced_name')
    if take('leave_reason'):
        result['leave_reason'] = clean_choice(data.get('leave_reason'), LEAVE_REASON_LABELS, label='Причина ухода',
                                              field='leave_reason')
    if take('leave_note'):
        result['leave_note'] = clean_text(data.get('leave_note'), TEXT_LIMITS['leave_note'], label='Причина ухода',
                                          field='leave_note')
    if take('left_at'):
        result['left_at'] = clean_date(data.get('left_at'), label='дата ухода сотрудника', field='left_at')
    if take('ceo_approved'):
        result['ceo_approved'] = clean_optional_bool(data.get('ceo_approved'))
    if take('opened_at'):
        result['opened_at'] = clean_date(data.get('opened_at'), label='дата открытия вакансии', required=not partial,
                                         field='opened_at')
        if partial and result['opened_at'] is None:
            raise NlError('Укажите дату открытия вакансии', 'HIRING_NL_REQUIRED', fields={'opened_at': 'Укажите дату'})
    if take('plan_days'):
        result['plan_days'] = clean_int(data.get('plan_days'), label='Плановое кол-во дней', minimum=1,
                                        maximum=MAX_PLAN_DAYS, required=True, field='plan_days')
    if take('probation_months'):
        result['probation_months'] = clean_int(data.get('probation_months'), label='Испытательный срок, мес.', minimum=0,
                                               maximum=MAX_PROBATION_MONTHS, field='probation_months')
        if result['probation_months'] is None:
            result['probation_months'] = DEFAULT_PROBATION_MONTHS
    for key, label in (('description', 'Описание'), ('portrait', 'Портрет'), ('requirements', 'Требования')):
        if take(key):
            result[key] = clean_long_text(data.get(key), TEXT_LIMITS[key], label=label)
    if take('posting_url'):
        result['posting_url'] = clean_url(data.get('posting_url'), label='Ссылка на вакансию', field='posting_url')
    return result


REPLACEMENT_FIELDS = ('replaced_user_id', 'replaced_name', 'leave_reason', 'leave_note', 'left_at')


def replacement_fields_off(fields):
    """Заменяемый, причина и дата ухода — только у «Замены»: у новой и у перевода их не храним."""
    return dict(fields, **{key: None for key in REPLACEMENT_FIELDS})


# ─── Вакансия: числа (статистика файла) ──────────────────────────────────────

def days_in_work(vacancy, today):
    """«Кол-во дней в работе»: от открытия до закрытия, у открытой — до сегодня. В файле =TODAY()-N и у закрытой —
    там число росло бы и после закрытия."""
    opened = vacancy.get('opened_at')
    if not opened:
        return None
    end = vacancy.get('closed_at') if vacancy.get('status') == CLOSED and vacancy.get('closed_at') else today
    return max((end - opened).days, 0)


def plan_ratio(plan_days, days):
    """«% выполнения установленных сроков» — как в файле: плановые дни ÷ дни в работе (=P/Q). Ноль дней — None (в файле
    там #ДЕЛ/0!)."""
    if not plan_days or not days:
        return None
    return round(float(plan_days) / float(days), 4)


def is_overdue(vacancy, today):
    """Вакансия в работе дольше плановых дней."""
    if vacancy.get('status') != IN_WORK:
        return False
    days = days_in_work(vacancy, today)
    return bool(days is not None and vacancy.get('plan_days') and days > int(vacancy['plan_days']))


def days_absent(vacancy, hired, today):
    """«Кол-во дней отсутствия сотрудника» — у замены с датой ухода: от ухода до выхода нового (первого из вышедших),
    пока никто не вышел — до сегодня. Ушёл ещё не наступил — ноль."""
    if vacancy.get('kind') != KIND_REPLACEMENT or not vacancy.get('left_at'):
        return None
    starts = sorted(person['start_date'] for person in hired or () if person.get('start_date'))
    end = starts[0] if starts else today
    return max((end - vacancy['left_at']).days, 0)


def close_month(closed_at):
    return MONTHS[closed_at.month - 1] if closed_at else None


def probation_end(start, months):
    """Конец испытательного срока: тот же день через months месяцев (31 января + 1 месяц — 28/29 февраля)."""
    if not start:
        return None
    if not months:
        return None
    month_index = start.month - 1 + int(months)
    year, month = start.year + month_index // 12, month_index % 12 + 1
    return date(year, month, min(start.day, calendar.monthrange(year, month)[1]))


def funnel(counts):
    """Колонки S…X файла из счётчиков вакансии: [(код, подпись, число)]."""
    counts = counts or {}
    return [(code, label, int(counts.get(code) or 0)) for code, label in STAGES]


# ─── Кандидат: шаги ──────────────────────────────────────────────────────────

def stage_index(stage):
    return STAGE_CODES.index(stage) if stage in STAGE_CODES else 0


def next_stage(stage):
    index = stage_index(stage)
    return STAGE_CODES[index + 1] if index + 1 < len(STAGE_CODES) else None


def actions(candidate):
    """Что можно с кандидатом сейчас — экран рисует ровно эти кнопки. Отказ — до выхода на работу: после выхода
    итог решает испытательный срок («Не прошёл»)."""
    if candidate.get('rejected_at'):
        return ['restore']
    stage = candidate.get('stage') or NEW
    result = []
    if stage == OFFER:
        answer = candidate.get('offer_answer')
        if answer is None:
            result += ['offer_accepted', 'offer_declined']
        elif answer == OFFER_ACCEPTED:
            result.append('advance')
    elif stage == HIRED:
        result += ['probation_reset'] if candidate.get('probation_result') else ['probation_passed', 'probation_failed']
    else:
        result.append('advance')
    if stage != NEW:
        result.append('back')
    if stage != HIRED:
        result.append('reject')
    return result


def advance_changes(candidate, now, *, start_date=None, probation_months=None):
    """Следующий шаг: (поля кандидата, код события, текст события). Выход на работу — с датой, конец испытательного
    срока считается от неё."""
    stage = candidate.get('stage') or NEW
    if candidate.get('rejected_at'):
        raise NlError('Кандидату отказано — сначала верните его в работу', 'HIRING_NL_REJECTED', 409)
    target = next_stage(stage)
    if target is None:
        raise NlError('Кандидат уже вышел на работу', 'HIRING_NL_LAST_STEP', 409)
    if stage == OFFER and candidate.get('offer_answer') != OFFER_ACCEPTED:
        raise NlError('Сначала отметьте ответ на предложение: принял или отказался', 'HIRING_NL_NEED_ANSWER', 409)
    changes = {'stage': target, 'updated_at': now}
    if target == HIRED:
        if not start_date:
            raise NlError('Укажите дату выхода на работу', 'HIRING_NL_REQUIRED', fields={'start_date': 'Укажите дату'})
        changes['start_date'] = start_date
        changes['probation_end'] = probation_end(start_date, DEFAULT_PROBATION_MONTHS if probation_months is None
                                                 else probation_months)
        changes['probation_result'] = None
        changes['probation_at'] = None
        body = 'Вышел на работу %s' % start_date.strftime('%d.%m.%Y')
    else:
        changes[STAGE_MARKS[target]] = now
        if target == OFFER:
            changes['offer_answer'] = None
            changes['offer_answer_at'] = None
        body = STAGE_LABELS[target]
    return changes, 'stage', body


def back_changes(candidate, now):
    """«Шаг назад» (ошибся кнопкой): снимает отметку последнего шага. У предложения с ответом сначала снимается
    ответ."""
    stage = candidate.get('stage') or NEW
    if candidate.get('rejected_at'):
        raise NlError('Кандидату отказано — сначала верните его в работу', 'HIRING_NL_REJECTED', 409)
    if stage == OFFER and candidate.get('offer_answer'):
        return {'offer_answer': None, 'offer_answer_at': None, 'updated_at': now}, 'back', 'Ответ на предложение снят'
    if stage == NEW:
        raise NlError('Это первый шаг', 'HIRING_NL_FIRST_STEP', 409)
    previous = STAGE_CODES[stage_index(stage) - 1]
    changes = {'stage': previous, 'updated_at': now, STAGE_MARKS[stage]: None}
    if stage == HIRED:
        changes.update({'probation_end': None, 'probation_result': None, 'probation_at': None})
    if stage == OFFER:
        changes.update({'offer_answer': None, 'offer_answer_at': None})
    return changes, 'back', 'Шаг назад: снова «%s»' % STAGE_LABELS[previous]


def offer_answer_changes(candidate, answer, now):
    """Ответ на предложение: принял — дальше «Вышел на работу»; отказался — отказ кандидата на шаге предложения."""
    if candidate.get('rejected_at'):
        raise NlError('Кандидату отказано — сначала верните его в работу', 'HIRING_NL_REJECTED', 409)
    if candidate.get('stage') != OFFER:
        raise NlError('Ответ бывает только на предложение о работе', 'HIRING_NL_NOT_OFFER', 409)
    if answer not in OFFER_ANSWERS:
        raise NlError('Неизвестный ответ на предложение')
    changes = {'offer_answer': answer, 'offer_answer_at': now, 'updated_at': now}
    if answer == OFFER_DECLINED:
        changes.update({'rejected_at': now, 'reject_side': SIDE_CANDIDATE, 'reject_reason': 'declined_offer',
                        'reject_note': None, 'reject_stage': OFFER})
        return changes, 'offer', 'Отказался от предложения'
    return changes, 'offer', 'Принял предложение'


def reject_changes(candidate, side, reason, note, now):
    if candidate.get('rejected_at'):
        raise NlError('Кандидату уже отказано', 'HIRING_NL_REJECTED', 409)
    side = clean_choice(side, REJECT_SIDE_LABELS, label='Кто отказал', field='side', required=True)
    reasons = dict(REJECT_REASONS[side])
    reason = clean_choice(reason, reasons, label='Причина', field='reason', required=True)
    note = clean_text(note, CANDIDATE_LIMITS['reject_note'], label='Комментарий', field='note')
    if reason == REASON_OTHER and not note:
        raise NlError('Напишите причину своими словами', 'HIRING_NL_REQUIRED', fields={'note': 'Напишите причину'})
    changes = {'rejected_at': now, 'reject_side': side, 'reject_reason': reason, 'reject_note': note,
               'reject_stage': candidate.get('stage') or NEW, 'updated_at': now}
    text = '%s: %s' % (REJECT_SIDE_LABELS[side], note if reason == REASON_OTHER else reasons[reason])
    return changes, 'reject', text


def restore_changes(candidate, now):
    """Вернуть в работу после отказа — на тот же шаг. Отказ кандидата от предложения снимает и его ответ."""
    if not candidate.get('rejected_at'):
        raise NlError('Кандидат и так в работе', 'HIRING_NL_NOT_REJECTED', 409)
    changes = {'rejected_at': None, 'reject_side': None, 'reject_reason': None, 'reject_note': None,
               'reject_stage': None, 'updated_at': now}
    if candidate.get('stage') == OFFER and candidate.get('offer_answer') == OFFER_DECLINED:
        changes.update({'offer_answer': None, 'offer_answer_at': None})
    return changes, 'restore', 'Снова в работе'


def probation_changes(candidate, result, now):
    if candidate.get('stage') != HIRED:
        raise NlError('Итог испытательного срока — у вышедших на работу', 'HIRING_NL_NOT_HIRED', 409)
    if result is None:
        return {'probation_result': None, 'probation_at': None, 'updated_at': now}, 'probation', 'Итог ИС снят'
    if result not in PROBATION_LABELS:
        raise NlError('Неизвестный итог испытательного срока')
    return ({'probation_result': result, 'probation_at': now, 'updated_at': now}, 'probation',
            'Испытательный срок: %s' % PROBATION_LABELS[result].lower())


def reject_label(candidate):
    """«Мы отказали · Не подходит по опыту» — для строки и выгрузки."""
    side = candidate.get('reject_side')
    if not candidate.get('rejected_at') or side not in REJECT_SIDE_LABELS:
        return None
    reason = candidate.get('reject_reason')
    text = candidate.get('reject_note') if reason == REASON_OTHER else dict(REJECT_REASONS[side]).get(reason)
    return ' · '.join(part for part in (REJECT_SIDE_LABELS[side], text) if part)


def source_label(code, note=None):
    if code == REASON_OTHER and note:
        return note
    return SOURCE_LABELS.get(code, code or '')


# ─── Кандидат: форма ─────────────────────────────────────────────────────────

def clean_candidate(data, *, partial=False):
    """Резюме вручную (владелец 07.12.2026: «кнопки добавить резюме с возможностью ручного внесения с указанием
    источника»). Источник обязателен; ссылка на резюме или файл — тоже («у каждого резюме должна быть ссылка»), но
    файл приходит отдельно — эту проверку делает сервис."""
    data = data if isinstance(data, dict) else {}
    result = {}

    def take(key):
        return not partial or key in data

    if take('full_name'):
        result['full_name'] = clean_text(data.get('full_name'), CANDIDATE_LIMITS['full_name'], label='ФИО',
                                         required=True, field='full_name')
    if take('phone'):
        phone = clean_text(data.get('phone'), CANDIDATE_LIMITS['phone'], label='Телефон', field='phone')
        if phone and not phone_key(phone):
            raise NlError('Телефон указан неверно', fields={'phone': 'Неверный телефон'})
        result['phone'] = phone
        result['phone_key'] = phone_key(phone)
    if take('email'):
        result['email'] = clean_email(data.get('email'))
    if take('city'):
        result['city'] = clean_text(data.get('city'), CANDIDATE_LIMITS['city'], label='Город', field='city')
    if take('source'):
        result['source'] = clean_choice(data.get('source'), SOURCE_LABELS, label='Источник', field='source',
                                        required=True)
    if take('source_note'):
        result['source_note'] = clean_text(data.get('source_note'), CANDIDATE_LIMITS['source_note'],
                                           label='Источник своими словами', field='source_note')
    if 'source' in result and result['source'] == REASON_OTHER and not result.get('source_note') \
            and (not partial or 'source_note' in data):
        raise NlError('Напишите, откуда резюме', 'HIRING_NL_REQUIRED', fields={'source_note': 'Откуда резюме'})
    if 'source' in result and result['source'] != REASON_OTHER:
        result['source_note'] = None
    if take('resume_url'):
        result['resume_url'] = clean_url(data.get('resume_url'), label='Ссылка на резюме', field='resume_url')
    if take('received_at'):
        day = clean_date(data.get('received_at'), label='дата отклика', field='received_at')
        result['received_at'] = datetime.combine(day, time(12, 0)) if day else None
    if take('comment'):
        result['comment'] = clean_long_text(data.get('comment'), CANDIDATE_LIMITS['comment'], label='Комментарий')
    return result


def file_kind(name):
    """Тип файла резюме по расширению или None — такой файл не принимаем."""
    match = re.search(r'\.([A-Za-z0-9]{1,5})$', str(name or ''))
    if not match:
        return None
    return FILE_TYPES.get(match.group(1).lower())


def safe_file_name(name):
    base = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', '_', str(name or '').strip()) or 'resume'
    return base[-120:]


# ─── hh.kz ───────────────────────────────────────────────────────────────────

def hh_floor(vacancy):
    """С какого момента переносить отклики закреплённой вакансии hh: со дня открытия вакансии (владелец 07.12.2026:
    «И прежние, со дня открытия») — начало дня по Алматы."""
    opened = vacancy.get('opened_at')
    return datetime.combine(opened, time.min) if opened else None


def hh_vacancy_url(hh_vacancy_id):
    return HH_VACANCY_URL % int(hh_vacancy_id) if hh_vacancy_id else None


# ─── Ссылки iCORE ────────────────────────────────────────────────────────────

def vacancy_link(base_url, vacancy_id):
    return '%s/?view=hiring&%s=%d' % (str(base_url or '').rstrip('/'), VACANCY_PARAM, int(vacancy_id))


def resume_link(base_url, candidate_id):
    return '%s/?view=hiring&%s=%d' % (str(base_url or '').rstrip('/'), RESUME_PARAM, int(candidate_id))


# ─── Выгрузка в Excel (колонки файла владельца) ──────────────────────────────

# (заголовок, ширина, заливка заголовка как в файле: синий 002060 — вносят руками, зелёный 00B050 — остальное).
# Заголовки — те же колонки в том же порядке; опечатки файла («Наименовани», «Ответсвенный», двойной пробел)
# исправлены.
EXPORT_COLUMNS = (
    ('Наименование компании', 16, '002060'),
    ('Город', 12, '00B050'),
    ('Департамент', 18, '00B050'),
    ('Категория', 20, '00B050'),
    ('Наименование вакансии', 40, '00B050'),
    ('Тип вакансии (новая, замена, перевод)', 14, '00B050'),
    ('Кол-во вакансий', 9, '002060'),
    ('Статус (в работе, закрыта, отложена)', 13, '00B050'),
    ('ФИО линейного руководителя', 26, '002060'),
    ('ФИО заменяемого', 24, '002060'),
    ('Причина ухода сотрудника', 24, '002060'),
    ('Кол-во дней отсутствия сотрудника', 12, '002060'),
    ('Утверждена ген. директором', 12, '002060'),
    ('Дата открытия вакансии', 13, '002060'),
    ('Ответственный за вакансию', 26, '00B050'),
    ('Плановое кол-во дней', 10, '002060'),
    ('Кол-во дней в работе', 10, '00B050'),
    ('% выполнения установленных сроков', 12, '00B050'),
    ('Кол-во полученных резюме', 10, '00B050'),
    ('Кол-во телеф. собеседований', 11, '00B050'),
    ('Кол-во канд-тов, прошедших собес-ние с HR', 12, '00B050'),
    ('Рекомендованы рук-лю', 11, '00B050'),
    ('Предложение о работе', 11, '00B050'),
    ('Выход на работу', 10, '00B050'),
    ('ФИО принятого на работу', 26, '002060'),
    ('Дата закрытия', 13, '002060'),
    ('Месяц закрытия', 12, '00B050'),
    ('Источник закрытия вакансии', 16, '00B050'),
    ('Испыт срок', 13, '002060'),
    ('Итог по испыт сроку', 16, '00B050'),
    ('Дата выхода факт', 13, '002060'),
)
# Колонки с датой, процентом и целым — форматы ячеек выгрузки (по номеру колонки, с нуля).
EXPORT_DATE_COLUMNS = (13, 25, 28, 30)
EXPORT_PERCENT_COLUMNS = (17,)


def leave_text(vacancy):
    """Причина ухода словами: выбранная из списка (с уточнением, если есть) или своими словами у «Другое»."""
    reason = vacancy.get('leave_reason')
    note = vacancy.get('leave_note')
    if reason == REASON_OTHER:
        return note or LEAVE_REASON_LABELS[REASON_OTHER]
    label = LEAVE_REASON_LABELS.get(reason)
    if label and note:
        return '%s — %s' % (label, note)
    return label or note


def _joined(values):
    seen = []
    for value in values:
        if value and value not in seen:
            seen.append(value)
    return ', '.join(seen) or None


def _dates(values):
    days = [value for value in values if value]
    if not days:
        return None
    return days[0] if len(set(days)) == 1 else ', '.join(day.strftime('%d.%m.%Y') for day in days)


def export_row(vacancy, counts, accepted, today):
    """Строка вакансии в колонках файла (EXPORT_COLUMNS). accepted — кандидаты, принявшие предложение (в том числе
    вышедшие): «ФИО принятого», источник закрытия, ИС и дата выхода."""
    counts = counts or {}
    accepted = list(accepted or ())
    days = days_in_work(vacancy, today)
    started = [person for person in accepted if person.get('start_date')]
    replacement = vacancy.get('kind') == KIND_REPLACEMENT
    ceo = vacancy.get('ceo_approved')
    return [
        vacancy.get('company_name'),
        vacancy.get('city'),
        vacancy.get('department_name'),
        (CATEGORY_LABELS.get(vacancy.get('category')) or '').lower() or None,
        vacancy.get('title'),
        (KIND_LABELS.get(vacancy.get('kind')) or '').lower() or None,
        vacancy.get('headcount'),
        STATUS_EXPORT.get(vacancy.get('status')),
        vacancy.get('manager_name'),
        (vacancy.get('replaced_label') or vacancy.get('replaced_name')) if replacement else None,
        leave_text(vacancy) if replacement else None,
        days_absent(vacancy, started, today),
        'Да' if ceo is True else ('Нет' if ceo is False else None),
        vacancy.get('opened_at'),
        vacancy.get('recruiter_name'),
        vacancy.get('plan_days'),
        days,
        plan_ratio(vacancy.get('plan_days'), days),
        int(counts.get(NEW) or 0),
        int(counts.get(PHONE) or 0),
        int(counts.get(HR) or 0),
        int(counts.get(RECOMMENDED) or 0),
        int(counts.get(OFFER) or 0),
        int(counts.get(HIRED) or 0),
        _joined(person.get('full_name') for person in accepted),
        vacancy.get('closed_at') if vacancy.get('status') == CLOSED else None,
        close_month(vacancy.get('closed_at')) if vacancy.get('status') == CLOSED else None,
        _joined(source_label(person.get('source'), person.get('source_note')) for person in accepted),
        _dates([person.get('probation_end') for person in started]),
        _joined(PROBATION_EXPORT.get(person.get('probation_result')) for person in started),
        _dates([person.get('start_date') for person in started]),
    ]


CANDIDATE_EXPORT_COLUMNS = (
    ('ФИО', 28), ('Телефон', 17), ('Почта', 24), ('Город', 14), ('Источник', 16), ('Дата отклика', 13),
    ('Шаг сейчас', 24), ('Телефонное интервью', 13), ('Собеседование с HR', 13), ('Рекомендован руководителю', 13),
    ('Предложение о работе', 13), ('Ответ на предложение', 14), ('Дата выхода', 13), ('Испыт. срок до', 13),
    ('Итог ИС', 14), ('Отказ', 34), ('Ссылка на резюме', 40), ('Ссылка в iCORE', 40), ('Комментарий', 40),
)


def candidate_export_row(candidate, base_url):
    answer = candidate.get('offer_answer')
    return [
        candidate.get('full_name') or None,
        candidate.get('phone'),
        candidate.get('email'),
        candidate.get('city'),
        source_label(candidate.get('source'), candidate.get('source_note')),
        candidate.get('received_at').date() if candidate.get('received_at') else None,
        STAGE_LABELS.get(candidate.get('stage'), candidate.get('stage')),
        _day(candidate.get('phone_at')),
        _day(candidate.get('hr_at')),
        _day(candidate.get('recommended_at')),
        _day(candidate.get('offer_at')),
        {OFFER_ACCEPTED: 'принял', OFFER_DECLINED: 'отказался'}.get(answer),
        candidate.get('start_date'),
        candidate.get('probation_end'),
        PROBATION_EXPORT.get(candidate.get('probation_result')) if candidate.get('start_date') else None,
        reject_label(candidate),
        candidate.get('resume_url'),
        resume_link(base_url, candidate['id']) if base_url else None,
        candidate.get('comment'),
    ]


def _day(value):
    if isinstance(value, datetime):
        return value.date()
    return value
