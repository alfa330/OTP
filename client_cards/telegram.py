# -*- coding: utf-8 -*-
"""Как запрос и алерт выглядят в Telegram. Чистые функции без сети.

Запрос в группе другого отдела решает ту же задачу, что обращение СЗоВ
(crm/telegram.py): сотрудник с одного взгляда понимает, о ком речь и что от него
нужно, а его ответ реплаем возвращается в карточку. Поэтому и правила те же: номер —
ссылкой в портал, строки-инструкции «ответьте на это сообщение» нет, расписка за
принятый ответ — реакцией, а не репликой в чат.

Чего нет у обращений: человека, по которому спрашивают, здесь называет не оператор,
а аккаунт Тез — вид, ID и ссылка в админку стоят в сообщении всегда: сотрудник
другого отдела работает в той же админке и открывает аккаунт одним нажатием.
"""

import html

from crm import telegram as crm_telegram

from . import rules

MESSAGE_LIMIT = crm_telegram.MESSAGE_LIMIT
REPLY_REACTION = crm_telegram.REPLY_REACTION

# Общие помощники разбора входящего сообщения — те же, что у «Обращений»: формат
# апдейта Telegram один, и второй разборщик однажды разошёлся бы с первым.
message_text = crm_telegram.message_text
sender_name = crm_telegram.sender_name
extract_attachment = crm_telegram.extract_attachment
mentions_line = crm_telegram.mentions_line


def _clip(text, limit):
    text = str(text or '')
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


def request_number(request_id):
    return '№%d' % int(request_id)


def request_link(request_id):
    """Прямая ссылка на запрос в портале: ?view=client_cards&cc_request=N (читает раздел,
    ClientCardsView.jsx). Метка своя, не request: ту носит «Оплата счетов», и портал стирает
    её из адреса любого другого раздела."""
    base = crm_telegram.WEB_APP_BASE_URL
    number = int(request_id or 0)
    if number <= 0 or not base:
        return ''
    return '%s?view=client_cards&cc_request=%d' % (base, number)


def report_link():
    base = crm_telegram.WEB_APP_BASE_URL
    return '%s?view=client_cards&cc_tab=report' % base if base else ''


def account_line(account, admin_url=rules.DEFAULT_ADMIN_URL):
    """«Водитель: Иванов Иван · ID 12345 · Алматы» — ID ссылкой в админку Тез."""
    if not account:
        return None
    label = rules.KIND_LABELS.get(account.get('kind'), 'Аккаунт')
    parts = []
    name = ' '.join(str(account.get('full_name') or '').split())
    if name:
        parts.append(html.escape(name))
    url = rules.account_url(account.get('kind'), account.get('tez_id'), admin_url)
    id_text = 'ID %s' % account.get('tez_id')
    parts.append('<a href="%s">%s</a>' % (html.escape(url, quote=True), id_text) if url else id_text)
    city = str(account.get('city') or '').strip()
    if city:
        parts.append(html.escape(city))
    return '<b>%s:</b> %s' % (label, ' · '.join(parts))


