# -*- coding: utf-8 -*-
"""Правила воронки найма (ТЗ #404, разделы 4–7). Чистая логика: ни базы, ни Flask.

Колонки доски — десять из ТЗ 4.1 и в его порядке, одиннадцатая — «Не отвечает звонок/чат» (архив молчащих,
владелец 20.11.2026); «Отказ» и «Отсев» — завершающие,
из них карточку возвращает только руководитель рекрутинга. Переходы — таблица ТЗ 4.2:
кто и при каком условии. Справочники причин (6.2, 6.3) и источников (5.1, 5.2) — отсюда
же, одним списком с кодами; в базе они живут строками и правятся руководителем, а здесь —
первичное наполнение.

Цепочка кнопок карточки — схема владельца 04.12.2026 («в карточках построить правильную последовательность нажиманий
кнопок»): «В работе» → «Дозвон / Переписка в WhatsApp» либо «Недозвон / Не ответил» (через 48 часов — в «Не отвечает
звонок/чат», при активности кандидата — обратно в работу); после дозвона или переписки — «Приглашен в офис» либо
«Собеседование онлайн»; в офисе, пока ждём, — «Пришел / Перенести визит / Не пришел» («Не пришел» — с подтверждением в «Не
отвечает звонок/чат»); после «Пришел» и после собеседования онлайн — «Написать итог», и только потом «Приглашен на
обучение» с выбором группы. «Отказ» — на каждом шаге. «Думает» (владелец 05.12.2026, с 07.12.2026 — после собеседования)
— кандидат прошёл собеседование, в офисе или онлайн, и ещё не решил; решит — его приглашают на обучение.
"""

import random
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

ALMATY = ZoneInfo('Asia/Almaty')

# ─── Этапы ────────────────────────────────────────────────────────────────────

CONTACTS, RESPONSES, IN_WORK, INVITED_OFFICE, INVITED_TRAINING = (
    'contacts', 'responses', 'in_work', 'invited_office', 'invited_training')
REFUSED, ON_TRAINING, ON_LINE, DROPPED, HIRED = 'refused', 'on_training', 'on_line', 'dropped', 'hired'
# «Не отвечает звонок/чат» (владелец 20.11.2026: «те, кто в работе, не отвечают ни на звонок, ни на ватсап в течение
# 72 часов, уходили в «Не отвечает звонок/чат». Это отдельный список, как архив»): последняя колонка доски, свёрнута
# и серая, пока её не раскрыли. Карточка остаётся за рекрутером и открытой; ответ кандидата возвращает её «В работу».
NO_RESPONSE = 'no_response'
# «Собеседование онлайн» — второй путь после дозвона или переписки, рядом с «Приглашен в офис». В схеме владельца
# 04.12.2026 он подписан «Обучение онлайн»: «Сразу с возможностью указать время обучения. В случае того если время будет
# указано позднее то эта карточка просто ожидает проведения онлайн обучения. В момент когда время приходит,
# ответственному рекрутеру приходит уведомление о начале»; в тот же день владелец уточнил: это онлайн-собеседование
# вместо визита в офис, этап называется «Собеседование онлайн». Дальше, как после визита, — «Написать итог» и
# «Приглашен на обучение».
ONLINE_INTERVIEW = 'online_interview'

STAGES = (
    (CONTACTS, 'Контакты'),
    (RESPONSES, 'Отклики'),
    (IN_WORK, 'В работе'),
    (INVITED_OFFICE, 'Приглашен в офис'),
    (ONLINE_INTERVIEW, 'Собеседование онлайн'),
    (INVITED_TRAINING, 'Приглашен на обучение'),
    (REFUSED, 'Отказ'),
    (ON_TRAINING, 'Вышел на обучение'),
    (ON_LINE, 'Вышел на линию'),
    (DROPPED, 'Отсев'),
    (HIRED, 'Отработал 7 дней'),
    (NO_RESPONSE, 'Не отвечает звонок/чат'),
)
STAGE_CODES = tuple(code for code, _ in STAGES)
STAGE_LABELS = dict(STAGES)
STAGE_ORDER = {code: index for index, code in enumerate(STAGE_CODES)}

# «Отработал 10 дней» (SZOV-10, 23.11.2026: «отдельная категория для учёта отработанных смен кандидатов тренером») —
# категория тренера, а не этап: карточка остаётся в «Отработал 7 дней» (найм закрыт, рекрутеру засчитано), а с десятой
# смены попадает ещё и сюда — «отображается одновременно в категориях «Отработал 7 смен» и «Отработал 10 смен»». Отметка —
# hiring_cards.hired10_at и строка истории этапов с этим кодом: по ней её видят воронка, «дата этапа» и история карточки.
HIRED_10 = 'hired_10'
HIRED_10_LABEL = 'Отработал 10 дней'
# Колонки доски: этапы и категория тренера сразу за «Отработал 7 дней».
BOARD_COLUMNS = tuple(item for code, label in STAGES
                      for item in (((code, label), (HIRED_10, HIRED_10_LABEL)) if code == HIRED else ((code, label),)))
# «Приглашен в офис» и «Приглашен на обучение» на доске поделены по дням (владелец 24.11.2026: «разбивку по датам
# приглашения начиная от сегодня, чтобы можно было, как в откликах, раскрыть и посмотреть людей, которые приглашены к этому
# дню»; «прошлые дни должны уходить вниз»). День в офисе — дата визита, на обучении — своя дата кандидата, если обучение
# переносили (training_date), иначе старт группы. «Собеседование онлайн» (04.12.2026) — так же по дням его времени; карточки,
# которым время ещё не назначили, — группой без даты.
DATED_STAGES = (INVITED_OFFICE, ONLINE_INTERVIEW, INVITED_TRAINING)


def board_day(card):
    """День карточки в колонке доски (DATED_STAGES): дата визита в офис, собеседования онлайн или дата обучения (перенесённая
    — своя, иначе старт группы); без даты и на других этапах — None. То же правило, что выражение queries._BOARD_DAY, по
    которому база считает карточки дня."""
    stage = card.get('stage')
    if stage in (INVITED_OFFICE, ONLINE_INTERVIEW):
        moment = card.get('office_visit_at' if stage == INVITED_OFFICE else 'online_at')
        return moment.date() if isinstance(moment, datetime) else moment
    if stage == INVITED_TRAINING:
        return card.get('training_date') or card.get('group_start_date')
    return None


# Перенос даты приглашения (владелец 24.11.2026: «в колонках Приглашен в офис и Приглашен в обучение возможность менять дату
# приглашения с указанием причины в категориях — форс-мажор, поменялись планы, учёба, другое с комментом»; HR-6: «просто
# изменить дату обучения в карточке кандидата… без необходимости создавать новое приглашение»). Визит — новые дата и время,
# обучение — своя дата кандидата поверх старта группы (группа и место в ней остаются). Причина и прежняя дата — строкой в
# ленте карточки: системное касание с исходом TOUCH_RESCHEDULED, данные — в его meta.
RESCHEDULE_REASONS = (
    ('force_majeure', 'Форс-мажор'),
    ('plans', 'Поменялись планы'),
    ('study', 'Учёба'),
    ('other', 'Другое'),
)
RESCHEDULE_LABELS = dict(RESCHEDULE_REASONS)
RESCHEDULE_NEEDS_COMMENT = ('other',)
TOUCH_RESCHEDULED = 'rescheduled'


def reschedule_text(stage, before, after, reason, comment=None, groups=None):
    """Строка ленты о переносе: «Визит перенесён: 25.11 10:00 → 27.11 14:00 · Поменялись планы», комментарий — ниже.
    Собеседованию онлайн время назначают и позже приглашения (reason None): «Собеседование онлайн назначено: 05.12 15:00».
    Обучение в другую группу (groups — прежнее и новое названия): «Обучение перенесено: 07.12, «ОАК 11:00» → 09.12,
    «ОАК 15:00» · Поменялись планы»."""
    timed = stage in (INVITED_OFFICE, ONLINE_INTERVIEW)
    fmt = '%d.%m %H:%M' if timed else '%d.%m'
    if stage == ONLINE_INTERVIEW and not reason:
        text = 'Собеседование онлайн назначено: %s' % (after.strftime(fmt) if after else '—')
    else:
        title = {INVITED_OFFICE: 'Визит перенесён', ONLINE_INTERVIEW: 'Собеседование онлайн перенесено'}.get(stage, 'Обучение перенесено')
        was, now = before.strftime(fmt) if before else '—', after.strftime(fmt) if after else '—'
        if groups:
            was, now = '%s, «%s»' % (was, groups[0] or '—'), '%s, «%s»' % (now, groups[1] or '—')
        text = '%s: %s → %s · %s' % (title, was, now, RESCHEDULE_LABELS.get(reason, reason))
    return text + ('\n' + comment if comment else '')


