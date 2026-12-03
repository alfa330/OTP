"""Тексты уведомлений раздела «Оплата счетов»: для колокола и для Telegram. Чистые функции.

ТЗ «Закуп и оплата», п. 17. Уведомление рождается в портале (колокол), а
Telegram — «дополнительный канал оповещения о новой задаче»: отбивка с краткой
информацией и ссылкой на заявку. Согласования, комментарии, документы и смена
статуса — только в iCore: в Telegram нет ни кнопок действий, ни ответа.

Здесь только сборка текста. Кому и когда уходит сообщение — решает flow.py;
отправка живёт в bot_schedule2 (`_send_telegram_text_message`) и приходит в
Blueprint аргументом. Так тексты проверяются тестом без сети.

Событие описывается тройкой: `title` и `body` — строка колокола, `telegram` —
HTML для Telegram. Заголовок говорит, ЧТО сделать, тело — по какой заявке.
"""

import html

from . import workflow

MAX_TITLE = 160

# Что сделать исполнителю — заголовок уведомления о новой задаче.
TASK_TITLES = {
    workflow.KIND_REGULAR_CHECK: 'Проверьте регулярный платёж',
    workflow.KIND_ENTITY: 'Выберите юр. лицо',
    workflow.KIND_IT: 'Проверьте IT-закуп',
    workflow.KIND_MANAGER: 'Согласуйте закуп',
    workflow.KIND_APPROVAL: 'Утвердите закуп',
    workflow.KIND_INVOICE: 'Новый счёт на оплату',
    workflow.KIND_CARD: 'Пополните карту',
    workflow.KIND_RECEIPT: 'Приложите чек',
    workflow.KIND_RECEIVING: 'Подтвердите получение',
    workflow.KIND_ASSETS: 'Поставьте имущество на учёт',
    workflow.KIND_CLOSING: 'Проверьте закрывающие документы',
}


def _esc(text, limit=None):
    value = str(text or '')
    if limit and len(value) > limit:
        value = value[:limit - 1].rstrip() + '…'
    return html.escape(value, quote=False)


def _cut(text, limit):
    value = str(text or '').strip()
    return value if len(value) <= limit else value[:limit - 1].rstrip() + '…'


def request_link(base_url, request_id):
    base = str(base_url or '').strip().rstrip('/')
    if not base:
        return None
    return '%s/?view=payments&request=%s' % (base, int(request_id))


def reply_markup(link):
    if not link:
        return None
    return {'inline_keyboard': [[{'text': 'Открыть заявку', 'url': link}]]}


def _amount(request):
    """Сумма заявки словами для уведомления; у IT-закупа до Helpdesk IT её может не быть вовсе
    (цены ставит он, владелец 04.11.2026) — тогда не «0 ₸», а ничего."""
    total = workflow.to_decimal(request.get('amount'))
    return workflow.fmt_money(total) if total > 0 else ''


def brief(request):
    """Заявка одной строкой для колокола: «№12 · Бумага А4 · 25 000 ₸»."""
    parts = ['№%s' % int(request.get('id') or 0), _cut(request.get('expense_name') or 'Заявка', 80), _amount(request)]
    return ' · '.join(part for part in parts if part)


def _headline(request):
    number = int(request.get('id') or 0)
    name = _esc(request.get('expense_name') or 'Заявка на закуп', MAX_TITLE)
    amount = _amount(request)
    return '<b>Заявка №%s</b>%s\n%s' % (number, ' · %s' % amount if amount else '', name)


def _who(request):
    parts = []
    if request.get('initiator_name'):
        parts.append('Инициатор: %s' % _esc(request['initiator_name']))
    if request.get('counterparty_name'):
        parts.append('Поставщик: %s' % _esc(request['counterparty_name']))
    if request.get('due_on'):
        parts.append('Срок: %s' % workflow.fmt_date(request['due_on']))
    return '\n'.join(parts)


def _message(header, request, lines=()):
    parts = [header, _headline(request)]
    extra = [line for line in lines if line]
    if extra:
        parts += [''] + extra
    return '\n'.join(parts)


def task(request, subtask):
    """Новая задача исполнителю подзадачи (п. 17: «назначении новой задачи»)."""
    kind = subtask.get('kind')
    title = TASK_TITLES.get(kind) or workflow.subtask_title(kind)
    return {
        'kind': 'task',
        # Вид подзадачи — по нему наблюдатель получает свой заголовок (for_observer).
        'subtask': kind,
        'title': title,
        'body': brief(request),
        'telegram': _message('💳 Оплата счетов — новая задача', request, [
            '<b>%s</b>' % _esc(title),
            _esc(workflow.subtask_brief(kind, request)),
            '',
            _who(request),
        ]),
    }


