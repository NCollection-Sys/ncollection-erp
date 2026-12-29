# -*- coding: utf-8 -*-
from odoo import Command
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestPurchaseAccrualLists(TransactionCase):

    def test_a_received_line_waits_for_its_bill(self):
        product = self.env['product.product'].create(
            {'name': 'Service', 'type': 'service', 'purchase_method': 'receive'})
        order = self.env['purchase.order'].create({
            'partner_id': self.env['res.partner'].create({'name': 'Supplier'}).id,
            'order_line': [Command.create({'product_id': product.id, 'product_qty': 4, 'price_unit': 25.0,
                                           'tax_ids': [Command.clear()]})]})
        order.button_confirm()
        line, Line = order.order_line, self.env['purchase.order.line']
        mine = [('order_id', '=', order.id)]
        self.assertFalse(Line.search(mine + [('nc_accrual', 'in', ('to_invoice', 'ahead'))]))
        line.qty_received = 3
        self.assertEqual(Line.search(mine + [('nc_accrual', '=', 'to_invoice')]), line)
        self.assertFalse(Line.search(mine + [('nc_accrual', '=', 'ahead')]))
        self.assertAlmostEqual(line.nc_accrual_amount, 75.0)
