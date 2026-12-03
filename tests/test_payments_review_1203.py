# -*- coding: utf-8 -*-
"""«Оплата счетов», правки 03.12.2026 — без базы, чтобы ловил CI.

* поиск по номеру карты (последние четыре цифры) и по примечаниям — дополнения #179;
* договор у счёта свыше 300 000 ₸ — до согласования, а не только перед оплатой (ТЗ Колкомбаевой);
* недочёты разбора роликов 02.12.2026: «№№» в номерах, подпись «iCore» у остановок системы, получение
  услуги без количества, вымышленный ответственный в образце импорта, колонка доски Helpdesk IT.

Ход заявки на настоящем SQL — test_payments_review_1203_postgres.py, test_payments_no_contract_postgres.py
и test_payments_helpdesk_postgres.py (в CI пропускаются).
"""
import unittest
from datetime import date
from decimal import Decimal

from payments import fixed, notify, privacy, queries, workflow as wf
from payments.web import ApiError, as_doc_number


# ─── Поиск по карте и примечаниям ────────────────────────────────────────────

class CardQueryTests(unittest.TestCase):
    def test_last_four_digits_in_any_spelling(self):
        for query, last4 in (('1234', '1234'), (' 1234 ', '1234'), ('•••• 1234', '1234'), ('*1234', '1234'),
                             ('**** 1234', '1234'), ('·· 1234', '1234'), ('4400 4302 1234 5678', '5678'),
                             ('4400-4302-1234-5678', '5678'), ('4400.4302.1234.5678', '5678'),
                             ('4400430212345678', '5678'), ('1234567890123', '0123'),
                             ('1234567890123456789', '6789')):
            with self.subTest(query):
                self.assertEqual(queries._card_last4_query(query), last4)

    def test_other_queries_are_not_a_card(self):
        for query in ('', None, '123', '12345', '123456789012', '12345678901234567890', 'СЧ-1234', '№1234',
                      'аренда', '12 34 аренда'):
            with self.subTest(query):
                self.assertIsNone(queries._card_last4_query(query))

    def test_search_covers_notes_and_the_card(self):
        params = {}
        where = queries._filter_clause(params, query='•••• 1234')
        self.assertEqual(params['card4'], '1234')
        for column in ('r.notes', 'r.justification', 'r.invoice_description'):
            with self.subTest(column):
                self.assertIn("COALESCE(%s, '') ILIKE %%(like)s" % column, where)
        self.assertIn('r.card_last4 = %(card4)s', where)
        params = {}
        queries._filter_clause(params, query='аренда')
        self.assertIsNone(params['card4'], 'не карта — сравнение с NULL ничего не находит')


# ─── Знак «№» в номерах ──────────────────────────────────────────────────────

class NumberSignTests(unittest.TestCase):
    def test_plain_number(self):
        for raw, plain in (('12', '12'), ('№12', '12'), ('№ 12/А', '12/А'), ('№№12', '12'), (' № № 7 ', '7'),
                           ('#7', '7'), ('N° 5', '5'), ('Nº5', '5'), ('12№', '12№'), ('N5', 'N5'),
                           ('СЧ-77', 'СЧ-77'), (None, ''), ('', ''), (42, '42')):
            with self.subTest(raw):
                self.assertEqual(wf.plain_number(raw), plain)

    def test_document_number_field(self):
        self.assertEqual(as_doc_number('№ 12', 'Номер договора', required=True), '12')
        self.assertEqual(as_doc_number('  СЧ-77 ', 'invoice_number'), 'СЧ-77')
        self.assertIsNone(as_doc_number('№', 'Номер Приказа'))
        self.assertIsNone(as_doc_number('', 'Номер Приказа'))
        with self.assertRaises(ApiError) as caught:
            as_doc_number(' № ', 'Номер договора', required=True)
        self.assertEqual(str(caught.exception), 'Заполните поле «Номер договора»')
        with self.assertRaises(ApiError):
            as_doc_number('1' * 101, 'Номер договора')

    def test_contract_gate_names_the_number_once(self):
        _ok, reason = wf.contract_gate(Decimal('450000'), {'number': '№ 12', 'status': 'terminated'})
        self.assertIn('Договор №12 имеет статус «Расторгнут»', reason)


# ─── Договор до согласования ─────────────────────────────────────────────────

class ContractGateStageTests(unittest.TestCase):
    def test_stage_says_where_the_invoice_does_not_go(self):
        ok, approval = wf.contract_gate(Decimal('450000'), None, stage=wf.GATE_APPROVAL)
        self.assertFalse(ok)
        self.assertIn('Договор не указан — до этого счёт не может быть отправлен на согласование. ', approval)
        self.assertTrue(approval.endswith(wf.CONTRACT_FIX))
        _ok, payment = wf.contract_gate(Decimal('450000'), None)
        self.assertIn('Договор не указан — до этого счёт не может быть передан в оплату. ', payment)
        _ok, regular = wf.contract_gate(Decimal('450000'), None, regular=True, stage=wf.GATE_APPROVAL)
        self.assertTrue(regular.endswith(wf.CONTRACT_FIX_REGULAR))

    def test_expired_contract_on_the_invoice_date(self):
        contract = {'number': '12', 'status': 'active', 'ends_on': date(2026, 11, 1)}
        ok, reason = wf.contract_gate(Decimal('450000'), contract, on_date='2026-11-10', stage=wf.GATE_APPROVAL)
        self.assertFalse(ok)
        self.assertIn('Договор №12 просрочен: срок действия истёк 01.11.2026, и счёт не может быть отправлен '
                      'на согласование.', reason)
        self.assertEqual(wf.contract_gate(Decimal('450000'), contract, on_date='2026-10-31'), (True, None),
                         'дата счёта строкой — та же дата')

    def test_threshold_is_strict_and_no_contract_passes(self):
        self.assertEqual(wf.contract_gate(Decimal('300000'), None, stage=wf.GATE_APPROVAL), (True, None))
        self.assertFalse(wf.contract_gate(Decimal('300000.01'), None, stage=wf.GATE_APPROVAL)[0])
        self.assertEqual(wf.contract_gate(Decimal('9000000'), None, no_contract=True, stage=wf.GATE_APPROVAL),
                         (True, None))