def day_order(days, today):
    """Порядок дней колонки: с сегодняшнего вперёд, ближний сверху; ниже прошедшие — от вчерашнего назад; карточки без
    даты — последней группой."""
    days = set(days)
    ahead = sorted(day for day in days if day is not None and day >= today)
    past = sorted((day for day in days if day is not None and day < today), reverse=True)
    return ahead + past + ([None] if None in days else [])


# Чем период доски отбирает колонки после «Откликов» — выбор у дат (владелец 07.12.2026: «Переключатель у дат»). По дню
# взятия в работу — как с 26.11.2026 («чтобы день принятия в работу корректно засчитывался»: отклик вчерашний, взятый
# сегодня, — в «сегодня»); по дню отклика — где сейчас кандидаты, откликнувшиеся в эти дни (на 5–6.12 «В работе» по дню
# взятия было пусто: отклики выходных взяли в понедельник). «Контакты» и «Отклики» — всегда по дню поступления.
PERIOD_BY_TAKEN, PERIOD_BY_RECEIVED = 'taken', 'received'
PERIOD_BASES = (PERIOD_BY_TAKEN, PERIOD_BY_RECEIVED)


def period_basis(value):
    """Основа периода доски из запроса: пустое и незнакомое — по дню взятия, как было до переключателя."""
    value = str(value or '').strip().lower()
    return value if value in PERIOD_BASES else PERIOD_BY_TAKEN


POOL_STAGES = (CONTACTS, RESPONSES)
FINAL_STAGES = (REFUSED, DROPPED, HIRED)
# Карточка «в работе» у рекрутера — закреплена и ещё не на обучении: по этим этапам
# считается срок без касаний (ТЗ 7.1) и задачи на сегодня.
ASSIGNED_STAGES = (IN_WORK, INVITED_OFFICE, ONLINE_INTERVIEW, INVITED_TRAINING)
# Кандидат уже стажёр (приглашён на обучение и дальше): его ФИО и дата рождения спрошены переводом и остаются полными.
TRAINEE_STAGES = (INVITED_TRAINING, ON_TRAINING, ON_LINE, HIRED)
# Сколько кандидат может молчать с первой попытки связаться (звонок без ответа, наше сообщение в WhatsApp или отметка
# «Недозвон / не ответил»), прежде чем карточка уйдёт из «В работе» в «Не отвечает звонок/чат» (решение владельца
# 20.11.2026: «с первой попытки»). Срок — 48 часов (схема владельца 04.12.2026: «После 48 часов переходит на не
# ответивших и при какой то активности/ответе обратно возвращается работу»); до этого было 72.
NO_RESPONSE_HOURS = 48


def hours_text(hours):
    """«48 часов», «72 часа», «1 час» — срок словами для подсказок и ленты."""
    hours = int(hours)
    tail, tens = hours % 10, hours % 100
    word = 'час' if tail == 1 and tens != 11 else 'часа' if tail in (2, 3, 4) and tens not in (12, 13, 14) else 'часов'
    return '%d %s' % (hours, word)
# Кандидат с закрытой карточкой (отказ, отсев, «Отработал 7 дней») пишет на номер WhatsApp найма снова: новая карточка
# «повторно» — только если он написал через 72 часа после закрытия и позже (владелец 23.11.2026: «чтобы не было повтора,
# если даже будет — только в том случае, если кандидат обратно напишет через 72 ч»). Раньше — сообщение остаётся в чате
# закрытой карточки. Только WhatsApp: повторный отклик с площадки (hh, OLX) — как прежде.
WA_REPEAT_AFTER_HOURS = 72


def wa_repeat_allowed(closed_at, message_at):
    """Заводить ли по сообщению WhatsApp новую карточку «повторно», если последняя карточка номера закрыта в closed_at."""
    if not closed_at or not message_at:
        return True
    return message_at >= closed_at + timedelta(hours=WA_REPEAT_AFTER_HOURS)
# В пул руководитель возвращает и карточку из «Не отвечает»: её закрепление то же, что «В работе».
RELEASABLE_STAGES = ASSIGNED_STAGES + (NO_RESPONSE,)
# Как взятая карточка возвращается в пул (hiring_assignments.reason): руководитель вручную, «без касаний» по сроку,
# отключение рекрутера. Такая карточка в пуле помечена «вернулась» — почему и от кого (владелец 09.12.2026: вернувшиеся
# при отключении рекрутера карточки приняли за новые отклики со старой датой).
POOL_RETURN_REASONS = ('release', 'auto_timeout', 'recruiter_off')
# Этапы, по которым строится воронка дашборда (ТЗ 8.1, блок 2), в порядке ТЗ; «Отработал 10 дней» — за 7 днями.
FUNNEL_STAGES = (IN_WORK, 'dialed', INVITED_OFFICE, ONLINE_INTERVIEW, INVITED_TRAINING, ON_TRAINING, ON_LINE, HIRED, HIRED_10)
FUNNEL_LABELS = dict(STAGES, dialed='Дозвон (хотя бы один успешный)', **{HIRED_10: HIRED_10_LABEL})
# «Приглашен в офис» и «Собеседование онлайн» — два пути из одной точки (схема 04.12.2026), а не шаги друг за другом: конверсия
# онлайн-собеседования считается от дозвона, как и у офиса, а «Приглашен на обучение» — от прошедших любой из двух путей.
# Строка воронки → этапы, от которых считается её конверсия «от предыдущего» (достиг хотя бы одного); нет в словаре —
# от строки выше.
FUNNEL_PREVIOUS = {ONLINE_INTERVIEW: ('dialed',), INVITED_TRAINING: (INVITED_OFFICE, ONLINE_INTERVIEW)}
# Ключ числа «достиг офиса или собеседования онлайн» в счётчиках воронки рекрутера (queries.stage_counts_for_recruiter).
FUNNEL_INVITED_ANY = 'invited_any'


def funnel_previous_count(stage, previous, counts):
    """Число, от которого считается конверсия строки воронки «от предыдущего»: у «Собеседования онлайн» — дозвон, у
    «Приглашен на обучение» — прошедшие офис или онлайн (counts[FUNNEL_INVITED_ANY]); у остальных — строка выше."""
    bases = FUNNEL_PREVIOUS.get(stage)
    if not bases:
        return previous
    if len(bases) == 1:
        return counts.get(bases[0], 0)
    return counts.get(FUNNEL_INVITED_ANY, 0)

KIND_CONTACT, KIND_RESPONSE = 'contact', 'response'
KIND_LABELS = {KIND_CONTACT: 'Контакт', KIND_RESPONSE: 'Отклик'}


def pool_stage_for(kind):
    return CONTACTS if kind == KIND_CONTACT else RESPONSES


# ─── Подстатусы ───────────────────────────────────────────────────────────────

