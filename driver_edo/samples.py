# -*- coding: utf-8 -*-
"""Тестовые водители ручки «ЭДО водителя».

Договор с Syntony: «вы даёте тестовый ИИН с известными статусами, мы гоняем сценарии ТЗ на тестовых номерах». ИИН
настоящие по форме, но дата рождения — 31.12.2030: живого человека с таким нет и не будет. Ответ собран из тех же
правил (rules.py), что и настоящий, месяцы — всегда три последних закрытых; ни Sapar, ни CRM, ни кабинет по ним не
спрашиваем. В ответе стоит "test": true.
"""

from datetime import timedelta

from dial_list import signing

from . import rules, service

PAPER = 'Бумажный документооборот'
NOT_FOUND = '301231500014'
WAITING = '301231500024'
SIGNS_ON_REFRESH = '301231500034'
NOT_ON_SAPAR = '301231500044'
SAPAR_SILENT = '301231500054'
EXPIRED = '301231500064'

# ИИН → что это за водитель. Тексты — для документа партнёру, набор сторожит тест.
TITLES = {
    NOT_FOUND: 'водителя нет',
    WAITING: 'перешёл на Sapar первого числа последнего закрытого месяца, АВР ждёт подписи',
    SIGNS_ON_REFRESH: 'только что подписал: без refresh — «ждёт подписи», с refresh — «подписан»',
    NOT_ON_SAPAR: 'не на Sapar, все месяцы — у другого провайдера',
    SAPAR_SILENT: 'Sapar не отвечает: с refresh — failed и последние известные статусы',
    EXPIRED: 'срок подписания истёк — случай для оператора',
}


def answer(iin, *, refresh, now):
    """Ответ тестового водителя или None — ИИН не тестовый."""
    if iin not in TITLES:
        return None
    outcome = service.DONE if refresh else service.SKIPPED
    checked_at = now if refresh else now - timedelta(minutes=40)
    if iin == NOT_FOUND:
        return service.empty('not_found', outcome, rules.iso(checked_at), test=True)
    months = rules.closed_months(now)
    since, last = months[0], rules.WAITING_DRIVER
    older = rules.NO_RECORD
    if iin == SIGNS_ON_REFRESH and refresh:
        last = rules.SIGNED
    if iin == EXPIRED:
        since, last, older = signing.shift_month(months[-1], -1), 'expired', rules.SIGNED
    if iin == SAPAR_SILENT and refresh:
        outcome, checked_at = service.FAILED, now - timedelta(minutes=40)
    if iin == NOT_ON_SAPAR:
        last = rules.NO_RECORD
    today = now.astimezone(rules.PERIOD_TZ).date()
    entries = {}
    for month, status in zip(months, (last, older, older)):
        signed = today if month == months[0] else signing.shift_month(month, 1).replace(day=10)
        entries[month] = {'status': status, 'signed_at': signed.isoformat() if status == rules.SIGNED else None,
                          'checked_at': checked_at}
    info = {'name': PAPER if iin == NOT_ON_SAPAR else 'Sapar', 'on_sapar': iin != NOT_ON_SAPAR,
            'since': None if iin == NOT_ON_SAPAR else since, 'since_read': True, 'previous': PAPER,
            'checked_at': checked_at}
    return {'status': 'ok', 'refresh': outcome, 'refreshed_at': rules.refreshed_at(months, entries),
            'driver': rules.driver(info), 'acts': rules.acts(months, entries, info), 'test': True}
