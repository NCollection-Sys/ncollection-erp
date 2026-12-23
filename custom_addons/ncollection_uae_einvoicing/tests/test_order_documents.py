# -*- coding: utf-8 -*-
"""What an ORDER has (money discount, freight, global discount) reaches the e-invoice of each partial invoice and of
the credit note with exactly the figures of the books. Needs the sales side of REQ-006."""
from odoo.fields import Command
from odoo.tests import tagged

from .common import EInvoiceCase


@tagged('post_install', '-at_install')
class TestOrderDocuments(EInvoiceCase):

    def setUp(self):
        super().setUp()
        if not hasattr(self.env.get('sale.order'), '_nc_set_charges'):
            self.skipTest('needs ncollection_sale_charges')
        account = self.env['account.account'].search(
            [('account_type', '=', 'income'), ('company_ids', 'in', self.company.ids)], limit=1)
        self.freight, self.rebate = self.env['ncollection.invoice.adjustment.type'].create([
            {'name': name, 'kind': kind, 'value_mode': 'fixed', 'tax_mode': 'lines', 'applies_to': 'both',
             'account_id': account.id, 'company_id': self.company.id, 'sequence': sequence}
            for name, kind, sequence in (('Global rebate', 'discount', 1), ('Freight', 'charge', 2))][::-1])
        self.product.invoice_policy = 'order'

    def _order(self, currency=None):
        pricelist = self.env['product.pricelist'].create({
            'name': 'E-invoice test', 'company_id': self.company.id,
            'currency_id': (currency or self.company.currency_id).id})
        order = self.env['sale.order'].create({
            'partner_id': self.buyer.id, 'company_id': self.company.id, 'pricelist_id': pricelist.id,
            'order_line': [Command.create({
                'product_id': self.product.id, 'product_uom_qty': 3.0, 'price_unit': 1000.0,
                'tax_ids': [Command.set(self.tax_s.ids)]})]})
        order.order_line.write({'nc_discount_mode': 'amount', 'nc_discount_fixed': 100.0})
        order._nc_set_charges({self.rebate: 33.33, self.freight: 50.0})
        order.action_confirm()
        return order

    def _figures(self, move):
        """Prepare and build the e-invoice; its totals, which must be those of the books."""
        record = self._einvoice(move)
        record.action_prepare()
        self.assertEqual(record.local_state, 'ready', record.validation_ids.mapped('message'))
        record.action_generate_xml()
        xml = record.sudo().xml_attachment_id.raw.decode()
        currency = move.currency_id.name
        for tag, amount in (('TaxExclusiveAmount', move.amount_untaxed), ('PayableAmount', move.amount_total)):
            self.assertIn('<cbc:%s currencyID="%s">%.2f<' % (tag, currency, amount), xml)
        return record, xml

    def test_two_partial_invoices_and_a_credit_note(self):
        order = self._order()
        self.assertEqual(round(order.amount_untaxed, 2), 2916.67)  # 3000 - 100 - 33.33 + 50
        first = order._create_invoices()
        first.invoice_line_ids.filtered(lambda line: line.product_id == self.product).quantity = 1.0
        first.action_post()
        second = order._create_invoices()
        second.action_post()
        self.assertEqual(round(first.amount_untaxed + second.amount_untaxed, 2), 2916.67)
        for move in first | second:
            last, _xml = self._figures(move)
            kinds = {line.adjustment: line.reason for line in last.line_ids if line.adjustment}
            self.assertLessEqual(set(kinds.items()), {('allowance', 'Global rebate'), ('charge', 'Freight')})
        reversal = self.env['account.move.reversal'].with_context(
            active_model='account.move', active_ids=second.ids).create(
                {'journal_id': second.journal_id.id, 'reason': 'Returned'})
        refund = self.env['account.move'].browse(reversal.reverse_moves()['res_id'])
        if refund.state == 'draft':
            refund.action_post()
        self.assertEqual(refund.amount_total, second.amount_total)
        self._validated(last)  # a credit note waits for its original
        record = self._einvoice(refund, credit_reason='DL8.61.1.D')
        record.action_prepare()
        self.assertEqual(record.local_state, 'ready', record.validation_ids.mapped('message'))
        self.assertEqual(sorted(line.adjustment or 'item' for line in record.line_ids),
                         sorted(line.adjustment or 'item' for line in last.line_ids), 'the same lines, given back')
        record.action_generate_xml()
        self.assertIn('<cbc:PayableAmount currencyID="AED">%.2f<' % refund.amount_total,
                      record.sudo().xml_attachment_id.raw.decode())

    def test_foreign_currency(self):
        usd = self.env.ref('base.USD')
        usd.active = True
        self.env['res.currency.rate'].create({
            'currency_id': usd.id, 'company_id': self.company.id, 'name': '2026-01-01',
            'inverse_company_rate': 3.6725})
        invoice = self._order(usd)._create_invoices()
        invoice.action_post()
        self.assertEqual(invoice.currency_id, usd)
        _record, xml = self._figures(invoice)
        self.assertIn('currencyID="AED">%.2f<' % abs(invoice.amount_tax_signed), xml)
