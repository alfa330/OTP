# -*- coding: utf-8 -*-
"""Уведомления раздела (ТЗ 8.3): строки колокола и тексты для Telegram. SQL — через queries.

Событие → получатель, как в таблице ТЗ:

    новый отклик в пуле                     рекрутеры (все активные выдачи)
    повторный отклик по закреплённой        закреплённый рекрутер
    наступила дата следующего контакта      закреплённый рекрутер
    пришло время собеседования онлайн            закреплённый рекрутер
    карточка возвращена в пул по сроку      рекрутер и руководитель рекрутинга
    выход на линию                          руководитель отдела, куда был найм
    начисление мотивации (7 смен)           рекрутер
    «Отработал 10 дней» (10 смен)           тренер группы кандидата
    номер WhatsApp найма остановлен / не на связи / телефон давно не в сети — руководители рекрутинга
    мост hh.kz потерял вход / сайт его не пускает / мост не на связи        — руководители рекрутинга

Руководитель рекрутинга для тревог — HR и выдача «lead» (queries.alert_user_ids); супер-админам раздел открыт, но
тревоги — только с выдачей (владелец 20.11.2026). Тревога номера в колоколе одна — о нынешнем состоянии: новая гасит
прежние, прошедшая беда гаснет сама (сторож, HiringService.wa_watchdog).

В Telegram дублируются нарушения сроков: возврат в пул по сроку и просроченные
задачи (утренняя сводка), — и остановка номера WhatsApp найма: пока он стоит, отклики
из рекламы в воронку не попадают. Новый отклик в пуле — тоже, но только тем, кто сам
включил отбивку по его источнику (IC-373, «Уведомления» в шапке раздела). Остальное —
колокол. Отправка живёт в bot_schedule2 (`_send_telegram_text_message`) и приходит
в сервис аргументом; здесь только тексты.
"""

import html

from . import queries, rules

KIND_NEW_RESPONSE = 'new_response'
KIND_REPEAT = 'repeat_response'
KIND_NEXT_CONTACT = 'next_contact'
KIND_ONLINE = 'online_interview'
KIND_RETURNED = 'returned_to_pool'
KIND_ON_LINE = 'on_line'
KIND_MOTIVATION = 'motivation'
KIND_REASSIGNED = 'reassigned'
KIND_WHATSAPP = 'whatsapp'
KIND_HH = 'hh'
KIND_HH_BASE = 'hh_base'


def _esc(text):
    return html.escape(str(text or ''), quote=False)


def card_title(card):
    name = (card.get('full_name') or '').strip() or 'Без имени'
    number = card.get('candidate_no')
    return ('№%s · %s' % (number, name)) if number else name


def card_link(base_url, card_id):
    base = str(base_url or '').strip().rstrip('/')
    return '%s/?view=hiring&card=%s' % (base, int(card_id)) if base else None


def reply_markup(link):
    return {'inline_keyboard': [[{'text': 'Открыть карточку', 'url': link}]]} if link else None


def new_response(cursor, card, now):
    """Новый отклик в пуле — всем рекрутерам. Один раз на карточку."""
    recipients = queries.recruiter_user_ids(cursor)
    body = ' · '.join(x for x in (card.get('source_name'), card.get('vacancy_name') or card.get('vacancy_text'),
                                   card.get('city')) if x)
    return queries.push_notification(cursor, recipients, KIND_NEW_RESPONSE, 'Новый отклик: %s' % card_title(card),
                                     body or None, card['id'], now, dedupe_key='new:%s' % card['id'])


def hh_base_contacts(cursor, card, recruiter_id, outcome, now):
    """Контакты кандидата из базы hh пришли — тому, кто нажал «Взять в работу»: карточка заведена у него или кандидат
    уже был в воронке. Один раз на карточку и рекрутера."""
    if outcome == 'created':
        title, body = 'Контакты из базы hh: %s' % card_title(card), 'Карточка «В работе» — можно звонить'
    else:
        title, body = 'Кандидат из базы hh уже в воронке: %s' % card_title(card), None
    return queries.push_notification(cursor, [recruiter_id], KIND_HH_BASE, title, body, card['id'], now,
                                     dedupe_key='hh_base:%s:%s' % (card['id'], recruiter_id))


def repeat_response(cursor, card, source_name, now):
    if not card.get('recruiter_id'):
        return 0
    return queries.push_notification(cursor, [card['recruiter_id']], KIND_REPEAT,
                                     'Повторный отклик: %s' % card_title(card),
                                     'Источник: %s' % (source_name or '—'), card['id'], now)


def next_contact(cursor, card, now):
    return queries.push_notification(cursor, [card['recruiter_id']], KIND_NEXT_CONTACT,
                                     'Пора связаться: %s' % card_title(card),
                                     'Дата следующего контакта наступила', card['id'], now, tone='warning',
                                     dedupe_key='next:%s:%s' % (card['id'], card['next_contact_at'].isoformat(timespec='minutes')))