# «Недозвон / не ответил» — кандидат не ответил ни на звонок, ни на сообщение в WhatsApp (владелец
# 09.11.2026; их число — плитка в «Отчётах»). Исход самого звонка по-прежнему «Недозвон» (CALL_RESULTS).
# «Думает» — кандидат прошёл собеседование, в офисе или онлайн, и ещё не решил, идти ли на обучение (владелец 07.12.2026:
# «Кнопку думает нужно поставить после собеседования, потому что оператор обдумывает решение после собеса»). Ставят после
# записанного итога; решил — его приглашают на обучение или оформляют отказ. Их число — плитка в «Отчётах». До 07.12.2026
# (с 05.12) «Думает» был статусом связи «В работе» — так он остался только у карточек, отмеченных тогда (CONTACT_SUBSTAGES).
THINKING = 'thinking'
THINKING_LABEL = 'Думает'
SUBSTAGES = {
    IN_WORK: (('dial', 'Дозвон'), ('no_answer', 'Недозвон / не ответил'), ('whatsapp', 'Переписка в WhatsApp')),
    INVITED_OFFICE: (('expected', 'Ожидается'), ('came', 'Пришел'), ('no_show', 'Не пришел'), (THINKING, THINKING_LABEL)),
    # Собеседование онлайн: ждёт своего времени (или его назначения), «Проведено» — когда записан итог.
    ONLINE_INTERVIEW: (('expected', 'Ожидается'), ('done', 'Проведено'), (THINKING, THINKING_LABEL)),
    REFUSED: (('ours', 'Наш отказ'), ('candidate', 'Отказ кандидата')),
    DROPPED: (('self', 'Сам'), ('we', 'Мы')),
}
SUBSTAGE_LABELS = {stage: dict(items) for stage, items in SUBSTAGES.items()}
# Собеседование состоялось: в офисе — «Пришел», онлайн — «Проведено» (записан итог). «Думает» ставят только после него, а
# снятая отметка возвращает карточку сюда же — собеседование остаётся состоявшимся.
HELD_SUBSTAGE = {INVITED_OFFICE: 'came', ONLINE_INTERVIEW: 'done'}
THINKING_STAGES = tuple(HELD_SUBSTAGE)
# Связь с кандидатом есть (схема 04.12.2026: «Дозвон / Переписка в ватсапе») — только из этих подстатусов «В работе»
# карточка идёт дальше: в офис или на собеседование онлайн. «Недозвон / не ответил» ждёт ответа кандидата. «Думает» здесь —
# отметка «В работе», поставленная 05–07.12.2026: кандидат тогда ответил, и пригласить его можно, как после дозвона;
# новой такой отметки «В работе» нет.
CONTACT_SUBSTAGES = ('dial', 'whatsapp', THINKING)
# Отметка статуса связи рукой рекрутера (кнопки «Дозвон», «Переписка в WhatsApp», «Недозвон / не ответил» в карточке) —
# системная строка ленты с таким исходом: кандидату звонили или писали мимо портала. «Недозвон» — попытка связаться, с
# неё идут 48 часов до «Не отвечает звонок/чат»; остальные — ответ кандидата (queries.silent_cards). mark_thinking —
# отметка «Думает» «В работе» до 07.12.2026: в ленте и в сроке молчания она остаётся ответом кандидата.
TOUCH_MARK_PREFIX = 'mark_'
TOUCH_MARKS = {'dial': 'mark_dial', 'whatsapp': 'mark_whatsapp', 'no_answer': 'mark_no_answer', THINKING: 'mark_thinking'}
# Отметки, которые значат «кандидат ответил»: с них срок молчания считается заново.
ANSWER_MARKS = tuple(TOUCH_MARKS[code] for code in CONTACT_SUBSTAGES)
# Отметка «Дозвон» — дозвонились мимо линии: в «Дозвоне» дашборда и «Моей воронки» она считается, как звонок с разговором
# (жалоба рекрутера 11.12.2026: дозвонилась до вчерашнего недозвона, отметила «Дозвон» — «в отчёте кол-во не меняется»).
DIALED_MARK = TOUCH_MARKS['dial']
# Подстатус «В работе», который ставит отметка статуса связи: mark_dial → dial, mark_no_answer → no_answer.
MARK_SUBSTAGES = {mark: code for code, mark in TOUCH_MARKS.items()}


def call_substage(current, talked):
    """Подстатус «В работе» после звонка: не дозвонились — «Недозвон / не ответил» (дальше, как у всех, срок молчания);
    дозвонились — «Дозвон». «Думает», отмеченный «В работе» до 07.12.2026, остаётся: кандидат ответил, но решение за ним,
    и снимает отметку рекрутер — приглашением, отказом или другим статусом."""
    if not talked:
        return 'no_answer'
    return THINKING if current == THINKING else 'dial'


def our_message_substage(current):
    """Подстатус «В работе» после нашего сообщения в WhatsApp — «Переписка в WhatsApp». Наше сообщение не ответ
    кандидата: «Недозвон / не ответил» снимает только его ответ, а «Думает» (отметка до 07.12.2026) — его решение."""
    return current if current in ('no_answer', THINKING) else 'whatsapp'


def substage_label(stage, code):
    """Подпись подстатуса этапа для выгрузок; «Думает», оставшийся «В работе» с 05–07.12.2026, — той же подписью."""
    return SUBSTAGE_LABELS.get(stage, {}).get(code) or (THINKING_LABEL if code == THINKING else code)


def thinking_problem(card):
    """Почему «Думает» ставить рано — текстом человеку; можно — None. Только после собеседования: в офисе — после
    «Пришел», онлайн — когда оно проведено, — и после записанного итога."""
    stage = card.get('stage')
    held = HELD_SUBSTAGE.get(stage)
    if not held:
        return '«Думает» отмечают после собеседования — в офисе или онлайн'
    if card.get('substage') not in (held, THINKING):
        return 'Сначала отметьте «Пришел»' if stage == INVITED_OFFICE else 'Сначала запишите итог собеседования онлайн'
    if not str(card.get('interview_result') or '').strip():
        return 'Сначала запишите итог собеседования'
    return None
# Собеседование — в офисе и онлайн — события ленты: кандидат пришёл, итог записан, не пришёл; «Думает» после него
# отмечен или снят.
TOUCH_CAME, TOUCH_CAME_UNDONE, TOUCH_NO_SHOW, TOUCH_RESULT = 'came', 'came_undone', 'no_show', 'interview_result'
TOUCH_THINKING, TOUCH_THINKING_UNDONE = 'thinking', 'thinking_undone'
# Системная строка ленты о стажёрской учётке карточки: создана, вход закрыт или открыт снова, переведена в операторскую.
TOUCH_ACCOUNT = 'account'
INTERVIEW_OFFICE, INTERVIEW_ONLINE = 'office', 'online'
INTERVIEW_LABELS = {INTERVIEW_OFFICE: 'Собеседование в офисе', INTERVIEW_ONLINE: 'Собеседование онлайн'}
INTERVIEW_RESULT_MAX = 4000


def interview_moment(planned_at, now):
    """Когда прошло собеседование (в офисе или онлайн), если его отметили сейчас: в назначенное время, если оно уже
    наступило, — отметку часто ставят позже самой встречи, а отчёт за день считает встречи этого дня; раньше
    назначенного или без него — сейчас."""
    if isinstance(planned_at, datetime) and planned_at <= now:
        return planned_at
    return now


def substage_allowed(stage, substage):
    if substage is None:
        return stage not in (REFUSED, DROPPED)
    return substage in SUBSTAGE_LABELS.get(stage, {})


# После стольких недозвонов подряд рекрутеру предлагается «Отказ» с причиной
# «Не выходит на связь» (ТЗ 4.2, предложение). Только предложение — решает человек.
NO_ANSWER_SUGGEST_AFTER = 3
# Без касаний столько дней — карточка сама возвращается в пул (ТЗ 7.1: «1 месяц»).
IDLE_RETURN_DAYS = 30
# «Отработал 7 дней» = семь отработанных смен на линии (ТЗ 7.2) — засчитывается рекрутеру.
SHIFTS_TO_HIRE = 7
# «Отработал 10 дней» = десять смен — засчитывается тренеру группы (SZOV-10). 8–9 смен: рекрутеру 7 засчитаны, тренеру
# 10 — нет.
SHIFTS_FOR_TRAINER = 10
# Смена считается из статусов работы сотрудника (daily_hours.work_time), а не руками (владелец
# 30.10.2026): день, где по статусам отработано не меньше часа, — выход на линию. Обе категории ставит
# сама система, без подтверждения в карточке (23.11.2026: «проверку смен надо сделать автоматической»).
SHIFT_MIN_HOURS = 1.0


