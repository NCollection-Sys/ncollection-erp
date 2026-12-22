# -*- coding: utf-8 -*-
"""REQ-006 E: RFQ -> purchase order -> receipt -> vendor bills -> refund, with a money discount, end to end."""
from odoo import Command, fields
from odoo.exceptions import ValidationError
from odoo.tests import Form, TransactionCase, tagged


@tagged('post_install', '-at_install', 'req006')
class TestReq006PurchaseWorkflow(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.vendor = cls.env['res.partner'].create({'name': 'Synthetic Vendor'})
        cls.product = cls.env['product.product'].create({
            'name': 'Synthetic Part', 'type': 'consu', 'purchase_method': 'purchase'})
        if 'is_storable' in cls.product._fields:
            cls.product.is_storable = True

    def _order(self, **vals):
        return self.env['purchase.order'].create({'partner_id': self.vendor.id, 'order_line': [
            Command.create({'display_type': 'line_section', 'name': 'Parts', 'product_qty': 0, 'sequence': 1}),
            Command.create({'product_id': self.product.id, 'product_qty': 4, 'price_unit': 25.0, 'tax_ids': False,
                            'nc_discount_mode': 'amount', 'nc_discount_fixed': 10.0, 'sequence': 2}),
            Command.create({'display_type': 'line_note', 'name': 'Handle with care', 'product_qty': 0,
                            'sequence': 3})], **vals})

    def _bill(self, order):
        order.action_create_invoice()
        bill = order.invoice_ids.sorted('id')[-1]
        bill.invoice_date = fields.Date.today()
        return bill

    def test_order_bill_refund_and_bill_again(self):
        order = self._order()
        order.button_confirm()
        self.assertEqual(order.amount_untaxed, 90.0)
        bill = self._bill(order)
        self.assertEqual(bill.amount_untaxed, 90.0)
        self.assertEqual(bill.invoice_line_ids.sorted('sequence').mapped('display_type'),
                         ['line_section', 'product', 'line_note'], 'sections and notes keep their place')
        bill.action_post()
        self.assertEqual(sum(bill.line_ids.mapped('balance')), 0.0)
        self.assertEqual(-bill.line_ids.filtered(lambda li: li.display_type == 'payment_term').balance, 90.0)
        refund = bill._reverse_moves([{'invoice_date': fields.Date.today()}])
        refund.action_post()
        self.assertEqual(refund.amount_untaxed, 90.0, 'a refund gives back what was billed, the discount included')
        again = self._bill(order)
        self.assertEqual(again.amount_untaxed, 90.0, 'after a full refund the discount is available again, once')

    def _received(self, qty, price=100.0, discount=100.0, **vals):
        self.product.purchase_method = 'receive'
        order = self.env['purchase.order'].create(dict({'partner_id': self.vendor.id, 'order_line': [Command.create({
            'product_id': self.product.id, 'product_qty': qty, 'price_unit': price, 'tax_ids': False,
            'nc_discount_mode': 'amount', 'nc_discount_fixed': discount})]}, **vals))
        order.button_confirm()
        return order

    def _receive(self, order, qty):
        # the received quantity as the stock moves would report it
        order.order_line.qty_received_method = 'manual'
        order.order_line.qty_received = qty
        return self._bill(order)

    def test_a_return_is_refunded_with_its_own_share(self):
        order = self._received(3)
        self._receive(order, 3).action_post()
        refund = self._receive(order, 2)
        self.assertEqual(refund.move_type, 'in_refund')
        self.assertEqual((refund.invoice_line_ids.quantity, refund.invoice_line_ids.nc_discount_fixed), (1.0, 33.33))
        self.assertEqual(refund.amount_untaxed, 66.67)

    def test_a_return_before_everything_is_billed(self):
        order = self._received(10)
        self._receive(order, 4).action_post()
        refund = self._receive(order, 3)
        self.assertEqual((refund.move_type, refund.amount_untaxed), ('in_refund', 90.0))

    def test_bills_in_two_currencies_give_the_discount_once(self):
        company = self.env.company.currency_id
        other = self.env['res.currency'].with_context(active_test=False).search(
            [('id', '!=', company.id), ('name', 'in', ('EUR', 'USD', 'GBP'))], limit=1)
        other.active = True
        self.env['res.currency.rate'].search([('currency_id', 'in', (company | other).ids)]).unlink()
        self.env['res.currency.rate'].create({'currency_id': other.id, 'name': '2020-01-01', 'rate': 0.25})
        order = self._received(4)
        first = self._receive(order, 2)
        line = first.invoice_line_ids
        first.write({'currency_id': other.id})
        line.write({'price_unit': 25.0, 'nc_discount_fixed': 12.5})
        first.action_post()
        self.assertEqual(self._receive(order, 4).invoice_line_ids.nc_discount_fixed, 50.0,
                         'the other half, not 100 minus a figure of another currency')

    def test_a_bill_in_another_unit_counts_its_real_quantity(self):
        dozen = self.env.ref('uom.product_uom_dozen')
        order = self._received(3, price=120.0, discount=30.0)
        line = order.order_line
        line.product_uom_id = dozen
        line.write({'price_unit': 120.0, 'nc_discount_mode': 'amount', 'nc_discount_fixed': 30.0})
        first = self._receive(order, 1)
        first.invoice_line_ids.write({'product_uom_id': self.product.uom_id.id, 'quantity': 12, 'price_unit': 10.0,
                                      'nc_discount_fixed': 10.0})
        first.action_post()
        self.assertEqual(self._receive(order, 2).invoice_line_ids.nc_discount_fixed, 10.0)

    def test_the_form_keeps_the_money_discount_over_the_vendor_price(self):
        self.product.seller_ids = [Command.create({'partner_id': self.vendor.id, 'price': 100.0, 'discount': 10.0})]
        form = Form(self.env['purchase.order'])
        form.partner_id = self.vendor
        with form.order_line.new() as row:
            row.product_id = self.product
            row.product_qty = 3
            row.nc_discount_amount = 50.0
            row.product_qty = 4
        order = form.save()
        self.assertEqual((order.order_line.nc_discount_mode, order.order_line.nc_discount_fixed), ('amount', 50.0))
        self.assertEqual(order.amount_untaxed, 350.0)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            order.order_line.write({'nc_discount_fixed': 300.0, 'product_qty': 1})

    def test_the_receipt_price_uses_the_exact_discount(self):
        order = self._received(1, price=100000.0, discount=333.33)
        self.assertAlmostEqual(order.order_line.price_unit_discounted, 99666.67, places=2)

    def test_a_cancelled_bill_frees_its_share(self):
        order = self._order()
        order.button_confirm()
        first = self._bill(order)
        first.button_cancel()
        self.assertEqual(self._bill(order).amount_untaxed, 90.0)

    def test_foreign_currency_discount_is_in_the_order_currency(self):
        currency = self.env['res.currency'].with_context(active_test=False).search(
            [('id', '!=', self.env.company.currency_id.id), ('name', 'in', ('EUR', 'USD', 'GBP'))], limit=1)
        currency.active = True
        currency.rate_ids.unlink()
        self.env['res.currency.rate'].create({'currency_id': currency.id, 'rate': 0.25, 'name': '2020-01-01'})
        order = self._order(currency_id=currency.id)
        order.button_confirm()
        bill = self._bill(order)
        self.assertEqual((bill.currency_id, bill.amount_untaxed), (currency, 90.0))
        bill.action_post()
        self.assertAlmostEqual(bill.amount_untaxed_signed, -360.0, 2)

    def test_the_receipt_is_valued_at_the_discounted_price(self):
        order = self._order()
        order.button_confirm()
        if 'picking_ids' not in order._fields:
            return      # Purchase without Inventory: nothing to receive
        picking = order.picking_ids
        picking.move_ids.quantity = 4
        picking.move_ids.picked = True
        picking.button_validate()
        self.assertEqual(picking.state, 'done')
        self.assertEqual(order.order_line.filtered('product_id').qty_received, 4)
        if 'value' in picking.move_ids._fields:     # stock_account: the inventory value of the receipt
            self.assertAlmostEqual(picking.move_ids.value, 90.0, 2, 'stock is valued at what the vendor is paid')
