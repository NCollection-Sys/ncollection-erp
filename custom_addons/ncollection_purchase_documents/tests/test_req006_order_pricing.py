# -*- coding: utf-8 -*-
"""REQ-006: RFQ / purchase order lines carry the invoice line tools; vendor bills never take a discount twice.
Synthetic data only."""
from odoo import Command
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'req006')
class TestReq006PurchaseOrderPricing(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.vendor = cls.env['res.partner'].create({'name': 'REQ006 Synthetic Supplier'})
        cls.tax = cls.env['account.tax'].create({'name': 'REQ006 Input VAT 5', 'amount': 5.0,
                                                 'type_tax_use': 'purchase'})
        cls.product = cls.env['product.product'].create({
            'name': 'REQ006 Purchased Item', 'standard_price': 100.0, 'type': 'consu', 'purchase_method': 'purchase',
            'supplier_taxes_id': [Command.set(cls.tax.ids)]})

    def _order(self, qty=4.0, price=50.0):
        return self.env['purchase.order'].create({
            'partner_id': self.vendor.id,
            'order_line': [Command.create({'product_id': self.product.id, 'product_qty': qty, 'price_unit': price,
                                           'tax_ids': [Command.set(self.tax.ids)]})],
        })

    def _bill(self, order, qty=None):
        action = order.action_create_invoice()
        bill = self.env['account.move'].browse(action['res_id'])
        if qty is not None:
            bill.invoice_line_ids.filtered(lambda line: line.display_type == 'product').quantity = qty
        return bill

    def test_fixed_discount_on_rfq_and_totals(self):
        order = self._order()
        line = order.order_line
        line.nc_discount_amount = 30.0
        self.assertEqual(line.nc_discount_mode, 'amount')
        self.assertAlmostEqual(line.price_subtotal, 170.0)
        self.assertAlmostEqual(order.nc_total_discount, 30.0)
        self.assertAlmostEqual(order.nc_total_after_discount, 170.0)
        line.nc_total_incl = 210.0
        self.assertAlmostEqual(line.price_total, 210.0, places=2)

    def test_partial_bills_sum_to_the_order(self):
        order = self._order(qty=4.0)
        order.order_line.nc_discount_amount = 10.0
        order.button_confirm()
        first = self._bill(order, qty=1.0)
        first.invoice_date = first.date
        first.action_post()
        second = self._bill(order)  # remaining 3
        second.invoice_date = second.date
        second.action_post()
        self.assertAlmostEqual(first.amount_untaxed + second.amount_untaxed, 190.0, places=2)
        self.assertAlmostEqual(first.amount_untaxed + second.amount_untaxed, order.amount_untaxed, places=2)

    def test_printed_order_shows_discount_summary(self):
        order = self._order()
        order.order_line.nc_discount_amount = 30.0
        html = self.env['ir.actions.report']._render_qweb_html(
            'purchase.action_report_purchase_order', order.ids)[0].decode()
        self.assertIn('nc_total_discount', html)
        self.assertIn('170.00', html)

    def test_custom_print_title_on_rfq_and_order(self):
        order = self._order()
        order.write({'nc_print_title_enabled': True, 'nc_print_title': 'REQ006 SUPPLY ORDER'})
        for report in ('purchase.report_purchase_quotation', 'purchase.action_report_purchase_order'):
            html = self.env['ir.actions.report']._render_qweb_html(report, order.ids)[0].decode()
            self.assertIn('REQ006 SUPPLY ORDER', html)