def shift_credits(stage, hired10_at, shifts):
    """Какие категории засчитать по числу смен — одним решением для обеих (SZOV-10): «Отработал 7 дней» — карточке на
    линии с семью сменами и больше, «Отработал 10 дней» — с десятью и больше, если ещё не засчитано. Десять смен за один
    пересчёт дают обе сразу; недобор до десяти ничего не отклоняет — засчитываются 7. Раз засчитанное не снимается,
    даже если статусы потом пересчитали в меньшее число."""
    shifts = int(shifts or 0)
    credits = []
    if stage == ON_LINE and shifts >= SHIFTS_TO_HIRE:
        credits.append(HIRED)
    if stage in (ON_LINE, HIRED) and not hired10_at and shifts >= SHIFTS_FOR_TRAINER:
        credits.append(HIRED_10)
    return credits

# ─── Группы на обучение ───────────────────────────────────────────────────────
# Вместимость группы задаёт тренер (владелец 18.11.2026): рекрутер, приглашая на обучение, видит, сколько
# ещё кандидатов войдёт в каждую группу, а в полную пригласить нельзя. Место занимает кандидат, которого
# пригласили в группу и который не отпал: приглашён, вышел на обучение, на линию, отработал 7 дней.
# Отказ до обучения и отсев место освобождают.
SEAT_STAGES = (INVITED_TRAINING, ON_TRAINING, ON_LINE, HIRED)
GROUP_CAPACITY_MAX = 500
# Этапы, на которых тренер карточку своей группы не видит: до приглашения на обучение она — работа рекрутера.
# Повторная активация и возврат в пул оставляют у карточки старую группу, а в пуле — телефон (разбор 18.11.2026).
TRAINER_HIDDEN_STAGES = POOL_STAGES + (IN_WORK, INVITED_OFFICE, ONLINE_INTERVIEW, NO_RESPONSE)


def parse_capacity(value):
    """Вместимость из формы: целое от 1 до GROUP_CAPACITY_MAX, иначе None."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, float):
        if not value.is_integer():
            return None
        value = int(value)
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if 1 <= number <= GROUP_CAPACITY_MAX else None


def seats_free(capacity, taken):
    """Сколько ещё кандидатов войдёт в группу. None — вместимость не задана (группы до 18.11.2026)."""
    if capacity is None:
        return None
    return max(0, int(capacity) - int(taken or 0))

# ─── Касания ──────────────────────────────────────────────────────────────────

TOUCH_CALL, TOUCH_WHATSAPP, TOUCH_COMMENT, TOUCH_REPEAT, TOUCH_SYSTEM = (
    'call', 'whatsapp', 'comment', 'repeat_response', 'system')
TOUCH_KINDS = (TOUCH_CALL, TOUCH_WHATSAPP, TOUCH_COMMENT, TOUCH_REPEAT, TOUCH_SYSTEM)
# Касания, которые делает сам рекрутер: по ним считается срок без касаний (ТЗ 7.1). Повторный отклик приходит сам,
# системные записи — тем более. Дальше «В работе» карточку пускает не касание, а статус связи — «Дозвон» или «Переписка
# в WhatsApp» (CONTACT_SUBSTAGES, схема 04.12.2026); наше сообщение с номера WhatsApp найма портал видит сам и считает
# перепиской, пока рекрутер не отметил «Недозвон / не ответил» (владелец 09.11.2026, service.move → queries.wa_our_message).
HUMAN_TOUCHES = (TOUCH_CALL, TOUCH_WHATSAPP, TOUCH_COMMENT)
CALL_RESULTS = (('dial', 'Дозвон'), ('no_answer', 'Недозвон'))
CALL_RESULT_CODES = tuple(code for code, _ in CALL_RESULTS)
TOUCH_LABELS = {TOUCH_CALL: 'Звонок', TOUCH_WHATSAPP: 'WhatsApp', TOUCH_COMMENT: 'Комментарий',
                TOUCH_REPEAT: 'Повторный отклик', TOUCH_SYSTEM: 'Система'}

# ─── Переходы (ТЗ 4.2) ────────────────────────────────────────────────────────
#
# who — кто вправе: owner (закреплённый рекрутер), recruiter (любой рекрутер — только
# «Взять в работу»), lead (руководитель рекрутинга / HR), trainer (тренер группы карточки),
# dept_head (руководитель отдела, куда был найм).
# needs — что обязано прийти с переходом: office (дата визита), group (группа на обучение),
# refusal (инициатор и причина), drop (инициатор, причина, день), line (дата выхода).
# contact — связь с кандидатом установлена: подстатус «Дозвон» или «Переписка в WhatsApp» (CONTACT_SUBSTAGES);
# operator — у кандидата уже есть аккаунт сотрудника (карточка: has_operator, его выясняет service.move);
# result — записан итог собеседования, в офисе или онлайн (карточка: interview_result).
# «Вышел на линию» → «Отработал 7 дней» здесь нет: его делает сама система на седьмой смене из статусов
# (shift_credits, HiringService._credit_shifts), руками не переводят (23.11.2026).
# «Вышел на линию» — только с операторским аккаунтом (владелец 17.12.2026: «Как они могут выйти на линию если операторского
# аккаунта ещё нет… Вышел на линию нужно поменять на сдал аттестацию»). Тренер отмечает аттестацию, аккаунт оформляет СВ в
# «Учёте сотрудников», и карточка выходит на линию сама (HiringService.trainee_settled). Руками — лишь когда аккаунт человеку
# завели мимо окна стажёров.
#
# Цепочка — схема владельца 04.12.2026: из «В работе» после дозвона или переписки — в офис или на собеседование онлайн; на
# обучение (в группу) — только после «Пришел» и итога либо после итога собеседования онлайн. Прямого пути «В работе» →
# «Приглашен на обучение» в схеме нет. «Отказ» — с каждого этапа до обучения (владелец: «Отказ должен быть доступной
# кнопкой на каждом этапе воронки, поскольку кандидат может не подойти в любой момент»); на обучении и на линии
# карточку закрывает «Отсев» — тот же выход со своим списком причин и днём.

TRANSITIONS = {
    (CONTACTS, IN_WORK): {'who': ('recruiter', 'lead'), 'take': True},
    (RESPONSES, IN_WORK): {'who': ('recruiter', 'lead'), 'take': True},
    (IN_WORK, INVITED_OFFICE): {'who': ('owner', 'lead'), 'contact': True, 'needs': ('office',)},
    # Время собеседования онлайн можно указать сразу или позже — обязательным оно не бывает.
    (IN_WORK, ONLINE_INTERVIEW): {'who': ('owner', 'lead'), 'contact': True},
    # Отказ — без обязательной связи (владелец 24.11.2026: «убрать надобность обязательного обращения в ватсап или по
    # звонку перед отказом (причины и т.д. обязательны)»; HR-6: кандидат отказался или не подошёл по звонку не с линии, а
    # статус меняли только после сообщения в WhatsApp). Инициатор и причина по-прежнему обязательны.
    (IN_WORK, REFUSED): {'who': ('owner', 'lead'), 'needs': ('refusal',)},
    # Пришёл и думает (владелец 07.12.2026) — тоже после собеседования: решил — приглашают на обучение.
    (INVITED_OFFICE, INVITED_TRAINING): {'who': ('owner', 'lead'), 'substage_in': ('came', THINKING), 'result': True,
                                         'needs': ('trainee', 'group')},
    (INVITED_OFFICE, REFUSED): {'who': ('owner', 'lead'), 'needs': ('refusal',)},
    # «Не пришел» — в «Не отвечает звонок/чат» до активности кандидата (схема 04.12.2026: «Переходит в последнюю колонку
    # не ответивших до момента активности (с подтверждением)»; подтверждение спрашивает интерфейс). Пришедшего (и
    # думающего после собеседования) туда не отправить: собеседование уже состоялось.
    (INVITED_OFFICE, NO_RESPONSE): {'who': ('owner', 'lead'), 'substage_not': ('came', THINKING)},
    (ONLINE_INTERVIEW, INVITED_TRAINING): {'who': ('owner', 'lead'), 'result': True, 'needs': ('trainee', 'group')},
    (ONLINE_INTERVIEW, REFUSED): {'who': ('owner', 'lead'), 'needs': ('refusal',)},
    (INVITED_TRAINING, ON_TRAINING): {'who': ('trainer', 'owner', 'lead')},
    (INVITED_TRAINING, REFUSED): {'who': ('owner', 'lead'), 'needs': ('refusal',)},
    (ON_TRAINING, ON_LINE): {'who': ('trainer', 'owner', 'lead'), 'operator': True, 'needs': ('line',)},
    (ON_TRAINING, DROPPED): {'who': ('trainer', 'owner', 'lead'), 'needs': ('drop',)},
    (ON_LINE, DROPPED): {'who': ('dept_head', 'owner', 'lead'), 'needs': ('drop',)},
    (REFUSED, IN_WORK): {'who': ('lead',), 'reactivate': True},
    (DROPPED, IN_WORK): {'who': ('lead',), 'reactivate': True},
    # Из «Не отвечает звонок/чат» уходят сами (ответ кандидата) или руками закреплённого рекрутера: снова в работу —
    # срок молчания считается заново, — или в «Отказ». Туда карточку переводит сторож (HiringService.archive_silent) и
    # рекрутер кнопкой «Не пришел» из «Приглашен в офис».
    (NO_RESPONSE, IN_WORK): {'who': ('owner', 'lead')},
    (NO_RESPONSE, REFUSED): {'who': ('owner', 'lead'), 'needs': ('refusal',)},
}

# Подсказки интерфейсу: какие переходы вообще есть из этапа (в порядке колонок).
TARGETS_FROM = {}
for (_src, _dst) in TRANSITIONS:
    TARGETS_FROM.setdefault(_src, []).append(_dst)
for _src in TARGETS_FROM:
    TARGETS_FROM[_src].sort(key=STAGE_ORDER.get)


class TransitionError(ValueError):
    """Переход невозможен. code — короткий код для ответа ручки, message — человеку."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def actor_kinds(ctx_caps, card, ctx_user_id, trainer_group_ids=()):
    """Кем выступает человек по отношению к карточке.

    ctx_caps — словарь access.capabilities(ctx); card — словарь карточки с recruiter_id,
    group_id и department_id (отдел вакансии); trainer_group_ids — группы, где человек тренер.
    """
    kinds = set()
    if ctx_caps.get('lead'):
        kinds.add('lead')
    if ctx_caps.get('recruiter') or ctx_caps.get('lead'):
        kinds.add('recruiter')
    # Владелец — только действующий рекрутер или руководитель: снятая выдача снимает и права на свои карточки.
    if (kinds & {'recruiter', 'lead'}) and card.get('recruiter_id') and int(card['recruiter_id']) == int(ctx_user_id):
        kinds.add('owner')
    if card.get('group_id') and int(card['group_id']) in {int(g) for g in trainer_group_ids}:
        kinds.add('trainer')
    headed = {int(x) for x in (ctx_caps.get('headed_ids') or ())}
    if card.get('department_id') and int(card['department_id']) in headed:
        kinds.add('dept_head')
    if ctx_caps.get('super_admin'):
        kinds.add('dept_head')
    return kinds