def returned(request, *, by_name, comment):
    """Согласующий вернул заявку на доработку (п. 7)."""
    return {
        'kind': 'returned',
        'title': 'Заявку вернули на доработку',
        'body': '%s%s' % (brief(request), ' — %s' % _cut(comment, 200) if comment else ''),
        'telegram': _message('↩️ Оплата счетов — заявку вернули на доработку', request, [
            'Вернул: %s' % _esc(by_name or 'согласующий'),
            'Что доработать: %s' % _esc(comment, 600) if comment else '',
        ]),
    }


def clarification(request, *, reason_label, comment, by_label):
    """Бухгалтерия или финансовый отдел запросили информацию (п. 8)."""
    detail = ' — '.join(part for part in (reason_label, _cut(comment, 200)) if part)
    return {
        'kind': 'clarification',
        'title': 'Требуется уточнение',
        'body': '%s%s' % (brief(request), ' — %s' % detail if detail else ''),
        'telegram': _message('❓ Оплата счетов — требуется уточнение', request, [
            'Запросил: %s' % _esc(by_label),
            'Причина: %s' % _esc(reason_label) if reason_label else '',
            _esc(comment, 600) if comment else '',
        ]),
    }


def entity_set(request):
    """Бухгалтерия согласовала заявку и выбрала юр. лицо (просьба владельца 15.10.2026, с
    16.11.2026 — у каждого нового закупа): инициатор знает, на какую компанию просить счёт у
    поставщика."""
    entity = request.get('legal_entity_name') or 'компания из справочника'
    return {
        'kind': 'entity_set',
        'title': 'Бухгалтерия выбрала юр. лицо',
        'body': '%s — %s' % (brief(request), _cut(entity, 120)),
        'telegram': _message('🏢 Оплата счетов — бухгалтерия выбрала юр. лицо', request, [
            'Юр. лицо: %s' % _esc(entity, MAX_TITLE),
        ]),
    }


def it_offers(request):
    """Helpdesk IT подобрал поставщиков и поставил цены (просьба владельца 04.11.2026):
    инициатор видит, у кого и за сколько предлагают купить; дальше заявка у бухгалтерии (юр. лицо),
    потом у утверждающего."""
    supplier = request.get('counterparty_name') or 'поставщик выбран'
    return {
        'kind': 'it_offers',
        'title': 'Helpdesk IT подобрал поставщиков',
        'body': '%s — %s' % (brief(request), _cut(supplier, 120)),
        'telegram': _message('🖥 Оплата счетов — Helpdesk IT подобрал поставщиков', request, [
            'Рекомендуемый поставщик: %s' % _esc(supplier, MAX_TITLE),
        ]),
    }


def issued_from_stock(request, issued=()):
    """Нужное нашлось в наличии — Helpdesk IT выдаёт его, заявка закрыта без закупа."""
    names = ', '.join(_cut(item.get('name') or '', 80) for item in issued or [] if item.get('name'))
    return {
        'kind': 'it_stock',
        'title': 'Выдано из наличия',
        'body': '%s%s' % (brief(request), ' — %s' % _cut(names, 200) if names else ''),
        'telegram': _message('📦 Оплата счетов — выдано из наличия', request, [
            'Выдают: %s' % _esc(names, 600) if names else '',
            'Закупать не нужно — за выданным обратитесь в Helpdesk IT.',
        ]),
    }


def approved(request, *, by_name):
    return {
        'kind': 'approved',
        'title': 'Заявка согласована',
        'body': brief(request),
        'telegram': _message('✅ Оплата счетов — заявка согласована', request, [
            'Согласовал: %s' % _esc(by_name or 'утверждающий'),
        ]),
    }


def rejected(request, *, by_name, comment):
    return {
        'kind': 'rejected',
        'title': 'Заявка отклонена',
        'body': '%s%s' % (brief(request), ' — %s' % _cut(comment, 200) if comment else ''),
        'telegram': _message('⛔ Оплата счетов — заявка отклонена', request, [
            'Отклонил: %s' % _esc(by_name or 'согласующий'),
            'Причина: %s' % _esc(comment, 600) if comment else '',
        ]),
    }


def paid(request):
    line = 'Оплачено %s — %s' % (workflow.fmt_date(request.get('paid_on')),
                                 workflow.fmt_money(request.get('paid_amount')))
    return {
        'kind': 'paid',
        'title': 'Счёт оплачен',
        'body': brief(request),
        'telegram': _message('💸 Оплата счетов — счёт оплачен', request, [line]),
    }


def topped_up(request):
    line = 'Переведено %s — %s' % (workflow.fmt_date(request.get('paid_on')),
                                   workflow.fmt_money(request.get('paid_amount')))
    return {
        'kind': 'topped_up',
        'title': 'Карта пополнена',
        'body': brief(request),
        'telegram': _message('💳 Оплата счетов — карта пополнена', request, [line]),
    }