def build_request_message(*, request_id, destination_title, body, account=None, phone=None,
                          topic_title=None, author_name=None, mentions=None,
                          admin_url=rules.DEFAULT_ADMIN_URL, type_title=None, fields=None, order_number=None,
                          source_label=None, direction=None):
    """Исходное сообщение запроса в группу отдела (HTML Telegram).

    Первой строкой — о чём запрос (причина обращения), второй — номер ссылкой и кому
    он адресован, третьей — тип запроса (IC-370). Дальше человек, по которому спрашивают,
    номер заказа и поля типа, текст оператора. Оператор и теги ответственных — последними
    строками и вне обрезки: у длинного текста обрезался бы хвост, и запрос ушёл бы без
    уведомления тому, кому адресован. source_label — откуда запрос, если не из звонка
    («Чат Тез», 18.12.2026): строкой рядом с типом.
    """
    number = request_number(request_id)
    link = request_link(request_id)
    title = ('<a href="%s">Запрос %s</a>' % (html.escape(link, quote=True), number)
             if link else 'Запрос %s' % number)
    lines = []
    # Исходящий звонок (18.12.2026): группа отдела видит запросы обоих направлений вместе — с пометкой.
    where = html.escape(str(destination_title or '')) + (' · исходящий звонок' if direction == rules.DIRECTION_OUT else '')
    if topic_title:
        lines.append('📨 <b>%s</b>' % html.escape(_clip(topic_title, 300)))
        lines.append('%s · %s' % (title, where))
    else:
        lines.append('📨 %s · %s' % (title, where))
    if type_title:
        lines.append('<b>Тип:</b> %s' % html.escape(_clip(type_title, 160)))
    if source_label:
        lines.append('<b>Источник:</b> %s' % html.escape(_clip(source_label, 160)))

    person = [line for line in (
        account_line(account, admin_url),
        '<b>Телефон:</b> %s' % html.escape(rules.format_phone(phone)) if phone else None,
        '<b>Заказ:</b> %s' % html.escape(str(order_number)) if order_number else None,
    ) if line]
    for field in fields or ():
        if field.get('value'):
            person.append('<b>%s:</b> %s' % (html.escape(_clip(field.get('label'), 80)),
                                             html.escape(_clip(field_value_text(field), 300))))
    if person:
        lines.append('')
        lines.extend(person)

    if body:
        lines.append('')
        lines.append(html.escape(_clip(body, rules.REQUEST_BODY_LIMIT)))

    tail = [line for line in (crm_telegram.author_line(author_name), mentions_line(mentions)) if line]
    text = '\n'.join(lines)
    if not tail:
        return _clip(text, MESSAGE_LIMIT)
    tail_text = '\n'.join(tail)
    return '%s\n\n%s' % (_clip(text, MESSAGE_LIMIT - len(tail_text) - 2), tail_text)


def field_value_text(field):
    """Значение поля типа для глаз: дата — «14.12.2026» (хранится ISO), остальное как есть."""
    value = str(field.get('value') or '')
    if field.get('kind') == rules.FIELD_DATE and len(value) == 10 and value[4] == '-' and value[7] == '-':
        return '%s.%s.%s' % (value[8:10], value[5:7], value[0:4])
    return value


def build_reply_message(*, request_id, author_name, body):
    """Сообщение оператора в открытую нить (уходит реплаем на сообщение группы)."""
    lines = ['💬 <b>Уточнение по запросу %s</b>' % request_number(request_id), '',
             html.escape(_clip(body, 3000))]
    if author_name:
        lines.append('')
        lines.append('<i>🙍 %s</i>' % html.escape(str(author_name)))
    return _clip('\n'.join(lines), MESSAGE_LIMIT)


def build_stage_notice(*, request_id, stage, actor_name=None, label=None, resolution=None):
    """Короткая отбивка в группу: запрос закрыли — разбираться больше не нужно.
    Стадия — словами отдела (label) или доски: «Решено», «Сделка провалена»; итог или
    причина отмены (IC-370, п. 5) — следующей строкой."""
    mark = '✅' if stage == rules.STAGE_RESOLVED else '⛔'
    text = '%s Запрос %s — %s' % (mark, request_number(request_id), html.escape(label or rules.stage_label(stage)))
    if actor_name:
        # Сообщение уходит с разметкой HTML: «<» в имени сломал бы его целиком.
        text += ' (%s)' % html.escape(str(actor_name))
    if resolution:
        text += '\n%s: %s' % ('Итог' if stage == rules.STAGE_RESOLVED else 'Причина',
                              html.escape(_clip(resolution, 600)))
    return text


_NOTICE_HEAD = {
    rules.NOTICE_NEW: '🆕 Новый запрос',
    rules.NOTICE_ASSIGNED: '👤 Вас назначили ответственным за запрос',
    rules.NOTICE_REPLY: '💬 Автор написал по запросу',
    rules.NOTICE_OVERDUE: '⏰ Срок прошёл — запрос',
    rules.TG_ANSWER: '📬 Новое по вашему запросу',
}