# ─── Подпись «iCore» у остановок системы ─────────────────────────────────────

class SystemSignatureTests(unittest.TestCase):
    def test_board_row(self):
        row = {'clarify_from': wf.KIND_INVOICE, 'clarify_by_name': wf.SYSTEM_NAME, 'clarify_by_system': True}
        self.assertEqual(privacy.hide_in_row(dict(row))['clarify_by_name'], 'iCore')
        asked = dict(row, clarify_by_name='Счётова Сауле', clarify_by_system=False)
        self.assertEqual(privacy.hide_in_row(asked)['clarify_by_name'], wf.ROLE_LABELS[wf.ROLE_ACCOUNTING])

    def test_initiator_step(self):
        stop = {'kind': wf.KIND_INITIATION, 'clarify_by': None, 'clarify_by_name': wf.SYSTEM_NAME,
                'clarify_reason': 'contract_required'}
        self.assertEqual(privacy.hide_in_subtask(dict(stop), wf.METHOD_INVOICE)['clarify_by_name'], 'iCore')
        asked = dict(stop, clarify_by=50, clarify_by_name='Счётова Сауле')
        hidden = privacy.hide_in_subtask(asked, wf.METHOD_INVOICE)
        self.assertEqual((hidden['clarify_by'], hidden['clarify_by_name']),
                         (None, wf.ROLE_LABELS[wf.ROLE_ACCOUNTING]))

    def test_department_step(self):
        step = {'kind': wf.KIND_INVOICE, 'assignee_id': 50, 'assignee_name': 'Счётова Сауле', 'clarify_by': None,
                'clarify_by_name': wf.SYSTEM_NAME}
        hidden = privacy.hide_in_subtask(dict(step), wf.METHOD_INVOICE)
        self.assertEqual((hidden['assignee_name'], hidden['clarify_by_name']),
                         (wf.ROLE_LABELS[wf.ROLE_ACCOUNTING], 'iCore'))
        # Человек с номером, даже под именем «iCore», — подразделение.
        named = privacy.hide_in_subtask(dict(step, clarify_by=50), wf.METHOD_INVOICE)
        self.assertEqual(named['clarify_by_name'], wf.ROLE_LABELS[wf.ROLE_ACCOUNTING])


# ─── Получение услуги ────────────────────────────────────────────────────────

class ServiceReceivingTests(unittest.TestCase):
    def test_service_receiving_asks_for_the_act_not_the_quantity(self):
        brief = wf.subtask_brief(wf.KIND_RECEIVING, {'object_type': wf.OBJECT_SERVICE})
        self.assertEqual(brief, wf.RECEIVING_BRIEF_SERVICE)
        self.assertNotIn('количеств', brief.lower())
        self.assertIn('акт выполненных работ', brief)
        goods = wf.subtask(wf.KIND_RECEIVING)['brief']
        self.assertIn('количество', goods)
        self.assertEqual(wf.subtask_brief(wf.KIND_RECEIVING, {'object_type': wf.OBJECT_GOODS}), goods)
        self.assertEqual(wf.subtask_brief(wf.KIND_RECEIVING), goods)
        self.assertEqual(wf.subtask_brief(wf.KIND_APPROVAL, {'object_type': wf.OBJECT_SERVICE}),
                         wf.subtask(wf.KIND_APPROVAL)['brief'])

    def test_telegram_task_uses_the_same_words(self):
        request = {'id': 7, 'expense_name': 'Уборка офиса', 'object_type': wf.OBJECT_SERVICE,
                   'amount': Decimal('50000')}
        message = notify.task(request, {'kind': wf.KIND_RECEIVING})['telegram']
        self.assertIn(wf.RECEIVING_BRIEF_SERVICE, message)
        self.assertNotIn('количество', message)


# ─── Образец импорта и доска Helpdesk IT ─────────────────────────────────────

class SampleAndCaptionTests(unittest.TestCase):
    def test_sample_responsible_is_made_up(self):
        header, *rows = fixed.template_sample_rows()
        column = header.index('Ответственный')
        self.assertEqual({row[column] for row in rows}, {fixed.SAMPLE_RESPONSIBLE})
        self.assertEqual(fixed.SAMPLE_RESPONSIBLE, 'Иванов Иван')

    def test_helpdesk_column_says_where_the_request_went(self):
        self.assertEqual(wf.COLUMN_CAPTIONS[wf.BOARD_HELPDESK]['offers'], 'Переданы в бухгалтерию')


if __name__ == '__main__':
    unittest.main()