def check_transition(card, target, kinds, *, payload, today=None):
    """Проверить переход карточки в target. Возвращает описание перехода или бросает
    TransitionError. payload — что пришло с переходом (office_visit_at, group_id, refusal…); today — день, на который
    считается возраст стажёра (по умолчанию сегодня в Алматы)."""
    source = card.get('stage')
    rule = TRANSITIONS.get((source, target))
    if rule is None:
        raise TransitionError('HIRING_BAD_TRANSITION', 'Из «%s» в «%s» карточка не переходит' % (
            STAGE_LABELS.get(source, source), STAGE_LABELS.get(target, target)))
    if not kinds.intersection(rule['who']):
        raise TransitionError('HIRING_FORBIDDEN', _who_message(rule['who']))
    if rule.get('take') and card.get('recruiter_id'):
        raise TransitionError('HIRING_ALREADY_TAKEN', 'Уже в работе')
    if rule.get('operator') and not card.get('has_operator'):
        raise TransitionError('HIRING_NO_OPERATOR', 'Операторского аккаунта ещё нет: его оформит супервайзер, и «Вышел на линию» '
                                                    'отметится само. Сейчас отметьте «Сдал аттестацию»')
    if rule.get('contact') and card.get('substage') not in CONTACT_SUBSTAGES:
        raise TransitionError('HIRING_NO_CONTACT', 'Сначала отметьте связь с кандидатом: «Дозвон» или «Переписка в WhatsApp»')
    if rule.get('substage_in') and card.get('substage') not in rule['substage_in']:
        raise TransitionError('HIRING_NOT_CAME', 'Переход только при отметке «Пришел»; не пришёл — нажмите «Не пришел» или оформите отказ')
    if rule.get('substage_not') and card.get('substage') in rule['substage_not']:
        raise TransitionError('HIRING_ALREADY_CAME', 'Кандидат уже пришёл на собеседование — запишите итог, пригласите на '
                                                     'обучение или оформите отказ')
    if rule.get('result') and not str(card.get('interview_result') or '').strip():
        raise TransitionError('HIRING_NEED_RESULT', 'Сначала запишите итог %s' % (
            'собеседования онлайн' if source == ONLINE_INTERVIEW else 'собеседования'))
    for need in rule.get('needs', ()):
        _check_need(need, payload, today)
    return rule


_WHO_LABELS = {
    'owner': 'закреплённый рекрутер', 'recruiter': 'рекрутер', 'lead': 'руководитель рекрутинга',
    'trainer': 'тренер группы', 'dept_head': 'руководитель отдела, куда был найм',
}


def _who_message(who):
    return 'Этот переход делает ' + ' или '.join(_WHO_LABELS[w] for w in who)


def _check_need(need, payload, today=None):
    payload = payload or {}
    if need == 'office' and not payload.get('office_visit_at'):
        raise TransitionError('HIRING_NEED_OFFICE_DATE', 'Укажите дату и время собеседования в офисе')
    if need == 'trainee':
        trainee_fields(payload, today or now_almaty().date())
    if need == 'group' and not payload.get('group_id'):
        raise TransitionError('HIRING_NEED_GROUP', 'Укажите группу на обучение')
    if need == 'refusal':
        if payload.get('initiator') not in SUBSTAGE_LABELS[REFUSED]:
            raise TransitionError('HIRING_NEED_INITIATOR', 'Укажите, чей это отказ: наш или кандидата')
        if not payload.get('reason_id'):
            raise TransitionError('HIRING_NEED_REASON', 'Укажите причину отказа')
    if need == 'drop':
        if payload.get('initiator') not in SUBSTAGE_LABELS[DROPPED]:
            raise TransitionError('HIRING_NEED_INITIATOR', 'Укажите инициатора отсева: сам или мы')
        if not payload.get('reason_id'):
            raise TransitionError('HIRING_NEED_REASON', 'Укажите причину отсева')
        if not _positive_int(payload.get('day')):
            raise TransitionError('HIRING_NEED_DAY', 'Укажите день отсева — номер дня обучения или день на линии')
    if need == 'line' and not payload.get('line_started_at'):
        raise TransitionError('HIRING_NEED_LINE_DATE', 'Укажите дату выхода на линию')


def _positive_int(value):
    try:
        return int(value) > 0
    except (TypeError, ValueError):
        return False


# ─── Журнал группы: дни обучения и присутствие ────────────────────────────────
# Владелец 04.12.2026: «тренер своей группе отмечает дни обучения (каждой группе) и когда эти стажеры приходят он
# должен у себя отмечать присутсвие». Старт группы — всегда день обучения, остальные дни тренер добавляет сам. Отметка
# дня у стажёра: «Был», «Не был» или пусто; ставят её тренер группы и руководитель — за сегодня и прошедшие дни.
# Отметка ничего никому не рассылает и не пишет в ленту карточки: случайное нажатие исправляется вторым без следов.
GROUP_DAYS_MAX = 60
# Не дальше стольких дней от старта: опечатка в месяце или годе не уводит журнал на год вперёд.
GROUP_DAYS_SPAN = 120


