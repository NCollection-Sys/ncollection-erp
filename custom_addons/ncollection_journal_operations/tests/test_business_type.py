# -*- coding: utf-8 -*-
"""R06 (release twelve): the journal Transactions Type is one of Payment / Receipt / Internal Transfer, derived
from the
real transaction and its direction; a manual journal entry on the bank account is NOT relabelled (empty Type)."""
from odoo import Command, fields
from odoo.tests import tagged

from .common import JournalOpsCommon


@tagged('post_install', '-at_install')
class TestBusinessType(JournalOpsCommon):

    def test_types_and_filters(self):
        receipt = self._op(self.bank, 'receipt', 'customer', 100.0, self.customer)
        receipt._nc_mark_as_paid()
        payment = self._op(self.bank, 'payment', 'supplier', 30.0, self.supplier)
        account_op = self._op(self.bank, 'payment', 'account', 12.0, account=self.fees)
        self._bank_line(self.bank, 55.0, 'deposit')
        self._bank_line(self.bank, -7.0, 'charge')
        transfer = self.env['ncollection.internal.transfer'].create({
            'source_journal_id': self.bank.id, 'destination_journal_id': self.bank2.id, 'amount': 40.0, 'memo': 't'})
        transfer.action_post()
        entry = self.env['account.move'].create({
            'move_type': 'entry', 'journal_id': self.company_data['default_journal_misc'].id,
            'date': fields.Date.today(), 'line_ids': [
                Command.create({'account_id': self.bank.default_account_id.id, 'debit': 9.0, 'credit': 0.0}),
                Command.create({'account_id': self.other_income.id, 'debit': 0.0, 'credit': 9.0})]})
        entry.action_post()
        self.env.flush_all()
        Tx = self.env['ncollection.journal.transaction']
        rows = Tx.search([('journal_id', '=', self.bank.id)])
        by_payment = {r.payment_id: r.business_type for r in rows if r.payment_id}
        self.assertEqual(by_payment[receipt], 'receipt')
        self.assertEqual(by_payment[payment], 'payment')
        self.assertEqual(by_payment[account_op], 'payment', 'an Account operation is still a Payment by direction')
        self.assertEqual(by_payment[transfer.source_payment_id], 'transfer')
        bank_rows = rows.filtered(lambda r: r.operation == 'bank')
        self.assertEqual(sorted(bank_rows.mapped('business_type')), ['payment', 'receipt'])
        entry_rows = rows.filtered(lambda r: r.move_id == entry)
        self.assertEqual(len(entry_rows), 1)
        self.assertFalse(entry_rows.business_type, 'a manual entry is not misclassified')
        self.assertIn(entry_rows, Tx.search([('journal_id', '=', self.bank.id), ('business_type', '=', False)]))
        # server-side filter + group by use the same value
        self.assertEqual(set(Tx.search([('journal_id', '=', self.bank.id),
                                        ('business_type', '=', 'transfer')]).mapped('business_type')), {'transfer'})
        groups = Tx.read_group([('journal_id', '=', self.bank.id)], ['amount:sum'], ['business_type'])
        self.assertEqual({g['business_type'] for g in groups}, {'payment', 'receipt', 'transfer', False})

    def test_type_colours_validated_and_in_session_value(self):
        appearance = self.env['ncollection.fin.appearance']._nc_for_company(self.company)
        appearance.txn_receipt_color = '#0b5d1e'
        value = appearance._nc_session_value()
        self.assertEqual(value['txn']['txn_receipt_color'], '#0b5d1e')
        with self.assertRaises(Exception):
            appearance.txn_payment_color = '#ffffaa'          # unreadable: refused
            appearance.flush_recordset()
        appearance.action_reset_defaults()
        self.assertEqual(appearance.txn_receipt_color, '#1e6b45')
