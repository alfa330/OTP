# -*- coding: utf-8 -*-
"""ЭДО водителя: чистые правила — без базы и сети.

Три вопроса, на которые отвечает модуль:

1. Какие месяцы показать — три последних закрытых: АВР за текущий месяц ещё нет ни у кого.

2. Какой статус у месяца. У водителя за месяц 2–13 документов Яндекса, а ответ нужен один. Ждёт подписи хотя бы один
   документ — «ждёт водителя»: ему есть что подписать, и это главное. Иначе — худший из статусов, как в «Обзвоне»
   (signing.SIGN_RANK): «подписано» говорим, только когда подписано всё.

3. Чей это месяц. Есть документы в Sapar — месяц в Sapar, что бы ни говорила дата. Нет — решает дата перехода из
   карточки: месяц, который кончился до неё, подписывают у прежнего провайдера. Месяц самого перехода считается за
   Sapar, как просит договор с партнёром; если документов за него в Sapar нет, они могли остаться у прежнего
   (статья вики «Смена провайдера»), — партнёру это сказано в документе.

Не знаем — так и говорим: provider месяца null, on_sapar null. «Не удалось узнать» и «не на Sapar» — разные ответы
водителю, и подменять первый вторым нельзя.
"""

from datetime import datetime, timedelta

from dial_list import signing
from dial_list.activation import is_sapar

PERIOD_TZ = signing.PERIOD_TZ
MONTHS = 3

SAPAR, PREVIOUS = 'sapar', 'previous'

# Коды статусов — договор: те же слова и тот же смысл, что у CRM (Partners API, edo-act-status). Её manual_signed
# («оператор отметил подписание вручную») здесь не бывает: отметка живёт в CRM, а не в Sapar.
WAITING_DRIVER = 'waiting_driver'
WAITING_YANDEX = 'waiting_yandex'
SIGNED = 'signed'
NOT_SIGNED = 'not_signed'          # статус документа Sapar, которого мы не знаем
NO_RECORD = 'no_edo_record'        # водитель есть, а документов за месяц в Sapar нет
ACT_STATUS = {
    signing.SIGNED: SIGNED,
    signing.PROCESSING: WAITING_YANDEX,
    signing.UNSIGNED: WAITING_DRIVER,
    signing.NOT_FORMED: 'not_created',
    signing.EXPIRED: 'expired',
    signing.REJECTED: 'rejected',
}
STATUSES = tuple(ACT_STATUS.values()) + (NOT_SIGNED, NO_RECORD)

# Сколько верим карточке Fleet. На Sapar переходят один раз: обратно почти не возвращаются. Кто ещё не перешёл — может
# перейти сегодня: при refresh переспрашиваем, если ответу больше четверти часа.
ON_SAPAR_FRESH = timedelta(days=7)
OFF_SAPAR_FRESH = timedelta(hours=24)
OFF_SAPAR_FRESH_REFRESH = timedelta(minutes=15)


def closed_months(now):
    """Три последних закрытых месяца (первые числа), новые первыми. now — с поясом."""
    current = signing.month_start(now.astimezone(PERIOD_TZ).date())
    return [signing.shift_month(current, -back) for back in range(1, MONTHS + 1)]


def month_key(month):
    return month.strftime('%Y-%m')


def act_entry(documents, checked_at):
    """Документы Sapar за месяц → что храним и показываем: статус, дата подписи, когда спросили."""
    status = act_status(documents)
    return {'status': status, 'signed_at': _signed_on(documents, status), 'checked_at': checked_at}


def act_status(documents):
    if not documents:
        return NO_RECORD
    words = [str((document or {}).get('Status') or '').strip() for document in documents]
    waiting = [word for word in words if signing.group_of(word) == signing.UNSIGNED]
    if any(word in signing.SAPAR_STATUS_GROUP for word in waiting):
        return WAITING_DRIVER
    if waiting:
        return NOT_SIGNED
    return ACT_STATUS[signing.aggregate(documents)]


