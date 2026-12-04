"""R13 (release twelve): the bank / cash card shows no separate "Misc. Operations" amount, and hiding it loses nothing.

A posted miscellaneous entry on the journal's account stays in Current Balance and in Transactions and never becomes
pending; genuine pending receipts / payments stay in Pending Balance; settling one removes it exactly once; the card,
the Transactions rows and the General Ledger agree.
"""
from lxml import etree

from odoo import Command, fields
from odoo.tests import tagged

from .common import JournalOpsCommon


@tagged('post_install', '-at_install')
class TestNoSeparateMiscOperations(JournalOpsCommon):

    def _ledger(self, journal):
        lines = self.env['account.move.line'].search(
            [('account_id', '=', journal.default_account_id.id), ('parent_state', '=', 'posted')])
        return round(sum(lines.mapped('balance')), 2)

    def _misc_entry(self, journal, amount, counterpart):
        """A plain journal entry on the bank account: no payment, no bank transaction - Odoo's "Misc. Operations"."""
        move = self.env['account.move'].create({
            'move_type': 'entry', 'journal_id': journal.id, 'date': fields.Date.today(), 'line_ids': [
                Command.create({'account_id': journal.default_account_id.id, 'name': 'misc', 'debit': amount}),
                Command.create({'account_id': counterpart.id, 'name': 'misc', 'credit': amount})]})
        move.action_post()
        return move

    def _rows(self, journal):
        self.env.flush_all()
        return self.env['ncollection.journal.transaction'].search([('journal_id', '=', journal.id)])

    def test_card_hides_the_misc_operations_row_for_every_operations_card(self):
        view = self.env.ref('account.account_journal_dashboard_kanban_view')
        views = self.env['account.journal'].get_views([(view.id, 'kanban')])
        arch = etree.fromstring(views['views']['kanban']['arch'])
        rows = arch.xpath("//div[@id='dashboard_bank_cash_misc_total']/..")
        self.assertEqual(len(rows), 1, "Odoo's row is still there (kept for non-operations cards)")
        self.assertIn('!dashboard.nc_ops', rows[0].get('t-if'), 'never shown on a bank / cash operations card')
        for journal in (self.bank, self.cash, self.env['account.journal'].create(
                {'name': 'Fresh Bank R13', 'type': 'bank', 'code': 'FR13'})):
            self.assertTrue(journal._get_journal_dashboard_data_batched()[journal.id]['nc_ops'], journal.name)

    def test_posted_misc_entry_is_in_balance_and_transactions_never_pending(self):
        self._misc_entry(self.bank, 200.0, self.other_income)
        odoo = self.bank._get_journal_dashboard_data_batched()[self.bank.id]
        self.assertEqual(odoo['nb_misc_operations'], 1, 'Odoo would have shown it as a separate amount')
        figures = self._figures(self.bank)
        self.assertAlmostEqual(figures['balance'], 200.0, msg='in Current Balance')
        self.assertAlmostEqual(figures['balance'], self._ledger(self.bank), msg='= General Ledger')
        self.assertEqual(figures['pending_count'], 0, 'a posted entry is not pending')
        rows = self._rows(self.bank)
        self.assertAlmostEqual(sum(rows.mapped('liquidity_balance')), 200.0, msg='a row of Transactions')

    def test_undo_of_a_direct_payment_nets_to_zero(self):
        """The production pattern: a direct payment (method account = bank account) reversed by a posted entry."""
        method = self.bank2.outbound_payment_method_line_ids[:1]
        method.payment_account_id = self.bank2.default_account_id
        pay = self._op(self.bank2, 'payment', 'supplier', 200.0, self.supplier)
        reversal = pay.move_id._reverse_moves(cancel=True)
        self.assertEqual(reversal.state, 'posted')
        self.assertEqual(self.bank2._get_journal_dashboard_data_batched()[self.bank2.id]['nb_misc_operations'], 1)
        figures = self._figures(self.bank2)
        self.assertAlmostEqual(figures['balance'], 0.0, msg='net bank effect of payment + undo is 0')
        self.assertAlmostEqual(self._ledger(self.bank2), 0.0)
        self.assertEqual(figures['pending_count'], 0)

    def test_pending_in_and_out_then_settle_exactly_once(self):
        self._misc_entry(self.bank, 200.0, self.other_income)
        receipt = self._op(self.bank, 'receipt', 'customer', 762.0, self.customer)
        self._op(self.bank, 'payment', 'supplier', 340.0, self.supplier)
        figures = self._figures(self.bank)
        self.assertAlmostEqual(figures['pending_in'], 762.0)
        self.assertAlmostEqual(figures['pending_out'], -340.0)
        self.assertEqual(figures['pending_count'], 2)
        self.assertAlmostEqual(figures['balance'], 200.0, msg='pending money is not in Current Balance')
        moves_before = self.env['account.move'].search_count([('journal_id', '=', self.bank.id)])
        receipt._nc_mark_as_paid()
        figures = self._figures(self.bank)
        self.assertEqual(figures['pending_count'], 1, 'removed from Pending exactly once')
        self.assertAlmostEqual(figures['pending_in'], 0.0)
        self.assertAlmostEqual(figures['pending_out'], -340.0)
        self.assertAlmostEqual(figures['balance'], 962.0)
        self.assertAlmostEqual(figures['balance'], self._ledger(self.bank))
        self.assertEqual(self.env['account.move'].search_count([('journal_id', '=', self.bank.id)]),
                         moves_before + 1, 'one settlement entry, no duplicate')
        self.assertEqual(receipt.state, 'paid')
        receivable_line = receipt.move_id.line_ids.filtered(
            lambda line: line.account_id.account_type == 'asset_receivable')
        self.assertFalse(receivable_line.reconciled, 'the customer side is untouched by the settlement')
        rows = self._rows(self.bank)
        self.assertAlmostEqual(sum(rows.mapped('liquidity_balance')), self._ledger(self.bank))