def cancelled(request, *, comment=None):
    """Заявку отменили — тому, у кого она была в работе, и инициатору."""
    return {
        'kind': 'cancelled',
        'title': 'Заявка отменена',
        'body': '%s%s' % (brief(request), ' — %s' % _cut(comment, 200) if comment else ''),
        'telegram': _message('🚫 Оплата счетов — заявка отменена', request, [
            'Причина: %s' % _esc(comment, 600) if comment else '',
        ]),
    }


def unreachable(event):
    """То же уведомление о задаче, но администратору раздела: исполнителю раздел
    не открыт, и кроме администратора задачу никто не увидит."""
    note = 'Исполнителю раздел не открыт — задачу видят только администраторы'
    return dict(event, body='%s. %s' % (event.get('body') or '', note) if event.get('body') else note,
                telegram='%s\n\n⚠️ %s.' % (event.get('telegram') or '', note))


def watching(request):
    """Человека добавили наблюдателем заявки (просьба владельца 15.10.2026). Только колокол:
    Telegram — канал о новой задаче, а у наблюдателя задач нет. Чья заявка — в теле: она
    чужая, и по номеру с названием это не всегда понятно."""
    who = request.get('initiator_name')
    return {
        'kind': 'watching',
        'title': 'Вас добавили наблюдателем заявки',
        'body': '%s · инициатор: %s' % (brief(request), _cut(who, 120)) if who else brief(request),
        'telegram': _message('👀 Оплата счетов — вы наблюдатель заявки', request, [_who(request)]),
    }


# То, что инициатору говорит «сделайте» или зовёт к действию, наблюдателю — что происходит:
# действовать по заявке он не может. Остальные заголовки («Заявка согласована», «Счёт
# оплачен», «Заявку вернули на доработку») о ходе и так говорят нейтрально — как есть.
_OBSERVER_TITLES = {
    'docs_needed': 'Бухгалтерия ждёт закрывающие документы',
    'clarification': 'Инициатора попросили уточнить заявку',
}

# Задачи самого инициатора — чек и получение. Наблюдатель узнаёт, что заявка ждёт его:
# ради отпуска инициатора наблюдателей и добавляют (разбор 15.10.2026).
_OBSERVER_TASK_TITLES = {
    workflow.KIND_RECEIPT: 'Заявка ждёт чек от инициатора',
    workflow.KIND_RECEIVING: 'Заявка ждёт подтверждения получения от инициатора',
}


def for_observer(event):
    """То же событие о ходе заявки — для её наблюдателя."""
    event = event or {}
    if event.get('kind') == 'task':
        title = _OBSERVER_TASK_TITLES.get(event.get('subtask'))
        return dict(event, kind='waits_initiator', title=title) if title else event
    title = _OBSERVER_TITLES.get(event.get('kind'))
    return dict(event, title=title) if title else event


def _until(due_on):
    return ' до %s' % workflow.fmt_date(due_on) if due_on else ''


def docs_needed(request, due_on=None):
    """Инициатору: приложите закрывающие документы (п. 17) — до срока, если он есть (16.11.2026)."""
    return {
        'kind': 'docs_needed',
        'title': 'Приложите закрывающие документы%s' % _until(due_on),
        'body': brief(request),
        'telegram': _message('📎 Оплата счетов — нужны закрывающие документы', request, [
            'Приложите в заявке накладную, акт или чек%s. Оригиналы передайте в бухгалтерию.' % _until(due_on),
        ]),
    }


def docs_due(request, due_on):
    """Бухгалтер поставил срок закрывающих документов (владелец 16.11.2026, п. 5) — инициатору
    к сведению: сама задача «приложите документы» у него уже есть."""
    return {
        'kind': 'docs_due',
        'title': 'Срок закрывающих документов — до %s' % workflow.fmt_date(due_on),
        'body': brief(request),
    }


def docs_deferred(request, due_on):
    """Бухгалтер закрыл заявку раньше закрывающих документов (владелец 16.11.2026, п. 6): заявка
    закрыта, а документы ждут до срока. Документов ещё нет — это задача инициатору (тот же вид,
    что «приложите документы»: строка гаснет, когда скан приложат); скан уже есть — к сведению:
    осталось передать оригиналы."""
    waiting_scan = (request.get('closing_docs_status') or workflow.DOCS_NONE) == workflow.DOCS_NONE
    action = ('Приложите в заявке накладную, акт или чек%s. Оригиналы передайте в бухгалтерию.' if waiting_scan
              else 'Оригиналы закрывающих документов передайте в бухгалтерию%s.') % _until(due_on)
    return {
        'kind': 'docs_needed' if waiting_scan else 'closed',
        'title': ('Заявка закрыта — приложите закрывающие документы%s' if waiting_scan
                  else 'Заявка закрыта — оригиналы документов%s') % _until(due_on),
        'body': brief(request),
        'telegram': _message('📎 Оплата счетов — заявка закрыта, ждём закрывающие документы', request, [action]),
    }