def _signed_on(documents, status):
    """Когда водитель подписал (дата по Алматы): последняя из подписей. Нет времени хотя бы у одной — None."""
    if status not in (SIGNED, WAITING_YANDEX):
        return None
    moments = [signing.driver_sign_time(document) for document in documents]
    return max(moments).astimezone(PERIOD_TZ).date().isoformat() if all(moments) else None


# ── Провайдер водителя ──────────────────────────────────────────────────────

def provider_of(cards):
    """Что известно о провайдере водителя: {'name', 'on_sapar', 'since', 'previous', 'checked_at'} или None.

    cards — карточки его аккаунтов из кеша (store.load_cards). Провайдер у человека один: Яндекс меняет его сразу всем
    профилям, — поэтому верим карточке, которую спросили последней. Пустое имя — ответ: у сотрудника парка
    провайдера нет вовсе; но если другой аккаунт его называет, верим названному.
    """
    cards = sorted(cards, key=lambda card: card['checked_at'], reverse=True)
    if not cards:
        return None
    current = next((card for card in cards if card['provider']), cards[0])
    on_sapar = is_sapar(current['provider'])
    previous = current['provider'] or None
    if on_sapar:
        others = [card['provider'] for card in cards if card['provider'] and not is_sapar(card['provider'])]
        previous = current['previous'] or (others[0] if others else None)
    return {'name': current['provider'], 'on_sapar': on_sapar, 'since': current['since'] if on_sapar else None,
            'since_read': current['since_read'], 'previous': previous, 'checked_at': current['checked_at']}


def provider_is_fresh(info, now, *, refresh):
    """Хватит ли того, что знаем, или пора спросить карточку."""
    if info is None:
        return False
    age = now - info['checked_at']
    if info['on_sapar']:
        return info['since_read'] and age < ON_SAPAR_FRESH
    return age < (OFF_SAPAR_FRESH_REFRESH if refresh else OFF_SAPAR_FRESH)


# ── Ответ ───────────────────────────────────────────────────────────────────

def month_provider(month, entry, info, first_seen):
    """Чей АВР за месяц: 'sapar', 'previous' или None — узнать не удалось.

    entry — что известно о месяце из Sapar; first_seen — самый ранний из показанных месяцев с документами в Sapar: с
    него водитель там заведомо есть, даже если карточка молчит или даты в ней нет."""
    if entry and entry['status'] != NO_RECORD:
        return SAPAR
    since = info['since'] if info else None
    if since:
        return SAPAR if signing.shift_month(month, 1) > since else PREVIOUS
    if first_seen and month >= first_seen:
        return SAPAR
    if info and not info['on_sapar'] and info['name']:
        return PREVIOUS
    return None


def acts(months, entries, info):
    seen = [month for month in months if entries.get(month) and entries[month]['status'] != NO_RECORD]
    first_seen = min(seen) if seen else None
    result = []
    for month in months:
        entry = entries.get(month)
        provider = month_provider(month, entry, info, first_seen)
        known = entry if entry and provider != PREVIOUS else {}
        result.append({'month': month_key(month), 'provider': provider, 'status': known.get('status'),
                       'signed_at': known.get('signed_at')})
    return result


def driver(info):
    """Блок driver ответа. on_sapar null — карточку узнать не удалось."""
    if info is None:
        return {'on_sapar': None, 'sapar_since': None, 'previous_provider': None, 'provider_checked_at': None}
    return {'on_sapar': info['on_sapar'], 'sapar_since': info['since'].isoformat() if info['since'] else None,
            'previous_provider': info['previous'], 'provider_checked_at': iso(info['checked_at'])}


def refreshed_at(months, entries):
    """Когда показанные статусы последний раз сверяли с Sapar — по самому давнему из них."""
    moments = [entries[month]['checked_at'] for month in months if entries.get(month)]
    return iso(min(moments)) if len(moments) == len(months) else None


def iso(moment):
    if not isinstance(moment, datetime):
        return None
    return moment.astimezone(PERIOD_TZ).replace(microsecond=0).isoformat()