def online_due(cursor, card, now):
    """Время собеседования онлайн пришло — закреплённому рекрутеру (схема владельца 04.12.2026: «В момент когда время
    приходит, ответственному рекрутеру приходит уведомление о начале»). Одно на назначенное время."""
    moment = card['online_at']
    return queries.push_notification(cursor, [card['recruiter_id']], KIND_ONLINE,
                                     'Собеседование онлайн: %s' % card_title(card),
                                     'Начало в %s' % moment.strftime('%H:%M'), card['id'], now, tone='warning',
                                     dedupe_key='online:%s:%s' % (card['id'], moment.isoformat(timespec='minutes')))


def returned_to_pool(cursor, card, recruiter_id, now):
    leads = queries.alert_user_ids(cursor)
    recipients = set(leads) | ({int(recruiter_id)} if recruiter_id else set())
    return queries.push_notification(cursor, recipients, KIND_RETURNED,
                                     'Вернулась в пул: %s' % card_title(card),
                                     'Без касаний %s дней' % rules.IDLE_RETURN_DAYS, card['id'], now, tone='warning')


def reassigned(cursor, card, old_recruiter_id, new_recruiter_id, now, comment=None):
    """Переназначение или возврат в пул руководителем: старому — что сняли, новому — что дали."""
    created = 0
    if old_recruiter_id:
        created += queries.push_notification(cursor, [old_recruiter_id], KIND_REASSIGNED,
                                             'Карточка снята: %s' % card_title(card), comment or None, card['id'], now)
    if new_recruiter_id and new_recruiter_id != old_recruiter_id:
        created += queries.push_notification(cursor, [new_recruiter_id], KIND_REASSIGNED,
                                             'Вам передана карточка: %s' % card_title(card), comment or None, card['id'], now)
    return created


def _department_head(cursor, card):
    department_id = card.get('department_id')
    heads = queries.heads_of_departments(cursor, [department_id]) if department_id else {}
    return heads.get(int(department_id)) if department_id else None


def on_line(cursor, card, now):
    """Выход на линию — руководителю отдела, куда был найм: смены и обе категории считаются сами (SZOV-10)."""
    head = _department_head(cursor, card)
    if not head:
        return 0
    return queries.push_notification(cursor, [head], KIND_ON_LINE, 'Вышел на линию: %s' % card_title(card),
                                     'Смены считаются из статусов работы сами: на седьмой — «Отработал 7 дней», '
                                     'на десятой — «Отработал 10 дней»',
                                     card['id'], now, dedupe_key='line:%s' % card['id'])


def motivation_counted(cursor, card, recruiter_id, now):
    if not recruiter_id:
        return 0
    return queries.push_notification(cursor, [recruiter_id], KIND_MOTIVATION,
                                     'Мотивация засчитана: %s' % card_title(card),
                                     'Кандидат отработал 7 смен — найм закрыт', card['id'], now,
                                     dedupe_key='motivation:%s' % card['id'])


def trainer_counted(cursor, card, now):
    """«Отработал 10 дней» — тренеру группы кандидата: десятая смена засчитана ему (SZOV-10). Без группы — некому."""
    trainer_id = card.get('trainer_id')
    if not trainer_id:
        return 0
    return queries.push_notification(cursor, [trainer_id], KIND_MOTIVATION,
                                     'Отработал 10 дней: %s' % card_title(card),
                                     'Кандидат вашей группы отработал 10 смен — засчитано вам', card['id'], now,
                                     dedupe_key='shifts10:%s' % card['id'])


# ─── Telegram (только нарушения сроков) ───────────────────────────────────────

def returned_html(card, link):
    text = ('⏰ <b>Карточка вернулась в пул</b>\n%s\nБез касаний %s дней — закрепление снято.'
            % (_esc(card_title(card)), rules.IDLE_RETURN_DAYS))
    return text + ('\n' + link if link else '')


def whatsapp_alert(cursor, alert, now, tone='warning'):
    """Тревога номера WhatsApp найма — руководителям рекрутинга, одна на ключ (hiring/whatsapp.alert_for). Новая
    гасит прежние: они о прошлом состоянии номера. Отдаёт тех, кому строка колокола создана впервые: им же Telegram."""
    key, title, body = alert
    queries.wa_alerts_read(cursor, now, except_key=key)
    created = []
    for user_id in queries.alert_user_ids(cursor):
        if queries.push_notification(cursor, [user_id], KIND_WHATSAPP, title, body, None, now, tone=tone, dedupe_key=key):
            created.append(user_id)
    return created


def hh_alert(cursor, alert, now):
    """Тревога моста hh.kz (потерян вход в кабинет, сайт не пускает, мост замолчал) — руководителям рекрутинга, одна
    на случай: ключ — вид беды и её начало. Новая гасит прежние; беда прошла — их гасит доклад моста. Только колокол."""
    key, title, body = alert
    queries.wa_alerts_read(cursor, now, kind=KIND_HH, except_key=key)
    return queries.push_notification(cursor, queries.alert_user_ids(cursor), KIND_HH, title, body, None, now,
                                     tone='warning', dedupe_key=key)


def whatsapp_alert_html(title, body, base_url):
    base = str(base_url or '').strip().rstrip('/')
    text = '⚠️ <b>%s</b>\n%s' % (_esc(title), _esc(body))
    return text + ('\n%s/?view=hiring' % base if base else '')


