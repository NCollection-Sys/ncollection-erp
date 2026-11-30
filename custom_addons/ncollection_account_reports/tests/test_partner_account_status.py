# -*- coding: utf-8 -*-
"""Requirement 05: Customer / Supplier account status (Fully Paid / Over Paid / Over Due / Partially Paid / Not Yet
Due) is decided by accounting facts - due dates of the open items, the account's side, rounding - never by the sign
alone; and the Balance button shows the partner's real balance, the Summary's own closing figure."""
from datetime import timedelta

from odoo import Command, fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.tests import tagged


@tagged('post_install', '-at_install')
class TestPartnerAccountStatus(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.today = fields.Date.today()
        cls.customer = cls.env['res.partner'].create({'name': 'AS Customer', 'customer_rank': 1})
        cls.supplier = cls.env['res.partner'].create({'name': 'AS Supplier', 'supplier_rank': 1})

    def _doc(self, partner, amount, move_type='out_invoice', due_in=0):
        move = self.env['account.move'].create({
            'move_type': move_type, 'partner_id': partner.id,
            'invoice_date': self.today + timedelta(days=min(due_in, 0)),
            'invoice_date_due': self.today + timedelta(days=due_in),
            'invoice_line_ids': [Command.create({'name': 'x', 'quantity': 1, 'price_unit': amount,
                                                 'tax_ids': [Command.clear()]})]})
        move.action_post()
        return move

    def _pay(self, move, amount):
        self.env['account.payment.register'].with_context(active_model='account.move', active_ids=move.ids).create(
            {'amount': amount})._create_payments()

    def _status(self, partner, side='customer'):
        partner.invalidate_recordset()
        return partner['nc_%s_status' % side]

    def test_not_yet_due_is_never_over_due(self):
        self._doc(self.customer, 100.0, due_in=10)
        self.assertEqual(self._status(self.customer), 'outstanding')
        self.assertEqual(dict(self.customer._fields['nc_customer_status'].selection)['outstanding'], 'Not Yet Due')

    def test_past_due_is_over_due_even_when_partly_paid(self):
        inv = self._doc(self.customer, 100.0, due_in=-5)
        self.assertEqual(self._status(self.customer), 'overdue')
        self._pay(inv, 40.0)
        self.assertEqual(self._status(self.customer), 'overdue', 'the overdue remainder is still overdue')
        self._pay(inv, 60.0)
        self.assertEqual(self._status(self.customer), 'settled')
        self.assertEqual(dict(self.customer._fields['nc_customer_status'].selection)['settled'], 'Fully Paid')

    def test_partly_paid_and_not_due_is_partially_paid(self):
        inv = self._doc(self.customer, 100.0, due_in=15)
        self._pay(inv, 30.0)
        self.assertEqual(self._status(self.customer), 'partial')

    def test_multiple_invoices_one_overdue(self):
        self._doc(self.customer, 100.0, due_in=20)
        self._doc(self.customer, 50.0, due_in=-1)
        self.assertEqual(self._status(self.customer), 'overdue')

    def test_credit_balance_is_over_paid(self):
        self.env['account.payment'].create({'payment_type': 'inbound', 'partner_type': 'customer',
                                            'partner_id': self.customer.id, 'amount': 25.0}).action_post()
        self.assertEqual(self._status(self.customer), 'credit')
        self.assertEqual(dict(self.customer._fields['nc_customer_status'].selection)['credit'], 'Over Paid')

    def test_supplier_side_signs(self):
        self._doc(self.supplier, 70.0, 'in_invoice', due_in=-3)
        self.assertEqual(self._status(self.supplier, 'supplier'), 'overdue')
        supplier2 = self.env['res.partner'].create({'name': 'AS Supplier 2', 'supplier_rank': 1})
        self._doc(supplier2, 70.0, 'in_invoice', due_in=30)
        self.assertEqual(self._status(supplier2, 'supplier'), 'outstanding')

    def test_balance_button_shows_the_summary_closing_balance(self):
        inv = self._doc(self.customer, 930.0, due_in=5)
        self.assertAlmostEqual(inv.nc_partner_balance, 930.0)
        self.assertEqual(inv.nc_partner_balance_currency_id, inv.company_id.currency_id)
        self._pay(inv, 30.0)
        inv.invalidate_recordset()
        self.assertAlmostEqual(inv.nc_partner_balance, 900.0, msg='follows the payment')
        bill = self._doc(self.supplier, 18360.0, 'in_invoice', due_in=5)
        self.assertAlmostEqual(bill.nc_partner_balance, -18360.0, msg='a supplier we owe is negative, as the Summary')
        action = bill.action_nc_partner_balance()
        data = self.env['ncollection.report.service'].nc_report_run(
            action['context']['nc_report_model'], action['context']['nc_report_filters'])
        rows = [r for r in data['rows'] if r.get('partner_id') == self.supplier.id]
        self.assertAlmostEqual(rows[-1]['running_balance'], bill.nc_partner_balance)
        payment = self.env['account.payment'].create({'payment_type': 'outbound', 'partner_type': 'supplier',
                                                      'partner_id': self.supplier.id, 'amount': 360.0})
        self.assertAlmostEqual(payment.nc_partner_balance, -18360.0, msg='a draft payment is not posted yet')
        payment.action_post()
        payment.invalidate_recordset()
        self.assertAlmostEqual(payment.nc_partner_balance, -18000.0)
