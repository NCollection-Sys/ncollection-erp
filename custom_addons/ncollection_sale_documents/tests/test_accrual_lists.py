# -*- coding: utf-8 -*-
from odoo import Command
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestSaleAccrualLists(TransactionCase):

    def test_a_line_is_listed_until_the_invoice_catches_up(self):
        product = self.env['product.product'].create(
            {'name': 'Service', 'type': 'service', 'invoice_policy': 'delivery'})
        order = self.env['sale.order'].create({
            'partner_id': self.env['res.partner'].create({'name': 'Customer'}).id,
            'order_line': [Command.create({'product_id': product.id, 'product_uom_qty': 4, 'price_unit': 25.0,
                                           'tax_ids': [Command.clear()]})]})
        order.action_confirm()
        line, Line = order.order_line, self.env['sale.order.line']
        mine = [('order_id', '=', order.id)]
        self.assertFalse(Line.search(mine + [('nc_accrual', 'in', ('to_invoice', 'ahead'))]))
        line.qty_delivered = 3
        self.assertEqual(Line.search(mine + [('nc_accrual', '=', 'to_invoice')]), line)
        self.assertAlmostEqual(line.nc_accrual_amount, 75.0)
        invoice = order._create_invoices()
        invoice.action_post()
        self.assertFalse(Line.search(mine + [('nc_accrual', '=', 'to_invoice')]))
        line.qty_delivered = 1
        self.assertEqual(Line.search(mine + [('nc_accrual', '=', 'ahead')]), line)
        self.assertAlmostEqual(line.nc_accrual_amount, 50.0)