# Перевод стажёра в другую группу из журнала (владелец 07.12.2026: «в самих группах добавить возможность удобно переводить
# стажеров между группами если вдруг они решили поменять группу»; «перевести его со всеми отметками»): тех, кто приглашён
# на обучение или уже учится. Отметки журнала едут вместе с ним — в журнал новой группы.
TRANSFER_STAGES = (INVITED_TRAINING, ON_TRAINING)
TOUCH_GROUP_MOVED = 'group_moved'
# ФИО стажёра поменяли отдельно от правки карточки — и тренер его группы (владелец 07.12.2026): строка ленты.
TOUCH_RENAMED = 'renamed'


# Вакансия стажёра (владелец 17.12.2026: «бывают моменты когда стажер пришел по вакансии тех поддержки но ушел в отдел
# продаж, тренеру нужно добавить возможность поменять вакансию на отдел в который стажер устроился»): её меняют тому, кто
# приглашён на обучение, учится или вышел на линию. Отдел учётки идёт за отделом вакансии (accounts.move_department).
# После «Отработал 7 дней» — нет: найм закрыт в план своей вакансии. По строке ленты с этим исходом видно, что вакансию
# выбрали осознанно, а не она осталась от отклика (employees/trainees.py).
VACANCY_STAGES = (INVITED_TRAINING, ON_TRAINING, ON_LINE)
TOUCH_VACANCY = 'vacancy_changed'


def vacancy_changed_text(before, after, department=None):
    """Строка ленты о смене вакансии: «Вакансия: «Оператор тех. поддержки» → «Отдел активации клиентов», отдел — «Отдел
    продаж»»."""
    text = 'Вакансия: %s → «%s»' % ('«%s»' % before if before else 'не указана', after)
    return text + (', отдел — «%s»' % department if department else '')


def group_moved_text(before, after, marks=0):
    """Строка ленты о переводе: «Переведён в группу «ОАК 15:00» из «ОАК 11:00» — с отметками журнала: 2»."""
    text = 'Переведён в группу «%s»' % (after or '—')
    if before:
        text += ' из «%s»' % before
    return text + (' — с отметками журнала: %d' % marks if marks else '')


# Поиск стажёра в журнале группы (владелец 07.12.2026: «добавить возможность Поиска в плашке отметок по номеру телефона, по
# фио и т.д»; «если стажера поиск нашел в другой группе то будет кнопка перевести его в эту») — то же правило, что у поиска
# на экране (hiringMeta.journalRowMatches): ФИО — слова в любом порядке, «е» и «ё» одинаковы; телефон и WhatsApp — от трёх
# цифр, с «8» или «+7» впереди и без; № кандидата — точно. По другим группам сервер ищет от двух знаков (номер кандидата —
# и одной цифрой) и отдаёт не больше JOURNAL_SEARCH_LIMIT человек.
JOURNAL_PHONE_MIN_DIGITS = 3
JOURNAL_SEARCH_MIN_CHARS = 2
JOURNAL_SEARCH_LIMIT = 20
_NUMBER_QUERY = re.compile(r'^[0-9\s()+\-№]+$')


def journal_search_ready(query):
    """Искать ли по другим группам: от двух знаков, а номер кандидата — и одной цифрой (совпадение точное)."""
    text = ' '.join(str(query or '').split())
    return len(text) >= JOURNAL_SEARCH_MIN_CHARS or text.isdigit()


def search_text(value):
    """Строка для сравнения: нижний регистр, «ё» → «е», пробелы схлопнуты."""
    return ' '.join(str(value or '').lower().replace('ё', 'е').split())


def trainee_matches(card, query):
    """Подходит ли стажёр под запрос поиска журнала (правило — в комментарии выше)."""
    text = search_text(query)
    if not text:
        return True
    name = search_text(card.get('full_name'))
    if all(word in name for word in text.split(' ')):
        return True
    if not _NUMBER_QUERY.match(text):
        return False
    digits = re.sub(r'[^0-9]', '', text)
    if not digits:
        return False
    if str(card.get('candidate_no') if card.get('candidate_no') is not None else '') == digits:
        return True
    if len(digits) < JOURNAL_PHONE_MIN_DIGITS:
        return False
    # «8 705…» — тот же номер, что «+7 705…»: восьмёрка впереди — выход на межгород, в записи номера её нет.
    local = digits[1:] if len(digits) > 1 and digits[0] == '8' else digits
    for phone in (card.get('phone'), card.get('whatsapp')):
        own = re.sub(r'[^0-9]', '', str(phone or ''))
        if own and (digits in own or local in own):
            return True
    return False


def day_open_for(day, start_date, has_mark):
    """Можно ли поставить или поменять отметку стажёра в этот день журнала. День раньше старта группы есть в журнале
    только из-за чьих-то отметок (стажёра перевели из другой группы, старт сдвинули позже) — в нём меняют лишь уже стоящие
    отметки, новых не ставят: остальные стажёры группы тогда ещё не учились."""
    return bool(has_mark) or start_date is None or day >= start_date


def group_days(start_date, stored, marked=()):
    """Дни обучения группы по порядку: старт, добавленные тренером дни после него и дни, где уже стоят отметки
    (старт перенесли позже — отмеченное не пропадает из журнала)."""
    return sorted({start_date} | {day for day in stored if day > start_date} | set(marked))


def group_day_problem(day, start_date, days):
    """Почему день нельзя добавить в дни обучения группы — текстом человеку; можно — None."""
    if day is None:
        return 'Укажите день обучения'
    if day in days:
        return 'Этот день уже есть в днях обучения'
    if day < start_date:
        return 'День раньше старта группы — сначала смените дату старта'
    if (day - start_date).days > GROUP_DAYS_SPAN:
        return 'День слишком далеко от старта группы — проверьте дату'
    if len(days) >= GROUP_DAYS_MAX:
        return 'В группе уже %d дней обучения — больше не добавить' % GROUP_DAYS_MAX
    return None


# ─── Аттестация стажёра ───────────────────────────────────────────────────────
# Владелец 10.12.2026, к отчёту по источникам (пункты «завершили обучение» и «прошли обучение и аттестацию»): «Надо добавить
# возможность отметить сдал не сдал (с возможностью в дальнейшем поменять)». Отметку ставят в журнале группы её тренер и
# руководитель рекрутинга — стажёру, который вышел на обучение (и дальше: на линии, «Отработал 7 дней», в отсеве — отсев
# бывает только с обучения или с линии). Нажатие на выбранную отметку её снимает, как у «Был / Не был»; каждая смена —
# строка в ленте карточки: кто и когда поменял. Карточку отметка никуда не переводит. С 17.12.2026 «Сдал аттестацию» — и
# кнопка самой карточки на месте прежнего «Вышел на линию»: ею тренер заканчивает обучение, а сдавших СВ видит первыми в
# окне «Добавить оператора» (employees/trainees.py).
ATTESTATION_PASSED, ATTESTATION_FAILED = 'passed', 'failed'
ATTESTATION_RESULTS = ((ATTESTATION_PASSED, 'Сдал'), (ATTESTATION_FAILED, 'Не сдал'))
ATTESTATION_LABELS = dict(ATTESTATION_RESULTS)
ATTESTATION_STAGES = (ON_TRAINING, ON_LINE, HIRED, DROPPED)
TOUCH_ATTESTATION = 'attestation'


def attestation_text(before, after):
    """Строка ленты о смене отметки: «Аттестация: сдал», «Аттестация: не сдал (было: сдал)», «Отметка аттестации снята
    (было: не сдал)»."""
    was = ' (было: %s)' % ATTESTATION_LABELS[before].lower() if before in ATTESTATION_LABELS else ''
    if after in ATTESTATION_LABELS:
        return 'Аттестация: %s%s' % (ATTESTATION_LABELS[after].lower(), was)
    return 'Отметка аттестации снята' + was


# ─── Стажёр: ФИО и дата рождения при переводе на обучение ─────────────────────
# Владелец 04.12.2026: «в момент перевода карточки сразу указать ФИО стажера и дату рождения только после чего выбирается
# группа». Имя из отклика бывает ником («Асель», «Алия hh») — на обучение идёт человек с фамилией и именем. Дата рождения
# с 07.12.2026 необязательна (владелец: «Указание день рождения при переводе на обучение нужно убрать или сделать не
# обязательной»): вписанная отличает однофамильцев и проверяется, как раньше; не вписали — перевод идёт без неё. Возраст —
# защита от опечатки в годе, а не правило найма.
TRAINEE_AGE_MIN, TRAINEE_AGE_MAX = 14, 80
TRAINEE_NAME_MAX = 200


