# -*- coding: utf-8 -*-
"""Необязательная проверка настоящим SQL: PAYMENTS_TEST_PORT — порт локального Postgres.

Правки «Оплаты счетов» 03.12.2026 на схеме раздела (payments.schema):

* поиск реестра находит заявку по примечанию, обоснованию, описанию счёта и по последним четырём
  цифрам карты — как их ни впиши («1234», «•••• 1234», полный номер с пробелами);
* остановку системы (нет договора перед оплатой) реестр и окно заявки подписывают «iCore» для
  всех, а запрос бухгалтера — по-прежнему «Бухгалтерия».

Ход заявки с договором до согласования — test_payments_no_contract_postgres.py и
test_payments_helpdesk_postgres.py. Только 127.0.0.1, своя схема со случайным именем; люди и
компании выдуманы.

    PAYMENTS_TEST_PORT=55433 PGPASSWORD=... python -m pytest tests/test_payments_review_1203_postgres.py
"""
import pytest

from payments import flow, privacy, queries, workflow
from tests.test_payments_no_contract_postgres import (  # noqa: F401 — фикстура db
    ACCOUNTANT, APPROVER, INITIATOR, PORT, accounting_picks, act, db, new_purchase, person, submit)

pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (PAYMENTS_TEST_PORT)')


def found(cur, query):
    _total, rows = queries.list_requests(cur, limit=20, query=query)
    return sorted(row['id'] for row in rows)


def test_search_by_notes_justification_invoice_text_and_card(db):
    with db.cursor() as cur:
        rid = new_purchase(cur, amount=1000)
        actor = person(cur, INITIATOR)
        others = []
        for fields in ({'notes': 'Оплатить через кассу до обеда'}, {'justification': 'Переезд склада'},
                       {'invoice_description': 'Картриджи HP 106A'}):
            other = queries.create_request(cur, fields=dict({'request_kind': 'purchase', 'expense_name': 'Закуп'},
                                                            **fields),
                                           items=[], actor=actor, initiator=actor)
            others.append(other)
        cur.execute("UPDATE payment_requests SET card_last4 = '5678' WHERE id = %s", (rid,))
        with_notes, with_reason, with_invoice = others

        assert found(cur, 'кассу') == [with_notes]
        assert found(cur, 'СКЛАДА') == [with_reason]
        assert found(cur, 'картридж') == [with_invoice]
        for query in ('5678', '•••• 5678', '*5678', '4400 4302 1234 5678', '4400-4302-1234-5678'):
            assert found(cur, query) == [rid], query
        assert found(cur, '5679') == []
        assert found(cur, '45678') == [], 'пять цифр — не карта'
        # Номер заявки ищется как прежде, и четыре цифры его не перебивают.
        assert found(cur, str(with_notes)) == [with_notes]


def test_system_stop_is_signed_icore_and_the_accountant_as_accounting(db):
    with db.cursor() as cur:
        rid = new_purchase(cur, amount=900000, no_contract=True)
        cur.execute("INSERT INTO payment_contracts (counterparty_id, number, status) VALUES (%s, '12', 'active') "
                    "RETURNING id", (queries.read_request(cur, rid)['counterparty_id'],))
        contract = cur.fetchone()[0]
        queries.update_request_fields(cur, rid, {'contract_id': contract, 'no_contract': False})
        submit(cur, rid)
        accounting_picks(cur, rid)
        cur.execute("UPDATE payment_contracts SET status = 'terminated' WHERE id = %s", (contract,))
        act(cur, rid, workflow.KIND_APPROVAL, 'approve', APPROVER)

        # Перед оплатой счёт остановила система: подпись «iCore» — и в реестре, и в окне заявки.
        row = queries.read_request(cur, rid)
        assert (row['clarify_from'], row['clarify_by_name'], row['clarify_by_system']) == (
            workflow.KIND_INVOICE, 'iCore', True)
        _total, rows = queries.list_requests(cur, limit=5, query=str(rid))
        assert privacy.hide_in_row(rows[0])['clarify_by_name'] == 'iCore'
        initiation = queries.read_subtask(cur, rid, workflow.KIND_INITIATION)
        assert privacy.hide_in_subtask(dict(initiation), workflow.METHOD_INVOICE)['clarify_by_name'] == 'iCore'

        # Ответ «Без договора» — и бухгалтер сам запрашивает договор: подпись — подразделение.
        queries.update_request_fields(cur, rid, {'contract_id': None, 'no_contract': True})
        submit(cur, rid)
        act(cur, rid, workflow.KIND_INVOICE, 'request_info', ACCOUNTANT, reason='contract_required')
        row = queries.read_request(cur, rid)
        assert (row['clarify_by_name'], row['clarify_by_system']) == ('Счётова Сауле', False)
        assert privacy.hide_in_row(row)['clarify_by_name'] == workflow.ROLE_LABELS[workflow.ROLE_ACCOUNTING]
        initiation = queries.read_subtask(cur, rid, workflow.KIND_INITIATION)
        assert privacy.hide_in_subtask(dict(initiation), workflow.METHOD_INVOICE)['clarify_by_name'] == \
            workflow.ROLE_LABELS[workflow.ROLE_ACCOUNTING]


def test_answer_to_the_approver_needs_the_contract_too(db):
    """Утверждающий вернул на доработку счёт свыше порога, ушедший к нему ещё до правила 03.12.2026 — без
    договора и без отметки. Согласование впереди (этап ждёт ответа): без договора ответ к нему не уйдёт, и
    окно заявки называет это заранее; с «Без договора» — уходит, этап снова открыт."""
    with db.cursor() as cur:
        rid = new_purchase(cur, amount=900000, no_contract=True)
        submit(cur, rid)
        accounting_picks(cur, rid)
        cur.execute('UPDATE payment_requests SET no_contract = FALSE WHERE id = %s', (rid,))
        act(cur, rid, workflow.KIND_APPROVAL, 'return', APPROVER, comment='Уточните сроки поставки')
        assert queries.read_subtask(cur, rid, workflow.KIND_APPROVAL)['state'] == 'waiting'
        row = queries.read_request(cur, rid)
        assert flow.answer_problems(cur, row) == [workflow.contract_missing_text(row)]
        with pytest.raises(flow.FlowError) as refused:
            submit(cur, rid)
        assert 'не может быть отправлен на согласование' in refused.value.missing[-1]

        queries.update_request_fields(cur, rid, {'no_contract': True})
        assert flow.answer_problems(cur, queries.read_request(cur, rid)) == []
        assert submit(cur, rid)['next'] == workflow.KIND_APPROVAL
        assert queries.read_subtask(cur, rid, workflow.KIND_APPROVAL)['state'] == 'open'