TAIL_DOCS_TITLE = 'Проверьте документы закрытой заявки'


def docs_arrived(request):
    """Бухгалтерии: инициатор приложил закрывающие документы к заявке, закрытой раньше них
    (владелец 16.11.2026, п. 6) — она снова в «Моих задачах»: проверить, отметить оригинал, закрыть."""
    return {
        'kind': 'task',
        'subtask': workflow.KIND_CLOSING,
        'title': TAIL_DOCS_TITLE,
        'body': brief(request),
        'telegram': _message('📎 Оплата счетов — пришли закрывающие документы', request, [
            '<b>%s</b>' % TAIL_DOCS_TITLE,
            'Заявку закрыли раньше документов — инициатор их приложил. Проверьте, отметьте оригинал и закройте документы.',
            '',
            _who(request),
        ]),
    }


def closed(request):
    return {
        'kind': 'closed',
        'title': 'Заявка закрыта',
        'body': brief(request),
        'telegram': _message('✅ Оплата счетов — заявка закрыта', request, [
            'Все этапы пройдены, закрывающие документы получены.',
        ]),
    }


def due_soon(request, days_left):
    """Напоминание о сроке (п. 17: «приближении срока»)."""
    when = 'сегодня' if days_left <= 0 else ('завтра' if days_left == 1 else 'через %s дн.' % days_left)
    return {
        'kind': 'due_soon',
        'title': 'Срок оплаты — %s' % when,
        'body': brief(request),
        'tone': 'default',
        'telegram': _message('⏳ Оплата счетов — срок подходит', request, [
            'Срок оплаты: %s (%s)' % (workflow.fmt_date(request.get('due_on')), when),
            'Сейчас: %s' % _esc(request.get('current_assignee_name') or request.get('stage_label') or ''),
        ]),
    }


def overdue(request, days_late):
    """Срок прошёл, а заявка не оплачена (п. 17: «просрочке»)."""
    return {
        'kind': 'overdue',
        'title': 'Заявка просрочена на %s дн.' % max(1, int(days_late)),
        'body': brief(request),
        'tone': 'warning',
        'telegram': _message('⚠️ Оплата счетов — заявка просрочена', request, [
            'Срок оплаты был %s.' % workflow.fmt_date(request.get('due_on')),
            'Сейчас: %s' % _esc(request.get('current_assignee_name') or request.get('stage_label') or ''),
        ]),
    }


# Сроки этапов после оплаты (п. 17, решение владельца 09.11.2026): чек и закрывающие
# документы. Только колокол — как напоминания о сроке оплаты: Telegram — канал о новой задаче.
_STAGE_DEADLINE_WORDS = {
    workflow.KIND_RECEIPT: ('receipt', 'Чек', 'Чек просрочен'),
    workflow.KIND_CLOSING: ('docs', 'Закрывающие документы', 'Закрывающие документы просрочены'),
}


def stage_due_soon(request, kind, due_on, days_left):
    """Срок чека или закрывающих документов — завтра либо сегодня."""
    code, subject, _late = _STAGE_DEADLINE_WORDS[kind]
    when = 'сегодня' if days_left <= 0 else 'завтра'
    return {
        'kind': '%s_due_soon' % code,
        'title': '%s — срок %s, %s' % (subject, when, workflow.fmt_date(due_on)),
        'body': brief(request),
        'tone': 'default',
    }


def stage_overdue(request, kind, due_on, days_late):
    """Срок чека или закрывающих документов прошёл."""
    code, _subject, late = _STAGE_DEADLINE_WORDS[kind]
    return {
        'kind': '%s_overdue' % code,
        'title': '%s на %s дн. — срок был %s' % (late, max(1, int(days_late)), workflow.fmt_date(due_on)),
        'body': brief(request),
        'tone': 'warning',
    }


def generated(request, template_name):
    """Заявку по регулярному платежу создал календарь — сообщение ответственному."""
    lines = ['Платёж: %s' % _esc(template_name, MAX_TITLE)]
    if request.get('due_on'):
        lines.append('Срок оплаты: %s' % workflow.fmt_date(request['due_on']))
    lines.append('Заявка уже отправлена на согласование; вы её инициатор — счёт понадобится перед оплатой.')
    return {
        'kind': 'generated',
        'title': 'Создана заявка по регулярному платежу',
        'body': brief(request),
        'telegram': _message('🗓 Оплата счетов — создана заявка по регулярному платежу', request, lines),
    }