def trainee_name(value):
    """ФИО стажёра: пробелы схлопнуты; нужны хотя бы фамилия и имя — два слова с буквами. Не годится — ''."""
    name = ' '.join(str(value or '').split())[:TRAINEE_NAME_MAX]
    words = [word for word in name.split(' ') if re.search(r'[^\W\d_]', word)]
    return name if len(words) >= 2 else ''


def parse_birth_date(value):
    """Дата рождения из 'ГГГГ-ММ-ДД' (или date/datetime); пусто или не дата — None."""
    if isinstance(value, datetime):
        return value.date()
    if hasattr(value, 'year') and hasattr(value, 'month') and hasattr(value, 'day'):
        return value
    try:
        return datetime.strptime(str(value or '').strip()[:10], '%Y-%m-%d').date()
    except ValueError:
        return None


def age_on(birth_date, day):
    """Полных лет на день."""
    return day.year - birth_date.year - ((day.month, day.day) < (birth_date.month, birth_date.day))


def birth_date_problem(birth_date, today):
    """Почему дата рождения не годится — текстом человеку; годится — None."""
    if birth_date is None:
        return 'Укажите дату рождения стажёра'
    if not TRAINEE_AGE_MIN <= age_on(birth_date, today) <= TRAINEE_AGE_MAX:
        return 'Проверьте дату рождения: стажёру должно быть от %d до %d лет' % (TRAINEE_AGE_MIN, TRAINEE_AGE_MAX)
    return None


def trainee_fields(payload, today):
    """(ФИО, дата рождения) стажёра из тела перехода на обучение — проверенные; иначе TransitionError. Дата рождения
    необязательна: пусто — None; вписанная, но не дата или вне возраста — отказ."""
    payload = payload or {}
    name = trainee_name(payload.get('full_name'))
    if not name:
        raise TransitionError('HIRING_NEED_TRAINEE_NAME', 'Укажите ФИО стажёра: фамилию и имя')
    raw = payload.get('birth_date')
    if raw is None or not str(raw).strip():
        return name, None
    birth_date = parse_birth_date(raw)
    if birth_date is None:
        raise TransitionError('HIRING_BAD_BIRTH_DATE', 'Не разобрать дату рождения')
    problem = birth_date_problem(birth_date, today)
    if problem:
        raise TransitionError('HIRING_BAD_BIRTH_DATE', problem)
    return name, birth_date


def drop_stage_for(source_stage):
    """Этап отсева: на обучении или на линии (ТЗ 6.3)."""
    return 'line' if source_stage == ON_LINE else 'training'


DROP_STAGE_LABELS = {'training': 'Обучение', 'line': 'Линия'}

# ─── Справочники из ТЗ ────────────────────────────────────────────────────────

REASON_REFUSAL_OURS, REASON_REFUSAL_CANDIDATE = 'refusal_ours', 'refusal_candidate'
REASON_DROP_SELF, REASON_DROP_WE = 'drop_self', 'drop_we'
# «Не подходит» в «Базе hh» (задача IC-5; владелец 02.12.2026: «Сделай настройки») — тот же справочник, свой список:
# руководитель переименовывает, добавляет и выключает причины, по ним учится бот (hiring/hh_base.py). У причины этого
# вида есть постоянный код — оценки хранят его, поэтому переименование не ломает статистику.
REASON_HH_BASE = 'hh_base'
REASON_KINDS = (REASON_REFUSAL_OURS, REASON_REFUSAL_CANDIDATE, REASON_DROP_SELF, REASON_DROP_WE, REASON_HH_BASE)
REASON_KIND_LABELS = {
    REASON_REFUSAL_OURS: 'Наш отказ', REASON_REFUSAL_CANDIDATE: 'Отказ кандидата',
    REASON_DROP_SELF: 'Отсев «сам»', REASON_DROP_WE: 'Отсев «мы»',
    REASON_HH_BASE: 'База hh: «Не подходит»',
}
# Инициатор перехода → вид причины.
REASON_KIND_FOR = {
    (REFUSED, 'ours'): REASON_REFUSAL_OURS, (REFUSED, 'candidate'): REASON_REFUSAL_CANDIDATE,
    (DROPPED, 'self'): REASON_DROP_SELF, (DROPPED, 'we'): REASON_DROP_WE,
}

OTHER = 'Другое'
SEED_REASONS = {
    REASON_REFUSAL_OURS: (
        'Не подходит по возрасту',
        'Недостаточный водительский стаж / нет прав нужной категории',
        'Нет необходимых документов',
        'Не прошел проверку (штрафы, лишение прав и т. п.)',
        'Не прошел собеседование в офисе',
        'Языковой барьер',
        'Некорректное поведение',
        'Нет потребности по вакансии / в городе',
        'Уже работает у нас / дубль',
        OTHER,
    ),
    REASON_REFUSAL_CANDIDATE: (
        'Не устроил доход',
        'Не устроили условия: комиссия, аренда авто, график',
        'Далеко добираться / другой город',
        'Нашел другую работу',
        'Передумал / неактуально',
        'Не пришел в офис',
        'Не пришел на обучение',
        'Не выходит на связь',
        OTHER,
    ),
    REASON_DROP_SELF: (
        'Не устроил доход / условия',
        'Не понравилась работа',
        'Нашел другую работу',
        'Личные обстоятельства',
        'Пропал без объяснения',
        OTHER,
    ),
    REASON_DROP_WE: (
        'Пропуски обучения',
        'Не сдал аттестацию',
        'Низкое качество работы на линии',
        'Нарушение правил и дисциплины',
        OTHER,
    ),
}
# Причины, которые интерфейс подставляет сам (ТЗ 4.2): не пришёл в офис / на обучение,
# три недозвона подряд.
# Отказ после состоявшегося собеседования: по этой причине восстановлены собеседования до 04.12.2026
# (schema._backfill_interviews) — с неё кандидат в офисе был.
REASON_FAILED_INTERVIEW = 'Не прошел собеседование в офисе'
REASON_NO_SHOW_OFFICE = 'Не пришел в офис'
REASON_NO_SHOW_TRAINING = 'Не пришел на обучение'
REASON_NO_CONTACT = 'Не выходит на связь'

SOURCE_CONTACTS, SOURCE_RESPONSES = 'contacts', 'responses'
# (code, name, kind, platform) — platform: откуда приходит само (hh, olx, webhook, whatsapp) или None.
SEED_SOURCES = (
    ('hh', 'HeadHunter', SOURCE_RESPONSES, 'hh'),
    ('kaspi', 'Kaspi', SOURCE_RESPONSES, 'webhook'),
    ('olx', 'OLX', SOURCE_RESPONSES, 'olx'),
    ('target', 'Таргет', SOURCE_RESPONSES, 'webhook'),
    ('manual', 'Вручную', SOURCE_RESPONSES, None),
    ('referral', 'Приведи друга', SOURCE_RESPONSES, None),
    ('base_ex_drivers', 'База бывших водителей', SOURCE_CONTACTS, None),
    ('base_bought', 'Купленная база', SOURCE_CONTACTS, None),
    ('base_partners', 'База партнеров', SOURCE_CONTACTS, None),
)
# Появились после выкладки раздела — доливаются в заполненный справочник по коду (schema._seed).
# WhatsApp — номер найма, куда ведёт таргет (владелец 06.11.2026, hiring/whatsapp.py).
LATE_SOURCES = (
    ('whatsapp', 'WhatsApp', SOURCE_RESPONSES, 'whatsapp'),
    # Поиск по базе резюме hh.kz (владелец 25.11.2026: «с источником База HeadHunter»): кандидат, которого рекрутер взял
    # из базы и открыл ему контакты на hh, — контакт, а не отклик. Приходит сам (мост), файлом его не загрузить.
    ('hh_base', 'База HeadHunter', SOURCE_CONTACTS, 'hh'),
    # Анкета по QR из рекламного ролика (задача IC-373, владелец 10.12.2026): страница icorehub.kz/job, приходит сама —
    # hiring/apply.py. Источник выключен — страница говорит, что приём закрыт.
    ('qr_form', 'QR-анкета', SOURCE_RESPONSES, 'form'),
)
# Цвет источника, долитого после выкладки, — при первом заведении (дальше его меняет руководитель).
LATE_SOURCE_COLORS = {'hh_base': 'orange', 'qr_form': 'violet'}
SOURCE_HH_BASE = 'hh_base'
SOURCE_QR_FORM = 'qr_form'