def overdue_digest_html(count, base_url):
    base = str(base_url or '').strip().rstrip('/')
    text = ('⏰ <b>Воронка найма: просроченные задачи</b>\nКарточек с пропущенной датой контакта: <b>%d</b>.'
            % int(count))
    return text + ('\n%s/?view=hiring' % base if base else '')


# ─── Telegram: отбивка о новом отклике (IC-373) ───────────────────────────────
# Владелец 11.12.2026: «чтобы рекрутерам приходила отбивка что типо новое заполнение анкеты… по каждому направлению
# можно было включить». Включает её сам человек — «Уведомления» в шапке раздела, по каждому источнику откликов; без
# этого новый отклик — только строка колокола, как было. Уходит после коммита (HiringService._transaction).

# Ответы анкеты по QR — теми же словами, что в карточке (hiringMeta.js FORM_*_LABELS, тест сверяет).
FORM_LANGUAGE_LABELS = {'both': 'казахский и русский', 'ru': 'только русский', 'kk': 'только казахский'}
FORM_SHIFT_LABELS = {'morning': 'утро', 'day': 'день', 'evening': 'вечер', 'night': 'ночь', 'any': 'в любое время'}
FORM_UNFIT_LABELS = {'age': 'младше 18', 'no_kk': 'нет казахского', 'no_ru': 'нет русского'}
# Больше стольких новых откликов одной транзакцией одному человеку (пачка моста hh, OLX, вебхука) — одна сводка, а не
# сообщение на каждый: двадцать откликов пачкой — не двадцать сигналов телефона подряд.
NEWS_ONE_BY_ONE = 3


def _plural(number, one, few, many):
    number = abs(int(number))
    if number % 10 == 1 and number % 100 != 11:
        return one
    if 2 <= number % 10 <= 4 and not 12 <= number % 100 <= 14:
        return few
    return many


def form_answers_line(answers, show_age=True):
    """Ответы анкеты по QR строкой: «19 лет · казахский и русский · утро, вечер»; без анкеты — ''. show_age=False —
    удалённому рекрутеру: возраст из анкеты ему в пуле не положен (routes.public_card), пометка «младше 18» — да."""
    if not isinstance(answers, dict):
        return ''
    parts = []
    age = answers.get('age')
    if show_age and isinstance(age, int) and not isinstance(age, bool):
        parts.append('%d %s' % (age, _plural(age, 'год', 'года', 'лет')))
    if answers.get('languages') in FORM_LANGUAGE_LABELS:
        parts.append(FORM_LANGUAGE_LABELS[answers['languages']])
    shifts = [FORM_SHIFT_LABELS[code] for code in (answers.get('shifts') or ()) if code in FORM_SHIFT_LABELS]
    if shifts:
        parts.append(', '.join(shifts))
    return ' · '.join(parts)


def form_unfit_line(answers):
    """«не подходит: младше 18, нет казахского» или ''."""
    codes = (answers or {}).get('unfit') if isinstance(answers, dict) else None
    reasons = [FORM_UNFIT_LABELS[code] for code in (codes or ()) if code in FORM_UNFIT_LABELS]
    return ('не подходит: ' + ', '.join(reasons)) if reasons else ''


def new_response_html(card, show_age=True):
    """Отбивка о новом отклике в пуле. Анкета по QR — «Новая анкета» с ответами и пометкой «не подходит»; остальные
    источники — «Новый отклик» с вакансией и городом. Телефона нет: он в карточке, а удалённому рекрутеру в пуле не
    положен вовсе (ТЗ 2). Кнопка «Открыть карточку» — reply_markup(card_link(...))."""
    answers = card.get('form_answers') if isinstance(card.get('form_answers'), dict) else None
    head = 'Новая анкета' if answers else 'Новый отклик'
    source = (card.get('source_name') or '').strip()
    lines = ['🆕 <b>%s</b>%s' % (head, (' · ' + _esc(source)) if source else ''), '<b>%s</b>' % _esc(card_title(card))]
    if answers:
        details = form_answers_line(answers, show_age=show_age)
        unfit = form_unfit_line(answers)
    else:
        details = ' · '.join(x for x in (card.get('vacancy_name') or card.get('vacancy_text'), card.get('city')) if x)
        unfit = ''
    if details:
        lines.append(_esc(details))
    if unfit:
        lines.append('⚠️ ' + _esc(unfit[:1].upper() + unfit[1:]))
    return '\n'.join(lines)


def news_digest_html(counts):
    """Сводка вместо пачки отбивок: counts — [(имя источника, сколько)] в порядке справочника."""
    total = sum(int(count) for _name, count in counts)
    lines = ['🆕 <b>Новых откликов: %d</b>' % total]
    lines += ['%s — %d' % (_esc(name or 'Без источника'), int(count)) for name, count in counts]
    return '\n'.join(lines)


def board_link(base_url):
    base = str(base_url or '').strip().rstrip('/')
    return '%s/?view=hiring' % base if base else None


def board_markup(link):
    return {'inline_keyboard': [[{'text': 'Открыть воронку', 'url': link}]]} if link else None
