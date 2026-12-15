# -*- coding: utf-8 -*-
"""Откуда ручка «ЭДО водителя» берёт данные. Сеть — только здесь; второй раз ни один источник не заводится.

* Sapar — crm/sapar.driver_documents: документы водителя за месяц, живой ответ.
* CRM — Partners API, driver-search по ИИН: все аккаунты водителя в наших парках (клиент — dial_list.CrmSource).
* Кабинет Fleet — карточка водителя: провайдер ЭДО и с какого числа он выбран (клиент и выбор учётки —
  dial_list.FleetSource). Лимит кабинета — ~22 карточки в минуту на учётку, общий с выгрузками и «Активацией»,
  поэтому спрашиваем редко (rules.provider_is_fresh) и кладём ответ в общий кеш.
"""

from crm import sapar
from dial_list.activation_sources import CrmSource, FleetSource, ParkDenied, SourceError
from fleet_edm.client import FleetClient

SAPAR_TIMEOUT_SEC = 6
CRM_TIMEOUT_SEC = 5
CABINET_TIMEOUT_SEC = 5

# Провайдер ЭДО бывает только у ИП и самозанятых: у сотрудника парка поля в карточке нет.
_NO_PROVIDER_EMPLOYMENT = 'park_employee'


def documents(iin, month):
    """Документы Яндекса водителя за месяц (строки Sapar). Sapar не ответил — SourceError: пустой список значит
    «документов нет», и подменять им молчание нельзя."""
    answer = sapar.driver_documents(iin, month.month, month.year, timeout=SAPAR_TIMEOUT_SEC)
    if not answer['ok']:
        raise SourceError('Sapar не ответил: %s' % str(answer['error'])[:160])
    return answer['yandex']


class Crm(CrmSource):
    @staticmethod
    def _unwrap(payload):
        """Живой ответ driver-search обёрнут в data (замер 09.11.2026), а спецификация CRM рисует поля сразу —
        принимаем оба вида; что это и правда ответ поиска, проверяет accounts."""
        data = CrmSource._unwrap(payload)
        return data if isinstance(data, dict) else payload

    def accounts(self, iin):
        """Аккаунты водителя по ИИН → [(ID водителя, парк)], сначала те, у кого провайдер вероятнее: ИП и
        самозанятые, действующие, с последним заказом. Водителя нет — пустой список; CRM молчит — SourceError."""
        data = self._post('driver-search', {'iin': iin}, CRM_TIMEOUT_SEC)
        rows = (data or {}).get('accounts')
        if data is not None and not isinstance(rows, list):
            raise SourceError('CRM вернула незнакомый ответ на поиск водителя')
        found = [row for row in rows or () if isinstance(row, dict) and row.get('account_id') and row.get('yandex_park_id')]
        found.sort(key=lambda row: str(row.get('last_order_at') or ''), reverse=True)
        found.sort(key=lambda row: (row.get('employment_type') == _NO_PROVIDER_EMPLOYMENT, bool(row.get('is_archive')),
                                    row.get('work_status') != 'working'))
        return [(str(row['account_id']).strip().lower(), str(row['yandex_park_id']).strip().lower()) for row in found]


class _AnswerClient(FleetClient):
    """Клиент кабинета, чьего ответа ждёт человек: отказ 429 тратит попытку, а не минуты ожидания."""
    LOG_LABEL = 'ЭДО водителя'
    THROTTLE_SPENDS_ATTEMPT = True
    NETWORK_RETRY_PAUSE = 0.5


class Cabinet(FleetSource):
    def _connect(self, row):
        return _AnswerClient(row['cookies'], row.get('user_agent'), concurrency=1, max_delay=1.0,
                             timeout=CABINET_TIMEOUT_SEC)

    def card(self, park_id, driver_id):
        """(провайдер, с какого числа выбран «ГГГГ-ММ-ДД» или '') либо None — водителя в этом парке нет или учётке
        туда хода нет. Кабинет не ответил — SourceError."""
        try:
            profile = self.profile(park_id, driver_id)
        except ParkDenied:
            return None
        if profile is None:
            return None
        return FleetClient.card_provider(profile), FleetClient.card_provider_changed_at(profile)
