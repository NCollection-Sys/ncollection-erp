# -*- coding: utf-8 -*-
"""R07 (release twelve): Mark as Paid, then Edit (reset to draft), change the amount, confirm, Mark as Paid again.

Production case PBNKMR/2026/00038: paid at 250, edited to 240; the old settlement stayed on the bank (250) and Mark as
Paid refused with "already marked as paid"."""
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import JournalOpsCommon


@tagged('post_install', '-at_install')
class TestEditAfterPaid(JournalOpsCommon):

    def _bank_balance(self, journal):
        lines = self.env['account.move.line'].search([('account_id', '=', journal.default_account_id.id),
                                                      ('parent_state', '=', 'posted')])
        return sum(lines.mapped('balance'))

    def test_edit_a_paid_payment_then_mark_paid_again_for_the_new_amount(self):
        payment = self._op(self.bank, 'payment', 'supplier', 250.0, self.supplier)
        payment._nc_mark_as_paid()
        self.assertEqual(payment.state, 'paid')
        self.assertAlmostEqual(self._bank_balance(self.bank), -250.0)
        with self.assertRaises(UserError):          # idempotent: a second confirmation is refused
            payment._nc_mark_as_paid()

        payment.action_draft()                       # "Edit"
        self.assertEqual(payment.state, 'draft')
        self.assertFalse(payment._nc_settlement_lines(), 'the old settlement must not stay behind')
        self.assertAlmostEqual(self._bank_balance(self.bank), 0.0)

        payment.amount = 240.0
        payment.action_post()
        self.assertEqual(payment.state, 'in_process')
        self.assertTrue(payment.nc_can_mark_paid)
        st_line = payment._nc_mark_as_paid()
        self.assertEqual(payment.state, 'paid')
        self.assertFalse(payment.nc_can_mark_paid)
        self.assertAlmostEqual(st_line.amount, -240.0)
        self.assertEqual(len(payment._nc_settlement_lines()), 1)
        self.assertAlmostEqual(self._bank_balance(self.bank), -240.0)
        for move in (payment.move_id | st_line.move_id):
            self.assertAlmostEqual(sum(move.line_ids.mapped('debit')), sum(move.line_ids.mapped('credit')))

    def test_receipt_edit_without_amount_change(self):
        receipt = self._op(self.bank, 'receipt', 'customer', 100.0, self.customer)
        receipt._nc_mark_as_paid()
        receipt.action_draft()
        receipt.action_post()
        receipt._nc_mark_as_paid()
        self.assertEqual(receipt.state, 'paid')
        self.assertEqual(len(receipt._nc_settlement_lines()), 1)
        self.assertAlmostEqual(self._bank_balance(self.bank), 100.0)