def build_notice_message(item, labels=None):
    """Личное уведомление в Telegram (IC-370, п. 6–7): что случилось, номер ссылкой, отдел и
    о чём запрос; автору — ещё и где запрос сейчас. Текст оператора — коротко: прочитать
    его целиком и ответить можно по ссылке."""
    number = request_number(item['request_id'])
    link = request_link(item['request_id'])
    numbered = ('<a href="%s">%s</a>' % (html.escape(link, quote=True), number) if link else number)
    head = '%s <b>%s</b>' % (_NOTICE_HEAD.get(item.get('kind'), '📨 Запрос'), numbered)
    if item.get('destination_title'):
        head += ' · %s' % html.escape(str(item['destination_title']))
    lines = [head]
    about = item.get('type_title') or item.get('topic_title')
    if about:
        lines.append(html.escape(_clip(about, 200)))
    if item.get('kind') == rules.TG_ANSWER:
        lines.append('Статус: %s' % html.escape(rules.stage_label(item.get('stage'), labels)))
    elif item.get('body'):
        lines.append('')
        lines.append(html.escape(_clip(item['body'], 300)))
    return _clip('\n'.join(lines), MESSAGE_LIMIT)


def file_caption(request_id):
    return '📎 Вложение к запросу %s' % request_number(request_id)


# ─── Алерт о росте обращений ─────────────────────────────────────────────────

_ALERT_HEAD = {
    rules.ALERT_NEW: 'Рост обращений',
    rules.ALERT_GROWING: 'Обращений становится больше',
    rules.ALERT_STILL: 'Обращений по-прежнему много',
}


def _window_text(window_min):
    minutes = int(window_min)
    if minutes % 60 == 0:
        hours = minutes // 60
        if hours == 1:
            return 'за последний час'
        return 'за последние %d ч' % hours
    return 'за последние %d мин' % minutes


def _usual_text(baseline):
    """«обычно около 3» — без ложной точности; меньше одного — «обычно единичные»."""
    value = float(baseline or 0)
    if value < 0.5:
        return 'обычно таких обращений нет'
    if value < 1.5:
        return 'обычно около одного'
    return 'обычно около %d' % int(round(value))


def _people(count):
    count = int(count)
    tail, tens = count % 10, count % 100
    if tail == 1 and tens != 11:
        return '%d человек' % count
    if 2 <= tail <= 4 and not 12 <= tens <= 14:
        return '%d человека' % count
    return '%d человек' % count


def build_alert_message(*, department_name, items, window_min):
    """Одно сообщение руководителю обо всех причинах, по которым обращений стало больше.

    items — [{'kind', 'title', 'parent_title', 'audience', 'count', 'baseline', 'cities',
    'subtopics'}]; parent_title — путь до причины по дереву («Запрос → Проблема с заказом»),
    subtopics — её следующий уровень, audience — чья причина: у водителей, клиентов и
    третьих лиц свои ветки, и одинаково названные причины в них — разные.
    Несколько причин — одним сообщением: общий сбой поднимает сразу несколько, и
    пять сообщений подряд об одном и том же — тот самый спам, которого быть не должно.
    """
    kinds = {item['kind'] for item in items}
    head = _ALERT_HEAD[next(iter(kinds))] if len(kinds) == 1 else _ALERT_HEAD[rules.ALERT_NEW]
    lines = ['⚠️ <b>%s</b> · %s' % (head, html.escape(str(department_name or '')))
             if department_name else '⚠️ <b>%s</b>' % head]
    window = _window_text(window_min)
    for item in items:
        path = item['title'] if not item.get('parent_title') else '%s → %s' % (item['parent_title'], item['title'])
        audience = rules.AUDIENCE_LABELS.get(item.get('audience'))
        lines.append('')
        lines.append('%s<b>%s</b>' % ('%s · ' % audience if audience else '', html.escape(_clip(path, 300))))
        lines.append('%s %s, %s' % (_people(item['count']), window, _usual_text(item['baseline'])))
        subtopics = item.get('subtopics') or []
        if subtopics:
            lines.append('Подтемы: ' + ', '.join(
                '%s — %d' % (html.escape(_clip(sub['title'], 80)), sub['count']) for sub in subtopics))
        cities = [city for city in (item.get('cities') or []) if city.get('city')]
        if cities:
            lines.append('Города: ' + ', '.join(
                '%s — %d' % (html.escape(_clip(city['city'], 60)), city['count']) for city in cities))
    link = report_link()
    if link:
        lines.append('')
        lines.append('<a href="%s">Открыть отчёт</a>' % html.escape(link, quote=True))
    return _clip('\n'.join(lines), MESSAGE_LIMIT)
