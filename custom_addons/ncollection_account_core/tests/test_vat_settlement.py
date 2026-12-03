# -*- coding: utf-8 -*-
"""R10 (release twelve): automatic VAT net settlement on a reference ledger - every figure read from journal items."""
from datetime import date

from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

START = date(2026, 1, 1)


@tagged('post_install', '-at_install')
class TestVatSettlement(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Account = cls.env['account.account']
        cls.output_vat = Account.create({'name': 'Output VAT t', 'code': 'VT201', 'account_type': 'liability_current'})
        cls.input_vat = Account.create({'name': 'Input VAT t', 'code': 'VT101', 'account_type': 'asset_current'})
        cls.vat_payable = Account.create({'name': 'VAT Payable t', 'code': 'VT202',
                                         'account_type': 'liability_current'})
        cls.vat_receivable = Account.create({'name': 'VAT Receivable t', 'code': 'VT102',
                                             'account_type': 'asset_current'})
        cls.group = cls.env['account.tax.group'].create({
            'name': 'VAT 5% (test)', 'tax_payable_account_id': cls.vat_payable.id,
            'tax_receivable_account_id': cls.vat_receivable.id})

        def tax(name, use, account, factor=100.0, amount=5.0):
            rep = [Command.create({'repartition_type': 'base'}),
                   Command.create({'repartition_type': 'tax', 'factor_percent': factor, 'account_id': account.id})]
            if factor < 100:
                rep.append(Command.create({'repartition_type': 'tax', 'factor_percent': 100 - factor}))
            return cls.env['account.tax'].create({
                'name': name, 'amount': amount, 'type_tax_use': use, 'tax_group_id': cls.group.id,
                'invoice_repartition_line_ids': rep,
                'refund_repartition_line_ids': [Command.create(dict(c[2])) for c in rep]})

        cls.sale_tax = tax('Out 5% t', 'sale', cls.output_vat)
        cls.purchase_tax = tax('In 5% t', 'purchase', cls.input_vat)
        cls.half_recoverable = tax('In 5% half t', 'purchase', cls.input_vat, factor=50.0)
        cls.zero_tax = tax('Zero t', 'sale', cls.output_vat, amount=0.0)
        cls.group.write({'nc_vat_auto_settle': True, 'nc_vat_settle_start': START,
                         'nc_vat_settle_journal_id': cls.company_data['default_journal_misc'].id})

    # ---------------------------------------------------------------- helpers
    def _doc(self, move_type, amount, tax, day=date(2026, 3, 1), currency=None, post=True):
        move = self.env['account.move'].create({
            'move_type': move_type, 'partner_id': self.partner_a.id, 'invoice_date': day, 'date': day,
            'currency_id': (currency or self.env.company.currency_id).id,
            'invoice_line_ids': [Command.create({'name': 'x', 'quantity': 1, 'price_unit': amount,
                                                 'tax_ids': [Command.set(tax.ids)]})]})
        if post:
            move.action_post()
        return move

    def _bal(self, account):
        lines = self.env['account.move.line'].search(
            [('account_id', '=', account.id), ('parent_state', '=', 'posted')])
        return round(sum(lines.mapped('balance')), 2)

    def _check(self, payable, receivable):
        """payable as a liability (positive = owed), receivable as an asset; input/output cleared."""
        self.assertAlmostEqual(-self._bal(self.vat_payable), payable)
        self.assertAlmostEqual(self._bal(self.vat_receivable), receivable)
        self.assertAlmostEqual(self._bal(self.output_vat), 0.0)
        self.assertAlmostEqual(self._bal(self.input_vat), 0.0)
        self.assertFalse(payable and receivable, 'never both at once')

    def _all_balanced(self):
        for move in self.env['account.move'].search([('nc_vat_settlement_group_id', '=', self.group.id)]):
            self.assertAlmostEqual(sum(move.line_ids.mapped('debit')), sum(move.line_ids.mapped('credit')))
            self.assertFalse(move.line_ids.tax_tag_ids, 'a settlement never carries tax grids')
            self.assertFalse(move.line_ids.tax_ids or move.line_ids.tax_line_id)

    # ---------------------------------------------------------------- scenarios
    def test_sale_purchase_net_payable_then_receivable_and_back(self):
        sale = self._doc('out_invoice', 1000.0, self.sale_tax)              # output 50
        self.assertEqual(len(sale.nc_vat_settlement_ids), 1)
        self._check(payable=50.0, receivable=0.0)
        self._doc('in_invoice', 600.0, self.purchase_tax)                    # input 30 -> net payable 20
        self._check(payable=20.0, receivable=0.0)
        self._doc('in_invoice', 1000.0, self.purchase_tax)                   # input 50 -> net receivable 30
        self._check(payable=0.0, receivable=30.0)
        self._doc('out_invoice', 2000.0, self.sale_tax)                      # output 100 -> net payable 70
        self._check(payable=70.0, receivable=0.0)
        self._all_balanced()

    def test_credit_note_reverses_its_share(self):
        self._doc('out_invoice', 1000.0, self.sale_tax)
        self._doc('out_refund', 400.0, self.sale_tax)                        # -20
        self._check(payable=30.0, receivable=0.0)
        self._doc('in_refund', 200.0, self.purchase_tax)                     # purchase refund: input -10 -> +10 owed
        self._check(payable=40.0, receivable=0.0)
        self._all_balanced()

    def test_reopen_reverses_settlement_and_reposting_settles_new_amount(self):
        self._doc('in_invoice', 1000.0, self.purchase_tax)                   # receivable 50
        sale = self._doc('out_invoice', 600.0, self.sale_tax)                # output 30 -> receivable 20
        self._check(payable=0.0, receivable=20.0)
        sale.button_draft()
        settlement = sale.nc_vat_settlement_ids.filtered(lambda m: not m.reversed_entry_id)
        self.assertTrue(settlement.nc_vat_settlement_reversed)
        self._check(payable=0.0, receivable=50.0)
        sale.invoice_line_ids.price_unit = 2000.0                            # output 100 -> payable 50
        sale.action_post()
        self._check(payable=50.0, receivable=0.0)
        self._all_balanced()

    def test_idempotent_repeated_settlement(self):
        sale = self._doc('out_invoice', 1000.0, self.sale_tax)
        sale._nc_vat_settle()
        sale._nc_vat_settle()
        self.assertEqual(len(sale.nc_vat_settlement_ids), 1)
        self._check(payable=50.0, receivable=0.0)

    def test_non_recoverable_share_and_zero_rated(self):
        self._doc('out_invoice', 1000.0, self.sale_tax)                      # 50 owed
        self._doc('in_invoice', 1000.0, self.half_recoverable)               # 25 recoverable, 25 cost
        self._check(payable=25.0, receivable=0.0)
        zero = self._doc('out_invoice', 500.0, self.zero_tax)
        self.assertFalse(zero.nc_vat_settlement_ids, 'nothing to settle on a zero-rated sale')
        self._check(payable=25.0, receivable=0.0)

    def test_before_start_date_is_never_settled(self):
        old = self._doc('out_invoice', 1000.0, self.sale_tax, day=date(2025, 12, 31))
        self.assertFalse(old.nc_vat_settlement_ids)
        self.assertAlmostEqual(self._bal(self.output_vat), -50.0, msg='history stays where it was')

    def test_multi_currency_settles_booked_company_amount(self):
        currency = self.setup_other_currency('EUR', rounding=0.01, rates=[('2026-01-01', 2.0)])
        sale = self._doc('out_invoice', 1000.0, self.sale_tax, currency=currency)   # 50 EUR = 25 company
        booked = -sum(sale.line_ids.filtered('tax_line_id').mapped('balance'))
        self._check(payable=booked, receivable=0.0)
        self.assertAlmostEqual(booked, 25.0)

    def test_configuration_is_validated_and_frozen_once_used(self):
        with self.assertRaises(ValidationError):
            self.env['account.tax.group'].create({'name': 'Incomplete', 'nc_vat_auto_settle': True})
        self._doc('out_invoice', 100.0, self.sale_tax)
        with self.assertRaises(UserError):
            self.group.nc_vat_settle_start = date(2026, 6, 1)

    def test_tax_report_figures_unchanged(self):
        """The tax return reads tax lines (tax_line_id / tags) - the settlement adds none, so the VAT of the period
        read the tax way is exactly the documents' VAT."""
        self._doc('out_invoice', 1000.0, self.sale_tax)
        self._doc('in_invoice', 600.0, self.purchase_tax)
        tax_lines = self.env['account.move.line'].search([('tax_line_id.tax_group_id', '=', self.group.id),
                                                          ('parent_state', '=', 'posted')])
        self.assertAlmostEqual(sum(tax_lines.mapped('balance')), -20.0)
        self.assertFalse(tax_lines.move_id.filtered('nc_vat_settlement_group_id'))

    def test_settlement_entry_cannot_be_reopened_reversed_or_deleted_by_hand(self):
        sale = self._doc('out_invoice', 1000.0, self.sale_tax)
        settlement = sale.nc_vat_settlement_ids
        with self.assertRaises(UserError):
            settlement.button_draft()
        wizard = self.env['account.move.reversal'].with_context(
            active_model='account.move', active_ids=settlement.ids).create({'journal_id': settlement.journal_id.id})
        with self.assertRaises(UserError):
            wizard.reverse_moves()
        with self.assertRaises(UserError):
            settlement.unlink()
        self._check(payable=50.0, receivable=0.0)

    def test_payable_and_receivable_must_be_current_accounts(self):
        bad = self.env['account.account'].create({'name': 'AR t', 'code': 'VT900', 'account_type': 'asset_receivable',
                                                  'reconcile': True})
        with self.assertRaises(ValidationError):
            self.env['account.tax.group'].create({
                'name': 'Bad group', 'nc_vat_auto_settle': True, 'nc_vat_settle_start': START,
                'tax_payable_account_id': self.vat_payable.id, 'tax_receivable_account_id': bad.id,
                'nc_vat_settle_journal_id': self.company_data['default_journal_misc'].id})

    # ---------------------------------------------------------------- R11 drilldown
    def test_detail_reconciles_to_the_ledger(self):
        self._doc('out_invoice', 1000.0, self.sale_tax)                     # +50 owed
        self._doc('in_invoice', 400.0, self.purchase_tax)                    # -20
        self._doc('out_refund', 200.0, self.sale_tax)                        # -10 -> payable 20
        action = self.env['ncollection.vat.position.detail'].nc_open_for(
            self.vat_payable, self.env.company, date(2026, 12, 31), date(2026, 1, 1))
        detail = self.env['ncollection.vat.position.detail'].browse(action['res_id'])
        self.assertAlmostEqual(detail.closing, self._bal(self.vat_payable))
        self.assertAlmostEqual(detail.opening + sum(detail.line_ids.mapped('balance')), detail.closing)
        self.assertAlmostEqual(detail.output_vat, -40.0, msg='sales 50 less the credit note 10, as credits')
        self.assertAlmostEqual(detail.input_vat, 20.0)
        self.assertTrue(all(line.move_id.nc_vat_settlement_group_id for line in detail.line_ids))
        self.assertTrue(detail.line_ids.filtered(lambda line: line.kind == 'output').source_id)
        self.assertFalse(self.env['ncollection.vat.position.detail'].nc_open_for(
            self.output_vat, self.env.company, date(2026, 12, 31)), 'not a settlement account: normal drill')