# Цвет источника (владелец 20.11.2026: «понятие Канал надо убрать и всё запихать в источник… добавить возможность
# выбрать цвет прямо в источниках»). Каналы — бывшие метки откликов с цветом (09.11.2026) — слиты с источниками
# (schema._merge_channels_into_sources): то, откуда кандидат пришёл, теперь одно поле карточки. Цвет — из палитры, как
# у списков «Напоминаний», коды те же, что SOURCE_COLORS в hiringMeta.js; источник без цвета — серый. Стартовые цвета —
# словами владельца о каналах 09.11.2026: Таргет — синий, hh — красный, Каспи — розовый.
SOURCE_COLORS = ('red', 'orange', 'yellow', 'green', 'teal', 'blue', 'violet', 'pink', 'gray')
SEED_SOURCE_COLORS = {'target': 'blue', 'hh': 'red', 'kaspi': 'pink'}
SOURCE_NAME_MAX = 120
# «Таргет» ставится сам (владелец 09.11.2026: «те что пришли с таргета нужно автоматом отмечать как Таргет»): отклик
# WhatsApp по рекламе (whatsapp.from_ads) приходит с источником «Таргет», а не «WhatsApp».
SOURCE_TARGET = 'target'
# Источники, которые говорят, КАК отклик пришёл, а не откуда человек узнал о вакансии: номер WhatsApp найма и ввод
# руками. Повторный отклик с «Таргета» делает такую карточку «Таргетом» — как раньше ставилась метка «Таргет» карточке
# без метки; площадки (hh, OLX, Kaspi) и «Приведи друга» — уже канал, их источник не перетирается.
SOURCES_WITHOUT_CHANNEL = ('whatsapp', 'manual')

# Отклики hh.kz (владелец 23.11.2026: «по данному сайту нужно автоматизировать передачу откликов в icore в воронку
# найма»): мост на шлюзе (cdr_bridge/hh_bridge.py) читает их в кабинете работодателя под входом владельца — как
# рекрутер на сайте; API hh для откликов платный — и приносит порталу (hiring/hh.py). Решения владельца в тот же день:
# переносить только отклики, пришедшие «с этой минуты», и все вакансии, кроме «Младший маркетолог»; новые вакансии hh
# переносятся сами, выключает их (или ставит им вакансию iCORE) руководитель в «Настройки → Интеграции». Обе отметки
# ложатся в настройки интеграции один раз (schema._seed_hh), дальше это данные, а не код.
SOURCE_HH = 'hh'
HH_SINCE_DEFAULT = datetime(2026, 11, 23, 12, 8)
HH_OFF_DEFAULT = ('139508734',)
# Паузу моста до следующего опроса hh называет портал, и она случайная (владелец 23.11.2026: «максимально безопасно…
# чтобы не получить банов», затем «добавь случайный тайминг в опросе лидов а ночью от 45 мин до 2 часов»): опрос ровной
# сеткой — почерк робота. Днём — от двух до пяти минут, как рекрутер, который поглядывает на отклики; ночью — от 45 минут
# до двух часов: ночные отклики рекрутеры всё равно разбирают утром. Ночная пауза не перескакивает начало дня — первый
# утренний опрос в начале девятого, а не к десяти. Часы — Алматы.
HH_DAY_HOURS = (8, 21)
HH_POLL_DAY_SECONDS = (120, 300)
HH_POLL_NIGHT_SECONDS = (2700, 7200)
# Мост молчит дольше — «не на связи» и тревога руководителям: не меньше 20 минут и не меньше полутора пауз, которые ему
# назвали, с запасом в пять минут (ночью пауза — до двух часов).
HH_SILENT_AFTER = timedelta(minutes=20)


def hh_poll_seconds(now, rnd=random):
    """Случайная пауза моста hh до следующего опроса, секунды (now — Алматы)."""
    start, end = HH_DAY_HOURS
    if start <= now.hour < end:
        return rnd.randint(*HH_POLL_DAY_SECONDS)
    wait = rnd.randint(*HH_POLL_NIGHT_SECONDS)
    morning = now.replace(hour=start, minute=0, second=0, microsecond=0)
    if now.hour >= end:
        morning += timedelta(days=1)
    until_morning = int((morning - now).total_seconds())
    if wait > until_morning:
        wait = until_morning + rnd.randint(*HH_POLL_DAY_SECONDS)
    return wait


def hh_silent_after(expected_seconds):
    """Сколько молчания моста — уже «не на связи» при названной ему паузе."""
    try:
        expected = max(0, int(expected_seconds or 0))
    except (TypeError, ValueError, OverflowError):
        expected = 0
    return max(HH_SILENT_AFTER, timedelta(seconds=expected * 3 // 2 + 300))

MOTIVATION_PENDING, MOTIVATION_COUNTED, MOTIVATION_PAID, MOTIVATION_CANCELLED = (
    'pending', 'counted', 'paid', 'cancelled')
# «Ждёт 7 смен»: подтверждать начисление больше некому — его засчитывает седьмая смена сама (SZOV-10).
MOTIVATION_LABELS = {MOTIVATION_PENDING: 'Ждёт 7 смен', MOTIVATION_COUNTED: 'Засчитано',
                     MOTIVATION_PAID: 'Выплачено', MOTIVATION_CANCELLED: 'Отменено'}

GRANT_LEAD, GRANT_STAFF, GRANT_REMOTE = 'lead', 'staff', 'remote'
GRANT_KINDS = (GRANT_LEAD, GRANT_STAFF, GRANT_REMOTE)
GRANT_LABELS = {GRANT_LEAD: 'Руководитель рекрутинга', GRANT_STAFF: 'Штатный рекрутер',
                GRANT_REMOTE: 'Удалённый рекрутер'}

# ─── Телефон ──────────────────────────────────────────────────────────────────

_DIGITS = re.compile(r'\D+')


def normalize_phone(value):
    """К виду +7XXXXXXXXXX (ТЗ 5.1). None — номер не казахстанский мобильный/городской:
    принимаются 10 цифр, 11 с ведущей 7 или 8, а также с «+7»."""
    digits = _DIGITS.sub('', str(value or ''))
    if len(digits) == 11 and digits[0] in '78':
        digits = digits[1:]
    if len(digits) != 10 or not digits.isdigit():
        return None
    return '+7' + digits


def phone_key(value):
    """Последние десять цифр — ключ сравнения с телефонами сотрудников в любой записи."""
    normalized = normalize_phone(value)
    return normalized[-10:] if normalized else None


def pretty_phone(value):
    """«+7 705 123 45 67» — так телефон читается в карточке и в Telegram."""
    normalized = normalize_phone(value)
    if not normalized:
        return str(value or '')
    d = normalized[2:]
    return '+7 %s %s %s %s' % (d[:3], d[3:6], d[6:8], d[8:])


def whatsapp_link(value):
    normalized = normalize_phone(value)
    return 'https://web.whatsapp.com/send?phone=%s' % normalized[1:] if normalized else None

# ─── Время ────────────────────────────────────────────────────────────────────


def now_almaty():
    return datetime.now(ALMATY).replace(tzinfo=None)


def month_bounds(month):
    """'2026-10' → (1 октября 00:00, 1 ноября 00:00)."""
    year, mon = (int(x) for x in str(month).split('-')[:2])
    start = datetime(year, mon, 1)
    end = datetime(year + (mon // 12), mon % 12 + 1, 1)
    return start, end


def month_of(moment):
    return '%04d-%02d' % (moment.year, moment.month)


def idle_deadline(now, days=IDLE_RETURN_DAYS):
    return now - timedelta(days=days)


def through_rate(reached, base):
    """Конверсия в процентах с одним знаком; None — делить не на что."""
    if not base:
        return None
    return round(100.0 * reached / base, 1)
